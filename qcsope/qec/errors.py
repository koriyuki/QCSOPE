"""物理 → syndrome 圖錯誤模型（spec §14.2）/ physics → syndrome-graph error model (spec §14.2).

每個 fusion 量測兩個穩定子元素（XX 與 ZZ），分別成為 primal 與 dual 圖的一條邊。一個 fusion 的兩個
結果的聯合分佈 ``joint[a, b]``（a、b ∈ {OK, FLIP, ERASE}）由 fusion instrument 推導：
Each fusion measures XX and ZZ, which become one primal and one dual edge. The joint distribution of
a fusion's two outcomes, ``joint[a, b]`` with a, b ∈ {OK, FLIP, ERASE}, is derived from the fusion
instrument:

1. 最大混合輸入（GHZ / 6-ring 葉的約化態）下的 success、fail（只得到 ZZ）、lost（erased、fail、
   invalid）機率 / success, fail (ZZ only) and lost probabilities on the maximally mixed input.
2. success 時的翻轉由 :func:`~qcsope.channels.primitives.twirl_to_pauli_erasure` 得到（XX 翻轉 ↔ Z、
   ZZ 翻轉 ↔ X、兩者 ↔ Y）；fail 時保留的 ZZ 結果的翻轉率由四個計算基底輸入直接計算。
   Flips given success come from the Pauli–erasure twirl; the flip rate of the ZZ value kept on
   failure is computed directly from computational-basis inputs.
3. 失敗基底隨機化（Bartolucci et al. 2023 附錄 B1）：失敗時抹除 primal 或 dual 的機率各 1/2；
   XX/ZZ 與 primal/dual 的對應同樣對稱化 / randomized failure basis (B1): a failure erases the primal
   or the dual outcome with probability 1/2 each; the XX/ZZ ↔ primal/dual roles are symmetrized.
4. 光子在到達 fusion 前遺失（來源、開關、延遲線、緩衝）→ 兩個結果都 erasure；資源態製備的 Pauli
   錯誤（GHZ 基底 twirl）→ 結果翻轉（XOR 合成）/ a photon lost before the fusion erases both outcomes;
   resource-state Pauli errors flip outcomes (XOR composition).

(2,2) Shor 編碼 fusion（附錄 B2，spec §9.4 ``encoded_fusion_22``）由 4 個物理 fusion instrument 在編碼
邏輯 Bell 態上直接組合（:func:`encoded_fusion_22`，T1 密度矩陣分支）；只有古典聯合分佈時退回 4 個物理
結果的列舉（:func:`encoded22`）/ the (2,2)-Shor encoded fusion composes the 4 physical fusion
instruments on encoded logical Bell states (density-matrix branching); with only a classical joint
it falls back to the enumeration over the 4 physical outcomes.

相關錯誤（§7.16）以 :class:`CorrelatedErrorGroup` 表示，抽樣時按群組進行；邊際 ``p_erase``/``p_flip``
只用於解碼器權重 / correlated errors are sampled per group; the marginals only weight the decoder.
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.channels.primitives import PreparationInstrument, twirl_to_pauli_erasure
from qcsope.engines.t2.frame import FrameSimulator
from qcsope.provenance.trace import ApproximationStep

if TYPE_CHECKING:
    from qcsope.channels.extraction import Instrument
    from qcsope.qec.lattice import FBQCLattice

__all__ = [
    "ASSEMBLY_ASSUMED_IDEAL",
    "ASSEMBLY_ASSUMED_IDEAL_EN",
    "ERASE",
    "FLIP",
    "OK",
    "CorrelatedErrorGroup",
    "EdgeErrorModel",
    "EncodedFusion22",
    "FusionOutcomeModel",
    "LatticeErrorModel",
    "encoded22",
    "encoded_fusion_22",
    "fusion_outcome_model",
    "ghz_qubit_pauli_rates",
    "lattice_error_model",
    "syndrome_error_model",
]

OK, FLIP, ERASE = 0, 1, 2

#: 錯誤模型沒有涵蓋的部分，寫進 trace、警告與資源報告（spec §3 P8）/ what the error model leaves out; written to
#: the trace, the warnings and the resource report (spec §3 P8)
ASSEMBLY_ASSUMED_IDEAL_EN = (
    "resource-state assembly assumed ideal: the type-II fusions that join GHZ-3 states into the resource "
    "states are counted once each but not simulated, so their failures, losses and flips are missing and only "
    "the Pauli rates and false heralds of the bare GHZ-3 enter; hardware counts are lower bounds and logical "
    "error rates are optimistic"
)
ASSEMBLY_ASSUMED_IDEAL = (
    "資源態的組裝視為理想：把 GHZ-3 連成資源態的 type-II fusion 各計一次，但沒有模擬，所以不含它們的失敗、遺失與翻轉，只有 "
    "GHZ-3 本身的 Pauli 錯誤率與假預告；硬體用量是下限，邏輯錯誤率偏樂觀 / " + ASSEMBLY_ASSUMED_IDEAL_EN
)


# ------------------------------------------------------------------------------- per-fusion model
@dataclass(frozen=True, slots=True)
class FusionOutcomeModel:
    """一個 fusion 兩個結果的聯合分佈 / joint distribution of one fusion's two outcomes.

    Attributes:
        joint: float[3, 3]，``joint[a, b]`` = P(第一個結果狀態 a、第二個結果狀態 b)；第一個 = XX（或
            對稱化後的 primal），第二個 = ZZ（dual）/ P(first outcome in state a, second in state b).
        name: 說明 / description.
        trace: 近似步驟 / approximation steps.
    """

    joint: NDArray[np.float64]
    name: str = "fusion"
    trace: tuple[ApproximationStep, ...] = ()
    # 推導此分佈的物理 fusion instrument（編碼 fusion 以它直接組合）/ the physical fusion instrument
    # this joint was derived from (the encoded fusion is composed from it)
    instrument: Instrument | None = field(default=None, compare=False, repr=False)
    randomize_failure_basis: bool = True

    def __post_init__(self) -> None:
        j = np.asarray(self.joint, dtype=np.float64)
        if j.shape != (3, 3) or np.any(j < -1e-12) or abs(j.sum() - 1.0) > 1e-9:
            raise ValueError(f"joint must be a 3×3 distribution / 需為 3×3 機率分佈: {j}")

    def marginal(self, side: int) -> NDArray[np.float64]:
        return np.asarray(self.joint.sum(axis=1 - side), dtype=np.float64)

    def p_erase(self, side: int = 0) -> float:
        return float(self.marginal(side)[ERASE])

    def p_flip(self, side: int = 0) -> float:
        """P(翻轉 | 未抹除) / flip probability given not erased."""
        m = self.marginal(side)
        return float(m[FLIP] / (m[OK] + m[FLIP])) if m[OK] + m[FLIP] > 0 else 0.5

    def symmetrized(self) -> FusionOutcomeModel:
        """XX/ZZ ↔ primal/dual 隨機對應 / randomized role assignment."""
        return replace(self, joint=0.5 * (self.joint + self.joint.T))

    def with_photon_loss(self, eta_per_photon: Sequence[float]) -> FusionOutcomeModel:
        """任一輸入光子遺失 → 兩個結果都 erasure / any lost input photon erases both outcomes."""
        p_both = float(np.prod(np.asarray(eta_per_photon, dtype=float)))
        j = self.joint * p_both
        j[ERASE, ERASE] += 1.0 - p_both
        return replace(self, joint=j)

    def with_flips(self, flip_joint: NDArray[np.float64]) -> FusionOutcomeModel:
        """XOR 合成獨立的翻轉 q[f1, f2]（float[2, 2]）/ XOR-compose independent flips q[f1, f2]."""
        q = np.asarray(flip_joint, dtype=float)
        j = np.zeros((3, 3))
        for a, b in itertools.product(range(3), range(3)):
            for f1, f2 in itertools.product(range(2), range(2)):
                a2 = a if a == ERASE else a ^ f1
                b2 = b if b == ERASE else b ^ f2
                j[a2, b2] += self.joint[a, b] * q[f1, f2]
        return replace(self, joint=j)

    def to_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "joint": self.joint.tolist(),
            "p_erase": [self.p_erase(0), self.p_erase(1)],
            "p_flip": [self.p_flip(0), self.p_flip(1)],
        }


_SUCCESS_MAP = {f"success_xx{a}_zz{b}": f"{a}{b}" for a in (0, 1) for b in (0, 1)}


def fusion_outcome_model(
    instr: Instrument,
    *,
    randomize_failure_basis: bool = True,
) -> FusionOutcomeModel:
    """由 type-II（boosted）fusion instrument 推導聯合分佈 / joint outcome model of a fusion instrument.

    Args:
        randomize_failure_basis: 失敗時隨機抹除 XX 或 ZZ（Bartolucci B1）；False 時失敗永遠抹除 XX /
            a failure erases XX or ZZ at random (B1); when False it always erases XX.
    """
    mixed = np.eye(4, dtype=np.complex128) / 4.0
    outs = set(instr.outcomes)
    succ = [m for m in outs if m in _SUCCESS_MAP]
    fails = [m for m in ("fail_z00", "fail_z11") if m in outs]
    p_s = sum(instr.probability(m, mixed) for m in succ)
    p_f = sum(instr.probability(m, mixed) for m in fails)
    p_lost = max(0.0, 1.0 - p_s - p_f)
    tw = twirl_to_pauli_erasure(instr, _SUCCESS_MAP)
    norm = max(1e-300, 1.0 - tw.p_erasure)
    qx, qy, qz = tw.p_x / norm, tw.p_y / norm, tw.p_z / norm
    qok = max(0.0, 1.0 - qx - qy - qz)
    # fail：保留的 ZZ 值錯誤率 / wrong-parity rate of the ZZ value kept on failure
    wrong = tot = 0.0
    for bits in ((0, 0), (0, 1), (1, 0), (1, 1)):
        v = np.zeros(4, dtype=np.complex128)
        v[2 * bits[0] + bits[1]] = 1.0
        rho = np.outer(v, v.conj())
        par = bits[0] ^ bits[1]
        for m in fails:
            p = instr.probability(m, rho)
            tot += p
            if (int(m[-2]) ^ int(m[-1])) != par:  # fail_zab 量到 Z_a、Z_b；保留的值是 a ⊕ b / keeps a ⊕ b
                wrong += p
    qf = wrong / tot if tot > 0 else 0.0
    j = np.zeros((3, 3))
    j[ERASE, ERASE] += p_lost
    j[OK, OK] += p_s * qok
    j[FLIP, OK] += p_s * qz  # 只有 XX 翻轉 ↔ Z / XX flip only ↔ Z
    j[OK, FLIP] += p_s * qx
    j[FLIP, FLIP] += p_s * qy
    w_xx = 0.5 if randomize_failure_basis else 1.0
    j[ERASE, OK] += p_f * w_xx * (1 - qf)
    j[ERASE, FLIP] += p_f * w_xx * qf
    j[OK, ERASE] += p_f * (1 - w_xx) * (1 - qf)
    j[FLIP, ERASE] += p_f * (1 - w_xx) * qf
    j = np.clip(j, 0.0, None)
    j /= j.sum()
    steps = (
        ApproximationStep(
            "T1",
            "T2",
            "pauli_twirl",
            ("coherent_error_components",),
            error_bound=float(tw.twirl_infidelity),
        ),
        ApproximationStep(
            "T2",
            "T2",
            "randomized_failure_basis" if randomize_failure_basis else "fixed_failure_basis",
            ("none",),
            justification=(
                "the failure basis is a protocol choice modelled exactly, not an approximation: randomized = "
                "a failed fusion erases XX or ZZ with probability 1/2 (Bartolucci 2023 App. B1); fixed = XX"
            ),
        ),
    )
    return FusionOutcomeModel(
        j,
        name=instr.name or "fusion",
        trace=steps,
        instrument=instr,
        randomize_failure_basis=randomize_failure_basis,
    )


def ghz_qubit_pauli_rates(prep: PreparationInstrument) -> tuple[float, float, float]:
    """GHZ-n 製備態的每個 qubit Pauli 錯誤率 (p_x, p_y, p_z)（GHZ 基底 twirl）/ per-qubit Pauli rates.

    GHZ 基底 |s, b⟩（s = X⊗n 的符號，b = 相鄰 ZZ 奇偶）上的對角權重 → 最小權重的 Pauli 代表：Z 錯誤
    均分到 n 個 qubit，X 錯誤依 ZZ 型樣決定位置。這是標籤語意（目標態），不是閘矩陣。
    Diagonal weights in the GHZ basis map to minimum-weight Pauli representatives: Z errors are spread
    over the n qubits and X errors are located by the ZZ pattern. Target-state label semantics only.
    """
    n = prep.n_qubits
    rho = np.asarray(prep.state_given_herald, dtype=np.complex128)
    dim = 2**n
    px = py = pz = 0.0
    for xs in range(2 ** (n - 1)):  # X 型樣（qubit 0 固定為 0）/ X pattern with qubit 0 fixed to 0
        xbits = [0] + [(xs >> k) & 1 for k in range(n - 1)]
        alt = [1 - b for b in xbits]  # 補數等價（差一個 X⊗n 穩定子）/ complement is equivalent
        pattern = xbits if sum(xbits) <= sum(alt) else alt
        idx0 = sum(b << (n - 1 - k) for k, b in enumerate(xbits))
        idx1 = (dim - 1) ^ idx0
        for s in (0, 1):
            v = np.zeros(dim, dtype=np.complex128)
            v[idx0] = 1.0
            v[idx1] = -1.0 if s else 1.0
            w = float(np.real(v.conj() @ rho @ v)) / 2.0
            k = sum(pattern)
            zq = s / n  # Z 錯誤均分到 n 個 qubit / the Z error sits on a uniformly random qubit
            py += w * k * zq / n
            px += w * k * (1 - zq) / n
            pz += w * (n - k) * zq / n
    return max(0.0, px), max(0.0, py), max(0.0, pz)


def _photon_flip_joint(p_x: float, p_y: float, p_z: float) -> NDArray[np.float64]:
    """一個光子的 Pauli → (XX 翻轉, ZZ 翻轉) 的聯合分佈 / one photon's Pauli → (XX flip, ZZ flip)."""
    q = np.zeros((2, 2))
    q[0, 0] = 1.0 - p_x - p_y - p_z
    q[1, 0] = p_z  # Z 翻轉 XX / Z flips XX
    q[0, 1] = p_x  # X 翻轉 ZZ / X flips ZZ
    q[1, 1] = p_y
    return q


