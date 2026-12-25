"""AC-08.5、AC-08.9：``literature_2026`` 預設下的 Bell / GHZ-3 與相關雜訊（spec §7.16）。

AC-08.5, AC-08.9: Bell / GHZ-3 under ``literature_2026`` and correlated noise (spec §7.16).

文獻預設的 shot 成功率約 10⁻⁵，因此以 ``condition_on_heralds=True`` 條件化抽樣（與態無關的事件以解析
機率 presurvival 記錄，變異數縮減）。
The literature success rate is ~10⁻⁵, so these runs use ``condition_on_heralds=True`` (state-independent
events are recorded analytically as the presurvival, a variance reduction).

保真度：Bell 態的 F = (1 + ⟨ZZ⟩ + ⟨XX⟩ − ⟨YY⟩)/4，只量 ZZ 與 XX 時落在 [(⟨ZZ⟩ + ⟨XX⟩)/2,
(1 + min(⟨ZZ⟩, ⟨XX⟩))/2]。成本模型的 1 − infidelity 描述控制系統所知的裝置（``known()``），所以在該裝置上與這個
區間比較（AC-08.8 (e)）；實際製造的裝置還有未知的製造偏差，只能在模型不確定度內比較。
Fidelity: a Bell state has F = (1 + ⟨ZZ⟩ + ⟨XX⟩ − ⟨YY⟩)/4; ZZ and XX alone bound it to [(⟨ZZ⟩ + ⟨XX⟩)/2,
(1 + min(⟨ZZ⟩, ⟨XX⟩))/2]. The cost model's 1 − infidelity describes the device the control system knows
(``known()``), so it is compared with that interval there (AC-08.8 (e)); the fabricated device also has unknown
fabrication deviations, so there the comparison holds within the model uncertainty only.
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
from qcsope.hardware import RealizedDevice

M = 128


@cache
def _prog(name: str, preset: str = "literature_2026") -> MBQCProgram:
    qc = {"bell": bell, "ghz3": ghz3, "bell_x": _bell_x}[name]()
    return compile_mbqc(qc, p2_cached(preset), CompileOptions(multiplexing=M))


def _bell_x() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell_xx")
    qc.h(0)
    qc.cx(0, 1)
    for q in (0, 1):
        qc.h(q)
        qc.measure(q, q)
    return qc


def _run(prog: MBQCProgram, shots: int, seed: int, rd: RealizedDevice | None = None) -> T1Result:
    exe, _ = executable_pattern(prog, p2_cached("literature_2026") if rd is None else rd)
    return T1Engine(rng=np.random.default_rng(seed)).run_pattern(exe, shots, condition_on_heralds=True)


def _parity(res: T1Result) -> tuple[float, float]:
    """⟨Z…Z⟩ 與標準差 / the parity expectation and its standard error."""
    n = res.accepted
    even = sum(v for k, v in res.counts.items() if k.count("1") % 2 == 0)
    e = (2 * even - n) / n
    return e, math.sqrt(max(1 - e * e, 1e-12) / n)


def _fidelity_bounds(zz: T1Result, xx: T1Result) -> tuple[tuple[float, float], tuple[float, float]]:
    """Bell 態保真度的（下界、上界）與各自的標準差 / (lower, upper) bounds of the Bell fidelity, with sigmas."""
    (ez, sz), (ex, sx) = _parity(zz), _parity(xx)
    upper, s_upper = min((ez, sz), (ex, sx))
    return ((ez + ex) / 2, (1 + upper) / 2), (math.hypot(sz, sx) / 2, s_upper / 2)


def test_ac_08_5_literature_bell_report() -> None:
    zz_p, xx_p = _prog("bell"), _prog("bell_x")
    zz, xx = _run(zz_p, 2500, 1), _run(xx_p, 2500, 2)
    # 回報 accepted_fraction（含條件化的解析存活率）/ accepted fraction with the analytic presurvival
    for res, prog in ((zz, zz_p), (xx, xx_p)):
        assert res.conditioned
        assert 0 < res.accepted_fraction < 1e-3
        p = prog.predicted_shot_success
        assert abs(res.accepted_fraction - p) < 5 * res.accepted_fraction_sigma() + 0.05 * p
    (f_low, f_high), (s_low, s_high) = _fidelity_bounds(zz, xx)
    f_pred = zz_p.cost.fidelity
    # 由 CP6 instrument 相加的不保真度預測下降，量到的保真度也確實下降（5σ）/ the infidelity summed from the
    # CP6 instruments predicts a drop, and the measured fidelity does drop (5σ)
    assert f_pred < 1.0
    assert f_high < 1.0 - 5 * s_high, (f_high, s_high)
    assert f_low > f_pred - zz_p.cost.uncertainty["infidelity"] - 5 * s_low, (f_low, f_pred)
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


@pytest.mark.parametrize("preset", ["literature_2026", "projected_10x"])
def test_ac_08_8_e_predicted_infidelity_matches_t1(preset: str) -> None:
    """spec §10.6 (e)：預測的不保真度與 T1 的計數一致（5σ）；在控制系統所知的裝置上比較，兩邊的元件參數才相同。
    Spec §10.6 (e): the predicted infidelity agrees with the T1 counts (5σ), on the device the control system
    knows, so that both sides use the same component parameters."""
    known = p2_cached(preset).known()
    zz_p, xx_p = _prog("bell", preset), _prog("bell_x", preset)
    assert zz_p.cost.fidelity == pytest.approx(xx_p.cost.fidelity, rel=1e-9)
    (f_low, f_high), (s_low, s_high) = _fidelity_bounds(
        _run(zz_p, 4000, 1, known), _run(xx_p, 4000, 2, known)
    )
    assert f_low - 5 * s_low < zz_p.cost.fidelity < f_high + 5 * s_high, (f_low, f_high)


def test_ac_08_5_literature_ghz_lower_than_bell() -> None:
    b, g = _prog("bell"), _prog("ghz3")
    # 預測：更多資源態與 fusion → 保真度與成功率都較低 / more states and fusions → lower both
    assert g.cost.fidelity < b.cost.fidelity < 1.0
    assert g.predicted_shot_success < b.predicted_shot_success
    res = _run(g, 8000, 3)
    n = res.accepted
    pop = (res.counts.get("000", 0) + res.counts.get("111", 0)) / n
    s = math.sqrt(max(pop * (1 - pop), 1e-12) / n)
    # 族群 P(000) + P(111) 是保真度的上界，量到的值低於 1（5σ）/ the populations P(000) + P(111) bound the
    # fidelity from above; the measured value is below 1 (5σ)
    assert g.cost.fidelity - 5 * s < pop < 1.0 - 5 * s
    assert pop > 0.9


def _phase_errors(res: T1Result) -> NDArray[np.float64]:
    """每條軌跡中各 mx_static 量測的有效相位誤差 / effective phase error of each mx_static measurement."""
    rows = []
    sig: list[str] | None = None
    for rec in res.records:
        ms = rec.measurements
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
        copies = {s: v[1] for s, v in res.records[0].measurements.items() if v[0] == "mx_static"}
        assert len(set(copies.values())) >= 2  # 兩個不同的 MZI 原型 / two distinct MZI prototypes
        assert np.all(a.std(axis=0) > 0)
        c = np.corrcoef(a.T)
        out[str(ind)] = min(c[i, j] for i in range(len(c)) for j in range(len(c)) if i != j)
        out[f"max{ind}"] = max(abs(c[i, j]) for i in range(len(c)) for j in range(len(c)) if i != j)
        out[f"n{ind}"] = a.shape[0]
    assert out["False"] > 0.95
    assert out["maxTrue"] < 5 / math.sqrt(out["nTrue"])
