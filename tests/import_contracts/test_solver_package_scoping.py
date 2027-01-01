"""求解套件只能由指定的配接模組匯入（spec §23.4、§23.6）/ solver packages are imported only by their adapters.

每個替換 PR 在加入套件時擴充 ``ADAPTERS``；import-linter 的合約只涵蓋物理層與分析層，其餘模組由此測試限制。
Each replacement PR extends ``ADAPTERS`` when it adds its package; the import-linter contract covers the physics
and analysis layers only, this test covers every module.
"""

from __future__ import annotations

import ast
from pathlib import Path

#: 套件 → 可直接匯入它的模組 / package → the modules that may import it directly
ADAPTERS: dict[str, frozenset[str]] = {
    "pymatching": frozenset({"qcsope.qec.decoders"}),
    "stim": frozenset(
        {
            "qcsope.engines.t2.frame",
            "qcsope.engines.t2.tableau",
            "qcsope.compiler.stabilizer",
            "qcsope.qec.experiment",
        }
    ),
    "openqasm3": frozenset({"qcsope.frontend.qasm3"}),
    "qutip": frozenset({"qcsope.engines.lindblad"}),
    "thewalrus": frozenset({"qcsope.kernels.walrus"}),
    "qcodes": frozenset({"qcsope.integration.drivers.qcodes_adapter"}),
    "skrf": frozenset({"qcsope.integration.touchstone"}),
    "gdsfactory": frozenset({"qcsope.integration.gdsfactory_layout"}),
    "kfactory": frozenset({"qcsope.integration.gdsfactory_layout"}),
    "klayout": frozenset(),
    "fusion_blossom": frozenset(),
}


def _imports(source: str) -> set[str]:
    """一個檔案直接匯入的頂層套件，含函式內的延遲匯入 / top-level packages imported, lazily or not."""
    out: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            out |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module.split(".")[0])
    return out


def test_imports_finds_lazy_imports() -> None:
    src = "def f():\n    import stim\n    from qutip.solver import x\n    from .pymatching import y\n"
    assert _imports(src) == {"stim", "qutip"}


def test_spec_23_4_solver_packages_only_in_their_adapters(repo_root: Path) -> None:
    used: dict[str, set[str]] = {p: set() for p in ADAPTERS}
    for f in sorted((repo_root / "qcsope").rglob("*.py")):
        module = ".".join(f.relative_to(repo_root).with_suffix("").parts).removesuffix(".__init__")
        for p in _imports(f.read_text(encoding="utf-8")) & set(ADAPTERS):
            used[p].add(module)
    # 相等而不是包含：清單不能留下已經不用的例外 / equality, so that no unused exception stays in the list
    assert used == {p: set(m) for p, m in ADAPTERS.items()}