def _xor_conv(a: NDArray[np.float64], b: NDArray[np.float64]) -> NDArray[np.float64]:
    out = np.zeros((2, 2))
    for i, j, k, l in itertools.product(range(2), repeat=4):  # noqa: E741
        out[i ^ k, j ^ l] += a[i, j] * b[k, l]
    return out


def encoded22(phys: FusionOutcomeModel) -> FusionOutcomeModel:
    """(2,2) Shor 編碼 fusion（Bartolucci et al. 2023 附錄 B2）的精確列舉 / exact encoded fusion.

    區塊 (1,2)、(3,4)；穩定子 Z1Z2、Z3Z4、X1X2X3X4；X̄ = X1X2、Z̄ = Z1Z3。編碼 fusion 的 4 個物理
    fusion 一一配對兩個編碼 qubit 的同號 qubit。Blocks (1,2), (3,4); X̄ = X1X2, Z̄ = Z1Z3; the 4
    physical fusions pair equal-index qubits of the two encoded qubits.

    * X̄X̄ = (X1X1)(X2X2) = (X3X3)(X4X4)：兩對中任一對兩個 XX 都存在即可；兩對都存在且不一致 → 偵測到
      錯誤，視為 erasure / available from either pair; two disagreeing pairs herald an error (erased).
    * Z̄Z̄ = (區塊 1 的任一 ZZ)(區塊 2 的任一 ZZ)：每個區塊至少一個；同區塊兩個不一致 → erasure /
      one ZZ from each block; two disagreeing values within a block herald an error.

    無翻轉時邊際 erasure 為 [1−(1−p0)²]² 與 1−(1−p0²)²，平均即論文的 p_enc / with no flips the
    marginals reproduce the paper's formulas.
    """
    j = np.asarray(phys.joint)
    states = np.arange(9)
    combos = np.array(list(itertools.product(states, repeat=4)))  # [6561, 4]
    w = np.prod(j.ravel()[combos], axis=1)
    xx = combos // 3  # 每個物理 fusion 的 XX 狀態 / XX state per physical fusion
    zz = combos % 3

    def pair(a: NDArray[np.int64], b: NDArray[np.int64]) -> NDArray[np.int64]:
        ok = (a != ERASE) & (b != ERASE)
        return np.where(ok, (a ^ b) & 1, ERASE)

    def merge(u: NDArray[np.int64], v: NDArray[np.int64]) -> NDArray[np.int64]:
        """兩個等價的估計：一致取值、不一致 erasure、缺一取另一個 / combine two redundant estimates."""
        both = (u != ERASE) & (v != ERASE)
        out = np.where(u != ERASE, u, v)
        return np.where(both & (u != v), ERASE, out)

    x_l = merge(pair(xx[:, 0], xx[:, 1]), pair(xx[:, 2], xx[:, 3]))
    b1 = merge(zz[:, 0], zz[:, 1])
    b2 = merge(zz[:, 2], zz[:, 3])
    z_l = np.where((b1 == ERASE) | (b2 == ERASE), ERASE, (b1 ^ b2) & 1)
    out = np.zeros((3, 3))
    np.add.at(out, (x_l, z_l), w)
    step = ApproximationStep(
        "T2",
        "T2",
        "encoded_fusion_22",
        ("none",),
        justification="exact enumeration over the 4 physical fusions (Bartolucci 2023 App. B2)",
    )
    return FusionOutcomeModel(out / out.sum(), name=f"encoded22({phys.name})", trace=(*phys.trace, step))


