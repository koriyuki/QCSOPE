"""校正量測的工作階段：以控制系統的模型產生 PIR，透過驅動執行並取回點擊樣式。

A calibration measurement session: build a PIR from the control system's model, run it through the
drivers and read back the click patterns.

``LabSession`` 只透過 :class:`~qcsope.backends.drivers.DriverSet` 接觸實驗室；``model`` 是控制系統對
裝置的認識（設計 + 已有的校正），用來決定偵測視窗與光路拓撲，永遠不是隱藏的真實裝置。
``LabSession`` touches the lab only through a :class:`~qcsope.backends.drivers.DriverSet`; ``model`` is
the control system's knowledge of the device (design + calibrations so far), used for detection
windows and topology — never the hidden true device.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import DriverSet, apply_control
from qcsope.compiler.pir import Instruction, PhysicalIR, StaticSetting
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import BackendError
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorResponse, SourceEmission
from qcsope.physics.env_model import EnvironmentModel

__all__ = ["Counts", "LabSession"]


@dataclass(frozen=True, slots=True)
class Counts:
    """一次量測的點擊統計 / click statistics of one measurement.

    Attributes:
        detectors: 探測器順序 / detector order.
        shots: shot 數 / number of shots.
        patterns: 點擊樣式（每個探測器是否點擊）→ shot 數 / click pattern → shots.
        controls: 量測時的控制量 / controls during the measurement.
    """

    detectors: tuple[str, ...]
    shots: int
    patterns: Mapping[tuple[bool, ...], int]
    controls: Mapping[str, float] = field(default_factory=dict)

    def clicks(self, detector: str) -> int:
        """該探測器點擊的 shot 數 / shots in which the detector clicked."""
        j = self.detectors.index(detector)
        return sum(n for p, n in self.patterns.items() if p[j])

    def coincidences(self, a: str, b: str) -> int:
        """兩個探測器同時點擊的 shot 數 / shots in which both clicked."""
        i, j = self.detectors.index(a), self.detectors.index(b)
        return sum(n for p, n in self.patterns.items() if p[i] and p[j])

    def cell(self, pattern: Sequence[bool]) -> int:
        """特定點擊樣式的 shot 數 / shots with exactly this pattern."""
        return int(self.patterns.get(tuple(bool(x) for x in pattern), 0))


class LabSession:
    """校正量測 / calibration measurements.

    Args:
        drivers: 實驗室驅動 / lab drivers.
        model: 控制系統的裝置模型 / the control system's device model.
        window_s: 偵測視窗最小寬度 / minimum detection-window width.
    """

    def __init__(self, drivers: DriverSet, model: RealizedDevice, window_s: float = 2e-9) -> None:
        self.drivers = drivers
        self.model = model
        self.window_s = float(window_s)
        f = model.device.f_rep_hz
        self.slot_s = 1.0 / f if f else 12.5e-9
        self.shots_used = 0
        self._touched: dict[str, float] = {}

    # -- topology helpers --------------------------------------------------------------------------
    def wavelength(self, source: str) -> float:
        comp = self.model.device.components[source]
        if comp.type == "spdc_source":
            return 2.0 * self.model.resolve(f"{source}.pump_wavelength").value_si
        return self.model.resolve(f"{source}.wavelength").value_si

    def builder(self, controls: Mapping[str, float], source: str) -> NetworkBuilder:
        """控制量下的模型光路建構器 / the model's network builder under the given controls."""
        rt = self.model.device.runtime_state()
        for path, v in controls.items():
            rt.set(path, float(v), 0.0)
        env = EnvironmentModel.from_device(self.model).nominal()
        return NetworkBuilder(self.model, rt, env, self.wavelength(source))

    # -- measurements ------------------------------------------------------------------------------
    def pir(
        self, sources: Sequence[str], detectors: Sequence[str], controls: Mapping[str, float]
    ) -> PhysicalIR:
        """量測用的 PIR（視窗由模型的到達時間決定）/ the measurement PIR (windows from model arrivals)."""
        nb = self.builder(controls, sources[0])
        starts: list[PortMode] = []
        delays: list[float] = []
        for sid in sources:
            em = nb.action(sid)
            if not isinstance(em, SourceEmission):
                raise BackendError("BACK-E002", f"{sid} 不是光源", f"{sid} is not a source")
            starts.extend(PortMode(f"{sid}.{m}", em.polarization.get(m, "")) for m in em.modes_out)
            delays.append(em.emission_delay_s)
        net = nb.network(starts)
        arrival: dict[str, list[float]] = {}
        for lab, d in zip(net.modes_out, net.delays_s, strict=True):
            arrival.setdefault(lab.split(":", 1)[0], []).append(float(d))
        t_emit = float(np.mean(delays)) if delays else 0.0
        instr = [Instruction(0, 0.0, "trigger_source", s) for s in sources]
        for det in detectors:
            resp = nb.action(det)
            if not isinstance(resp, DetectorResponse):
                raise BackendError("BACK-E002", f"{det} 不是探測器", f"{det} is not a detector")
            width = max(self.window_s, 10.0 * resp.jitter_sigma_s)
            t = t_emit + float(np.mean(arrival.get(det, [0.0])))
            slot = int(t // self.slot_s)
            instr.append(
                Instruction(
                    slot, t - slot * self.slot_s - width / 2.0, "detect_window", det, None, None, width
                )
            )
        return PhysicalIR(
            device_hash=self.model.device.hash(),
            clock_source="pump_laser",
            slot_s=self.slot_s,
            static_settings=tuple(
                StaticSetting(p.split(".", 1)[0], p.split(".", 1)[1], float(v), "")
                for p, v in sorted(controls.items())
            ),
            instructions=tuple(instr),
            logical_bits=(),
            metadata={"circuit": "calibration", "wavelength_m": self.wavelength(sources[0])},
        )

    def measure(
        self,
        sources: Sequence[str],
        detectors: Sequence[str],
        controls: Mapping[str, float],
        shots: int,
    ) -> Counts:
        """設定控制量、觸發並計算點擊樣式 / set controls, trigger and tally click patterns."""
        rt0 = self.model.device.runtime_state()
        for path, v in controls.items():
            if path not in self._touched:
                self._touched[path] = float(rt0.get(path)) if rt0.has(path) else 0.0
            apply_control(self.drivers, path, float(v))
        pir = self.pir(sources, detectors, controls)
        self.drivers.timing.configure_sequence(pir)
        self.drivers.detectors.start()
        self.drivers.timing.trigger(int(shots))
        self.drivers.detectors.stop()
        stream = self.drivers.detectors.get_timestamps()
        self.shots_used += int(shots)
        clicked = np.zeros((int(shots), len(detectors)), dtype=bool)
        windows = pir.windows()
        for j, det in enumerate(detectors):
            if det not in stream.detector_table:
                continue
            k = stream.detector_table.index(det)
            start, width = windows[det]
            sel = stream.detector == k
            t_in_shot = stream.t_click_s[sel] - stream.shot[sel] * stream.slot_s
            hit = (t_in_shot >= start) & (t_in_shot <= start + width)
            clicked[stream.shot[sel][hit], j] = True
        return Counts(tuple(detectors), int(shots), _tally(clicked), dict(controls))

    def restore(self) -> None:
        """把量測動過的控制量還原為模型的初始 runtime 值（避免殘留的加熱功率經熱串擾影響之後的量測）。
        Restore every control touched by a measurement to the model's initial runtime value (so a
        leftover heater power cannot bias later measurements through thermal crosstalk)."""
        for path, v in self._touched.items():
            apply_control(self.drivers, path, v)
        self._touched.clear()

    def dark_counts(self, detectors: Sequence[str], duration_s: float) -> dict[str, int]:
        """光源關閉時的自由計數 / free-running counts with all sources off."""
        self.drivers.detectors.start()
        self.drivers.timing.wait(float(duration_s))
        self.drivers.detectors.stop()
        counts = self.drivers.detectors.get_counts()
        return {d: int(counts.get(d, 0)) for d in detectors}


def _tally(clicked: NDArray[np.bool_]) -> dict[tuple[bool, ...], int]:
    if clicked.shape[1] == 0:
        return {(): int(clicked.shape[0])}
    weights = 1 << np.arange(clicked.shape[1])
    codes = clicked.astype(np.int64) @ weights
    vals, cnt = np.unique(codes, return_counts=True)
    n = clicked.shape[1]
    return {tuple(bool((int(v) >> j) & 1) for j in range(n)): int(c) for v, c in zip(vals, cnt, strict=True)}
