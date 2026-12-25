"""AC-06.1–AC-06.9：糾纏基元與通道萃取（spec §9.2–§9.6、§25 CP6）。

AC-06.1–AC-06.9: entangling primitives and channel extraction.

理想矩陣只出現在這裡的比較（``qcsope.validation.ideal``），萃取本身只用物理模型。
Ideal matrices appear only in these comparisons; the extraction itself uses physics models only.
"""

from __future__ import annotations

import itertools
import math
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.calibration.literature import load_literature
from qcsope.channels import (
    extract_instrument,
    extract_instrument_family,
    extract_preparation,
    twirl_to_pauli_erasure,
)
from qcsope.channels.primitives import P1_PRIMITIVES, readout_decoder
from qcsope.engines.t0.detection import click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.environment import EnvironmentSample
from qcsope.provenance.vocabulary import DISCARDED_INFORMATION, PHYSICAL_EFFECTS
from qcsope.validation.ideal import (
    bell_state,
    ghz_state,
    ideal_bell_measurement_effects,
    ideal_cz,
    ideal_type_ii_fusion_effects,
)

DEVICE = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_primitives.qhdl.yaml"
LIT = load_literature()
FUSION_DETS = P1_PRIMITIVES["fusion_II"].detectors


@cache
def _rd(preset: str) -> RealizedDevice:
    return load_device(DEVICE, preset=preset).realize(seed=0)


def _mixed(d: int) -> np.ndarray:
    return np.eye(d, dtype=np.complex128) / d


def _p(instr, outcome: str, rho: np.ndarray) -> float:
    return instr.probability(outcome, rho)


def _success(instr, rho: np.ndarray) -> float:
    return sum(_p(instr, m, rho) for m in instr.outcomes if m.startswith("success"))


def _check_cp_tni_tp(instr) -> None:
    assert instr.tp_error() < 1e-9
    for m in instr.outcomes:
        assert instr.max_effect_eigenvalue(m) <= 1 + 1e-9
        assert float(np.min(np.linalg.eigvalsh(instr.choi(m)))) > -1e-9


# ------------------------------------------------------------------------------------- AC-06.1
def test_ac_06_1_l0_theory_values() -> None:
    """C8、C9、C11、C13：0.5、0.75、1/32、1/9（< 1e-9）/ theory values at L0."""
    rd = _rd("ideal")
    c8, c9 = LIT["Browne2005"].data["C8"], LIT["Ewert2014"].data["C9"]
    c11, c13 = LIT["Bartolucci2021"].data["C11"], LIT["Ralph2002"].data["C13"]
    fus = extract_instrument(rd, "fusion_II")
    assert _success(fus, _mixed(4)) == pytest.approx(c8.value, abs=c8.tolerance)
    plus = np.full(4, 0.5, dtype=np.complex128)
    assert _success(fus, np.outer(plus, plus)) == pytest.approx(0.5, abs=1e-9)
    boosted = extract_instrument(rd, "fusion_II_boosted")
    assert _success(boosted, _mixed(4)) == pytest.approx(c9.value, abs=c9.tolerance)
    ghz = extract_preparation(rd, "ghz3_heralded")
    assert ghz.herald_prob == pytest.approx(c11.value, abs=c11.tolerance)
    assert ghz.fidelity(ghz_state(3)) == pytest.approx(1.0, abs=1e-9)
    assert ghz.false_herald_fraction == pytest.approx(0.0, abs=1e-12)
    bell = extract_preparation(rd, "bell_pair_heralded")
    assert bell.herald_prob == pytest.approx(
        LIT["Bartolucci2021"].data["bell_pair_predetermined_modes"].value, abs=1e-9
    )
    assert bell.fidelity(bell_state(0, 0)) == pytest.approx(1.0, abs=1e-9)
    cz = extract_instrument(rd, "cz_postselected")
    for i in range(4):  # 每個基底輸入的成功率都是 1/9 / 1/9 for every basis input
        e = np.zeros(4, dtype=np.complex128)
        e[i] = 1
        assert _p(cz, "success", np.outer(e, e)) == pytest.approx(c13.value, abs=c13.tolerance)