# ------------------------------------------------------------------------- encoded fusion from T1
_S2 = 1.0 / np.sqrt(2.0)
_H2 = np.kron(np.array([[1.0, 1.0], [1.0, -1.0]]) * _S2, np.array([[1.0, 1.0], [1.0, -1.0]]) * _S2)
_PAULI = (
    np.eye(2, dtype=np.complex128),
    np.array([[0, 1], [1, 0]], dtype=np.complex128),
    np.array([[0, -1j], [1j, 0]], dtype=np.complex128),
    np.diag([1.0, -1.0]).astype(np.complex128),
)


def _record_of(label: str) -> tuple[int, int]:
    """物理 fusion outcome → (XX 值或 ERASE, ZZ 值或 ERASE) / physical outcome → classical record."""
    if label.startswith("success_xx"):
        return int(label[10]), int(label[-1])
    if label.startswith("fail_z") and len(label) == 8 and label[-2:].isdigit():
        return ERASE, int(label[-2]) ^ int(label[-1])  # fail_zab：量到 Z_a、Z_b / measured Z_a, Z_b
    if label in ("fail_zz0", "fail_zz1"):
        return ERASE, int(label[-1])
    return ERASE, ERASE  # erased、invalid、無法解讀的 fail / erased, invalid, uninterpretable fail


def _record_effects(instr: Instrument, randomize: bool) -> NDArray[np.complex128]:
    """每個古典記錄（3·x + z）的 effect E_r = Σ K†K（4×4）；隨機失敗基底時一半以 H⊗H 旋轉並交換
    XX/ZZ 角色 / per-record effects; with a randomized failure basis half the fusions run in the
    H⊗H-rotated basis with the XX/ZZ roles swapped."""
    eff = np.zeros((9, 4, 4), dtype=np.complex128)
    w = 0.5 if randomize else 1.0
    for label, ks in instr.outcomes.items():
        e = sum((k.conj().T @ k for k in ks), np.zeros((4, 4), dtype=np.complex128))
        x, z = _record_of(label)
        eff[3 * x + z] += w * e
        if randomize:
            eff[3 * z + x] += w * (_H2 @ e @ _H2)  # H⊗H 旋轉後 XX ↔ ZZ / roles swap after H⊗H
    return eff


