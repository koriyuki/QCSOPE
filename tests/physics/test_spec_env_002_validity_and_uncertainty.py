"""SPEC-ENV-002：模型適用範圍與參數不確定度（spec §7.17）。

* 每個元件模型（含跨架構 plugin）在 L0 以上的每個精度層級都有非空的 ``ValidityDomain.ranges``；
* 每條執行路徑（虛擬、實驗室、T3、QEC bundle、跨架構 plugin）的 manifest 都記錄 QHDL-W004；
* ``ParameterUncertainty`` 由校正與量測值的 ± 不確定度建立，``Result.model_uncertainty`` 抽樣它們。

SPEC-ENV-002: model validity domains and parameter uncertainty (spec §7.17).

* every component model (cross-architecture plug-ins included) has non-empty ``ValidityDomain.ranges``
  at every fidelity level above L0;
* every run path (virtual, lab, T3, QEC bundle, plug-in) records QHDL-W004 in its manifest;
* ``ParameterUncertainty`` comes from the ± of calibrated and measured values, and
  ``Result.model_uncertainty`` samples it.
"""

from __future__ import annotations

import copy
import inspect
import json
import math
from pathlib import Path

import numpy as np
import pytest
from fbqc_helpers import P2, _doc

from qcsope.backends import MockLab, RealBackend, VirtualBackend
from qcsope.compiler import QECOptions
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import device_from_mapping, load_device
from qcsope.hardware.registry import ParameterUncertainty
from qcsope.logical import LogicalErrorModel, build_logical_error_model
from qcsope.physics.models import MODEL_REGISTRY, load_model_plugins
from qcsope.results import Result
from qcsope.rng import make_generator

ROOT = Path(__file__).resolve().parents[2]


def _circuit() -> QuantumCircuit:
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    return qc


def _hits(res: Result, component: str) -> list[dict[str, str]]:
    return [w for w in res.manifest["model_validity"] if w["component"] == component]


# -- validity domains -----------------------------------------------------------------------------------
def test_spec_env_002_every_level_above_l0_has_ranges() -> None:
    load_model_plugins()
    empty = [
        f"{name} {level}"
        for name, cls in sorted(MODEL_REGISTRY.items())
        for level, dom in cls.validity_domains.items()
        if level != "L0" and not dom.ranges
    ]
    assert not empty, empty


def test_spec_env_002_detector_dark_counts_out_of_domain() -> None:
    """門檻式探測器 L1 的「每個視窗至多一次點擊」假設 / the one-click-per-window assumption."""
    dev = load_device(
        device_path("p1_single_qubit"),
        preset="literature_2026",
        overrides={"det_r0.dark_count_rate": {"value": 5e6, "unit": "Hz"}},
    )
    b = VirtualBackend(dev, seed=0)
    res = b.run(b.compile(_circuit()), 100).result()
    hits = _hits(res, "det_r0")
    assert hits
    assert "dark_count_rate" in hits[0]["message_en"]


# -- every run path records QHDL-W004 ------------------------------------------------------------------
def test_spec_env_002_lab_manifest_records_validity() -> None:
    dev = load_device(
        device_path("p1_single_qubit"),
        preset="literature_2026",
        overrides={"qd0.radiative_lifetime": {"value": 5, "unit": "ns"}},
    )
    lab = MockLab(dev, seed=0)
    rb = RealBackend(dev, lab.drivers, seed=0)
    res = rb.run(_circuit(), 100, seed=1).result()
    assert res.manifest["tier"] == "lab"
    assert _hits(res, "qd0")
    assert "QHDL-W004" in res.manifest["model_validity_warnings"]


def _p2_with_dark_counts(rate_hz: float) -> object:
    ov = {
        "bf_d*.fidelity": "L1",
        "bf_d*.system_efficiency": 0.995,
        "bf_d10.dark_count_rate": {"value": rate_hz, "unit": "Hz"},
    }
    return device_from_mapping(copy.deepcopy(_doc()), preset="ideal", overrides=ov, base_dir=P2.parent)


def test_spec_env_002_t3_manifest_records_validity() -> None:
    dev = _p2_with_dark_counts(5e6)
    b = VirtualBackend(
        dev, tier="T3", seed=0, qec=QECOptions(d=3), logical_error_model=LogicalErrorModel.ideal()
    )
    res = b.run(_circuit(), 50).result()
    assert res.manifest["tier"] == "T3"
    assert _hits(res, "bf_d10")
    ok = VirtualBackend(
        _p2_with_dark_counts(10.0),
        tier="T3",
        seed=0,
        qec=QECOptions(d=3),
        logical_error_model=LogicalErrorModel.ideal(),
    )
    assert not _hits(ok.run(_circuit(), 50).result(), "bf_d10")


