"""EDR DEF-PHYS-002：Shor-15 的成功率回報、5-qubit iterative、T3 compile→run 與 qcsope.rng。

DEF-PHYS-002: Shor-15 success reporting, the 5-qubit iterative variant, T3 compile → run and
qcsope.rng.
"""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest
from fbqc_helpers import p2_backend
from logical_helpers import t3_backend

import qcsope
from qcsope.algorithms import bits_to_int, shor_circuit, shor_factor
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.native import decompose
from qcsope.errors import CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.validation.ideal import ideal_distribution


def test_edr_iterative_uses_five_qubits_with_reused_control() -> None:
    qc = shor_circuit(15, 7, "iterative")
    assert qc.n_qubits == 5
    ops = qc.to_ir().ops
    assert sum(op.name == "reset" for op in ops) == 2
    assert {op.qubits[0] for op in ops if op.name in ("measure", "reset", "rz_if")} == {0}
    dist = ideal_distribution(qc.to_ir())
    got = {bits_to_int(k): p for k, p in dist.items() if p > 1e-12}
    assert got.keys() == {0, 2, 4, 6}
    assert all(math.isclose(p, 0.25, abs_tol=1e-9) for p in got.values())


def test_edr_mbqc_reset_after_measure_is_a_fresh_wire() -> None:
    """量測後 reset → 新的 wire（新光子）；仍活著的 qubit 不得 reset / a reset after measurement opens
    a fresh wire; a live qubit must not be reset."""
    nat = decompose(shor_circuit(15, 7, "iterative"))
    assert nat.n_qubits == 7  # 4 工作 + 3 輪控制光子 / 4 work + 3 control photons
    assert (
        nat.count("MZ") + nat.count("MX") == 3
    )  # 量測前的 H 併入 MX / an H before a measurement folds into MX
    bad = QuantumCircuit(1, 1)
    bad.h(0)
    bad.reset(0)
    with pytest.raises(CompileError, match="COMP-E020"):
        decompose(bad)


def test_edr_conditioned_shor_never_claims_unconditional_success() -> None:
    rep = shor_factor(
        p2_backend("ideal", seed=3), 15, 7, max_runs=6, shots_per_run=4, variant="compiled",
        options=CompileOptions(multiplexing=64),
    )  # fmt: skip
    assert rep.conditioned
    assert not rep.success  # 條件化樣本不是實際成功 / conditioned samples are not real successes
    assert rep.conditional_success
    assert rep.factors == (3, 5)
    assert rep.p_success_given_accepted is not None
    assert 0.0 < rep.p_success_given_accepted <= 1.0
    assert rep.log10_accepted_fraction is not None
    # 接受率極小（與成本模型預估一致，含 fusion 重試）/ tiny acceptance, matching the cost model
    prog = p2_backend("ideal", seed=3).compile(
        shor_circuit(15, 7, "compiled"), CompileOptions(multiplexing=64)
    )
    pred = prog.cost.log_success / math.log(10.0)
    assert pred < -10
    assert rep.log10_accepted_fraction == pytest.approx(pred, abs=0.5)
    assert rep.log10_p_success_per_shot is not None
    # 每 shot 成功率 = 接受率 × P(成功 | 接受) / per-shot success = acceptance × P(success | accepted)
    assert math.isclose(
        rep.log10_p_success_per_shot,
        rep.log10_accepted_fraction + math.log10(rep.p_success_given_accepted),
        rel_tol=1e-12,
    )
    assert rep.p_success_per_shot is not None
    assert rep.p_success_per_shot < 1e-10  # 與上面的預估一致 / consistent with the prediction above
    doc = rep.to_json()
    assert doc["success"] is False
    assert doc["conditional_success"] is True


def test_edr_t3_shor_compile_then_run() -> None:
    """T3：compile() 後 run() 不崩潰，且是實際抽樣（無條件）/ compile then run works on T3 and the
    samples are real (unconditioned)."""
    # 400 shot：理想值 1/2，σ ≈ 0.025，(0.3, 0.6] 在 4σ 以外才會失敗 / ideal 1/2, σ ≈ 0.025
    rep = shor_factor(t3_backend("below", "none"), 15, 7, max_runs=5, shots_per_run=400, variant="iterative")
    assert not rep.conditioned
    assert rep.accepted_fraction == pytest.approx(1.0)
    assert rep.success  # 低於閾值時必然分解 / below threshold it must factor
    assert rep.factors == (3, 5)
    assert rep.p_success_given_accepted is not None
    assert 0.3 < rep.p_success_given_accepted <= 0.6


def test_edr_no_stdlib_random_in_package() -> None:
    """P7：套件內不得使用 stdlib ``random`` / no stdlib ``random`` in the package."""
    root = Path(qcsope.__file__).parent
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(a.name != "random" for a in node.names), path
            if isinstance(node, ast.ImportFrom):
                assert node.module != "random", path