def _encoded_basis() -> NDArray[np.complex128]:
    """(2,2) Shor 碼的 |0̄⟩、|1̄⟩（區塊 (1,2)、(3,4)；Z̄ = Z1Z3、X̄ = X1X2）/ the code words."""
    v = np.zeros((2, 16), dtype=np.complex128)
    v[0, [0b0000, 0b1111]] = _S2
    v[1, [0b0011, 0b1100]] = _S2
    return v


@dataclass(frozen=True, slots=True)
class EncodedFusion22:
    """編碼 fusion 的無損耗記錄分佈 P0[輸入, r1, r2, r3, r4]（r = 3·XX + ZZ）/ loss-free record
    distribution per logical Bell input; photon loss is applied classically afterwards (a lost
    photon's fusion records (ERASE, ERASE) and its qubits are traced out, i.e. its records are
    marginalised, which is exact)."""

    p0: NDArray[np.float64]  # [4, 9, 9, 9, 9]
    name: str
    #: 每個物理記錄的 effect（9×4×4）與製備 Pauli 通道：:meth:`instrument` 由它們重建完整算符
    #: per-record physical effects and the preparation Pauli channel, from which :meth:`instrument`
    #: rebuilds the full operators
    record_effects: NDArray[np.complex128] = field(
        default_factory=lambda: np.zeros((9, 4, 4), dtype=np.complex128), compare=False, repr=False
    )
    prep_pauli: tuple[float, float, float] = (0.0, 0.0, 0.0)
    physical: Instrument | None = field(default=None, compare=False, repr=False)

    def instrument(self) -> Instrument:
        """編碼 fusion 的 Instrument(2→0)（spec §9.4 ``encoded_fusion_22``：composed, T1）：作用在兩個
        邏輯 qubit（各一個 (2,2) Shor 碼區塊）上，結果為邏輯 (X̄X̄, Z̄Z̄) 讀值，標籤 ``"XX=b,ZZ=b"``
        （b 為 0、1 或 ``e`` = 該讀值 erasure）。effect 為 E = V†(⊗ 物理記錄 effect)V（V = 編碼 +
        製備 Pauli 通道），以密度矩陣分支逐一組合四個物理 fusion，再依邏輯讀值合併；不 twirl。
        The encoded fusion as an Instrument(2→0) on two logical qubits: outcomes are the logical
        (X̄X̄, Z̄Z̄) readings, labelled ``"XX=b,ZZ=b"`` (b ∈ {0, 1, e}); each effect is V†(⊗ physical
        record effects)V composed by density-matrix branching over the four physical fusions, then
        merged per logical reading, without twirling.
        """
        from qcsope.channels.extraction import Instrument, Provenance

        eff = np.zeros((9, 9, 9, 9, 4, 4), dtype=np.complex128)
        code = _encoded_basis()
        logical = [np.kron(code[a], code[b]) for a in (0, 1) for b in (0, 1)]
        for i in range(4):
            for j in range(i, 4):
                op = np.outer(logical[i], logical[j].conj())
                for rec, val in _compose_records(op, self.record_effects, self.prep_pauli).items():
                    # val = Tr[E_rec |i⟩⟨j|] = ⟨j|E_rec|i⟩
                    eff[(*rec, j, i)] = val
                    if i != j:
                        eff[(*rec, i, j)] = np.conj(val)
        combos = np.array(list(itertools.product(range(9), repeat=4)), dtype=np.int64)
        xx, zz = combos // 3, combos % 3
        x_l = _merge(_pair(xx[:, 0], xx[:, 1]), _pair(xx[:, 2], xx[:, 3]))
        b1, b2 = _merge(zz[:, 0], zz[:, 1]), _merge(zz[:, 2], zz[:, 3])
        z_l = np.where((b1 == ERASE) | (b2 == ERASE), ERASE, (b1 ^ b2) & 1)
        flat = eff.reshape(-1, 4, 4)
        tag = {0: "0", 1: "1", ERASE: "e"}
        effects: dict[str, NDArray[np.complex128]] = {}
        for k in range(flat.shape[0]):
            label = f"XX={tag[int(x_l[k])]},ZZ={tag[int(z_l[k])]}"
            effects[label] = effects.get(label, np.zeros((4, 4), dtype=np.complex128)) + flat[k]
        outcomes: dict[str, tuple[NDArray[np.complex128], ...]] = {}
        for label, e in sorted(effects.items()):
            w, v = np.linalg.eigh(0.5 * (e + e.conj().T))
            ks = tuple(
                np.asarray(np.sqrt(lam) * vec.conj().reshape(1, 4), dtype=np.complex128)
                for lam, vec in zip(w, v.T, strict=True)
                if lam > 1e-15
            )
            if ks:
                outcomes[label] = ks
        bits = {lab: (int(lab[3]), int(lab[-1])) for lab in outcomes if "e" not in (lab[3], lab[-1])}
        phys = self.physical
        prov = phys.provenance if phys is not None else Provenance("", (), {}, {}, {}, "", 0)
        step = ApproximationStep(
            "T1",
            "T1",
            "instrument_composition",
            ("none",),
            justification=(
                "(2,2)-Shor encoded fusion composed exactly from four physical fusion instruments and the "
                "preparation Pauli channel by density-matrix branching (Bartolucci et al. 2023)"
            ),
        )
        return Instrument(
            2,
            0,
            outcomes,
            frozenset(lab for lab in outcomes if lab == "XX=e,ZZ=e"),
            bits,
            prov,
            {},
            phys.effects_included if phys is not None else (),
            phys.params if phys is not None else (),
            (*(phys.approximations if phys is not None else ()), step),
            self.name,
        )

    def joint(self, eta_pair: tuple[float, float] = (1.0, 1.0)) -> NDArray[np.float64]:
        """編碼 fusion 的 (X̄X̄, Z̄Z̄) 聯合分佈（OK/FLIP/ERASE；對四個邏輯 Bell 輸入平均）/ joint
        distribution of the encoded (X̄X̄, Z̄Z̄) outcomes, averaged over the logical Bell inputs."""
        keep = float(eta_pair[0]) * float(eta_pair[1])
        p = self.p0
        for ax in range(1, 5):
            lost = p.sum(axis=ax, keepdims=True)
            pad = np.zeros_like(p)
            idx = [slice(None)] * 5
            idx[ax] = slice(8, 9)  # 記錄 (ERASE, ERASE) = 3·2 + 2 / record (ERASE, ERASE)
            pad[tuple(idx)] = lost
            p = keep * p + (1.0 - keep) * pad
        combos = np.array(list(itertools.product(range(9), repeat=4)), dtype=np.int64)
        xx, zz = combos // 3, combos % 3
        x_l = _merge(_pair(xx[:, 0], xx[:, 1]), _pair(xx[:, 2], xx[:, 3]))
        b1, b2 = _merge(zz[:, 0], zz[:, 1]), _merge(zz[:, 2], zz[:, 3])
        z_l = np.where((b1 == ERASE) | (b2 == ERASE), ERASE, (b1 ^ b2) & 1)
        out = np.zeros((3, 3))
        for i, (bx, bz) in enumerate(itertools.product((0, 1), repeat=2)):
            w = p[i].reshape(-1)
            sx = np.where(x_l == ERASE, ERASE, x_l ^ bx)
            sz = np.where(z_l == ERASE, ERASE, z_l ^ bz)
            np.add.at(out, (sx, sz), 0.25 * w)
        total = float(out.sum())
        return np.asarray(out / total, dtype=np.float64)


