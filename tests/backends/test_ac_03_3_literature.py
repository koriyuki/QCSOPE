"""AC-03.3：L2 ``literature_2026`` 偏離理想，偏離量與 noise budget 一致；erased = 1 − η_total（5σ）。

AC-03.3: with L2 ``literature_2026`` results deviate from ideal, consistently with the noise budget,
and the erased fraction equals 1 − η_total (5σ).
"""

from __future__ import annotations

import numpy as np
import pytest
from cp3_helpers import accepted_p1, backend, five_sigma, h_circuit

from qcsope.analysis import ideal_settings, noise_budget, probability_metric
from qcsope.backends.executor import pir_runtime
from qcsope.hardware import ResolvedParam
from qcsope.physics import ModeTransfer, build_component, component_params
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.components.fiber import FiberDelayLine
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.materials.sellmeier import get_material
from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH


def _bias(p: dict[str, float]) -> float:
    return accepted_p1(p) - 0.5


def _accepted(p: dict[str, float]) -> float:
    return p.get("0", 0.0) + p.get("1", 0.0)


@pytest.mark.platform_p1
def test_ac_03_3_literature_deviates_from_ideal() -> None:
    b = backend("p1", seed=7)
    exact = b.exact(h_circuit())
    assert abs(_bias(exact)) > 1e-3  # 製程誤差造成可見的偏差 / visible fabrication-induced bias
    assert exact["erased"] > 0.3  # 光源、損耗與偵測效率 / source, loss and detector efficiency
    assert b.device.fidelity_levels()["mzi_q0"] == "L2"


@pytest.mark.platform_p1
@pytest.mark.parametrize("metric", [_bias, _accepted], ids=["bias", "accepted"])
def test_ac_03_3_deviation_is_explained_by_noise_budget(metric: object) -> None:
    """全部群組理想 → 理想值；只把 budget 中顯著的群組理想化，就消除 > 95 % 的偏離。
    All groups ideal → ideal value; idealizing only the budget's significant groups removes > 95 %."""
    fn = metric  # type: ignore[assignment]
    b = backend("p1", seed=7)
    qc = h_circuit()
    nb = noise_budget(b, qc, probability_metric(fn), shots=None)  # type: ignore[arg-type]
    ideal_value = 0.0 if fn is _bias else 1.0
    assert nb.ideal.value == pytest.approx(ideal_value, abs=1e-9)
    deviation = nb.total.value - ideal_value
    assert abs(deviation) > 1e-3
    significant = [g for g, e in nb.contributions.items() if abs(e.value) > 0.01 * abs(deviation)]
    assert significant
    partial = b.exact(qc, ideal_settings(b.realized, significant))
    assert abs(fn(partial) - ideal_value) < 0.05 * abs(deviation)  # type: ignore[operator]
    assert "不可直接相加" in nb.note


@pytest.mark.platform_p1
def test_ac_03_3_sampled_budget_all_ideal_matches_ideal() -> None:
    """抽樣模式下全部群組理想 → P(1) = 0.5、無 erasure（5σ）/ sampled, all groups ideal → ideal (5σ)."""
    b = backend("p1", seed=7)
    shots = 20_000
    settings = ideal_settings(
        b.realized,
        [
            "source_efficiency",
            "source_multiphoton",
            "waveguide_loss",
            "coupler_error",
            "phase_error",
            "switch_loss",
            # 光纖連線的 Rayleigh 損耗（SPEC-ENV-011）/ the fiber connections' Rayleigh loss
            "delay_loss",
            "detector_efficiency",
            "dark_counts",
            "jitter_and_deadtime",
            "environment_drift",
        ],
    )
    res = b.run(h_circuit(), shots=shots, seed=2, settings=settings).result()
    assert res.shot_classes["erased"] == 0
    assert abs(res.counts["1"] / shots - 0.5) <= five_sigma(0.5, shots)


def _connection(length_m: float, lam: float) -> dict[str, ResolvedParam]:
    """光纖連線：長度與熔融石英的 Rayleigh 損耗（SPEC-ENV-011）/ a fiber connection's length and loss."""
    return {
        "length": ResolvedParam("f.length", length_m, None, "design", "connection"),
        "loss": ResolvedParam(
            "f.loss", get_material("SiO2").rayleigh_attenuation(lam), None, "design", "SiO2 Rayleigh"
        ),
    }


