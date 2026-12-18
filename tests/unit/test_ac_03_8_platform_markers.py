"""AC-03.8（spec §5.3.1）：B1 / P1 的 marker 稽核 / marker audit for B1 and P1.

* 每個 ``test_ac_03_*`` 測試恰好標示一個平台 / every AC-03 test names exactly one platform.
* 用到 B1 裝置的參數化測試必須標為 ``platform_b1`` / tests parametrized on B1 are ``platform_b1``.
* AC-03.1–AC-03.7 每一條至少有一個 ``platform_p1`` 測試：P1 的驗收不得只由 B1 測試滿足。
  Each of AC-03.1–03.7 has at least one ``platform_p1`` test; P1 acceptance never rests on B1 alone.
* B1 結果帶「驗證平台，非目標架構」標籤 / B1 results carry the validation-bench label.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from functools import cache

import pytest
from cp3_helpers import ROOT, backend, h_circuit

from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH


@cache
def _collect(marker: str | None) -> frozenset[str]:
    args = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:xdist",
    ]
    args += ["-m", marker] if marker else []
    args += ["-k", "ac_03", "tests"]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    out = subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env, check=False
    )
    ids = [line.strip() for line in out.stdout.splitlines() if "::" in line]
    assert ids or marker is not None, out.stdout + out.stderr
    return frozenset(i for i in ids if "::test_ac_03_" in i and "test_ac_03_8_platform_markers" not in i)


@pytest.mark.platform_p1  # 稽核屬於 P1 的驗收 / the audit belongs to P1 acceptance
def test_ac_03_8_every_ac03_test_names_exactly_one_platform() -> None:
    every, p1, b1 = _collect(None), _collect("platform_p1"), _collect("platform_b1")
    assert every
    assert not (p1 & b1), sorted(p1 & b1)
    unmarked = every - p1 - b1
    assert not unmarked, sorted(unmarked)


@pytest.mark.platform_p1  # 稽核屬於 P1 的驗收 / the audit belongs to P1 acceptance
def test_ac_03_8_b1_parametrizations_are_marked_b1() -> None:
    every, b1 = _collect(None), _collect("platform_b1")
    b1_like = {i for i in every if re.search(r"\[(.*-)?b1(-.*)?\]", i)}
    assert b1_like <= b1, sorted(b1_like - b1)


@pytest.mark.platform_p1  # 稽核屬於 P1 的驗收 / the audit belongs to P1 acceptance
@pytest.mark.parametrize("k", range(1, 8))
def test_ac_03_8_p1_acceptance_never_rests_on_b1_alone(k: int) -> None:
    p1 = _collect("platform_p1")
    assert any(f"test_ac_03_{k}_" in i for i in p1), f"AC-03.{k} 沒有 P1 測試 / has no P1 test"


@pytest.mark.platform_b1
def test_b1_results_and_capabilities_carry_the_label() -> None:
    b = backend("b1", seed=1)
    label = f"{B1_LABEL_ZH} / {B1_LABEL_EN}"
    assert label in b.capabilities.notes
    res = b.run(h_circuit(), shots=200, seed=1).result()
    assert res.platform_label == label
    assert backend("p1").run(h_circuit(), shots=10).result().platform_label is None


_B1_USE = re.compile(r"b1_polarization|[\"']b1[\"']")


@pytest.mark.platform_p1  # 稽核屬於 P1 的驗收 / the audit belongs to P1 acceptance
def test_spec_env_012_every_test_using_b1_is_marked() -> None:
    """不限 AC-03：任何用到 B1 裝置的測試都標 ``platform_b1``（spec §5.3.1，SPEC-ENV-012）。
    Beyond AC-03: every test that uses the B1 device carries ``platform_b1``."""
    import ast
    from pathlib import Path

    missing = []
    for path in sorted((Path(ROOT) / "tests").rglob("test_*.py")):
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src)
        module_mark = any(
            isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "pytestmark" for t in n.targets)
            and "platform_b1" in (ast.get_source_segment(src, n) or "")
            for n in tree.body
        )
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or not node.name.startswith(
                "test"
            ):
                continue
            body = "\n".join(ast.get_source_segment(src, s) or "" for s in node.body)
            decos = " ".join(ast.get_source_segment(src, d) or "" for d in node.decorator_list)
            if (
                (_B1_USE.search(body) or _B1_USE.search(decos))
                and "platform_b1" not in decos
                and not module_mark
            ):
                missing.append(f"{path.relative_to(ROOT)}::{node.name}")
    assert not missing, missing