def _pair(a: NDArray[np.int64], b: NDArray[np.int64]) -> NDArray[np.int64]:
    ok = (a != ERASE) & (b != ERASE)
    return np.where(ok, (a ^ b) & 1, ERASE)


def _merge(u: NDArray[np.int64], v: NDArray[np.int64]) -> NDArray[np.int64]:
    """兩個等價的估計：一致取值、不一致 erasure、缺一取另一個 / combine two redundant estimates."""
    both = (u != ERASE) & (v != ERASE)
    out = np.where(u != ERASE, u, v)
    return np.where(both & (u != v), ERASE, out)


def encoded_fusion_22(
    instr: Instrument,
    prep_pauli: tuple[float, float, float] = (0.0, 0.0, 0.0),
    *,
    randomize_failure_basis: bool = True,
) -> EncodedFusion22:
    """以物理 fusion instrument 組合 (2,2) Shor 編碼 fusion（spec §9.4 ``encoded_fusion_22``）。

    兩個編碼 qubit（各 4 個光子）在四個邏輯 Bell 態之一；每個光子先經資源態製備的 Pauli 通道
    （``prep_pauli``），再由 4 個物理 fusion（第 i 個作用在兩個編碼 qubit 的第 i 個光子）依序作用。
    以密度矩陣對每個 fusion 的古典記錄分支（同記錄的 outcome 合併），得到記錄的精確聯合分佈；
    保留 instrument 的相干誤差與 fusion 之間的關聯（不先 twirl）。
    Compose the (2,2)-Shor encoded fusion from the physical fusion instrument: the two encoded qubits
    start in one of the four logical Bell states, each photon passes the preparation Pauli channel, and
    the 4 physical fusions act in turn; density-matrix branching over each fusion's classical record
    gives the exact joint record distribution, keeping the instrument's coherent errors and the
    correlations between fusions (no twirl first).
    """
    eff = _record_effects(instr, randomize_failure_basis)
    code = _encoded_basis()
    p0 = np.zeros((4, 9, 9, 9, 9))
    for i, (bx, bz) in enumerate(itertools.product((0, 1), repeat=2)):
        # |Φ̄(bx, bz)⟩ = (|0̄, bz⟩ + (−1)^bx |1̄, 1 ⊕ bz⟩)/√2（XX = (−1)^bx、ZZ = (−1)^bz）
        psi = _S2 * (np.kron(code[0], code[bz]) + (-1) ** bx * np.kron(code[1], code[1 ^ bz]))
        for rec, val in _compose_records(np.outer(psi, psi.conj()), eff, prep_pauli).items():
            p0[(i, *rec)] = max(float(np.real(val)), 0.0)
    return EncodedFusion22(
        p0,
        f"encoded_fusion_22({instr.name or 'fusion'})",
        eff,
        (float(prep_pauli[0]), float(prep_pauli[1]), float(prep_pauli[2])),
        instr,
    )


def _compose_records(
    op: NDArray[np.complex128],
    eff: NDArray[np.complex128],
    prep_pauli: Sequence[float],
) -> dict[tuple[int, ...], complex]:
    """把 8 光子算符 ``op``（256×256）經製備 Pauli 通道，再以 4 個物理 fusion 依序分支：回傳每個記錄
    (r1..r4) 的 Tr[(⊗ E_rk) Φ(op)]。``op`` 可以不是 Hermitian（用來取 effect 的矩陣元）。
    Pass the 8-photon operator through the preparation Pauli channel and branch over the four physical
    fusions; returns Tr[(⊗ E_rk) Φ(op)] per record. ``op`` need not be Hermitian (for matrix elements).
    """
    p_ch = (1.0 - sum(prep_pauli), *prep_pauli)
    rho = np.asarray(op, dtype=np.complex128).reshape((2,) * 16)
    for q in range(8):
        if p_ch[0] < 1.0:
            acc = np.zeros_like(rho)
            for w, pm in zip(p_ch, _PAULI, strict=True):
                if w > 0:
                    t = np.tensordot(pm, rho, axes=(1, q))
                    t = np.moveaxis(t, 0, q)
                    t = np.tensordot(t, pm.conj().T, axes=(8 + q, 0))
                    acc += w * np.moveaxis(t, -1, 8 + q)
            rho = acc
    # 軸順序：a1..a4、b1..b4（ket），再 bra；fusion k 作用在 (a_k, b_k) / fusion k on (a_k, b_k)
    states: dict[tuple[int, ...], NDArray[np.complex128]] = {(): rho}
    for _k in range(4):
        nxt: dict[tuple[int, ...], NDArray[np.complex128]] = {}
        for rec, st in states.items():
            n = st.ndim // 2
            a, b = 0, n // 2  # 剩下的 a 光子在前、b 光子在後；每次取第一個 / first remaining a and b
            # 把 (a, b) ket 與 bra 軸移到最前 / move the fused ket and bra axes to the front
            order = [a, b, n + a, n + b] + [x for x in range(2 * n) if x not in (a, b, n + a, n + b)]
            t = np.transpose(st, order)
            t = t.reshape(4, 4, *t.shape[4:])
            for r in range(9):
                e = eff[r]
                if not np.any(e):
                    continue
                post = np.einsum("ji,ij...->...", e, t)
                pr = abs(np.trace(post.reshape(2 ** (n - 2), -1))) if n > 2 else abs(complex(post))
                if pr > 1e-15 or (n > 2 and np.max(np.abs(post)) > 1e-15):
                    nxt[(*rec, r)] = post
        states = nxt
    return {rec: complex(val) for rec, val in states.items()}