# ------------------------------------------------------------------------------------- AC-06.2
def test_ac_06_2_l0_fusion_equals_ideal_bell_projection() -> None:
    """成功 fusion 的 effect = 理想 Bell 投影；失敗 = Z_A Z_B 投影（< 1e-10）/ ideal fusion instrument."""
    fus = extract_instrument(_rd("ideal"), "fusion_II")
    ideal = ideal_type_ii_fusion_effects()
    for m, e in ideal.items():
        assert np.max(np.abs(fus.effect(m) - e)) < 1e-10, m
    for m in set(fus.outcomes) - set(ideal):
        assert np.max(np.abs(fus.effect(m))) < 1e-10, m
    assert fus.classical_bits["success_xx1_zz0"] == (1, 0)
    assert fus.classical_bits["fail_z01"] == (0, 1)


def test_ac_06_2_l0_boosted_fusion_and_cz_match_ideal() -> None:
    """Boosted：Ψ± 永遠成功、Φ± 一半；CZ 成功 Kraus = CZ/3（< 1e-10）/ boosted fusion and CZ."""
    rd = _rd("ideal")
    boosted = extract_instrument(rd, "fusion_II_boosted")
    ideal = ideal_bell_measurement_effects({(0, 0): 0.5, (1, 0): 0.5, (0, 1): 1.0, (1, 1): 1.0})
    for m, e in ideal.items():
        assert np.max(np.abs(boosted.effect(m) - e)) < 1e-10, m
    cz = extract_instrument(rd, "cz_postselected")
    (k,) = cz.outcomes["success"]
    assert np.max(np.abs(k - ideal_cz() / 3.0)) < 1e-10


# ------------------------------------------------------------------------------------- AC-06.3
@pytest.mark.parametrize("eta", [1.0, 0.9, 0.62])
def test_ac_06_3_fusion_success_scales_as_eta_squared(eta: float) -> None:
    """損耗 η（無暗計數）：成功率 = p_s η²（< 1e-9）/ fusion success p_s η²."""
    over = {d: {"system_efficiency": eta, "dark_count_rate": 0.0} for d in FUSION_DETS}
    over.update({c: {"excess_loss": 0.0} for c in ("fz_bs1", "fz_bs2")})
    fus = extract_instrument(_rd("literature_2026"), "fusion_II", overrides=over)
    p_s = 0.5
    assert _success(fus, _mixed(4)) == pytest.approx(p_s * eta * eta, abs=1e-9)
    _check_cp_tni_tp(fus)


# ------------------------------------------------------------------------------------- AC-06.4
def test_ac_06_4_fusion_error_linear_in_distinguishability() -> None:
    """XX 錯誤率 = (1 − M)/2：對小 1 − M 線性，斜率 = 解析一階展開 1/2 / error slope 1/2."""
    rd = _rd("ideal")
    phi = np.outer(bell_state(0, 0), bell_state(0, 0).conj())
    eps = [0.0, 0.005, 0.01, 0.02, 0.04]
    err = []
    for e in eps:
        x = math.sqrt(1.0 - e)  # M = x_a x_b = 1 − ε
        fus = extract_instrument(rd, "fusion_II", input_purity=[x, x])
        ok, bad = _p(fus, "success_xx0_zz0", phi), _p(fus, "success_xx1_zz0", phi)
        assert ok + bad == pytest.approx(1.0, abs=1e-12)  # 可區分性不改變成功率 / success unchanged
        err.append(bad / (ok + bad))
    slope = np.polyfit(eps, err, 1)[0]
    assert slope == pytest.approx(0.5, rel=1e-6)
    assert err[0] == pytest.approx(0.0, abs=1e-12)
    # 一般 Gram 矩陣（純態、重疊 ⟨ξ_a|ξ_b⟩ = r）給出相同結果：M = r² / pure states, M = r²
    r = math.sqrt(0.97)
    g = np.array([[1.0, r], [r, 1.0]], dtype=np.complex128)
    fus = extract_instrument(rd, "fusion_II", input_gram=g)
    assert _p(fus, "success_xx1_zz0", phi) == pytest.approx(0.03 / 2, abs=1e-12)


