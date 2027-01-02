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

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.base import checked_shots
from qcsope.backends.drivers import (
    DriverSet,
    TimeTagStream,
    apply_control,
    brief,
    put_back,
    recording,
    require_guard,
    restore_controls,
)
from qcsope.compiler.pir import Instruction, PhysicalIR, StaticSetting, photon_sequence
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import BackendError, HardwareError, choices
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.electronics import detection_window
from qcsope.physics.env_model import EnvironmentModel

__all__ = ["Counts", "LabSession", "count_clicks"]


@dataclass(frozen=True, slots=True)
class Counts:
    """一次量測的點擊統計 / click statistics of one measurement.

    Attributes:
        detectors: 探測器順序 / detector order.
        shots: shot 數 / number of shots.
        patterns: 點擊樣式（每個探測器是否點擊）→ shot 數 / click pattern → shots.
        controls: 量測時的控制量；儀器沒有照要求設定時是讀回的值 / controls during the measurement: the values
            read back where an instrument did not do as requested.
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

    Raises:
        HardwareError: HW-E001，真實儀器沒有經由 ``open_lab`` 連線 / real instruments that are not connected through
            ``open_lab``.
    """

    def __init__(self, drivers: DriverSet, model: RealizedDevice, window_s: float = 2e-9) -> None:
        require_guard(drivers)
        self.drivers = drivers
        self.model = model
        self.window_s = float(window_s)
        f = model.device.f_rep_hz
        self.slot_s = 1.0 / f if f else 12.5e-9
        self.shots_used = 0
        self._touched: dict[str, float] = {}

    # -- scan interface used by the routines -------------------------------------------------------
    # 校正流程只透過這三個方法量測，所以同一流程可用在真實儀器、錄製與離線資料上 / routines measure only
    # through these three methods, so the same routine runs on instruments, while recording, and on
    # recorded data
    def available(self, target: str) -> bool:
        """這個對象是否有得量 / whether this target can be measured."""
        return True

    def scan(
        self,
        target: str,
        sources: Sequence[str],
        detectors: Sequence[str],
        points: Sequence[Mapping[str, float]],
        shots: int,
    ) -> list[Counts]:
        """依序量測 ``points``。流程必須使用回傳的 ``controls`` 與 ``shots``：儀器實際設定的值與離線資料的
        取樣點可能與要求的不同。Measure ``points`` in order. Routines must use the returned ``controls`` and
        ``shots``: what an instrument really set, and the points of recorded data, may differ from the
        request.

        允差之內視為照要求設定，保留要求的值：之後的執行也以要求的值下指令，所以電源的小幅刻度誤差在校正與執行
        之間抵消（spec §12.5 測試 C：同一份 PIR 在虛擬與真實後端一致）。只要有一點超出允差，要求的值就不能描述
        元件的響應，這個控制量在整個掃描都改用儀器回報的值（spec §6.3 規則 4、§12.6.4 規則 4）；一個掃描不混用
        兩種刻度。
        Within the tolerance the request counts as carried out and is kept: later runs give their commands as
        requested values too, so a small scale error of a supply cancels between calibration and run (spec
        §12.5 Test C: the same PIR agrees on the virtual and the real back end). Once a single point exceeds
        it, requested values no longer describe the response of the component, and that control takes the
        values the instrument reports (spec §6.3 rule 4, §12.6.4 rule 4) throughout the scan: one scan never
        mixes the two scales.
        """
        mark = self.drivers.mark()
        rows, back = [], []
        for p in points:
            rows.append(self.measure(sources, detectors, p, shots))
            back.append({k: self.drivers.reported(k, v) for k, v in p.items()})
        off = self.drivers.deviating(mark)
        if not off:
            return rows
        return [
            replace(c, controls={k: b[k] if k in off else v for k, v in c.controls.items()})
            for c, b in zip(rows, back, strict=True)
        ]

    def derive(self, model: RealizedDevice | None = None, window_s: float | None = None) -> LabSession:
        """同一實驗室、不同模型或視窗的工作階段 / the same lab with another model or window."""
        out = LabSession(self.drivers, model or self.model, window_s or self.window_s)
        return self._share(out)

    def _share(self, sub: LabSession) -> LabSession:
        # 共用「動過的控制量」，任一個 restore 都會全部還原 / share the touched controls, so that restoring
        # either session puts everything back
        sub._touched = self._touched
        return sub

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
    def _ids(self, near: str, *types: str) -> str:
        """此裝置中這些型別的元件（修正建議用）/ the components of these types on this device, for fix hints."""
        return choices((c for c, x in self.model.device.components.items() if x.type in types), near)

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
                raise BackendError(
                    "BACK-E002",
                    f"{sid} 不是光源",
                    f"{sid} is not a source",
                    "以 qd_single_photon_source 或 spdc_source 型別的元件作為 sources；此裝置有："
                    f"{self._ids(sid, 'qd_single_photon_source', 'spdc_source')}",
                    "use components of type qd_single_photon_source or spdc_source as sources; this "
                    "device has: "
                    f"{self._ids(sid, 'qd_single_photon_source', 'spdc_source')}",
                )
            starts.extend(PortMode(f"{sid}.{m}", em.polarization.get(m, "")) for m in em.modes_out)
            delays.append(em.emission_delay_s)
        net = nb.network(starts)
        arrival: dict[str, list[float]] = {}
        for lab, d in zip(net.modes_out, net.delays_s, strict=True):
            arrival.setdefault(lab.split(":", 1)[0], []).append(float(d))
        # 此設定下振幅為 0 的探測器，也在光會到達的時間開窗 / a detector with zero amplitude at these settings
        # opens its window when light would arrive, too
        for det, d in nb.path_delays(starts).items():
            arrival.setdefault(det, [d])
        t_emit = float(np.mean(delays)) if delays else 0.0
        windows: dict[str, tuple[float, float]] = {}
        for det in detectors:
            resp = nb.action(det)
            if not isinstance(resp, DetectorPOVM):
                raise BackendError(
                    "BACK-E002",
                    f"{det} 不是探測器",
                    f"{det} is not a detector",
                    f"以 snspd 或 spad 型別的元件作為 detectors；此裝置有：{self._ids(det, 'snspd', 'spad')}",
                    "use components of type snspd or spad as detectors; this device has: "
                    f"{self._ids(det, 'snspd', 'spad')}",
                )
            width = detection_window(nb.rd, det, resp.jitter_sigma_s, self.window_s)
            windows[det] = (t_emit + float(np.mean(arrival.get(det, [0.0]))), width)
        return PhysicalIR(
            device_hash=self.model.device.hash(),
            clock_source="pump_laser",
            slot_s=self.slot_s,
            static_settings=tuple(
                StaticSetting(p.split(".", 1)[0], p.split(".", 1)[1], float(v), "")
                for p, v in sorted(controls.items())
            ),
            instructions=photon_sequence(
                [Instruction(0, 0.0, "trigger_source", s) for s in sources], windows, self.slot_s
            ),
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
        shots = checked_shots(shots)
        mark = self.drivers.mark()
        rt0 = self.model.device.runtime_state()
        for path, v in controls.items():
            if path not in self._touched:
                self._touched[path] = float(rt0.get(path)) if rt0.has(path) else 0.0
            apply_control(self.drivers, path, float(v))
        off = self.drivers.deviating(mark)
        actual = {k: self.drivers.reported(k, v) if k in off else v for k, v in controls.items()}
        pir = self.pir(sources, detectors, actual)
        self.drivers.timing.configure_sequence(pir)
        with recording(self.drivers):
            self.drivers.timing.trigger(shots)
        stream = self.drivers.detectors.get_timestamps()
        self.shots_used += shots
        return count_clicks(stream, pir, detectors, shots, actual)

    def restore(self) -> None:
        """把量測動過的控制量還原為模型的初始 runtime 值（避免殘留的加熱功率經熱串擾影響之後的量測）。
        Restore every control touched by a measurement to the model's initial runtime value (so a
        leftover heater power cannot bias later measurements through thermal crosstalk).

        每個控制量都會嘗試；失敗的留在清單中，可再呼叫一次 / every control is tried; those that fail stay on
        the list, so that calling again retries them.

        Raises:
            HardwareError: HW-E003，列出沒有還原的控制量 / names the controls that could not be restored.
        """
        restore_controls(self.drivers, self._touched)

    @property
    def touched(self) -> tuple[str, ...]:
        """量測動過、還沒還原的控制量 / controls a measurement moved and that are not restored yet."""
        return tuple(self._touched)

    def dark_counts(self, detectors: Sequence[str], duration_s: float) -> dict[str, int]:
        """光源關閉時的自由計數 / free-running counts with all sources off."""
        return self.dark_scan(detectors, duration_s)[0]

    def dark_scan(self, detectors: Sequence[str], duration_s: float) -> tuple[dict[str, int], float]:
        """(暗計數, 實際量測秒數) / (dark counts, seconds actually measured)."""
        laser = self.drivers.laser
        lasers = [c for c, d in self.model.device.components.items() if d.type == "pulsed_laser"]
        # 沒有雷射驅動時，光源不觸發即為關閉 / without a laser driver, untriggered means off
        on = [c for c in lasers if laser.get_emission(c)] if laser is not None else []

        def emit(c: str) -> Callable[[], None]:
            assert laser is not None
            return partial(laser.set_emission, c, True)

        again = {f"{c}.emission": emit(c) for c in on}
        try:
            for c in on:
                assert laser is not None
                laser.set_emission(c, False)
            with recording(self.drivers):
                self.drivers.timing.wait(float(duration_s))
        except BaseException as exc:
            for name, err in put_back(again).items():
                exc.add_note(f"雷射沒有重新開啟 / laser not switched on again: {name}: {brief(err)}")
            raise
        failed = put_back(again)
        if failed:
            why = "; ".join(f"{name}: {brief(err)}" for name, err in failed.items())
            raise HardwareError(
                "HW-E003",
                f"雷射沒有重新開啟：{why}",
                f"lasers could not be switched on again: {why}",
                f"確認雷射的連線與安全聯鎖，並在下一次量測前手動開啟 {', '.join(failed)}；暗計數的資料沒有使"
                "用",
                f"check the connection and the interlock of the laser, and switch {', '.join(failed)} on "
                "by hand before the next measurement; the dark counts were not used",
            )
        counts = self.drivers.detectors.get_counts()
        return {d: int(counts.get(d, 0)) for d in detectors}, float(duration_s)


def count_clicks(
    stream: TimeTagStream,
    pir: PhysicalIR,
    detectors: Sequence[str],
    shots: int,
    controls: Mapping[str, float] | None = None,
) -> Counts:
    """時間標記 → 每個 shot 在偵測視窗內的點擊樣式 / time tags → the click pattern of each shot within the
    detection windows of ``pir``."""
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
    return Counts(tuple(detectors), int(shots), _tally(clicked), dict(controls or {}))


def _tally(clicked: NDArray[np.bool_]) -> dict[tuple[bool, ...], int]:
    if clicked.shape[1] == 0:
        return {(): int(clicked.shape[0])}
    weights = 1 << np.arange(clicked.shape[1])
    codes = clicked.astype(np.int64) @ weights
    vals, cnt = np.unique(codes, return_counts=True)
    n = clicked.shape[1]
    return {tuple(bool((int(v) >> j) & 1) for j in range(n)): int(c) for v, c in zip(vals, cnt, strict=True)}