# ------------------------------------------------------------------------------- edge-level models
@dataclass(frozen=True, slots=True)
class CorrelatedErrorGroup:
    """共同原因事件（§7.16）/ a shared-cause event.

    Attributes:
        edges: int64[k] 邊索引（晶格的串接邊空間：primal 邊在前、dual 邊在後）/ edge indices in the
            lattice's concatenated edge space (primal first, then dual).
        p_event: 每個 shot 中共同原因發生的機率 / probability the cause fires in a shot.
        effect: ``erase``、``flip``、``erase_or_flip``（各 1/2）/ effect on the hit edges.
        cause: 例如 ``photon_loss:...``、``env:pump_power`` / e.g. the physical cause.
        p_conditional: 事件發生時每個單元被擊中的機率（延伸欄位，預設 1）；可為 float[n_units]
            （依 :meth:`unit_ids` 的單元順序）/ per-unit hit probability given the event (extension,
            default 1); may be float[n_units] in :meth:`unit_ids` order.
        units: int64[k] 單元編號；同單元的邊一起被擊中（例如一個 fusion 的兩個結果）；None = 每條邊
            自成一個單元 / unit id per edge; edges sharing a unit are hit together.
    """

    edges: NDArray[np.int64]
    p_event: float
    effect: Literal["erase", "flip", "erase_or_flip"]
    cause: str
    p_conditional: float | NDArray[np.float64] = 1.0
    units: NDArray[np.int64] | None = None

    def unit_ids(self) -> tuple[NDArray[np.int64], int]:
        if self.units is None:
            return np.arange(len(self.edges), dtype=np.int64), len(self.edges)
        u, inv = np.unique(np.asarray(self.units), return_inverse=True)
        return inv.astype(np.int64), len(u)

    def unit_conditional(self) -> NDArray[np.float64]:
        """每個單元的條件擊中機率 float[n_units] / per-unit conditional hit probability."""
        _, nu = self.unit_ids()
        c = np.asarray(self.p_conditional, dtype=float)
        if c.ndim == 0:
            return np.full(nu, float(c))
        if c.shape != (nu,):
            raise ValueError(f"p_conditional needs {nu} per-unit values, got shape {c.shape}")
        return c

    def edge_hit(self) -> NDArray[np.float64]:
        """每條邊被擊中的機率 p_event · c[unit] / per-edge hit probability."""
        uid, _ = self.unit_ids()
        return np.asarray(self.p_event * self.unit_conditional()[uid], dtype=np.float64)


@dataclass(frozen=True, slots=True)
class EdgeErrorModel:
    """一個 syndrome 圖的邊際錯誤率（解碼器權重）與相關群組 / marginals and groups of one graph.

    Attributes:
        p_erase: float64[E] 邊際 erasure 機率 / marginal erasure probability.
        p_flip: float64[E] 未抹除時的翻轉機率 / flip probability given not erased.
        correlated_groups: 作用在此圖的群組（邊索引為本圖的索引）/ groups acting on this graph (local
            edge indices).
        trace: 近似步驟 / approximation steps.
    """

    p_erase: NDArray[np.float64]
    p_flip: NDArray[np.float64]
    correlated_groups: tuple[CorrelatedErrorGroup, ...] = ()
    trace: tuple[ApproximationStep, ...] = ()

    def weights(self) -> NDArray[np.float64]:
        """MWPM 權重 log((1−p)/p) / matching weights."""
        p = np.clip(self.p_flip, 1e-12, 0.5 - 1e-12)
        return np.asarray(np.log((1 - p) / p), dtype=np.float64)


class _MarginalMemo:
    """邊際機率的備忘槽（明確型別，spec §23.5 規則 2）/ the marginals memo slot (explicitly typed)."""

    __slots__ = ("marginals",)

    def __init__(self) -> None:
        self.marginals: tuple[NDArray[np.float64], NDArray[np.float64]] | None = None

    def copy(self) -> _MarginalMemo:
        out = _MarginalMemo()
        out.marginals = self.marginals
        return out


