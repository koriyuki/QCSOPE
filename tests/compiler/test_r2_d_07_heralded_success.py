"""D-07：預測成功率計入預告探測器（spec §10.6）/ the predicted success counts the herald detectors.

獨立基準：後端的精確點擊分布（``VirtualBackend.exact``，由 T0 引擎算出；編譯器不使用它）。
Independent reference: the backend's exact click distribution (``VirtualBackend.exact``, computed by the T0
engine, which the compiler does not use).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qcsope.backends import VirtualBackend
from qcsope.compiler import CompileOptions
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit

DEVICES = Path(__file__).parents[2] / "devices" / "photonic"


def _backend(device: str) -> VirtualBackend:
    return VirtualBackend(
        DEVICES / f"{device}.qhdl.yaml", preset="literature_2026", fabrication="known", seed=3
    )


@pytest.mark.parametrize(
    "device",
    [
        pytest.param("b1_polarization", marks=pytest.mark.platform_b1),
        "p1_postselected_cz_spdc",
        "p1_single_qubit",
    ],
)
def test_r2_d_07_prediction_equals_the_exact_acceptance(device: str) -> None:
    """1 qubit 電路：成功率 = 精確分布中被接受的位元串之和。SPDC 閘模型晶片的兩個光源都要被預告，
    即使電路只用一個 / one-qubit circuit: success = the exact distribution's accepted bitstrings. On the
    SPDC gate-model chip both sources must be heralded although the circuit uses one."""
    be = _backend(device)
    prog = be.compile(QuantumCircuit(1).ry(1.0, 0).measure(0))
    exact = be.exact(prog)
    cost = prog.cost  # type: ignore[union-attr]
    assert cost is not None
    # 暗計數與閘模型晶片訊號的多光子項不在預測內 / dark counts, and the signals' multi-photon terms on the
    # gate-model chip, are not in the prediction
    accepted = exact.get("0", 0.0) + exact.get("1", 0.0)
    assert cost.success_probability == pytest.approx(accepted, rel=0.02)
    # 缺少的預告是失敗，不是損失 / a missing herald is a failure, not a loss
    assert cost.failure_prob == pytest.approx(exact.get("aborted_herald", 0.0), rel=1e-3, abs=1e-9)


@pytest.mark.platform_b1
def test_r2_d_07_min_success_probability_binds_on_the_heralded_success() -> None:
    be = _backend("b1_polarization")
    qc = QuantumCircuit(1).ry(1.0, 0).measure(0)
    cost = be.compile(qc).cost  # type: ignore[union-attr]
    assert cost is not None
    s = cost.success_probability
    be.compile(qc, CompileOptions(min_success_probability=0.99 * s))
    with pytest.raises(CompileError) as e:
        be.compile(qc, CompileOptions(min_success_probability=1.01 * s))
    assert e.value.code == "COMP-E060"