def _transmission(act: ModeTransfer, col: int = 0) -> float:
    return float(np.sum(np.abs(act.matrix[:, col]) ** 2))


@pytest.mark.platform_p1
def test_ac_03_3_erased_equals_one_minus_eta_total() -> None:
    """η_total 由各元件逐一相乘（光源 → 光纖 → demux → rail0 → MZI → 探測器）；erased 符合（5σ）。
    η_total is the product along the path; the erased fraction agrees within 5σ."""
    b = backend("p1", seed=7)
    prog = b.compile(h_circuit())
    rd = b.realized
    rt = pir_runtime(rd, prog.physical_ir)
    env = EnvironmentModel.from_device(rd).nominal()
    lam = float(prog.physical_ir.metadata["wavelength_m"])

    def act(cid: str) -> object:
        return build_component(rd, cid).derive_dynamics(component_params(rd, cid, rt), env, lam)

    src = act("qd0")
    assert isinstance(src, SourceEmission)
    fiber = FiberDelayLine("qd0->fiber", "L1").derive_dynamics(_connection(1.0, lam), env, lam)
    eta_path = _transmission(fiber)
    for cid in ("demux0", "rail0", "mzi_q0"):
        a = act(cid)
        assert isinstance(a, ModeTransfer)
        eta_path *= _transmission(a)
    det = act("det_r0")
    assert isinstance(det, DetectorPOVM)
    eta = eta_path * det.efficiency  # 兩個探測器效率相同 / both detectors have the same efficiency
    expected = sum(p * (1.0 - eta) ** occ[0] for occ, p in src.distribution.items())
    exact = b.exact(prog)
    assert exact["erased"] == pytest.approx(expected, abs=1e-6)  # 暗計數 ~1e-9 / dark counts ~1e-9
    shots = 40_000
    res = b.run(prog, shots=shots, seed=9).result()
    assert abs(res.shot_classes["erased"] / shots - expected) <= five_sigma(expected, shots)


@pytest.mark.platform_b1
def test_ac_03_3_b1_literature_heralding_and_label() -> None:
    """B1：herald 失敗比例符合熱分布 × herald 效率（5σ），結果帶驗證平台標籤。
    B1: the failed-herald fraction follows the thermal distribution × herald efficiency."""
    b = backend("b1", seed=4)
    prog = b.compile(h_circuit())
    exact = b.exact(prog)
    rd = b.realized
    env = EnvironmentModel.from_device(rd).nominal()
    lam = float(prog.physical_ir.metadata["wavelength_m"])
    src = build_component(rd, "spdc0").derive_dynamics(component_params(rd, "spdc0"), env, lam)
    assert isinstance(src, SourceEmission)
    fc = build_component(rd, "fc_herald").derive_dynamics(component_params(rd, "fc_herald"), env, lam)
    assert isinstance(fc, ModeTransfer)
    fiber = FiberDelayLine("f", "L1").derive_dynamics(_connection(2.0, lam), env, lam)
    det = build_component(rd, "det_herald").derive_dynamics(component_params(rd, "det_herald"), env, lam)
    assert isinstance(det, DetectorPOVM)
    eta_h = _transmission(fc) * _transmission(fiber) * det.efficiency
    width = prog.physical_ir.windows()["det_herald"][1]
    p_dark = det.dark_probability(width)
    no_herald = sum(p * (1.0 - eta_h) ** occ[1] for occ, p in src.distribution.items()) * (1.0 - p_dark)
    assert exact["aborted_herald"] == pytest.approx(no_herald, rel=1e-6)
    shots = 200_000
    res = b.run(prog, shots=shots, seed=1).result()
    frac = res.shot_classes["aborted_herald"] / shots
    assert abs(frac - no_herald) <= five_sigma(no_herald, shots)
    assert res.platform_label == f"{B1_LABEL_ZH} / {B1_LABEL_EN}"
    assert res.manifest["device_platform"] == "B1"
