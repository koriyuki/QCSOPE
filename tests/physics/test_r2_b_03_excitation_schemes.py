"""R2 B-03：沒有模型的激發方案要報錯，不可當成共振激發 / an excitation scheme without a model is an error, not
resonant excitation (spec §7.17 rule 2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from phys_helpers import params

from qcsope.errors import PhysicsError
from qcsope.hardware import load_device
from qcsope.hardware.registry import get_spec
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.sources.qd import QuantumDotSource

DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml"


def _qd(level: str, scheme: str) -> QuantumDotSource:
    return QuantumDotSource("q", level, {"phonon.model": "none", "excitation.scheme": scheme})


@pytest.mark.parametrize(
    ("level", "scheme", "hint"),
    [
        ("L1", "phonon_assisted", "choose another"),
        ("L2", "phonon_assisted", "choose another"),
        ("L1", "above_band", "choose another"),
        ("L2", "above_band", "choose another"),
        ("L1", "cross_polarized_resonant", "use fidelity L2"),
        ("L1", "cavity_filtered_detuned", "use fidelity L2"),
    ],
)
def test_r2_b_03_scheme_without_a_model(level: str, scheme: str, hint: str) -> None:
    p = params(radiative_lifetime=1e-10, excitation__pulse_fwhm=5e-12)
    qd = _qd(level, scheme)
    for call in (
        lambda: qd.derive_dynamics(p, EnvironmentSample(), 925e-9),
        lambda: qd.properties(p),
        lambda: qd.intrinsic_g2(p),
    ):
        with pytest.raises(PhysicsError) as err:
            call()
        assert err.value.code == "PHYS-E002"
        assert scheme in str(err.value)
        assert hint in str(err.value)


def _accepts(level: str, scheme: str) -> bool:
    try:
        _qd(level, scheme)._modelled_scheme()
    except PhysicsError:
        return False
    return True


def test_r2_b_03_every_registered_scheme_is_modelled_or_rejected() -> None:
    """登錄的方案要嘛有模型，要嘛被拒絕 / every registered scheme has a model or is rejected."""
    spec = get_spec("qd_single_photon_source")
    assert spec is not None
    choices = spec.runtime_fields["excitation.scheme"].choices
    l2 = {"resonant_pi_pulse", "two_photon", "cross_polarized_resonant", "cavity_filtered_detuned"}
    assert {s for s in choices if _accepts("L1", s)} == {"resonant_pi_pulse", "two_photon"}
    assert {s for s in choices if _accepts("L2", s)} == l2


def test_r2_b_03_ideal_level_ignores_the_scheme() -> None:
    """L0 是理想單光子，與激發方案無關 / L0 is the ideal single photon whatever the scheme."""
    em = _qd("L0", "above_band").derive_dynamics(params(), EnvironmentSample(), 925e-9)
    assert dict(em.distribution) == {(1,): 1.0}


def test_r2_b_03_device_run_reports_the_scheme() -> None:
    from qcsope import QuantumCircuit
    from qcsope.backends import VirtualBackend

    dev = load_device(
        DEVICE, preset="literature_2026", overrides={"qd0.runtime.excitation.scheme": "above_band"}
    )
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    with pytest.raises(PhysicsError, match="above_band"):
        VirtualBackend(dev, seed=0).run(qc, shots=10)
