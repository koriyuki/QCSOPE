"""SPEC-QEC-010（spec §14.2、AC-11.9）與 SPEC-ENG-017（spec §3 P7）。

* AC-11.9 的直接抽樣參考由 ``T1Engine`` 執行（每個 fusion 一條軌跡，資源態、光子遺失與 fusion
  instrument 都經引擎），不是以邊際機率做伯努利抽樣。
* 核心模組的亂數一律由 ``qcsope.rng``（SeedSequence）建立，不直接呼叫 ``np.random.default_rng``。

The AC-11.9 reference runs on ``T1Engine``; core modules build generators through ``qcsope.rng``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
from conftest import pump_drift_device

from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t1 import T1Engine
from qcsope.qec import device_qec_model
from qcsope.qec.experiment import direct_fusion_erasures

ROOT = Path(__file__).resolve().parents[2]


def test_spec_qec_010_direct_sampling_runs_t1(monkeypatch: object) -> None:
    rd = pump_drift_device(0.1)
    mi = ModuleInstruments(rd, known=rd.known())
    model = device_qec_model(rd, mods=mi)
    calls: list[int] = []
    orig = T1Engine.run_pattern

    def spy(self: T1Engine, pattern: object, shots: int, **kw: object) -> object:
        calls.append(shots)
        return orig(self, pattern, shots, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(T1Engine, "run_pattern", spy)  # type: ignore[attr-defined]
    out = direct_fusion_erasures(mi, model, 20, 50, np.random.default_rng(3))
    assert calls == [20] * 50  # 每個 shot 一次、每個 fusion 一條軌跡 / one run per shot, one per fusion
    assert out.shape == (50, 20, 2)
    # 統計一致性由 tests/qec/test_ac_11_9_correlated.py 檢查 / statistics checked by the AC-11.9 test
    assert 0.0 < float(np.mean(out)) < 1.0


def test_spec_eng_017_no_default_rng_in_core() -> None:
    bad = []
    for path in (ROOT / "qcsope").rglob("*.py"):
        if path.name == "rng.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Attribute) and n.attr == "default_rng":
                bad.append(f"{path.relative_to(ROOT).as_posix()}:{n.lineno}")
    assert not bad, bad
