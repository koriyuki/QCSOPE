"""AC-08.5、AC-08.9：``literature_2026`` 預設下的 Bell / GHZ-3 與相關雜訊（spec §7.16）。

AC-08.5, AC-08.9: Bell / GHZ-3 under ``literature_2026`` and correlated noise (spec §7.16).

文獻預設的 shot 成功率約 10⁻⁵，因此以 ``condition_on_heralds=True`` 條件化抽樣（與態無關的事件以解析
機率 presurvival 記錄，變異數縮減）。
The literature success rate is ~10⁻⁵, so these runs use ``condition_on_heralds=True`` (state-independent
events are recorded analytically as the presurvival, a variance reduction).

保真度：Bell 以 F ≥ (⟨ZZ⟩ + ⟨XX⟩)/2（對可交換的 ±1 穩定子成立）估計；成本模型的
1 − infidelity 把每個基元的不保真度相加，是保守下界，所以量得的保真度不得低於它（5σ），且兩者都低於 1。
Fidelity: Bell uses the bound F ≥ (⟨ZZ⟩ + ⟨XX⟩)/2 (valid for commuting ±1 stabilizers); the cost model's
1 − infidelity adds every primitive's infidelity and is a conservative lower bound, so the measured
fidelity must not fall below it (5σ), and both are below 1.
"""

from __future__ import annotations

import cmath
import math
from functools import cache

import numpy as np
import pytest
from fbqc_helpers import bell, ghz3, p2_cached
from numpy.typing import NDArray

from qcsope.backends.fbqc import abort_budget, executable_pattern
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.mbqc import MBQCProgram, compile_mbqc
from qcsope.engines.t1 import T1Engine, T1Result
from qcsope.frontend import QuantumCircuit

M = 128


@cache
def _prog(name: str) -> MBQCProgram:
    qc = {"bell": bell, "ghz3": ghz3, "bell_x": _bell_x}[name]()
    return compile_mbqc(qc, p2_cached("literature_2026"), CompileOptions(multiplexing=M))


def _bell_x() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell_xx")
    qc.h(0)
    qc.cx(0, 1)
    for q in (0, 1):
        qc.h(q)
        qc.measure(q, q)
    return qc


def _run(prog: MBQCProgram, shots: int, seed: int) -> T1Result:
    exe, _ = executable_pattern(prog, p2_cached("literature_2026"))
    return T1Engine(rng=np.random.default_rng(seed)).run_pattern(exe, shots, condition_on_heralds=True)


def _parity(res: T1Result) -> tuple[float, float]:
    """⟨Z…Z⟩ 與標準差 / the parity expectation and its standard error."""
    n = res.accepted
    even = sum(v for k, v in res.counts.items() if k.count("1") % 2 == 0)
    e = (2 * even - n) / n
    return e, math.sqrt(max(1 - e * e, 1e-12) / n)


def test_ac_08_5_literature_bell_report() -> None:
    zz_p, xx_p = _prog("bell"), _prog("bell_x")
    zz, xx = _run(zz_p, 2500, 1), _run(xx_p, 2500, 2)
    # 回報 accepted_fraction（含條件化的解析存活率）/ accepted fraction with the analytic presurvival
    for res, prog in ((zz, zz_p), (xx, xx_p)):
        assert res.conditioned
        assert 0 < res.accepted_fraction < 1e-3
        p = prog.predicted_shot_success
        assert abs(res.accepted_fraction - p) < 5 * res.accepted_fraction_sigma() + 0.05 * p
    (ez, sz), (ex, sx) = _parity(zz), _parity(xx)
    f_lb, s_f = (ez + ex) / 2, math.hypot(sz, sx) / 2
    f_pred = zz_p.cost.fidelity
    assert f_pred < 1.0
    assert f_lb <= 1.0
    assert f_lb > f_pred - 5 * s_f, (f_lb, f_pred)
    # noise budget：成本分解與 T1 中止原因 / cost breakdown and abort reasons
    budget = zz_p.cost.as_dict()
    for k in ("failure_prob", "photon_loss", "infidelity", "total_failure"):
        assert 0.0 <= budget[k] <= 1.0
    assert budget["total_failure"] == pytest.approx(
        1 - (1 - budget["failure_prob"]) * (1 - budget["photon_loss"]) * (1 - budget["infidelity"])
    )
    aborts = abort_budget(zz)
    assert set(aborts) <= {"fusion_failed", "fusion_erased", "measurement_erased"}
    assert aborts.get("fusion_failed", 0) > 0


def test_ac_08_5_literature_ghz_lower_than_bell() -> None:
    b, g = _prog("bell"), _prog("ghz3")
    # 預測：更多資源態與 fusion → 保真度與成功率都較低 / more states and fusions → lower both
    assert g.cost.fidelity < b.cost.fidelity < 1.0
    assert g.predicted_shot_success < b.predicted_shot_success
    res = _run(g, 2500, 3)
    n = res.accepted
    pop = (res.counts.get("000", 0) + res.counts.get("111", 0)) / n
    s = math.sqrt(max(pop * (1 - pop), 1e-12) / n)
    assert g.cost.fidelity - 5 * s < pop <= 1.0
    assert pop > 0.9


def _phase_errors(res: T1Result) -> NDArray[np.float64]:
    """每條軌跡中各 mx_static 量測的有效相位誤差 / effective phase error of each mx_static measurement."""
    rows = []
    sig: list[str] | None = None
    for rec in res.records:
        ms = rec["measurements"]
        if sig is None:
            sig = sorted(s for s, v in ms.items() if v[0] == "mx_static")
        if not all(s in ms for s in sig):
            continue
        row = []
        for s in sig:
            _mod, _copy, angle, instr = ms[s]
            k = instr.outcomes["0"][0]
            row.append(cmath.phase(k[0, 1] / k[0, 0]) - angle)
        rows.append(row)
    a = np.array(rows)
    return (a + np.pi) % (2 * np.pi) - np.pi


def test_ac_08_9_chip_temperature_correlates_mzi_errors() -> None:
    """同一軌跡共用一個 EnvironmentSample → 兩個 MZI（mxt0、mxt1）的相位誤差強相關；
    independence_assumption=True（每個基元各自抽樣）時相關性消失。
    One EnvironmentSample per trajectory → the phase errors of the two MZIs (mxt0, mxt1) are strongly
    correlated; with independence_assumption=True (per-primitive draws) the correlation vanishes."""
    prog = _prog("bell")
    rd = p2_cached("literature_2026")
    out: dict[str, float] = {}
    for ind in (False, True):
        exe, _ = executable_pattern(prog, rd, independence_assumption=ind)
        res = T1Engine(rng=np.random.default_rng(9)).run_pattern(
            exe, 900, record=True, condition_on_heralds=True
        )
        a = _phase_errors(res)
        assert a.shape[0] > 40
        assert a.shape[1] >= 2
        copies = {s: v[1] for s, v in res.records[0]["measurements"].items() if v[0] == "mx_static"}
        assert len(set(copies.values())) >= 2  # 兩個不同的 MZI 原型 / two distinct MZI prototypes
        assert np.all(a.std(axis=0) > 0)
        c = np.corrcoef(a.T)
        out[str(ind)] = min(c[i, j] for i in range(len(c)) for j in range(len(c)) if i != j)
        out[f"max{ind}"] = max(abs(c[i, j]) for i in range(len(c)) for j in range(len(c)) if i != j)
        out[f"n{ind}"] = a.shape[0]
    assert out["False"] > 0.95
    assert out["maxTrue"] < 5 / math.sqrt(out["nTrue"])