# ------------------------------------------------------------------------------------- AC-06.5
def _direct_fusion_probabilities(rd: RealizedDevice, photons: list[np.ndarray]) -> dict[str, float]:
    """以 FockEngine + 門檻點擊模型直接計算 outcome 機率 / direct T0 outcome probabilities."""
    prim = P1_PRIMITIVES["fusion_II"]
    nb = NetworkBuilder(rd)
    starts = [PortMode(p) for pair in prim.qubits_in for p in pair]
    net = nb.network(starts, [(d, "") for d in prim.detectors])
    occ = detector_occupations(net, [MixedInput(1.0, tuple(photons))], FockEngine(4), prim.detectors)
    resp = [nb.action(d) for d in occ.detectors]
    assert all(isinstance(r, DetectorPOVM) for r in resp)
    eff = np.array([r.efficiency for r in resp if isinstance(r, DetectorPOVM)])
    pd = np.array([r.dark_probability(1e-9) for r in resp if isinstance(r, DetectorPOVM)])
    pats, pp = click_pattern_distribution(occ.occupations, occ.probabilities, eff, pd)
    order = [occ.detectors.index(d) for d in prim.detectors]
    decode = readout_decoder(rd, "fusion_II")
    out: dict[str, float] = {}
    for pat, p in zip(pats, pp, strict=True):
        lab = decode(tuple(int(pat[k]) for k in order))
        out[lab] = out.get(lab, 0.0) + float(p)
    return out


def test_ac_06_5_cp_tni_tp_and_born_probabilities_match_t0() -> None:
    """每個 outcome CP-TNI、整體 TP；Born 機率與 T0 直接計算一致（< 1e-9）/ invariants and T0 match."""
    rd = _rd("literature_2026")
    fus = extract_instrument(rd, "fusion_II")
    _check_cp_tni_tp(fus)
    s = 2**-0.5
    qubit_states = {"0": (1.0, 0.0), "1": (0.0, 1.0), "+": (s, s), "+i": (s, 1j * s)}
    for (na, a), (nb_, b) in itertools.product(qubit_states.items(), repeat=2):
        va, vb = np.array(a, dtype=np.complex128), np.array(b, dtype=np.complex128)
        rho = np.outer(np.kron(va, vb), np.kron(va, vb).conj())
        pa = np.zeros(4, dtype=np.complex128)
        pb = np.zeros(4, dtype=np.complex128)
        pa[0:2], pb[2:4] = va, vb  # 光子 A 在模式 0、1；光子 B 在 2、3 / photon A on modes 0, 1
        direct = _direct_fusion_probabilities(rd, [pa, pb])
        for m in fus.outcomes:
            assert _p(fus, m, rho) == pytest.approx(direct.get(m, 0.0), abs=1e-9), (na, nb_, m)
        assert sum(direct.values()) == pytest.approx(1.0, abs=1e-12)
    for name in ("cz_postselected", "fusion_II_boosted"):
        _check_cp_tni_tp(extract_instrument(rd, name))
    _check_cp_tni_tp(extract_instrument(_rd("ideal"), "fusion_II_boosted"))


