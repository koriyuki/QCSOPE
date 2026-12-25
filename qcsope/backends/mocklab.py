"""MockLab：模擬的真實實驗室（spec §12.4）/ MockLab: a simulated real lab (spec §12.4).

``MockLab`` 內部持有一個「隱藏的真實裝置」：同一份 QHDL，以另一個 seed 抽樣製程變異，並加入
未知的校正偏移（MZI 與 EO 的相位偏移、P_π／V_π 誤差、探測器效率與暗計數、波片角度偏移、
Stark 係數、熱串擾）與緩慢的相位漂移。外界只能透過 ``lab.drivers``（spec §12.3 的驅動介面）
接觸它，結果的 manifest 標示 ``twin_level = "V3-mock"``（spec §4.5）。
``MockLab`` holds a hidden "true device": the same QHDL with fabrication variation sampled from a
different seed, plus unknown calibration offsets (MZI and EO phase offsets, P_π / V_π errors,
detector efficiency and dark counts, wave-plate angle offsets, Stark coefficients, thermal crosstalk)
and a slow phase drift. It is reachable only through ``lab.drivers`` (the spec §12.3 driver
interfaces); results are labelled ``twin_level = "V3-mock"`` (spec §4.5).

``reveal(lab)`` 是測試用的「上帝視角」：只有驗收測試可以呼叫，``RealBackend`` 不得 import 本模組
（import-linter 合約 ``real-backend-isolation``，AC-07.4）。
``reveal(lab)`` is the test-only oracle: only acceptance tests may call it, and ``RealBackend`` must not
import this module (import-linter contract ``real-backend-isolation``, AC-07.4).
"""

from __future__ import annotations

import datetime as _dt
import math
import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from qcsope.backends.base import checked_seed
from qcsope.backends.drivers import DriverSet
from qcsope.backends.lab import SimulatedLab
from qcsope.hardware import Device, RealizedDevice
from qcsope.hardware.overlays import Overlay
from qcsope.jsontypes import JSONObject
from qcsope.rng import make_generator

__all__ = ["HiddenSpec", "MockLab", "MockLabTruth", "reveal"]


@dataclass(frozen=True, slots=True)
class HiddenSpec:
    """隱藏擾動的大小 / size of the hidden perturbations.

    Attributes:
        phase_offset: MZI／EO 相位偏移 ~ U(−a, a)（rad）/ phase offsets.
        power_per_pi_rel: P_π 相對誤差 σ / relative σ of P_π.
        v_pi_rel: V_π 相對誤差 σ / relative σ of V_π.
        efficiency_range: 探測器效率 = 設計值 × U(lo, hi) / detector efficiency factor.
        dark_count_range: 暗計數率 = 設計值 × U(lo, hi) / dark-count factor.
        waveplate_offset_sigma: 波片角度偏移 σ（rad）/ wave-plate angle offset σ.
        stark_rel: Stark 係數相對誤差 σ / relative σ of the Stark coefficient.
        crosstalk_rel: 熱串擾 R_th 相對誤差 σ / relative σ of crosstalk R_th.
        source_coupling_range: 量子點光纖耦合 = 設計值 × U(lo, hi) / QD fibre coupling factor.
        drift_sigma: MZI 內部相位漂移率 σ（rad/s）/ σ of the internal-phase drift rate.
    """

    phase_offset: float = math.pi
    power_per_pi_rel: float = 0.05
    v_pi_rel: float = 0.05
    efficiency_range: tuple[float, float] = (0.85, 1.0)
    dark_count_range: tuple[float, float] = (1.0, 3.0)
    waveplate_offset_sigma: float = math.radians(1.0)
    stark_rel: float = 0.10
    crosstalk_rel: float = 0.20
    source_coupling_range: tuple[float, float] = (0.85, 1.0)
    drift_sigma: float = 0.01 / 3600.0


