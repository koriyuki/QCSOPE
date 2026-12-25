"""ENG-02/08/13/14、QEC-07/11：執行設定與邏輯錯誤模型 / execution settings and logical models (bug.md)."""

from __future__ import annotations

from typing import Any

import pytest
from fbqc_helpers import P2, bell, p2_backend

from qcsope.analysis import noise_budget
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.compiler import CompileOptions, QECOptions
from qcsope.errors import BackendError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device, load_device
from qcsope.logical import LogicalErrorModel

P1 = "devices/photonic/p1_single_qubit.qhdl.yaml"
H = QuantumCircuit(1).h(0).measure(0)


def _p2(preset: str) -> Device:
    return load_device(P2, preset=preset)


def _refused(fn: Any) -> str:
    with pytest.raises(BackendError) as ei:
        fn()
    assert ei.value.code == "BACK-E003"
    return str(ei.value)


def test_bug_eng_02_configure_drops_the_derived_logical_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "qcsope.backends.t3.logical_model_for", lambda rd, qec, ov=None, *, known: rd.device.preset
    )
    b = VirtualBackend(_p2("ideal"), tier="T3", qec=QECOptions(shots=200))
    assert b.logical_error_model() == "ideal"
    assert b.logical_error_model(QECOptions(d=5)) == "ideal"
    b.configure(_p2("literature_2026"))
    assert b.logical_error_model() == "literature_2026"
    assert b.logical_error_model(QECOptions(d=5)) == "literature_2026"


def test_bug_eng_14_a_supplied_model_is_kept() -> None:
    lem = LogicalErrorModel.ideal(3)
    b = VirtualBackend(_p2("literature_2026"), tier="T3", logical_error_model=lem)
    for other in (b, b.with_realized(b.realized), b._instance(5)):
        assert other.logical_error_model() is lem
    b.configure(_p2("ideal"))
    assert b.logical_error_model() is lem


def test_bug_qec_07_a_supplied_model_refuses_overrides() -> None:
    b = VirtualBackend(_p2("ideal"), tier="T3", logical_error_model=LogicalErrorModel.ideal(3))
    ov = {"fz_d1a": {"system_efficiency": 0.5}}
    msg = _refused(lambda: b.run(bell(), 10, settings=ExecutionSettings(overrides=ov)))
    assert "logical_error_model" in msg
    _refused(
        lambda: noise_budget(
            b, bell(), lambda r: r.probabilities().get("00", 0.0), shots=20, groups=["detector_efficiency"]
        )
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"overrides": {"det_r0": {"system_eficiency": 0.1}}},
        {"overrides": {"typo": {"system_efficiency": 0.1}}},
        {"fidelity": {"typo": "L1"}},
        {"fidelity": {"det_r0": "L9"}},
    ],
)
def test_bug_eng_08_misspelt_settings_are_refused_on_t0(bad: dict[str, Any]) -> None:
    b = VirtualBackend(P1, preset="ideal", seed=1)
    prog = b.compile(H)
    st = ExecutionSettings(**bad)
    _refused(lambda: b.run(prog, 10, settings=st))
    _refused(lambda: b.exact(prog, st))


def test_bug_eng_08_t1_refuses_what_it_does_not_use() -> None:
    b = p2_backend("ideal", seed=1)
    prog = b.compile(bell(), CompileOptions(multiplexing=16))
    for bad in (
        {"spectral_bins": 8},
        {"max_photons": 1},
        {"overrides": {"fz_d1a": {"sytem_efficiency": 0.5}}},
    ):
        _refused(lambda bad=bad: b.run(prog, 4, settings=ExecutionSettings(**bad)))
    ok = ExecutionSettings(
        overrides={"@fiber_connections": {"loss": 0.0}, "fz_d1a": {"system_efficiency": 1.0}}
    )
    assert b.run(prog, 4, seed=1, settings=ok).result().n_shots == 4


def test_bug_eng_08_optional_and_template_parameters_are_known() -> None:
    """型別有、但裝置檔沒寫的選填參數與 template 欄位都可覆寫 / optional parameters the device file leaves out
    and template fields can be overridden."""
    b = VirtualBackend(P1, preset="ideal", seed=1)
    comps = b.device.components
    mzi = next(c for c, x in comps.items() if x.type == "mzi")
    qd = next(c for c, x in comps.items() if x.type == "qd_single_photon_source")
    ov = {mzi: {"arm_length_mismatch": 0.0, "coupler_a.excess_loss": 0.0, "waveguide.loss": 0.0,
                "control.internal_phase.dn_dT": 1e-5},
          qd: {"phonon.alpha": 0.0, "laser_leakage_fraction": 0.0}}  # fmt: skip
    assert sum(b.exact(b.compile(H), ExecutionSettings(overrides=ov)).values()) == pytest.approx(1.0)


def test_bug_qec_11_misspelt_what_if_is_refused() -> None:
    b = VirtualBackend(P1, preset="literature_2026", seed=1)

    def budget(ov: dict[str, dict[str, float]]) -> Any:
        return noise_budget(
            b, b.compile(H), lambda r: r.probabilities().get("0", 0.0), shots=None, groups=["dark_counts"],
            what_if={"x": ov},
        )  # fmt: skip

    budget({"det_r0": {"system_efficiency": 0.5}})
    _refused(lambda: budget({"det_r0": {"sytem_efficiency": 0.5}}))
    _refused(lambda: budget({"det_r0x": {"system_efficiency": 0.5}}))


@pytest.mark.parametrize("name", ["superconducting/sc_minimal", "trapped_ion/ion_minimal"])
@pytest.mark.parametrize("shots", [1.9, "7", True, 0, -1])
def test_bug_eng_13_plugins_validate_shots(name: str, shots: Any) -> None:
    b = VirtualBackend(f"devices/{name}.qhdl.yaml", preset=None)
    _refused(lambda: b.run(H, shots))
