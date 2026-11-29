"""§24.3：「沒有偷用理想閘」的動態證明與反例 / dynamic proof of "no hidden ideal gates" and the counter-example.

1. ``QCSOPE_FORBID_IDEAL=1`` 時，物理層呼叫 ``qcsope.gatedefs`` 會拋出 ``IdealLeakError``。
2. 整條管線（編譯 → 執行 → 萃取 → 斷層掃描）在此模式下仍可運作：物理層從未使用理想矩陣。
3. 反例：dn/dT = 0 時 MZI 不再隨加熱功率改變相位，H 無法實現 → COMP-E050。
"""

from __future__ import annotations

import pytest
from cp3_helpers import backend, circuit, h_circuit

from qcsope import gatedefs
from qcsope.analysis import process_tomography
from qcsope.errors import CompileError, IdealLeakError

PHYSICAL_MODULES = [
    "qcsope.physics.fake_component",
    "qcsope.engines.t0.fake_engine",
    "qcsope.compiler.fake_pass",
    "qcsope.backends.fake_backend",
    "qcsope.channels.extraction",
    "qcsope.results.fake",
]


def _call_from(module: str) -> object:
    """在指定模組名稱下呼叫理想閘 / call an ideal gate from a frame claiming to be ``module``."""
    ns: dict[str, object] = {"__name__": module, "gatedefs": gatedefs}
    exec("def leak():\n    return gatedefs.gate_matrix('h')\n", ns)
    return ns["leak"]()  # type: ignore[operator]


@pytest.mark.parametrize("module", PHYSICAL_MODULES)
def test_forbid_ideal_raises_from_physical_tiers(module: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")
    with pytest.raises(IdealLeakError):
        _call_from(module)


def test_forbid_ideal_allows_validation_and_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")
    assert _call_from("qcsope.validation.ideal") is not None
    assert gatedefs.gate_matrix("x").shape == (2, 2)


def test_forbid_ideal_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QCSOPE_FORBID_IDEAL", raising=False)
    assert _call_from("qcsope.physics.fake_component") is not None


@pytest.mark.parametrize(
    "platform",
    [pytest.param("p1", marks=pytest.mark.platform_p1), pytest.param("b1", marks=pytest.mark.platform_b1)],
)
def test_full_pipeline_never_touches_ideal_gates(platform: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")
    b = backend(platform, seed=2)
    qc = circuit(("u", (0.8, 0.1, 0.5)))
    prog = b.compile(qc)
    res = b.run(prog, shots=500, seed=1).result()
    assert sum(res.shot_classes.values()) == 500
    b.extract_measurement(prog)
    process_tomography(b, qc)


@pytest.mark.platform_p1
@pytest.mark.parametrize("preset", ["literature_2026", None])
def test_dn_dt_zero_makes_hadamard_unreachable(preset: str | None) -> None:
    """dn/dT = 0 → 加熱器無法調相 → COMP-E050；不會退回理想矩陣 / no fallback to an ideal matrix."""
    b = backend("p1", preset, overrides={"ps_default.dn_dT": {"value": 0, "unit": "1/K"}})
    with pytest.raises(CompileError) as exc:
        b.compile(h_circuit())
    assert exc.value.code == "COMP-E050"


def test_forbid_ideal_allows_the_t3_engine_started_by_a_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    """T3 是唯一允許理想閘的執行層（§8.5）：即使由後端啟動，T3 引擎的呼叫也允許；物理層經由
    validation 呼叫仍然禁止。T3 is the one tier allowed ideal gates (§8.5), even when a backend starts
    it; a physical tier going through validation is still refused."""
    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")
    ns: dict[str, object] = {"__name__": "qcsope.backends.fake_t3_entry"}
    inner: dict[str, object] = {"__name__": "qcsope.engines.t3.fake_engine", "gatedefs": gatedefs}
    exec("def apply():\n    return gatedefs.gate_matrix('t')\n", inner)
    ns["apply"] = inner["apply"]
    exec("def run():\n    return apply()\n", ns)
    assert ns["run"]() is not None  # type: ignore[operator]
    via: dict[str, object] = {"__name__": "qcsope.validation.fake", "gatedefs": gatedefs}
    exec("def helper():\n    return gatedefs.gate_matrix('h')\n", via)
    phys: dict[str, object] = {"__name__": "qcsope.physics.fake", "helper": via["helper"]}
    exec("def leak():\n    return helper()\n", phys)
    with pytest.raises(IdealLeakError):
        phys["leak"]()  # type: ignore[operator]


def test_t3_backend_runs_with_forbid_ideal(monkeypatch: pytest.MonkeyPatch) -> None:
    """有 QEC 的 T3 執行在 QCSOPE_FORBID_IDEAL=1 下可運作 / a T3 run works with QCSOPE_FORBID_IDEAL=1."""
    from fbqc_helpers import bell, p2_backend

    from qcsope.backends import VirtualBackend
    from qcsope.logical import LogicalErrorModel

    monkeypatch.setenv("QCSOPE_FORBID_IDEAL", "1")
    dev = p2_backend("ideal").device
    b = VirtualBackend(dev, tier="T3", logical_error_model=LogicalErrorModel.ideal())
    res = b.run(bell(), 200, seed=3).result()
    assert set(res.counts) <= {"00", "11"}
    assert res.manifest["abstraction_level"] == "logical"