@dataclass(frozen=True, slots=True)
class MockLabTruth:
    """隱藏的真實狀態（只供測試）/ the hidden truth (tests only).

    Attributes:
        realized: 真實裝置（含隱藏校正層）/ the true device incl. the hidden calibration layer.
        hidden: 隱藏校正項 ``元件.參數`` → SI 值 / hidden calibration entries.
        drift_rad_per_s: MZI 相移器 → 漂移率 / shifter → drift rate.
        clock_s: 目前實驗室時間 / current lab time.
    """

    realized: RealizedDevice
    hidden: Mapping[str, float]
    drift_rad_per_s: Mapping[str, float]
    clock_s: float
    extra: JSONObject = field(default_factory=dict)

    def offset_at(self, shifter: str, t_s: float | None = None) -> float:
        """相移器在時間 t 的隱藏相位偏移 / hidden phase offset of a shifter at time t."""
        t = self.clock_s if t_s is None else t_s
        return self.hidden[f"{shifter}.offset"] + self.drift_rad_per_s.get(shifter, 0.0) * t


_TRUTH: weakref.WeakKeyDictionary[MockLab, MockLabTruth] = weakref.WeakKeyDictionary()


class MockLab:
    """模擬的真實實驗室 / a simulated real lab.

    Args:
        device: QHDL 裝置（與 RealBackend 使用的同一份）/ the QHDL device (the same one RealBackend uses).
        seed: 隱藏實體與隱藏偏移的 seed / seed of the hidden instance and offsets.
        hidden: 擾動大小 / perturbation sizes.
        drift: 是否加入緩慢相位漂移 / whether to add the slow phase drift.
    """

    def __init__(
        self, device: Device, seed: int = 1, hidden: HiddenSpec | None = None, drift: bool = True
    ) -> None:
        seed = checked_seed(seed)
        spec = hidden or HiddenSpec()
        base = device.realize(10_007 + seed)  # 與虛擬實體不同的製程抽樣 / a different fabrication draw
        entries, values, thermal = _hidden_entries(base, spec, seed)
        now = device.reference_time or _dt.datetime.now(_dt.UTC)
        overlay = Overlay(
            layer="calibration",
            entries=entries,
            design_hash=device.design_hash(),
            applies_to_instance=base.instance_id,
            source="<mocklab:hidden>",
            extra={"thermal": {"crosstalk": thermal}} if thermal else {},
        )
        truth_rd = base.as_mock().with_calibration(overlay, now)
        rng = make_generator(seed, (41,))
        drift_rates = {
            k.rsplit(".", 1)[0]: (float(rng.normal(0.0, spec.drift_sigma)) if drift else 0.0)
            for k in sorted(values)
            if k.endswith("internal_phase.offset")
        }

        def overrides_at(t_s: float) -> dict[str, dict[str, float]]:
            out: dict[str, dict[str, float]] = {}
            for shifter, rate in drift_rates.items():
                if rate:
                    cid, which = shifter.split(".", 1)
                    out.setdefault(cid, {})[f"{which}.offset"] = values[f"{shifter}.offset"] + rate * t_s
            return out

        self._lab = SimulatedLab(
            truth_rd,
            seed=seed + 77,
            identity={"lab": "MockLab", "twin_level": "V3-mock", "device_id": device.id},
            overrides_at=overrides_at,
        )
        _TRUTH[self] = MockLabTruth(truth_rd, dict(values), drift_rates, 0.0, {"thermal": thermal})

    @property
    def drivers(self) -> DriverSet:
        """驅動介面（唯一的入口）/ the driver interfaces (the only entry point)."""
        return self._lab.drivers


def reveal(lab: MockLab) -> MockLabTruth:
    """測試用：取得隱藏的真實狀態 / tests only: the hidden truth."""
    t = _TRUTH[lab]
    return MockLabTruth(t.realized, t.hidden, t.drift_rad_per_s, lab._lab.clock_s, t.extra)