def _direct_herald_probability(rd: RealizedDevice, generator: str) -> float:
    """以 FockEngine 直接計算預告機率：每個光子不存在、在光源波包中，或可區分，列舉全部組合；每對探測器恰好一個光子
    即為預告。/ the herald probability computed directly with the FockEngine: every photon is missing, in the
    source's wavepacket or distinguishable (all combinations); one photon in each detector pair heralds."""
    prim = P1_PRIMITIVES[generator]
    nb = NetworkBuilder(rd)
    net = nb.network([PortMode(p) for p in prim.ancillas], [(d, "") for d in prim.detectors])
    source = nb.action(prim.source or "")
    assert isinstance(source, SourceEmission)
    n = len(prim.ancillas)
    lit, pure = 1.0 - source.distribution.get((0,), 0.0), source.lone_photon_purity()
    weights = (1.0 - lit, lit * pure, lit * (1.0 - pure))
    modes = np.eye(n, dtype=np.complex128)
    inputs = []
    for kinds in itertools.product(range(3), repeat=n):
        on = [i for i, k in enumerate(kinds) if k]
        same = [[float(i == j or kinds[i] == kinds[j] == 1) for j in on] for i in on]
        gram = np.array(same, dtype=np.complex128).reshape(len(on), len(on))
        if (w := math.prod(weights[k] for k in kinds)) > 0:
            inputs.append(MixedInput(w, tuple(modes[i] for i in on), gram))
    occ = detector_occupations(net, inputs, FockEngine(n, w_min=0.0), prim.detectors)
    responses = [nb.action(d) for d in occ.detectors]
    povm = {d: r.pnr_povm(n, 1e-9) for d, r in zip(occ.detectors, responses, strict=True) if r.pnr}  # type: ignore[union-attr]
    assert len(povm) == len(prim.detectors)
    at = {d: k for k, d in enumerate(occ.detectors)}
    total = 0.0
    for row, p in zip(occ.occupations, occ.probabilities, strict=True):
        for a, b in zip(prim.detectors[::2], prim.detectors[1::2], strict=True):
            na, nb_ = row[at[a]], row[at[b]]
            p *= povm[a][1, na] * povm[b][0, nb_] + povm[a][0, na] * povm[b][1, nb_]
        total += float(p)
    return total


@pytest.mark.parametrize("preset", ["ideal", "literature_2026"])
def test_ac_06_5_herald_probabilities_match_t0(preset: str) -> None:
    """Bell 與 GHZ 產生器的預告機率與 T0 直接計算一致；被截斷的雜質分支只差到回報的截斷權重。
    The herald probabilities of the Bell and GHZ generators match T0; the truncated impurity branches differ by
    no more than the reported truncated weight."""
    rd = _rd(preset)
    bell = extract_preparation(rd, "bell_pair_heralded", branch_min_weight=0.0)
    assert bell.truncated_weight == 0.0
    assert bell.herald_prob == pytest.approx(_direct_herald_probability(rd, "bell_pair_heralded"), abs=1e-9)
    ghz = extract_preparation(rd, "ghz3_heralded")
    missing = _direct_herald_probability(rd, "ghz3_heralded") - ghz.herald_prob
    assert -1e-9 <= missing <= ghz.truncated_weight + 1e-9


def test_ac_06_5_cache_is_bit_identical(tmp_path: Path) -> None:
    """快取命中時 Choi 位元相同 / cache hits are bit-identical."""
    rd = _rd("literature_2026")
    a = extract_instrument(rd, "fusion_II", input_purity=[0.97, 0.99], cache_dir=tmp_path)
    assert len(list(tmp_path.glob("*.npz"))) == 1
    b = extract_instrument(rd, "fusion_II", input_purity=[0.97, 0.99], cache_dir=tmp_path)
    for m in a.outcomes:
        assert a.choi(m).tobytes() == b.choi(m).tobytes()
    assert a.instrument_hash() == b.instrument_hash()
    assert a.provenance == b.provenance
    c = extract_instrument(rd, "fusion_II", input_purity=[0.97, 0.98], cache_dir=tmp_path)
    assert len(list(tmp_path.glob("*.npz"))) == 2
    assert c.instrument_hash() != a.instrument_hash()


def test_ac_06_5_heralded_preparation_with_loss_and_distinguishability() -> None:
    """有損與部分可區分：預告率下降、假預告出現、保真度 < 1，且每個量都在 [0, 1] / realistic GHZ."""
    rd = _rd("literature_2026")
    ghz = extract_preparation(rd, "ghz3_heralded")
    assert 0 < ghz.herald_prob < 1 / 32
    assert 0 < ghz.false_herald_fraction < 1
    rho = ghz.state_given_herald
    assert np.trace(rho).real == pytest.approx(1.0, abs=1e-12)
    assert float(np.min(np.linalg.eigvalsh(rho))) > -1e-12
    assert 0.9 < ghz.fidelity(ghz_state(3)) < 1.0
    assert ghz.truncated_weight < 1e-2