@dataclass(frozen=True, slots=True)
class LatticeErrorModel:
    """整個晶格的錯誤模型：每個 fusion 的聯合分佈 + 相關群組（抽樣用）/ lattice-wide sampling model.

    Attributes:
        joint: float64[F, 3, 3] 每個 fusion 的聯合分佈 / per-fusion joint distribution.
        groups: 相關群組（串接邊空間）/ correlated groups (concatenated edge space).
        iid: True = 每條邊獨立抽樣（只保留邊際；宣告的 i.i.d. 近似）/ every edge sampled
            independently from its marginals (declared i.i.d. approximation).
        trace: 近似步驟 / approximation steps.
        independence_assumptions: 宣告的獨立性假設（§7.16 規則 5）/ declared independence assumptions.
    """

    lattice: FBQCLattice
    joint: NDArray[np.float64]
    groups: tuple[CorrelatedErrorGroup, ...] = ()
    iid: bool = False
    trace: tuple[ApproximationStep, ...] = ()
    independence_assumptions: tuple[str, ...] = ()
    _marg: _MarginalMemo = field(default_factory=lambda: _MarginalMemo(), repr=False, compare=False)

    # -- marginals ------------------------------------------------------------------------------
    def _edge_base(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """串接邊空間的 (p_erase, p_flip_given_not_erased)，不含群組 / base marginals without groups."""
        lat = self.lattice
        mp = self.joint.sum(axis=2)  # [F, 3] 第一個結果 / first outcome
        md = self.joint.sum(axis=1)  # [F, 3]
        m = np.concatenate([mp[lat.primal_fusion], md[lat.dual_fusion]], axis=0)
        pe = m[:, ERASE]
        pf = np.where(m[:, OK] + m[:, FLIP] > 0, m[:, FLIP] / np.maximum(m[:, OK] + m[:, FLIP], 1e-300), 0.5)
        return pe, pf

    def marginals(self) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """含群組的串接邊際 (p_erase, p_flip | 未抹除) / marginals including the groups."""
        out = self._marg.marginals
        if out is None:
            pe, pf = self._edge_base()
            keep = 1.0 - pe
            pf = pf.copy()
            for g in self.groups:
                hit = g.edge_hit()
                if g.effect == "erase":
                    keep[g.edges] *= 1.0 - hit
                elif g.effect == "flip":
                    pf[g.edges] = pf[g.edges] + hit - 2 * pf[g.edges] * hit
                else:
                    # 抹除（hit/2）與翻轉（hit/2）互斥：以未抹除為條件的翻轉機率 / erase (hit/2) and
                    # flip (hit/2) exclude each other: the flip probability given "not erased"
                    keep[g.edges] *= 1.0 - hit / 2
                    q = (hit / 2) / (1.0 - hit / 2)
                    pf[g.edges] = pf[g.edges] + q - 2 * pf[g.edges] * q
            out = (1.0 - keep, pf)
            self._marg.marginals = out
        return out

    def edge_models(self) -> tuple[EdgeErrorModel, EdgeErrorModel]:
        """(primal, dual) 的 :class:`EdgeErrorModel`（spec §14.2 的回傳）/ per-graph models."""
        pe, pf = self.marginals()
        ep = self.lattice.primal.n_edges
        out = []
        for lo, hi in ((0, ep), (ep, ep + self.lattice.dual.n_edges)):
            gs = []
            for g in self.groups:
                sel = (g.edges >= lo) & (g.edges < hi)
                if sel.any():
                    gs.append(_subgroup(g, sel, lo))
            out.append(EdgeErrorModel(pe[lo:hi].copy(), pf[lo:hi].copy(), tuple(gs), self.trace))
        return out[0], out[1]

    def with_erasure_groups(self, cause: str = "photon_loss") -> LatticeErrorModel:
        """把每個 fusion「兩個結果都抹除」的機率移到 ``CorrelatedErrorGroup``（單元 = fusion，
        ``p_event`` = 1、``p_conditional`` = 該機率；相同機率的 fusion 共用一個群組），基礎聯合分佈改為
        「未全抹除」的條件分佈。抽樣分佈完全相同（只是表示法）。
        Move each fusion's both-erased mass into ``CorrelatedErrorGroup``s (unit = fusion,
        ``p_event`` = 1, ``p_conditional`` = that mass; fusions with equal mass share a group) and make
        the base joint the conditional "not both erased" law. The sampled law is identical."""
        lat = self.lattice
        j = self.joint.copy()
        q = j[:, ERASE, ERASE].copy()
        j[:, ERASE, ERASE] = 0.0
        rest = 1.0 - q
        j /= np.where(rest > 0, rest, 1.0)[:, None, None]
        full = rest <= 0
        if full.any():  # 全抹除的 fusion：基礎分佈任意（群組必然擊中）/ always erased
            j[full] = 0.0
            j[full, OK, OK] = 1.0
        ep = lat.primal.n_edges
        edge_f = np.concatenate([lat.primal_fusion, lat.dual_fusion]).astype(np.int64)
        edge_idx = np.arange(ep + lat.dual.n_edges, dtype=np.int64)
        vals, inv = np.unique(q, return_inverse=True)
        groups = list(self.groups)
        for k, v in enumerate(vals):
            if v <= 0:
                continue
            fus = np.flatnonzero(inv.reshape(-1) == k)
            sel = np.isin(edge_f, fus)
            groups.append(
                CorrelatedErrorGroup(
                    edge_idx[sel],
                    1.0,
                    "erase",
                    f"{cause}:p={v:.6g}",
                    p_conditional=float(v),
                    units=edge_f[sel],
                )
            )
        step = ApproximationStep(
            "T2",
            "T2",
            "erasure_groups",
            ("none",),
            justification=(
                f"both-erased mass of each fusion represented as {len(groups) - len(self.groups)} "
                f"'{cause}' CorrelatedErrorGroup(s) (unit = fusion); exact re-parametrization"
            ),
        )
        return replace(self, joint=j, groups=tuple(groups), trace=(*self.trace, step), _marg=_MarginalMemo())

    def iid_model(self) -> LatticeErrorModel:
        """邊獨立、邊際相同的模型（§7.16 測試 (c) 的對照組）/ the i.i.d. model with equal marginals."""
        # §7.16 (5)：i.i.d. 近似以 independence_assumption 宣告（ProvenanceTrace.independence_assumptions，
        # §9.5），不是 tier 間的近似步驟 / declared as an independence assumption (§7.16 rule 5, §9.5
        # field), not as a tier step.
        note = (
            "edge errors sampled independently from their marginals: shared-cause groups "
            "(photon loss, environment drift) dropped; declared comparison model (§7.16 test (c))"
        )
        return replace(
            self,
            iid=True,
            groups=self.groups,
            independence_assumptions=(*self.independence_assumptions, note),
            _marg=self._marg.copy(),
        )

    # -- sampling -------------------------------------------------------------------------------
    def sample(
        self, shots: int, rng: np.random.Generator
    ) -> tuple[NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_], NDArray[np.bool_]]:
        """抽樣 (erased_primal, flips_primal, erased_dual, flips_dual)；被抹除的邊以 1/2 機率翻轉。
        Sample erasures and flips; erased edges flip with probability 1/2 (random Pauli)."""
        lat = self.lattice
        ep = lat.primal.n_edges
        e_tot = ep + lat.dual.n_edges
        # 每條邊是 T2 frame 模擬器的一個 qubit；X 分量 = 翻轉、erasure 遮罩 = 抹除（被抹除的邊帶均勻
        # 隨機的 Pauli，所以翻轉機率 1/2）。相關錯誤群組由 frame 模擬器逐群組抽樣（spec §14.2）。
        # Each edge is one qubit of the T2 frame simulator: the X component is the flip and the erasure
        # mask the erasure (erased edges carry a uniformly random Pauli, so they flip with prob. 1/2).
        # Correlated groups are sampled group by group by the frame simulator (spec §14.2).
        sim = FrameSimulator(e_tot, shots)
        edges = np.arange(e_tot, dtype=np.int64)
        if self.iid:
            pe, pf = self.marginals()
            sim.inject(edges, np.stack([pf, np.zeros(e_tot), np.zeros(e_tot), pe], axis=1), rng)
        else:
            f = self.joint.shape[0]
            qa = np.full(f, -1, dtype=np.int64)
            qb = np.full(f, -1, dtype=np.int64)
            qa[lat.primal_fusion] = np.arange(ep)
            qb[lat.dual_fusion] = ep + np.arange(lat.dual.n_edges)
            sim.inject_joint(qa, qb, self.joint, rng)
            for g in self.groups:
                uid, _ = g.unit_ids()
                sim.inject_group(np.asarray(g.edges), g.p_event, uid, g.unit_conditional(), g.effect, rng)
        erased = sim.erased_mask(edges).T
        flips = sim.measure(edges, "Z").T
        return erased[:, :ep], flips[:, :ep], erased[:, ep:], flips[:, ep:]


def _subgroup(g: CorrelatedErrorGroup, sel: NDArray[np.bool_], lo: int) -> CorrelatedErrorGroup:
    """群組限制在被選的邊（本圖索引）；逐單元的條件機率跟著單元保留 / restrict a group to the
    selected edges, keeping per-unit conditional probabilities with their units."""
    c: float | NDArray[np.float64] = g.p_conditional
    if np.ndim(c) > 0:
        full_u = np.unique(np.asarray(g.units))
        sub_u = np.unique(np.asarray(g.units)[sel])
        c = g.unit_conditional()[np.searchsorted(full_u, sub_u)]
    return replace(
        g,
        edges=g.edges[sel] - lo,
        units=None if g.units is None else np.asarray(g.units)[sel],
        p_conditional=c,
    )