def _hidden_entries(
    rd: RealizedDevice, spec: HiddenSpec, seed: int
) -> tuple[dict[str, Any], dict[str, float], list[dict[str, Any]]]:
    """隱藏校正項（overlay 格式、SI 值、熱串擾）/ hidden calibration entries."""
    rng = make_generator(seed, (40,))
    entries: dict[str, Any] = {}
    values: dict[str, float] = {}

    stamp = (rd.device.reference_time or _dt.datetime.now(_dt.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def put(path: str, value: float, unit: str | None) -> None:
        entry: dict[str, Any] = {"value": value, "uncertainty": 0.0}
        if unit:
            entry["unit"] = unit
        entry.update(calibrated_at=stamp, routine="mocklab_hidden_truth")
        entries[path] = entry
        values[path] = value

    for cid in sorted(rd.device.components):
        comp = rd.device.components[cid]
        t = comp.type
        if t == "mzi":
            for which in ("internal_phase", "external_phase"):
                put(f"{cid}.{which}.offset", float(rng.uniform(-spec.phase_offset, spec.phase_offset)), "rad")
                try:
                    heater = _heater_power_per_pi(rd, cid, which)
                except Exception:
                    continue
                put(
                    f"{cid}.{which}.power_per_pi",
                    heater * (1.0 + float(rng.normal(0, spec.power_per_pi_rel))),
                    "W",
                )
        elif t == "eo_phase_modulator":
            v_pi = rd.resolve(f"{cid}.v_pi").value_si
            put(f"{cid}.v_pi", v_pi * (1.0 + float(rng.normal(0, spec.v_pi_rel))), "V")
            put(f"{cid}.offset", float(rng.uniform(-spec.phase_offset, spec.phase_offset)), "rad")
        elif t in ("snspd", "spad"):
            eta = rd.resolve(f"{cid}.system_efficiency").value_si
            put(f"{cid}.system_efficiency", eta * float(rng.uniform(*spec.efficiency_range)), None)
            dcr = rd.resolve(f"{cid}.dark_count_rate").value_si
            put(f"{cid}.dark_count_rate", dcr * float(rng.uniform(*spec.dark_count_range)), "Hz")
        elif t in ("half_wave_plate", "quarter_wave_plate"):
            put(f"{cid}.angle_offset", float(rng.normal(0.0, spec.waveplate_offset_sigma)), "rad")
        elif t == "qd_single_photon_source":
            fc = rd.resolve(f"{cid}.fiber_coupling_efficiency").value_si
            put(
                f"{cid}.fiber_coupling_efficiency", fc * float(rng.uniform(*spec.source_coupling_range)), None
            )
            try:
                k = rd.resolve(f"{cid}.stark_tuning_coefficient").value_si
            except Exception:
                continue
            put(f"{cid}.stark_tuning_coefficient", k * (1.0 + float(rng.normal(0, spec.stark_rel))), "Hz/V")
    thermal = []
    for ln in rd.crosstalk_links():
        r = ln.r_th * (1.0 + float(rng.normal(0.0, spec.crosstalk_rel)))
        thermal.append({"heater": ln.heater, "target": ln.target, "r_th": {"value": r, "unit": "K/W"}})
        values[f"thermal:{ln.heater}->{ln.target}"] = r
    return entries, values, thermal


def _heater_power_per_pi(rd: RealizedDevice, cid: str, which: str) -> float:
    """設計的 P_π = λ / (2 (dn/dT) R_th L)（相移器 template）/ design P_π of a shifter."""
    from qcsope.physics.components.phase_shifter import heater_from_params
    from qcsope.physics.models import build_component, component_params

    model = build_component(rd, cid)
    params = component_params(rd, cid)
    heater = heater_from_params(params, f"control.{which}.", model.settings)
    lam = _source_wavelength(rd)
    return heater.power_per_pi(lam)


def _source_wavelength(rd: RealizedDevice) -> float:
    for cid, comp in sorted(rd.device.components.items()):
        if comp.type == "qd_single_photon_source":
            return rd.resolve(f"{cid}.wavelength").value_si
        if comp.type == "spdc_source":
            return 2.0 * rd.resolve(f"{cid}.pump_wavelength").value_si
    return 925e-9