def test_spec_env_002_qec_bundle_records_validity(tmp_path: Path) -> None:
    rd = _p2_with_dark_counts(5e6).realize(1)  # type: ignore[attr-defined]
    build_logical_error_model(rd, 3, shots=100, run_dir=str(tmp_path))
    manifests = [json.loads(p.read_text(encoding="utf-8")) for p in tmp_path.rglob("manifest.json")]
    assert manifests
    for m in manifests:
        assert any(w["component"] == "bf_d10" for w in m["model_validity"])
        assert "QHDL-W004" in m["model_validity_warnings"]


@pytest.mark.parametrize(
    ("qhdl", "override", "component"),
    [
        ("superconducting/sc_minimal.qhdl.yaml", {"c01.max_coupling": {"value": 300, "unit": "MHz"}}, "c01"),
        ("trapped_ion/ion_minimal.qhdl.yaml", None, None),
    ],
)
def test_spec_env_002_plugin_manifest_records_validity(
    qhdl: str, override: dict[str, object] | None, component: str | None
) -> None:
    pytest.importorskip("qcsope_superconducting")
    pytest.importorskip("qcsope_trapped_ion")
    dev = load_device(ROOT / "devices" / qhdl, overrides=override)
    b = VirtualBackend(dev, seed=0)
    qc = QuantumCircuit(1, 1)
    qc.x(0)
    qc.measure(0, 0)
    res = b.run(qc, 50).result()
    assert "model_validity" in res.manifest
    if component is None:
        assert res.manifest["model_validity"] == []  # 名義裝置在範圍內 / the nominal device is in range
    else:
        hits = _hits(res, component)
        assert hits
        assert "max_coupling" in hits[0]["message_en"]


# -- parameter uncertainty ----------------------------------------------------------------------------
def test_spec_env_002_parameter_uncertainty_distributions() -> None:
    rng = make_generator(5)
    for value, sigma in [(0.93, 0.01), (29.4e-3, 0.3e-3), (-0.2, 0.05)]:
        u = ParameterUncertainty.of_value("x.y", value, sigma)
        assert u.kind == ("lognormal" if value > 0 else "normal")
        assert u.mean() == pytest.approx(value, rel=1e-12)
        draws = np.array([u.sample(rng) for _ in range(4000)])
        assert abs(draws.mean() - value) < 5 * sigma / math.sqrt(len(draws))
        assert draws.std(ddof=1) == pytest.approx(sigma, rel=0.08)
    assert ParameterUncertainty("a.b", "uniform", (1.0, 3.0)).mean() == 2.0
    assert ParameterUncertainty("a.b", "samples", (1.0, 2.0, 6.0)).mean() == 3.0
    with pytest.raises(ValueError, match="params"):
        ParameterUncertainty("a.b", "normal", (1.0,))
    with pytest.raises(ValueError, match="lo"):
        ParameterUncertainty("a.b", "uniform", (3.0, 1.0))


def test_spec_env_002_device_parameter_uncertainties_and_samples() -> None:
    rd = load_device(device_path("p1_small")).realize(0)
    us = {u.path: u for u in rd.parameter_uncertainties()}
    # 校正值（chip_0042 overlay）與量測的 instance 值都帶不確定度 / calibrated and measured values
    assert "wg_003.loss" in us
    assert "det_q0_r0.system_efficiency" in us
    assert "wg_003.width" in us
    s1, s1b, s2 = rd.with_parameter_sample(1), rd.with_parameter_sample(1), rd.with_parameter_sample(2)
    assert s1.hash() == s1b.hash()
    assert s1.hash() != s2.hash() != rd.hash()
    for path in us:
        a, b = rd.resolve(path), s1.resolve(path)
        assert b.source_layer == a.source_layer
        assert "[sample 1]" in b.source_ref
    assert s1.resolve("wg_003.loss").value_si != rd.resolve("wg_003.loss").value_si
    effs = [rd.with_parameter_sample(k).resolve("det_q0_r0.system_efficiency").value_si for k in range(200)]
    assert max(effs) <= 1.0  # 夾在物理範圍內 / clipped to the physical range
    assert np.std(effs) == pytest.approx(0.01, rel=0.3)


def test_spec_env_002_model_uncertainty_samples_parameter_uncertainty() -> None:
    """數位分身（不抽製程）上，模型不確定度只來自參數不確定度，所以不再是 0。
    On a digital twin (no fabrication draws) the model uncertainty comes from the parameter
    uncertainties alone, so it is no longer zero."""
    assert inspect.signature(Result.model_uncertainty).parameters["n_ensemble"].default == 32
    b = VirtualBackend(load_device(device_path("p1_small")), seed=0, fabrication="known")
    res = b.run(b.compile(_circuit()), 2000).result()
    mu = res.model_uncertainty(n_ensemble=6, metric=lambda r: r.probabilities().get("0", 0.0))
    assert mu.n_ensemble == 6
    assert len(set(mu.values)) > 1
    assert mu.model_std > 0.0
