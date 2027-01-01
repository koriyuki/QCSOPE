"""SPEC-ENG-013: the engines reach the §8.6 kernels through the registry (``kernel(name)``).

SPEC-ENG-013：引擎經由 registry 的 ``kernel(name)`` 取用 §8.6 kernel。
"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np

import qcsope
from qcsope.kernels import NUMPY_KERNELS, kernel

ROOT = Path(qcsope.__file__).parent

#: 生產碼經 kernel() 取用的 kernel / kernels the production code fetches through kernel()
WIRED = {
    "permanent_glynn",
    "permanent_glynn_batch",
    "dilate_lossy",
    "sellmeier_n",
    "fock_amplitudes",
}


def _kernel_calls() -> set[str]:
    names: set[str] = set()
    for path in ROOT.rglob("*.py"):
        if "kernels" in path.relative_to(ROOT).parts[:1]:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("kernel", "get_kernel")
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                names.add(str(node.args[0].value))
    return names


def test_spec_eng_013_engines_call_kernels_through_the_registry() -> None:
    called = _kernel_calls()
    assert called >= WIRED, sorted(WIRED - called)
    assert called <= set(NUMPY_KERNELS)
    # 不再直接匯入 kernel 實作 / no direct imports of kernel implementations outside qcsope.kernels
    for path in ROOT.rglob("*.py"):
        if "kernels" in path.relative_to(ROOT).parts[:1]:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("qcsope.kernels"):
                bad = {a.name for a in node.names} & WIRED
                assert not bad, (str(path), bad)


def test_spec_eng_013_engines_use_the_numpy_kernels() -> None:
    """裝了 The Walrus 也一樣：結果不隨選配套件改變 / also with The Walrus installed, so that an optional
    package never changes a result."""
    for name, fn in NUMPY_KERNELS.items():
        assert kernel(name) is fn


def test_spec_eng_013_fock_fast_path_matches_general_path() -> None:
    """純 Fock 輸入走 fock_amplitudes；與一般路徑（擴展光子向量）結果一致。
    Pure Fock inputs use fock_amplitudes and agree with the general (extended-vector) path."""
    from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork

    rng = np.random.default_rng(4)
    a = rng.normal(size=(4, 4)) + 1j * rng.normal(size=(4, 4))
    u, _ = np.linalg.qr(a)
    s = 0.9 * u[:, :3]  # lossy 4 × 3
    net = LinearOpticalNetwork(np.asarray(s, dtype=np.complex128), ("a", "b", "c"), ("w", "x", "y", "z"))
    e = np.eye(3, dtype=np.complex128)
    fock = [e[0], e[0], e[2]]
    eng = FockEngine()
    p_fast = eng.output_distribution(net, fock)
    # 同一個態，但乘上整體相位，強迫走一般路徑 / same state with a global phase → general path
    phase = np.exp(0.3j)
    p_gen = eng.output_distribution(net, [phase * v for v in fock])
    assert p_fast.keys() == p_gen.keys()
    for k, p in p_fast.items():
        assert abs(p - p_gen[k]) < 1e-12
    assert abs(sum(p_fast.values()) - 1.0) < 1e-12