# ------------------------------------------------------------------------------------- AC-06.6
def _ghz_fidelity_for_chen() -> float:
    """Chen 2024 條件：M = 0.87（量測 HOM），理想光路，後選每個 qubit 一個光子 / Chen conditions."""
    m = float(np.mean(LIT["Chen2024"].from_paper["hom_visibility_photon1_vs_others"]))
    ghz = extract_preparation(
        _rd("ideal"), "ghz3_heralded", photon_purity=math.sqrt(m), branch_min_weight=1e-5
    )
    return ghz.fidelity(ghz_state(3))


def test_ac_06_6_ghz_fidelity_prediction_is_bounded() -> None:
    """模型預測必須高於實驗值（只含可區分性，不含電路誤差與多光子）/ the model is an upper bound."""
    c12 = LIT["Chen2024"].data["C12"]
    f = _ghz_fidelity_for_chen()
    assert 0.85 < f < 0.95
    assert f > c12.value


@pytest.mark.xfail(
    strict=True,
    reason=(
        "模型限制：可區分性預測 F ≈ 0.90，加上多光子雜訊（g2、損耗）只到 0.83；其餘來自論文未給數值的晶片"
        "么正誤差與不同的 GHZ 電路（Gubarev 1/54 vs Varnava 1/32）/ model limitation: distinguishability "
        "gives F ≈ 0.90 and multi-photon noise (g2, loss) only brings it to 0.83; the rest is chip unitary "
        "error the paper gives no numbers for, and a different GHZ circuit (Gubarev 1/54 vs Varnava 1/32)"
    ),
)
def test_ac_06_6_ghz_fidelity_matches_c12() -> None:
    """C12：heralded GHZ-3 保真度 0.573 ± 0.05 / heralded GHZ-3 fidelity."""
    c12 = LIT["Chen2024"].data["C12"]
    assert abs(_ghz_fidelity_for_chen() - c12.value) < c12.tolerance


def test_ac_06_6_ghz_fidelity_known_deviation_is_quantified() -> None:
    """C12：heralded GHZ-3 保真度 0.573 ± 0.05；模型（只含可區分性）高於此值是已知、已量化的偏差
    （§22 誠實呈現，與 xfail 並存）/ the model's excess over C12 is a known, quantified deviation."""
    c12 = LIT["Chen2024"].data["C12"]
    lim = c12.limitation
    assert c12.verified
    assert lim is not None
    assert dict(lim.applies_to) == {"primitive": "ghz3_heralded"}
    f = _ghz_fidelity_for_chen()
    print(f"C12: F = {f:.4f} vs {c12.value} (deviation {c12.deviation(f):.1f} × bound)")
    assert f == pytest.approx(lim.predicted, abs=5e-4)
    assert c12.deviation(f) > 1.0


