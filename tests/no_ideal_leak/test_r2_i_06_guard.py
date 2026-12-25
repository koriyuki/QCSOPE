"""R2-I-06：理想閘守衛的漏洞（spec §3 P1、§24.3 規則 1–2）。

R2-I-06: the holes of the ideal-gate guard (spec §3 P1, §24.3 rules 1–2): two-qubit matrices outside
``gatedefs``, ideal results of ``validation.ideal`` that never reached the guard, worker threads (whose
stack does not show who submitted the work), the Lindblad integrator and the architecture plug-ins.
"""

from __future__ import annotations

import ast
import multiprocessing
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope import gatedefs
from qcsope.errors import IdealLeakError
from qcsope.frontend import QuantumCircuit
from qcsope.gatedefs import PLUGIN_GROUPS, gate_matrix
from qcsope.hardware.registry import plugins
from qcsope.validation import ideal

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _forbid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")


def _as_module(module: str, fn: Callable[[], Any]) -> Any:
    """由一個自稱 ``module`` 的堆疊框呼叫 ``fn`` / call ``fn`` from a frame that claims to be ``module``."""
    ns: dict[str, Any] = {"__name__": module, "fn": fn}
    exec("def leak():\n    return fn()\n", ns)
    return ns["leak"]()


def _cx() -> Any:
    qc = QuantumCircuit(2)
    qc.cx(0, 1)
    return qc.to_ir()


CALLS: dict[str, Callable[[], Any]] = {
    **{g: partial(gate_matrix, g) for g in ("cx", "cz", "swap", "ccx", "ccz", "cswap")},
    "ideal_cz": ideal.ideal_cz,
    "bell_state": partial(ideal.bell_state, 0, 0),
    "ghz_state": partial(ideal.ghz_state, 3),
    "ideal_bell_measurement_effects": partial(ideal.ideal_bell_measurement_effects, {(0, 0): 1.0}),
    "ideal_type_ii_fusion_effects": ideal.ideal_type_ii_fusion_effects,
    "ideal_measurement_effects": partial(ideal.ideal_measurement_effects, 0.0, 0.0),
    "ideal_mzi_unitary": partial(ideal.ideal_mzi_unitary, 0.0, 0.0),
    "circuit_unitary": partial(ideal.circuit_unitary, _cx()),
    "ideal_distribution": partial(ideal.ideal_distribution, _cx()),
}


@pytest.mark.parametrize("name", sorted(CALLS))
def test_r2_i_06_every_ideal_result_is_guarded(name: str) -> None:
    CALLS[name]()  # 測試本身可以用 / the test itself may use it
    with pytest.raises(IdealLeakError):
        _as_module("qcsope.compiler.fake", CALLS[name])


@pytest.mark.parametrize(
    "module", ["qcsope.engines.lindblad", "qcsope.channels.extractors", "qcsope_superconducting.x"]
)
def test_r2_i_06_lindblad_extractors_and_plugins_count_as_physical(module: str) -> None:
    with pytest.raises(IdealLeakError):
        _as_module(module, partial(gate_matrix, "h"))


@pytest.mark.parametrize("name", ["h", "ideal_cz", "bell_state"])
def test_r2_i_06_a_worker_thread_cannot_hide_the_caller(name: str) -> None:
    """執行緒池中的呼叫看不到交付者，一律拒絕；交付自己的函式則看得到。
    A call in a thread pool does not show who submitted it and is refused; a submitted function of one's
    own module does show it."""
    fn = CALLS.get(name, partial(gate_matrix, "h"))
    with ThreadPoolExecutor(1) as pool:
        with pytest.raises(IdealLeakError):
            _as_module("qcsope.physics.fake", lambda: pool.submit(fn).result())
        with pytest.raises(IdealLeakError):
            pool.submit(partial(_as_module, "qcsope.physics.fake", fn)).result()
        assert pool.submit(lambda: fn()).result() is not None


def test_r2_i_06_a_worker_process_cannot_hide_the_caller() -> None:
    with multiprocessing.get_context("spawn").Pool(1) as pool, pytest.raises(IdealLeakError):
        pool.apply_async(gate_matrix, ("h",)).get(timeout=120)


def test_r2_i_06_plugin_groups_match_the_registry() -> None:
    assert set(PLUGIN_GROUPS) == set(plugins.ENTRY_POINT_GROUPS)
    installed = {ep.module.partition(".")[0] for g in PLUGIN_GROUPS for ep in entry_points(group=g)}
    assert installed - {"qcsope"} == set(gatedefs._plugin_packages())


def test_r2_i_06_multi_qubit_matrices() -> None:
    """每個基底態的像直接由定義寫出 / the image of every basis state, written from the definition."""
    act: dict[str, Callable[..., tuple[int, ...]]] = {
        "cx": lambda c, t: (c, t ^ c),
        "swap": lambda a, b: (b, a),
        "ccx": lambda a, b, t: (a, b, t ^ (a & b)),
        "cswap": lambda c, a, b: (c, b, a) if c else (c, a, b),
        "cz": lambda *bits: bits,
        "ccz": lambda *bits: bits,
    }
    for name, f in act.items():
        n = 2 if name in ("cx", "cz", "swap") else 3
        want = np.zeros((2**n, 2**n))
        for col in range(2**n):
            bits = tuple((col >> (n - 1 - k)) & 1 for k in range(n))
            row = int("".join(map(str, f(*bits))), 2)
            want[row, col] = -1.0 if name in ("cz", "ccz") and all(bits) else 1.0
        got = gate_matrix(name)
        assert np.array_equal(got, want), name
        got[0, 0] = 7.0  # 回傳的是複本 / the caller gets a copy
        assert gate_matrix(name)[0, 0] == 1.0


#: 檔案 → 允許的理由 / file → why it may hold one
_TARGETS_ONLY = {
    # 校正脈衝時要逼近的目標；演化只用元件的 Hamiltonian / the target the pulse calibration aims at; the
    # evolution uses the Hamiltonians of the components only
    "plugins/qcsope-superconducting/src/qcsope_superconducting/compiler.py"
}


def _constant_matrices(tree: ast.AST) -> list[int]:
    """寫死的 2-qubit 閘矩陣（CX、CZ、SWAP）所在的行 / lines with a literal CX, CZ or SWAP matrix."""
    known = {
        "[1,1,1,-1]",
        "[[1,0,0,0],[0,1,0,0],[0,0,0,1],[0,0,1,0]]",
        "[[1,0,0,0],[0,0,1,0],[0,1,0,0],[0,0,0,1]]",
    }
    return [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.List) and ast.unparse(n).replace(" ", "").replace(".0", "") in known
    ]


def test_r2_i_06_no_two_qubit_gate_matrix_outside_gatedefs() -> None:
    found = {}
    for path in sorted((ROOT / "qcsope").rglob("*.py")) + sorted((ROOT / "plugins").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith("qcsope/gatedefs/"):
            lines = _constant_matrices(ast.parse(path.read_text(encoding="utf-8")))
            if lines:
                found[rel] = lines
    assert set(found) == _TARGETS_ONLY, found