def _per_fusion_etas(eta_per_photon: object, n_fusions: int) -> NDArray[np.float64]:
    """透射正規化為 float[F, 2] / normalize the transmissions to float[F, 2]."""
    a = np.asarray(eta_per_photon, dtype=float)
    if a.ndim == 0:
        return np.full((n_fusions, 2), float(a))
    if a.shape == (2,):
        return np.broadcast_to(a, (n_fusions, 2)).copy()
    if a.shape == (n_fusions,):
        return np.repeat(a[:, None], 2, axis=1)
    if a.shape == (n_fusions, 2):
        return a.copy()
    raise ValueError(
        f"eta_per_photon 形狀須為 ()、(2,)、(F,) 或 (F, 2)，F = {n_fusions}；得到 {a.shape} / "
        f"eta_per_photon must have shape (), (2,), (F,) or (F, 2)"
    )


def lattice_error_model(
    lattice: FBQCLattice,
    fusion: FusionOutcomeModel,
    *,
    eta_per_photon: float | tuple[float, float] | NDArray[np.float64] = 1.0,
    prep_pauli: tuple[float, float, float] = (0.0, 0.0, 0.0),
    groups: Sequence[CorrelatedErrorGroup] = (),
    symmetrize: bool = True,
) -> LatticeErrorModel:
    """組出晶格錯誤模型 / assemble the lattice error model.

    Args:
        fusion: 物理 fusion 的聯合分佈（:func:`fusion_outcome_model`）/ physical fusion model.
        eta_per_photon: 每個光子到達 fusion 的透射（來源後的開關、延遲線、緩衝）；一個數 = 所有光子
            相同；(光子 1, 光子 2)；float[F] 每個 fusion 一個值；或 float[F, 2] 每個 fusion 的每個光子
            （spec §14.2：延遲線損耗依每個光子的排程延遲）/ per-photon transmission up to the fusion:
            one value, a pair, one per fusion, or one per photon of each fusion (§14.2: delay-line
            loss from each photon's scheduled delay).
        prep_pauli: 每個資源態 qubit 的 (p_x, p_y, p_z)（:func:`ghz_qubit_pauli_rates`）/ per-qubit
            preparation Pauli rates.
        groups: 額外的相關群組（串接邊空間）/ extra correlated groups.
    """
    q = _photon_flip_joint(*prep_pauli)
    etas = _per_fusion_etas(eta_per_photon, lattice.n_fusions)
    uniq, inv = np.unique(etas, axis=0, return_inverse=True)
    joints = []
    steps = list(fusion.trace)
    composed = (
        encoded_fusion_22(
            fusion.instrument, prep_pauli, randomize_failure_basis=fusion.randomize_failure_basis
        )
        if lattice.resource == "ring6_encoded22" and fusion.instrument is not None
        else None
    )
    if composed is not None:
        # 編碼 fusion 直接由物理 instrument 組合，不經 twirl：取代物理層的 twirl 步驟 / composed from
        # the physical instrument without a twirl, replacing the physical-level twirl step
        steps = [
            ApproximationStep(
                "T1",
                "T2",
                "encoded_fusion_22",
                ("coherent_error_components",),
                justification=(
                    "4 physical fusion instruments composed exactly on (2,2)-Shor-encoded logical Bell states "
                    "(density-matrix branching, randomized failure basis); the encoded (XX, ZZ) record is then "
                    "reduced to OK/FLIP/ERASE"
                ),
            )
        ]
    for k, row in enumerate(uniq):
        if composed is not None:
            enc_j = composed.joint((float(row[0]), float(row[1])))
            joints.append(0.5 * (enc_j + enc_j.T) if symmetrize else enc_j)
            continue
        phys = fusion.with_photon_loss(tuple(float(x) for x in row)).with_flips(_xor_conv(q, q))
        if symmetrize:
            phys = phys.symmetrized()
        if lattice.resource == "ring6_encoded22":
            enc = encoded22(phys).symmetrized() if symmetrize else encoded22(phys)
            if k == 0:
                steps.extend(enc.trace[len(fusion.trace) :])
            phys = enc
        joints.append(phys.joint)
    steps.append(
        ApproximationStep(
            "T2",
            "T2",
            "syndrome_graph_model",
            # 資源態的每個光子帶 GHZ-3 本身的獨立 Pauli 錯誤率；組裝 fusion 沒有模擬，跨基元的關聯也丟棄 / each
            # photon carries the Pauli rates of the bare GHZ-3; the assembly fusions are not simulated and
            # correlations across the fused primitives are dropped
            ("inter_primitive_mode_entanglement",),
            justification=(
                f"{ASSEMBLY_ASSUMED_IDEAL_EN}; "
                + (
                    "cubic syndrome graph of the RHG cluster; "
                    if lattice.resource == "rhg"
                    else "FCC realization of the 6-ring syndrome graph (Z^3 with ±e_i, ±(e_i−e_j)); "
                )
                + "periodic boundaries in space and time"
            ),
        )
    )
    joint = np.stack(joints)[np.asarray(inv).reshape(-1)]
    return LatticeErrorModel(lattice, joint, tuple(groups), False, tuple(steps))


def syndrome_error_model(
    lattice: FBQCLattice,
    fusion_instr: Instrument,
    prep: PreparationInstrument | None,
    photon_delays_s: NDArray[np.float64] | float,
    fiber_loss_db_per_m: float,
    group_index: float = 1.468,
    upstream_transmission: float = 1.0,
) -> tuple[EdgeErrorModel, EdgeErrorModel]:
    """spec §14.2 的介面：回傳 (primal, dual) 邊模型 / the spec's interface, (primal, dual) models.

    ``photon_delays_s`` 為每個光子在光纖中的排程延遲：一個數、float[F]（每個 fusion）或 float[F, 2]
    （每個 fusion 的每個光子），逐光子換算透射（不取平均）。兩個結果同時被抹除的機率（光子遺失）
    以 ``CorrelatedErrorGroup``（``photon_loss``，單元 = fusion）表示，所以回傳的邊模型帶有相關群組；
    邊際只供解碼器權重。``upstream_transmission`` 為來源之後到延遲線之前的透射（開關樹等）。
    Scheduled fiber delay of each photon: a scalar, one per fusion or one per photon of each fusion,
    converted photon by photon (no averaging). The both-erased mass (photon loss) is carried by
    ``CorrelatedErrorGroup``s (``photon_loss``, unit = fusion), so the returned edge models hold
    correlated groups; marginals are for decoder weights only.
    """
    from qcsope.qec.latency import buffer_transmission

    delays = np.asarray(photon_delays_s, dtype=float)
    eta = upstream_transmission * np.vectorize(
        lambda t: buffer_transmission(float(t), fiber_loss_db_per_m, group_index), otypes=[float]
    )(delays)
    rates = ghz_qubit_pauli_rates(prep) if prep is not None else (0.0, 0.0, 0.0)
    if prep is not None:
        eta = eta * (1.0 - prep.false_herald_fraction / max(1, prep.n_qubits))
    lem = lattice_error_model(
        lattice, fusion_outcome_model(fusion_instr), eta_per_photon=eta, prep_pauli=rates
    )
    return lem.with_erasure_groups("photon_loss").edge_models()