# ------------------------------------------------------------------------------------- AC-06.7
def _direct_twirl_infidelity(instr, label_map: dict[str, str]) -> float:
    """獨立計算：分組 effect、對角化到 Bell 基底、對稱化錯誤，再算正規化 Choi 的 Uhlmann 保真度。
    Independent computation of the twirl infidelity (nuclear-norm fidelity)."""
    bell = {(a, b): bell_state(a, b) for a in (0, 1) for b in (0, 1)}
    groups: dict[str, np.ndarray] = {}
    for m in instr.outcomes:
        lab = label_map.get(m, "erased")
        groups[lab] = groups.get(lab, np.zeros((4, 4), dtype=np.complex128)) + instr.effect(m)
    perr = dict.fromkeys(bell, 0.0)
    for b, vb in bell.items():
        for b2 in bell:
            e = groups.get(f"{b2[0]}{b2[1]}", np.zeros((4, 4)))
            perr[(b[0] ^ b2[0], b[1] ^ b2[1])] += float(np.real(vb.conj() @ e @ vb)) / 4
    p_er = sum(
        float(np.real(vb.conj() @ groups.get("erased", np.zeros((4, 4))) @ vb)) / 4 for vb in bell.values()
    )
    tw = {"erased": p_er * np.eye(4)}
    for b2 in bell:
        tw[f"{b2[0]}{b2[1]}"] = sum(
            perr[(b[0] ^ b2[0], b[1] ^ b2[1])] * np.outer(vb, vb.conj()) for b, vb in bell.items()
        )
    labs = sorted(set(groups) | set(tw))
    j1 = np.zeros((4 * len(labs),) * 2, dtype=np.complex128)
    j2 = np.zeros_like(j1)
    for k, lab in enumerate(labs):
        j1[4 * k : 4 * k + 4, 4 * k : 4 * k + 4] = groups.get(lab, np.zeros((4, 4))).T / 4
        j2[4 * k : 4 * k + 4, 4 * k : 4 * k + 4] = tw.get(lab, np.zeros((4, 4))).T / 4

    # F = ‖√J1 √J2‖_1²（核範數，與實作的 Tr√(√ρσ√ρ) 不同的公式）/ nuclear-norm form
    def psd_sqrt(a: np.ndarray) -> np.ndarray:
        w, v = np.linalg.eigh(0.5 * (a + a.conj().T))
        return (v * np.sqrt(np.clip(w, 0, None))) @ v.conj().T

    f = float(np.sum(np.linalg.svd(psd_sqrt(j1) @ psd_sqrt(j2), compute_uv=False))) ** 2
    return 1.0 - f


def test_ac_06_7_twirl_infidelity_is_correct() -> None:
    """twirl_infidelity 與獨立直接計算一致；L0 為 0；錯誤率與可區分性一致 / twirl reporting."""
    label_map = {
        "success_xx0_zz0": "00",
        "success_xx1_zz0": "10",
        "success_xx0_zz1": "01",
        "success_xx1_zz1": "11",
    }
    rd = _rd("ideal")
    boosted = extract_instrument(rd, "fusion_II_boosted")
    ideal = twirl_to_pauli_erasure(boosted, label_map)
    # L0 沒有 Pauli 錯誤，但 erasure 機率依輸入而異（Φ± 一半、Ψ± 從不），twirl 把它平均成 1/4，
    # 所以 twirl_infidelity > 0 / no Pauli errors at L0, but the input-dependent erasure is averaged
    assert ideal.p_erasure == pytest.approx(0.25, abs=1e-9)
    assert max(ideal.p_x, ideal.p_y, ideal.p_z) < 1e-12
    assert ideal.twirl_infidelity == pytest.approx(_direct_twirl_infidelity(boosted, label_map), abs=1e-7)
    assert ideal.twirl_infidelity > 0.01
    x = math.sqrt(0.9)
    fus = extract_instrument(rd, "fusion_II", input_purity=[x, x])
    model = twirl_to_pauli_erasure(fus, label_map)
    assert model.twirl_infidelity == pytest.approx(_direct_twirl_infidelity(fus, label_map), abs=1e-7)
    assert model.twirl_infidelity > 1e-4
    # 失敗（fail_z..）在 FBQC 中視為 XX 的 erasure：p_erasure = 1/2 / failures count as erasures
    assert model.p_erasure == pytest.approx(0.5, abs=1e-12)
    # Φ± 輸入的 XX 錯誤率 (1 − M)/2，平均到四個 Bell 輸入（Ψ± 永遠失敗）→ p_z = (1 − M)/4
    assert model.p_z == pytest.approx(0.1 / 4, abs=1e-12)
    assert model.p_x == pytest.approx(0.0, abs=1e-12)
    assert model.approximations[-1].method == "pauli_twirl"
    assert model.approximations[-1].error_bound == model.twirl_infidelity


# ------------------------------------------------------------------------------------- AC-06.8
@pytest.mark.parametrize("name", ["fusion_II", "cz_postselected", "ghz3_heralded"])
def test_ac_06_8_provenance_trace(name: str) -> None:
    """trace：元件、效應、參數來源層、T0→T1 近似與丟棄資訊 / provenance for primitives."""
    rd = _rd("literature_2026")
    prim = P1_PRIMITIVES[name]
    obj = extract_preparation(rd, name) if prim.kind == "preparation" else extract_instrument(rd, name)
    tr = obj.trace(name)
    assert set(prim.components) <= set(tr.components)
    assert tr.effects_included
    assert set(tr.effects_included) <= PHYSICAL_EFFECTS
    assert {p.source_layer for p in tr.params} >= {"design"}
    assert all(p.path for p in tr.params)
    (step,) = tr.approximations
    assert (step.from_tier, step.to_tier) == ("T0", "T1")
    assert step.method == "instrument_extraction"
    assert step.discarded
    assert set(step.discarded) <= DISCARDED_INFORMATION
    assert tr.tiers() == ("T0", "T1")
    assert tr.instrument_hashes[0].startswith("sha256:")
    text = tr.render("both")
    assert name in text
    assert "T0 → T1" in text
    js = tr.to_json()
    assert js["components"] == list(tr.components)
    if prim.kind == "preparation":
        assert "source_inefficiency" in tr.effects_included
        assert step.error_bound is not None
        assert step.error_bound > 0


# ------------------------------------------------------------------------------------- AC-06.9
def test_ac_06_9_instrument_family_interpolation() -> None:
    """InstrumentFamily：網格點與內插點皆 CP-TNI／TP；內插誤差寫入 trace / environment family."""
    rd = _rd("literature_2026")
    temps = [296.0, 298.15, 300.3]
    fam = extract_instrument_family(rd, "cz_postselected", None, {"chip_temperature": temps})
    assert 0 < fam.interpolation_error < 0.01
    for t in [*temps, 297.1, 299.0]:
        ins = fam.at(EnvironmentSample.of({"chip_temperature": t}))
        _check_cp_tni_tp(ins)
        step = ins.approximations[-1]
        assert step.method == "interpolation"
        assert step.error_bound == fam.interpolation_error
    # 網格點上等於直接萃取 / equals direct extraction on the grid
    direct = extract_instrument(rd, "cz_postselected", env=EnvironmentSample.of({"chip_temperature": 300.3}))
    at = fam.at(EnvironmentSample.of({"chip_temperature": 300.3}))
    for m in direct.outcomes:
        assert np.max(np.abs(direct.choi(m) - at.choi(m))) < 1e-12
    # 溫度確實改變 instrument（慢變環境未被平均掉）/ the temperature really matters
    lo = fam.at(EnvironmentSample.of({"chip_temperature": 296.0}))
    assert abs(_p(lo, "success", _mixed(4)) - _p(at, "success", _mixed(4))) > 1e-3


def test_ac_06_6_multiphoton_noise_needs_loss_to_pass_the_herald() -> None:
    """多光子雜訊（spec §7.10 g2）：無損時多出的光子必定落在 codespace 外，態不變；有損時多出的光子
    可補上遺失的光子而通過預告，保真度下降，損耗越大越嚴重。
    Multi-photon noise: without loss the extra photon always leaves the codespace and the state is
    unchanged; with loss it can replace a lost photon and pass the herald, lowering the fidelity more
    as the loss grows."""
    rd = _rd("ideal")
    target = bell_state(0, 0)

    def fid(g2: float | None, eta: float) -> float:
        p = extract_preparation(
            rd, "bell_pair_heralded", photon_g2=g2, transmission=eta, branch_min_weight=1e-6
        )
        assert "multiphoton_emission" in p.effects_included
        return p.fidelity(target)

    assert fid(None, 0.25) == pytest.approx(1.0, abs=1e-12)
    assert fid(0.05, 1.0) == pytest.approx(1.0, abs=1e-12)
    f25, f05 = fid(0.05, 0.25), fid(0.05, 0.05)
    print(f"Bell pair, g2 = 0.05: F = {f25:.4f} (η 0.25), {f05:.4f} (η 0.05)")
    assert f05 < f25 < 0.95
