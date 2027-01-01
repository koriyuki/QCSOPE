"""多光子糾纏基元的通道萃取（spec §9.2–§9.6，CP6）。物理層：不得匯入理想閘。

Channel extraction for multi-photon entangling primitives (spec §9.2–§9.6, CP6). Must not import
ideal gates.

基元 / primitives (:data:`P1_PRIMITIVES`, device ``devices/photonic/p1_primitives.qhdl.yaml``):

* ``fusion_II`` — type-II fusion（Browne & Rudolph 2005），Instrument(2→0)，成功 1/2。
* ``fusion_II_boosted`` — Bell 對輔助（spec §9.4，Grice 2011 型）：輔助 Bell 對 (|00⟩+|11⟩)/√2 是
  ``bell_pair_heralded`` 的預告後態（同一裝置與環境萃取），8 模式光路由 50:50 耦合器與靜態 π/2
  相移組成，PNR 探測，成功 3/4。/ Bell-pair ancilla (the heralded state of ``bell_pair_heralded``),
  8-mode network of 50:50 couplers and static π/2 phases, PNR detection, success 3/4.
* ``fusion_II_boosted_evl`` — Ewert & van Loock 2014：每對模式加一個 Υ1 = (|20⟩+|02⟩)/√2 輔助
  （由兩個單光子經 HOM 產生），PNR 探測，成功 3/4 / two unentangled Υ1 ancillae, also 3/4.
* ``bell_pair_heralded`` / ``ghz3_heralded`` — 2n 個單光子的 GHZ-n 產生器（Bartolucci et al.
  2021 Fig. 10、Varnava et al. 2008）：n 個 1-primate 以 n 次「光子減除」fusion 串成環，
  成功 1/2^{2n−1}（Bell 1/8、GHZ-3 1/32）。PreparationInstrument。
* ``cz_postselected`` — Ralph et al. 2002：1/3 分光，後選成功 1/9。Instrument(2→2)。

萃取（§9.3）/ extraction:

1. ``NetworkBuilder`` 由裝置組出光路 S（探測器模式 + 開放輸出埠）；光源效率以 √η 縮放該輸入欄
   （單光子源：與損耗等價，精確）。S 以等距 [S; E] 擴張。
2. 對每個邏輯基底輸入，以 :func:`amplitude_terms` 求每個正交輸出項的振幅；內部態以正交雜質
   分支（x = √M）處理。
3. 探測器讀數 r 的機率 P(r | n)（門檻或 PNR，含效率與暗計數）作用在每一項上；同一 Kraus 指標
   （探測器與環境的佔據 + 每個輸出 qubit 光子的內部標籤）的輸出 qubit 基底 j 組成一個 Kraus 算符。
   精確計算 Choi 矩陣 J_m（不需要線性反演）；每個 outcome CP-TNI、總和 TP。
4. 解碼表（讀數 → outcome 與 Pauli／相位修正）由同一裝置的 L0 名義版本產生：
   effect 為 Bell 投影 → ``success_xx{a}_zz{b}``；計算基底 → ``fail_z{a}{b}``；L0 不可能的讀數
   依偵測光子數分為 ``erased``（少）或 ``invalid``（多）。
   預告產生器：L0 條件態在局部修正（軌交換 X、第二軌相位 0/π/2/π/3π/2）後等於目標態者為預告。
5. 以全部輸入的 SHA-256 快取（命中時位元相同）。

Twirl（§9.2）：:func:`twirl_to_pauli_erasure` 把量測 instrument 投影到理想基底的 Pauli ⊕ erasure
模型，並回報 twirl_infidelity = 1 − F(J, J_twirl)（正規化 Choi 的 Uhlmann 保真度）。
環境條件化（§9.6）：:func:`extract_instrument_family` 在環境網格上萃取，對 Choi 矩陣做多線性內插
（凸組合保持 CP-TNI 與 TP），以網格中點的直接萃取估計內插誤差。
"""

from __future__ import annotations

import difflib
import itertools
import json
import math
import warnings
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, astuple, dataclass, field, is_dataclass, replace
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from qcsope.channels.extraction import (
    CacheDir,
    Instrument,
    Provenance,
    _provenance_json,
    atomic_savez,
    cache_file_for,
    code_fingerprint,
    read_cache,
    retry_sharing,
)
from qcsope.engines.t0.amplitudes import AmplitudeTerms, amplitude_terms, isometry_extension
from qcsope.engines.t0.fock import FockEngine, internal_coordinates
from qcsope.engines.t0.network import NetworkBuilder, PortMode, check_overrides
from qcsope.errors import SimulationError
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.canonical import sha256_of
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.models import override_error, source_wavelength
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace
from qcsope.provenance.version import qcsope_version
from qcsope.provenance.vocabulary import check_effects
from qcsope.rng import make_generator

__all__ = [
    "P1_PRIMITIVES",
    "InstrumentFamily",
    "PauliErasureModel",
    "PreparationInstrument",
    "PrimitiveRef",
    "choi_to_kraus",
    "environment_changes_primitive",
    "extract_instrument",
    "extract_instrument_family",
    "extract_preparation",
    "fusion_quality",
    "preparation_quality",
    "readout_decoder",
    "twirl_to_pauli_erasure",
    "xy_measurement_quality",
]

ComplexArray = NDArray[np.complex128]
_EPS = 1e-12

# 標記 Bell 結果用的態（標籤語意，不是閘）/ states used to *label* Bell outcomes (semantics, not gates)
_S2 = 2**-0.5
_BELL: dict[tuple[int, int], ComplexArray] = {
    (0, 0): np.array([_S2, 0, 0, _S2], dtype=np.complex128),  # Φ+  (XX = +1, ZZ = +1)
    (1, 0): np.array([_S2, 0, 0, -_S2], dtype=np.complex128),  # Φ−
    (0, 1): np.array([0, _S2, _S2, 0], dtype=np.complex128),  # Ψ+
    (1, 1): np.array([0, _S2, -_S2, 0], dtype=np.complex128),  # Ψ−
}


# ------------------------------------------------------------------------------------- definitions
@dataclass(frozen=True, slots=True)
class PrimitiveRef:
    """一個基元在裝置上的位置與語意 / where a primitive sits on the device and what it means.

    Attributes:
        name: 基元名稱 / primitive name.
        kind: ``instrument``（有邏輯輸入）或 ``preparation``（預告產生器）.
        qubits_in: 每個輸入 qubit 的 (rail 0, rail 1) 輸入埠 / input ports per input qubit.
        ancillas: 注入一個輔助單光子的輸入埠 / input ports that each receive one ancilla photon.
        detectors: 讀數探測器 / read-out detectors.
        qubits_out: 每個輸出 qubit 的 (rail 0, rail 1) 開放輸出埠 / open output ports per output qubit.
        rule: 解碼規則 ``bell``、``codespace``、``target`` / decoding rule.
        target: ``target`` 規則的目標態名稱（``ghz``）/ target-state name.
        source: 提供輔助光子的光源元件（效率、不可區分性）/ source component of the ancilla photons.
        components: 基元的元件（provenance）/ the primitive's components.
        ancilla_state: 給定時，``ancillas`` 是一個 dual-rail 糾纏輔助態的模式（每 2 個埠一個 qubit），
            由這個預告產生器（同一裝置、同一環境）萃取的預告後態注入 / when given, ``ancillas`` are
            the modes of a dual-rail entangled ancilla (two ports per qubit) injected with the
            heralded state extracted from this generator (same device and environment).
    """

    name: str
    kind: Literal["instrument", "preparation"]
    qubits_in: tuple[tuple[str, str], ...]
    ancillas: tuple[str, ...]
    detectors: tuple[str, ...]
    qubits_out: tuple[tuple[str, str], ...]
    rule: Literal["bell", "codespace", "target"]
    target: str | None = None
    source: str | None = None
    components: tuple[str, ...] = ()
    ancilla_state: str | None = None

    @property
    def n_ancilla_photons(self) -> int:
        return len(self.ancillas) // 2 if self.ancilla_state is not None else len(self.ancillas)

    @property
    def n_photons(self) -> int:
        return len(self.qubits_in) + self.n_ancilla_photons


def _generator(prefix: str, n: int, name: str) -> PrimitiveRef:
    """2n 光子 GHZ-n 產生器的定義（裝置中的命名規則）/ definition of the 2n-photon GHZ-n generator."""
    ancillas = tuple(f"{prefix}_p{k}.in{o}" for k in range(n) for o in (0, 1))
    dets = tuple(f"{prefix}_d{k}{o}" for k in range(n) for o in (0, 1))
    # qubit k = (mode 2k+1, mode 2k+2 mod 2n) 的保留輸出 / kept outputs of modes 2k+1, 2k+2
    qout = tuple((f"{prefix}_s{2 * k + 1}.out0", f"{prefix}_s{(2 * k + 2) % (2 * n)}.out0") for k in range(n))
    comps = (
        tuple(f"{prefix}_p{k}" for k in range(n))
        + tuple(f"{prefix}_s{m}" for m in range(2 * n))
        + tuple(f"{prefix}_f{k}" for k in range(n))
        + dets
    )
    return PrimitiveRef(name, "preparation", (), ancillas, dets, qout, "target", "ghz", "qd_gen", comps)


def _generator_h(prefix: str, n: int, name: str) -> PrimitiveRef:
    """GHZ-n 產生器，qubit 0 的兩軌經耦合器 ``<prefix>_h``；目標態 H_0·GHZ / GHZ-n generator whose
    qubit 0 passes the coupler ``<prefix>_h``; target H_0·GHZ."""
    g = _generator(prefix, n, name)
    qout = ((f"{prefix}_h.out0", f"{prefix}_h.out1"), *g.qubits_out[1:])
    return replace(g, qubits_out=qout, target="ghz_h0", components=(*g.components, f"{prefix}_h"))


P1_PRIMITIVES: dict[str, PrimitiveRef] = {
    "fusion_II": PrimitiveRef(
        "fusion_II",
        "instrument",
        (("fz_bs1.in0", "fz_bs2.in1"), ("fz_bs2.in0", "fz_bs1.in1")),
        (),
        ("fz_d1a", "fz_d1b", "fz_d2a", "fz_d2b"),
        (),
        "bell",
        components=("fz_bs1", "fz_bs2", "fz_d1a", "fz_d1b", "fz_d2a", "fz_d2b"),
    ),
    # Bell 對輔助的 boosted fusion（spec §9.4：+ Bell 對輔助，3/4；Grice 2011 型）。輔助 Bell 對由
    # ``bell_pair_heralded`` 預告產生（多工後經開關送入），以其預告後的態注入 / Bell-pair-boosted fusion
    # (spec §9.4); the ancilla Bell pair is the heralded state of ``bell_pair_heralded``
    "fusion_II_boosted": PrimitiveRef(
        "fusion_II_boosted",
        "instrument",
        (("bf_c0.in0", "bf_c1.in0"), ("bf_ps0.in", "bf_ps1.in")),
        ("bf_c4.in0", "bf_c2.in0", "bf_ps4.in", "bf_c2.in1"),
        tuple(f"bf_d{k}{o}" for k in range(1, 5) for o in (0, 1)),
        (),
        "bell",
        source="qd_gen",
        components=(
            *(f"bf_c{k}" for k in range(9)),
            *(f"bf_ps{k}" for k in range(10)),
            *(f"bf_d{k}{o}" for k in range(1, 5) for o in (0, 1)),
        ),
        ancilla_state="bell_pair_heralded",
    ),
    # Ewert & van Loock 2014：兩個 Υ1 = (|20⟩+|02⟩)/√2 單光子輔助（4 顆），同樣 3/4 / two Υ1 ancillae of
    # single photons (four photons), also 3/4
    "fusion_II_boosted_evl": PrimitiveRef(
        "fusion_II_boosted_evl",
        "instrument",
        (("be_ac.in0", "be_bd.in0"), ("be_ac.in1", "be_bd.in1")),
        ("be_u1.in0", "be_u1.in1", "be_u2.in0", "be_u2.in1"),
        tuple(f"be_d{k}{o}" for k in range(1, 5) for o in (0, 1)),
        (),
        "bell",
        source="qd_gen",
        components=(
            "be_ac",
            "be_bd",
            "be_u1",
            "be_u2",
            "be_m1",
            "be_m2",
            "be_m3",
            "be_m4",
            *(f"be_d{k}{o}" for k in range(1, 5) for o in (0, 1)),
        ),
    ),
    # 單一 Υ1 的 boosted BSM（Bayerbach et al. 2023；兩顆輔助光子，成功 0.625）/ boosted BSM with one Υ1
    "fusion_II_boosted1": PrimitiveRef(
        "fusion_II_boosted1",
        "instrument",
        (("bb_ac.in0", "bb_bd.in0"), ("bb_ac.in1", "bb_bd.in1")),
        ("bb_u.in0", "bb_u.in1"),
        ("bb_d00", "bb_d01", "bb_d10", "bb_d11", "bb_d20", "bb_d21"),
        (),
        "bell",
        source="qd_gen",
        components=(
            "bb_ac",
            "bb_bd",
            "bb_u",
            "bb_m1",
            "bb_m2",
            "bb_d00",
            "bb_d01",
            "bb_d10",
            "bb_d11",
            "bb_d20",
            "bb_d21",
        ),
    ),
    "bell_pair_heralded": _generator("gb", 2, "bell_pair_heralded"),
    "ghz3_heralded": _generator("gz", 3, "ghz3_heralded"),
    # GHZ-3 後在第 0 個輸出 qubit 的兩軌加 50:50 耦合器（Hadamard 型；FBQC 的「星形」葉）/ GHZ-3 with a
    # 50:50 coupler on output qubit 0's rails (Hadamard type; the FBQC "star" leaf)
    "ghz3h_heralded": _generator_h("gh", 3, "ghz3h_heralded"),
    "cz_postselected": PrimitiveRef(
        "cz_postselected",
        "instrument",
        (("cz_ac.in0", "cz_mc.in0"), ("cz_at.in0", "cz_mc.in1")),
        (),
        (),
        (("cz_ac.out0", "cz_mc.out0"), ("cz_at.out0", "cz_mc.out1")),
        "codespace",
        components=("cz_ac", "cz_at", "cz_mc"),
    ),
}


# --------------------------------------------------------------------------------- result types
@dataclass(frozen=True, slots=True)
class PreparationInstrument:
    """預告態製備（spec §9.2）/ heralded state preparation.

    Attributes:
        herald_prob: P(預告) / herald probability.
        state_given_herald: 預告且在 codespace 中的態（已套用修正、正規化）/ codespace state given a
            herald, corrections applied, normalized.
        false_herald_fraction: 預告時落在 codespace 之外的權重 / herald weight outside the codespace.
        herald_patterns: 預告讀數 / herald read-outs.
        truncated_weight: 被截斷的內部態分支權重 / truncated internal-state branch weight.
    """

    n_qubits: int
    herald_prob: float
    state_given_herald: ComplexArray
    false_herald_fraction: float
    provenance: Provenance
    herald_patterns: tuple[tuple[int, ...], ...] = ()
    truncated_weight: float = 0.0
    effects_included: tuple[str, ...] = ()
    params: tuple[ResolvedParam, ...] = ()
    approximations: tuple[ApproximationStep, ...] = ()
    name: str = ""

    def fidelity(self, psi: ComplexArray) -> float:
        """⟨ψ|ρ|ψ⟩（ρ = 預告且在 codespace 的態）/ fidelity with a pure target."""
        v = np.asarray(psi, dtype=np.complex128)
        return float(np.real(v.conj() @ self.state_given_herald @ v))

    def save_npz(self, path: str | Path) -> Path:
        """存成 NPZ（ρ、預告機率與 provenance；spec §21.1 ``channels/``）/ save as NPZ."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        meta = {
            "kind": "preparation",
            "n_qubits": self.n_qubits,
            "herald_prob": self.herald_prob,
            "false_herald_fraction": self.false_herald_fraction,
            "truncated_weight": self.truncated_weight,
            "herald_patterns": [list(x) for x in self.herald_patterns],
            "provenance": _provenance_json(self.provenance),
            "effects": list(self.effects_included),
            "approximations": [a.to_json() for a in self.approximations],
            "params": [
                [q.path, q.value_si, q.uncertainty_si, q.source_layer, q.source_ref] for q in self.params
            ],
            "name": self.name,
        }
        atomic_savez(
            p, rho=np.asarray(self.state_given_herald), meta=np.array(json.dumps(meta, sort_keys=True))
        )
        return p

    def preparation_hash(self) -> str:
        return sha256_of(
            {
                "rho": [[float(x) for x in np.round(self.state_given_herald.real, 12).ravel()]],
                "rho_im": [[float(x) for x in np.round(self.state_given_herald.imag, 12).ravel()]],
                "p": round(self.herald_prob, 14),
                "provenance": _provenance_json(self.provenance),
            }
        )

    def trace(self, logical_op: str | None = None, *, twin_level: str = "V1") -> ProvenanceTrace:
        return ProvenanceTrace(
            None,
            logical_op or self.name,
            self.provenance.component_ids,
            "primitive",
            self.params,
            self.effects_included,
            (),
            (self.preparation_hash(),),
            self.approximations,
            (),
            twin_level,
            dict(self.provenance.fidelity_levels),
        )


@dataclass(frozen=True, slots=True)
class PauliErasureModel:
    """T2 近似：Pauli ⊕ erasure（spec §9.2）/ T2 approximation of an instrument.

    p_x、p_y、p_z 為聯合機率（與 p_erasure、無錯誤機率總和為 1）。對兩位元量測（XX, ZZ）：
    XX 翻轉 ↔ Z、ZZ 翻轉 ↔ X、兩者 ↔ Y；單位元量測：位元翻轉 ↔ X。
    Joint probabilities. For a two-bit measurement (XX, ZZ): an XX flip ↔ Z, a ZZ flip ↔ X, both ↔ Y;
    for a one-bit measurement a flip ↔ X.
    """

    p_erasure: float
    p_x: float
    p_y: float
    p_z: float
    twirl_infidelity: float
    provenance: Provenance
    approximations: tuple[ApproximationStep, ...] = ()


# ------------------------------------------------------------------------------------ utilities
def choi_to_kraus(choi: ComplexArray, d_out: int, d_in: int, tol: float = 1e-14) -> tuple[ComplexArray, ...]:
    """J = Σ λ v v† → K = √λ reshape(v, (d_out, d_in))（列優先）/ Kraus operators from a Choi matrix."""
    j = 0.5 * (choi + choi.conj().T)
    w, v = np.linalg.eigh(j)
    out = []
    for lam, vec in zip(w, v.T, strict=True):
        if lam > tol:
            out.append(np.asarray(math.sqrt(lam) * vec.reshape(d_out, d_in), dtype=np.complex128))
    return tuple(out)


def _bits(i: int, n: int) -> tuple[int, ...]:
    return tuple((i >> (n - 1 - q)) & 1 for q in range(n))


def _readout_matrix(resp: DetectorPOVM, n_max: int, window_s: float) -> NDArray[np.float64]:
    """R[r, n] = P(讀數 r | n 光子)：門檻（r ∈ {0,1}）或 PNR / read-out probabilities."""
    if resp.pnr:
        return resp.pnr_povm(n_max, window_s)
    p_d = resp.dark_probability(window_s)
    n = np.arange(n_max + 1)
    off = (1.0 - p_d) * (1.0 - resp.efficiency) ** n
    return np.vstack([off, 1.0 - off])


def _readout_distribution(
    mats: Sequence[NDArray[np.float64]], counts: Sequence[int], tol: float = 1e-18
) -> dict[tuple[int, ...], float]:
    """Π_d R_d[r_d, n_d] 的非零讀數 / non-zero read-outs of a product read-out model."""
    out: dict[tuple[int, ...], float] = {(): 1.0}
    for r_mat, n_d in zip(mats, counts, strict=True):
        col = r_mat[:, n_d]
        nxt: dict[tuple[int, ...], float] = {}
        for key, p in out.items():
            for r, q in enumerate(col):
                pq = p * float(q)
                if pq > tol:
                    nxt[(*key, r)] = pq
        out = nxt
    return out


def _local_correction(n: int, swaps: Sequence[int], phases: Sequence[int]) -> ComplexArray:
    """⊗_q X^{s_q} 後在第二軌乘 i^{φ_q}（作用在輸出 qubit）/ local correction on output qubits."""
    c: ComplexArray = np.ones((1, 1), dtype=np.complex128)
    for q in range(n):
        x = np.array([[0, 1], [1, 0]], dtype=np.complex128) if swaps[q] else np.eye(2, dtype=np.complex128)
        ph = np.diag([1.0, 1j ** phases[q]]).astype(np.complex128)
        c = np.asarray(np.kron(c, ph @ x), dtype=np.complex128)
    return c


def _target_state(name: str, n: int) -> ComplexArray:
    """目標態（標籤語意）/ target state (label semantics)."""
    if name not in ("ghz", "ghz_h0"):
        raise ValueError(f"unknown target {name} / 未知目標態")
    v = np.zeros(2**n, dtype=np.complex128)
    v[0] = v[-1] = _S2
    if name == "ghz_h0":
        # (|+⟩|0…0⟩ + |−⟩|1…1⟩)/√2：在 qubit 0 上以 |0⟩→|+⟩、|1⟩→|−⟩ 重新標記（標籤語意）/ relabel
        # qubit 0 in the X basis (label semantics)
        half = 2 ** (n - 1)
        w = np.zeros(2**n, dtype=np.complex128)
        w[0] = w[half] = 0.5
        w[half - 1] = 0.5
        w[-1] = -0.5
        return w
    return v


# --------------------------------------------------------------------------------- simulation core
@dataclass(frozen=True, slots=True)
class _Simulation:
    """一次 T0 模擬的 Choi 累積結果（每個讀數或每個 outcome）/ accumulated Choi blocks of one T0 run."""

    n_in: int  # 邏輯輸入數 / number of logical inputs
    d_out: int
    # 探測器光子數樣式 → (codespace Choi (d_out·n_in)², 非 codespace effect n_in²) /
    # detector photon-number pattern → (codespace Choi, non-codespace effect)
    patterns: Mapping[tuple[int, ...], tuple[ComplexArray, ComplexArray]]
    rmats: tuple[NDArray[np.float64], ...]
    truncated_weight: float
    network_components: tuple[str, ...]
    params: tuple[ResolvedParam, ...]
    fidelity: Mapping[str, str]
    model_versions: Mapping[str, str]
    effects: tuple[str, ...]
    multiphoton_bound: float
    # 額外丟棄的資訊（§27.H），例如糾纏輔助態以預告後的約化態注入 / extra discarded information, e.g.
    # an entangled ancilla injected as its heralded reduced state
    extra_discarded: tuple[str, ...] = ()

    def readouts(self, dk: tuple[int, ...]) -> dict[tuple[int, ...], float]:
        return _readout_distribution(self.rmats, dk, 1e-16)

    def grouped(
        self, key_of: Callable[[tuple[int, ...]], Any]
    ) -> dict[Any, tuple[ComplexArray, ComplexArray]]:
        """Σ_樣式 Σ_r P(r | 樣式)·區塊，依 key_of(r) 分組（None 略過）/ blocks summed per key_of(r)."""
        out: dict[Any, tuple[ComplexArray, ComplexArray]] = {}
        for dk, (choi, eff) in self.patterns.items():
            w: dict[Any, float] = {}
            for r, p in self.readouts(dk).items():
                k = key_of(r)
                if k is not None:
                    w[k] = w.get(k, 0.0) + p
            for k, p in w.items():
                c0, e0 = out.get(k, (np.zeros_like(choi), np.zeros_like(eff)))
                out[k] = (c0 + p * choi, e0 + p * eff)
        return out


def _all_components(rd: RealizedDevice) -> tuple[str, ...]:
    return tuple(sorted(rd.device.components))


def _simulate(
    rd: RealizedDevice,
    prim: PrimitiveRef,
    runtime: RuntimeState | None,
    env: EnvironmentSample,
    wavelength_m: float,
    overrides: Mapping[str, Mapping[str, float]] | None,
    fidelity: Mapping[str, str] | None,
    input_purity: Sequence[float] | None,
    input_gram: ComplexArray | None,
    window_s: float,
    ideal_photons: bool,
    branch_min_weight: float,
    engine: FockEngine | None = None,
    photon_g2: float | None = None,
    transmission: float = 1.0,
    max_doubled: int = 2,
    commands: RuntimeState | None = None,
) -> _Simulation:
    nb = NetworkBuilder(rd, runtime, env, wavelength_m, overrides, fidelity)
    nq_in, nq_out = len(prim.qubits_in), len(prim.qubits_out)
    starts = [PortMode(p) for pair in prim.qubits_in for p in pair] + [PortMode(p) for p in prim.ancillas]
    det_keys = [(d, "") for d in prim.detectors]
    out_ports = [p for pair in prim.qubits_out for p in pair]
    net = nb.network(starts, det_keys + [(p, "") for p in out_ports], open_outputs=out_ports)
    s = np.array(net.S, dtype=np.complex128)

    # 輔助光子的光源：效率（√η 縮放輸入欄）與純度 x = √M / ancilla source efficiency and purity
    n_ph = prim.n_photons
    if engine is not None and n_ph > engine.max_photons:
        raise SimulationError(
            "SIM-E001",
            f"{prim.name} 需要 {n_ph} 個光子，超過 T0 上限 max_photons={engine.max_photons}",
            f"{prim.name} needs {n_ph} photons, above the T0 limit max_photons={engine.max_photons}",
            "提高 FockEngine.max_photons",
            "raise FockEngine.max_photons",
        )
    if engine is not None:
        branch_min_weight = max(branch_min_weight, engine.w_min)
    purity = [1.0] * n_ph
    if input_purity is not None:
        for k, x in enumerate(input_purity):
            purity[k] = float(x)
    multi = 0.0
    src_params: list[ResolvedParam] = []
    if prim.source is not None and prim.ancillas and not ideal_photons:
        em = nb.action(prim.source)
        if not isinstance(em, SourceEmission):
            raise TypeError(f"{prim.source} is not a source / 不是光源")
        p1 = sum(p for occ, p in em.distribution.items() if sum(occ) >= 1)
        multi = sum(p for occ, p in em.distribution.items() if sum(occ) >= 2)
        # 加倍分支（photon_g2）自己產生額外光子；否則光源唯一的光子也可能是額外光子 / the doubled branches
        # (photon_g2) emit the extra photon themselves; otherwise the lone photon may be the extra one
        x_src = em.lone_photon_purity() if photon_g2 is None else math.sqrt(em.indistinguishability)
        for a in range(prim.n_ancilla_photons):
            if prim.ancilla_state is None:
                # 單光子輔助：光源效率 = 輸入欄 √η / single-photon ancilla: source efficiency on its column
                s[:, 2 * nq_in + a] *= math.sqrt(max(min(p1, 1.0), 0.0))
            purity[nq_in + a] = min(purity[nq_in + a], x_src)
        src_params = list(nb.params(prim.source).values())
    if transmission < 1.0:
        # 均勻傳輸率與線性光路對易：等同在每個輸入前加損耗 / uniform transmission commutes with the
        # linear network: the same as a loss before every input
        s = s * math.sqrt(max(transmission, 0.0))
    # 多光子分支（spec §7.10 g2）：輔助光子 a 的光源在同一脈衝多發一個光子（再激發光子，與所有光子
    # 可區分），相對權重 r = g2/2（量子點層級 p1 ≈ 1 時 P2/P1 = g2 P1/2）；最多 ``max_doubled`` 個光源
    # 同時加倍，其餘計入截斷權重。加倍機率 r、不加倍 1 − r，總和為 1。/ multi-photon branches: ancilla
    # a's source emits one extra photon in the same pulse (the re-excitation photon, distinguishable from
    # every photon) with probability r = g2/2 (P2 = g2 P1²/2 with P1 ≈ 1 at the dot), and none with
    # 1 − r, so the weights sum to 1; at most ``max_doubled`` sources are doubled at once, the rest is
    # counted as truncated.
    doubled: list[tuple[tuple[int, ...], float]] = [((), 1.0)]
    if prim.ancilla_state is not None and (photon_g2 or input_gram is not None):
        raise ValueError(
            "糾纏輔助態不支援 photon_g2／input_gram / an entangled ancilla does not support photon_g2 or input_gram"
        )
    anc = (
        _ancilla_branches(
            rd, prim.ancilla_state, runtime, env, wavelength_m, overrides, fidelity, window_s, ideal_photons,
            branch_min_weight, commands if commands is not None else runtime,
        )
        if prim.ancilla_state is not None
        else None
    )  # fmt: skip
    if photon_g2 is not None and photon_g2 > 0.0 and prim.ancillas:
        r, n_src = 0.5 * float(photon_g2), len(prim.ancillas)
        doubled = [
            (sub, r**k * (1.0 - r) ** (n_src - k))
            for k in range(min(max_doubled, n_src) + 1)
            for sub in itertools.combinations(range(n_src), k)
        ]
    n_ph_max = n_ph + max(len(sub) for sub, _ in doubled)
    u, n_env = isometry_extension(s)
    n_det, n_outm = len(det_keys), len(out_ports)
    env_rows = tuple(range(n_det + n_outm, n_det + n_outm + n_env))
    out_rows = tuple(range(n_det, n_det + n_outm))

    # 邏輯輸入：qubit q 的光子在 2q + bit；輔助光子固定 / logical inputs
    inputs: list[tuple[int, ...]] = []
    for i in range(2**nq_in):
        b = _bits(i, nq_in)
        inputs.append(
            tuple(2 * q + b[q] for q in range(nq_in))
            + (() if anc is not None else tuple(2 * nq_in + a for a in range(len(prim.ancillas))))
        )

    # 探測器讀數模型 / detector read-out models
    resp = [nb.action(d) for d in prim.detectors]
    if not all(isinstance(r, DetectorPOVM) for r in resp):
        raise TypeError("primitive detectors must be detectors / 基元探測器必須是探測器")
    rmats = [_readout_matrix(r, n_ph_max, window_s) for r in resp if isinstance(r, DetectorPOVM)]

    d_out = 2**nq_out
    dim = d_out * len(inputs)
    patterns: dict[tuple[int, ...], tuple[ComplexArray, ComplexArray]] = {}
    impure = [k for k in range(n_ph) if purity[k] < 1.0 - 1e-15]
    truncated = max(1.0 - math.fsum(w for _, w in doubled), 0.0) if len(doubled) > 1 else 0.0
    branches = [
        (sub, wd, mask)
        for sub, wd in doubled
        for mask in itertools.product((False, True), repeat=len(impure))
    ]
    for sub, w_doubled, mask in branches:
        private = {k for k, priv in zip(impure, mask, strict=True) if priv}
        w = w_doubled * math.prod((1.0 - purity[k]) if k in private else purity[k] for k in impure)
        if w <= 0.0:
            continue
        if w < branch_min_weight:
            truncated += w
            continue
        if sub:
            if input_gram is not None:
                raise ValueError("photon_g2 needs labels, not input_gram / photon_g2 不能與 input_gram 併用")
            ins = [(*x, *(2 * nq_in + a for a in sub)) for x in inputs]
            labels = [k + 1 if k in private else 0 for k in range(n_ph)]
            labels += [n_ph + 1 + i for i in range(len(sub))]  # 再激發光子：各自正交 / orthogonal
            _check_modes(engine, s, len(set(labels)))
            terms = amplitude_terms(u, ins, labels, merge_rows=env_rows, protect_rows=out_rows)
        elif input_gram is not None:
            g = _full_gram(input_gram, n_ph)
            for k in private:
                g[k, :] = 0.0
                g[:, k] = 0.0
                g[k, k] = 1.0
            coords = internal_coordinates(g)
            _check_modes(engine, s, coords.shape[0])
            terms = amplitude_terms(u, inputs, coords=coords)
        elif anc is not None:
            labels = [k + 1 if k in private else 0 for k in range(n_ph)]
            _check_modes(engine, s, len(set(labels)))
            _accumulate_ancilla(anc, u, inputs, labels, nq_in, w, n_det, n_outm, nq_out, dim, patterns)
            continue
        else:
            labels = [k + 1 if k in private else 0 for k in range(n_ph)]
            _check_modes(engine, s, len(set(labels)))
            terms = amplitude_terms(u, inputs, labels, merge_rows=env_rows, protect_rows=out_rows)
        _accumulate(terms, w, n_det, n_outm, nq_out, len(inputs), dim, patterns)

    comps = tuple(sorted(set(prim.components) | set(nb._actions) | (set(anc.components) if anc else set())))
    params: list[ResolvedParam] = list(src_params)
    for c in comps:
        params.extend(nb.params(c).values())
    # 不得靜默過濾未登錄詞彙（§27.H）：check_effects 遇到未定義詞彙即報錯 / never silently drop
    # undefined terms: check_effects raises on them.
    effects = sorted(
        set(check_effects(e for c in comps for e in nb.model(c).effects_included()))
        | ({"source_inefficiency", "multiphoton_emission"} if src_params else set())
        | ({"multiphoton_emission"} if len(doubled) > 1 else set())
        | ({"source_inefficiency"} if transmission < 1.0 else set())
        | (set(anc.effects) if anc else set())
    )
    return _Simulation(
        len(inputs),
        d_out,
        patterns,
        tuple(rmats),
        truncated,
        comps,
        tuple(params),
        {c: nb.model(c).fidelity for c in comps},
        {c: type(nb.model(c)).__name__ for c in comps},
        tuple(effects),
        anc.false_herald if anc is not None else multi * len(prim.ancillas),
        ("inter_primitive_mode_entanglement",) if anc is not None else (),
    )


@dataclass(frozen=True, slots=True)
class _Ancilla:
    """糾纏輔助態：預告後態的特徵分解與假預告比例 / entangled ancilla: eigen-decomposition of the heralded
    state and its false-herald fraction."""

    n_qubits: int
    branches: tuple[tuple[float, ComplexArray], ...]  # (λ_k, |v_k⟩)，Σ λ_k = 1 − false_herald
    false_herald: float
    components: tuple[str, ...]
    effects: tuple[str, ...]


def _ancilla_branches(
    rd: RealizedDevice,
    generator: str,
    runtime: RuntimeState | None,
    env: EnvironmentSample,
    wavelength_m: float,
    overrides: Mapping[str, Mapping[str, float]] | None,
    fidelity: Mapping[str, str] | None,
    window_s: float,
    ideal_photons: bool,
    branch_min_weight: float,
    commands: RuntimeState | None,
) -> _Ancilla:
    """在同一裝置與環境下萃取產生器的預告後態 / the generator's heralded state, same device and environment.

    假預告（預告成功但輔助態不在 codespace）以「沒有輔助光子」近似，權重計入近似誤差上界。
    A false herald (heralded but the ancilla is outside the codespace) is approximated by an absent
    ancilla; its weight enters the approximation bound.
    """
    gen = P1_PRIMITIVES[generator]
    table = _decode_table(
        _simulate(
            rd.known(), gen, commands, NOMINAL_ENVIRONMENT, wavelength_m, None,
            dict.fromkeys(_all_components(rd), "L0"), None, None, 1e-9, True, 0.0,
        ),
        gen,
    )  # fmt: skip
    sim = _simulate(
        rd, gen, runtime, env, wavelength_m, overrides, fidelity, None, None, window_s, ideal_photons,
        branch_min_weight,
    )  # fmt: skip
    rho, p_herald, p_code, _ = _heralded_state(sim, table, gen)
    f_false = 1.0 - p_code / p_herald if p_herald > 0 else 1.0
    w, v = np.linalg.eigh(0.5 * (rho + rho.conj().T))
    branches = tuple(
        (float(lam) * (1.0 - f_false), np.asarray(v[:, k], dtype=np.complex128))
        for k, lam in enumerate(w)
        if lam > 1e-12
    )
    return _Ancilla(len(gen.qubits_out), branches, f_false, sim.network_components, sim.effects)


def _accumulate_ancilla(
    anc: _Ancilla,
    u: ComplexArray,
    inputs: Sequence[tuple[int, ...]],
    labels: Sequence[int],
    nq_in: int,
    weight: float,
    n_det: int,
    n_outm: int,
    nq_out: int,
    dim: int,
    patterns: dict[tuple[int, ...], tuple[ComplexArray, ComplexArray]],
) -> None:
    """輔助態的每個特徵分支：輸入 = Σ_t v_t |i, t⟩（振幅對輸入線性，故先對每個基底 t 求振幅再疊加）。
    Each eigen-branch of the ancilla: input Σ_t v_t |i, t⟩ (amplitudes are linear in the input, so
    each basis term t is propagated and the amplitudes are superposed); merging rows is not used
    because the superposition must stay coherent."""
    n_a = anc.n_qubits
    n_t = 2**n_a
    base = 2 * nq_in
    anc_modes = [tuple(base + 2 * q + _bits(t, n_a)[q] for q in range(n_a)) for t in range(n_t)]
    for lam, vec in anc.branches:
        ins = [(*x, *anc_modes[t]) for x in inputs for t in range(n_t)]
        terms = amplitude_terms(u, ins, labels)
        amps = terms.amplitudes.reshape(-1, len(inputs), n_t) @ vec
        _accumulate(
            AmplitudeTerms(terms.occupations, np.asarray(amps, dtype=np.complex128)),
            weight * lam, n_det, n_outm, nq_out, len(inputs), dim, patterns,
        )  # fmt: skip
    if anc.false_herald > 0.0:
        terms = amplitude_terms(u, inputs, list(labels)[: len(inputs[0])])
        _accumulate(terms, weight * anc.false_herald, n_det, n_outm, nq_out, len(inputs), dim, patterns)


def _check_modes(engine: FockEngine | None, s: ComplexArray, k_eff: int) -> None:
    """m_spatial × K_eff 不得超過引擎的 ``max_modes``（SIM-E001）/ enforce the engine's mode cap."""
    if engine is None:
        return
    modes = max(s.shape) * k_eff
    if modes > engine.max_modes:
        raise SimulationError(
            "SIM-E001",
            f"{max(s.shape)} 個空間模式 × {k_eff} 個內部模式 = {modes} 超過 T0 上限 max_modes={engine.max_modes}",
            f"{max(s.shape)} spatial × {k_eff} internal = {modes} modes exceed the T0 limit "
            f"max_modes={engine.max_modes}",
            "提高 FockEngine.max_modes",
            "raise FockEngine.max_modes",
        )


def _row_keys(a: NDArray[np.int64]) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """二維整數陣列逐列唯一化（以位元組視圖加速）/ unique rows via a byte view."""
    a = np.ascontiguousarray(a.astype(np.int8))
    if a.shape[1] == 0:
        return np.zeros((1 if a.shape[0] else 0, 0), dtype=np.int64), np.zeros(a.shape[0], dtype=np.int64)
    view = a.view(np.dtype((np.void, a.shape[1])))
    _, first, inv = np.unique(view.ravel(), return_index=True, return_inverse=True)
    return a[first].astype(np.int64), inv.reshape(-1)


def _accumulate(
    terms: Any,
    weight: float,
    n_det: int,
    n_outm: int,
    nq_out: int,
    n_inputs: int,
    dim: int,
    patterns: dict[tuple[int, ...], tuple[ComplexArray, ComplexArray]],
) -> None:
    """依 Kraus 指標分組，按探測器光子數樣式累積 Choi / group by Kraus index, accumulate per pattern.

    Kraus 指標 = 探測器與環境的佔據（含內部標籤）+ 每個輸出 qubit 光子的內部標籤；同一指標下不同
    輸出基底 j 的項組成同一個 Kraus 算符的各列。/ The Kraus index is the detector and environment
    occupation (with internal labels) plus the internal label of each output-qubit photon; terms
    sharing an index form the rows j of one Kraus operator.
    """
    occ = terms.occupations  # (T, R, L)
    amps = terms.amplitudes * math.sqrt(weight)
    n_t = occ.shape[0]
    det_counts = occ[:, :n_det, :].sum(axis=2)  # (T, D)
    out_occ = occ[:, n_det : n_det + n_outm, :]
    out_sp = out_occ.sum(axis=2)
    code = np.ones(n_t, dtype=bool)
    j_idx = np.zeros(n_t, dtype=np.int64)
    qlab = np.full((n_t, nq_out), -1, dtype=np.int64)
    for q in range(nq_out):
        r0, r1 = out_sp[:, 2 * q], out_sp[:, 2 * q + 1]
        code &= (r0 + r1) == 1
        j_idx = j_idx * 2 + (r1 == 1)
        qlab[:, q] = np.argmax(out_occ[:, 2 * q, :] + out_occ[:, 2 * q + 1, :], axis=1)
    rest = np.concatenate(
        [occ[:, :n_det, :].reshape(n_t, -1), occ[:, n_det + n_outm :, :].reshape(n_t, -1)], axis=1
    )
    zero_c = np.zeros((dim, dim), dtype=np.complex128)
    zero_e = np.zeros((n_inputs, n_inputs), dtype=np.complex128)
    idx = np.flatnonzero(code)
    if idx.size:
        key_code = np.concatenate([rest[idx], qlab[idx], det_counts[idx]], axis=1)
        keys, inv = _row_keys(key_code)
        v = np.zeros((keys.shape[0], dim), dtype=np.complex128)
        cols = j_idx[idx][:, None] * n_inputs + np.arange(n_inputs)[None, :]
        np.add.at(v, (np.repeat(inv, n_inputs), cols.reshape(-1)), amps[idx].reshape(-1))
        dkeys, dinv = _row_keys(keys[:, keys.shape[1] - n_det :])
        for g in range(dkeys.shape[0]):
            sel = v[dinv == g]
            dk = tuple(int(x) for x in dkeys[g])
            c, e = patterns.get(dk, (zero_c, zero_e))
            patterns[dk] = (c + sel.T @ sel.conj(), e)  # Σ_k vec(K) vec(K)†
    idx = np.flatnonzero(~code)
    if idx.size:
        dkeys, dinv = _row_keys(det_counts[idx])
        a = amps[idx]
        for g in range(dkeys.shape[0]):
            sel = a[dinv == g]
            dk = tuple(int(x) for x in dkeys[g])
            c, e = patterns.get(dk, (zero_c, zero_e))
            patterns[dk] = (c, e + sel.conj().T @ sel)  # E = Σ K†K


# ------------------------------------------------------------------------------------- decoding
@dataclass(frozen=True, slots=True)
class _DecodeTable:
    labels: Mapping[tuple[int, ...], str]
    bits: Mapping[str, tuple[int, ...]]
    min_count: int
    corrections: Mapping[tuple[int, ...], ComplexArray] = field(default_factory=dict)
    output_correction: ComplexArray | None = None


def _effect_from_blocks(choi: ComplexArray, eff: ComplexArray, d_out: int, n_in: int) -> ComplexArray:
    """E = Tr_out J（codespace）+ 非 codespace effect / effect from Choi plus non-codespace part."""
    j4 = choi.reshape(d_out, n_in, d_out, n_in)
    # J[(j,i),(j',i')] = Σ K[j,i] K*[j',i'] → E[i',i]... E = Σ K†K: E[a,b] = Σ_j K*[j,a] K[j,b] = J[(j,b),(j,a)]
    e_cs = np.einsum("jbja->ab", j4)
    out: ComplexArray = e_cs + eff
    return out


def _classify_bell(e: ComplexArray) -> tuple[str, tuple[int, ...]] | None:
    """L0 effect → (label, bits)；None = 機率為零 / label of an L0 effect, None if it never occurs."""
    tr = float(np.trace(e).real)
    if tr < _EPS:
        return None
    w, v = np.linalg.eigh(0.5 * (e + e.conj().T))
    if w[-1] > _EPS and (w[:-1] < 1e-9 * w[-1]).all():
        vec = v[:, -1]
        for (xx, zz), b in _BELL.items():
            if abs(np.vdot(b, vec)) ** 2 > 1 - 1e-9:
                return f"success_xx{xx}_zz{zz}", (xx, zz)
        for k in range(4):
            if abs(vec[k]) ** 2 > 1 - 1e-9:
                a, b2 = k >> 1, k & 1
                return f"fail_z{a}{b2}", (a, b2)
    zzm = np.diag([1.0, -1.0, -1.0, 1.0])
    if np.allclose(zzm @ e @ zzm, e, atol=1e-9):
        par = float(np.real(np.trace(zzm @ e))) / tr
        if abs(par - 1) < 1e-9:
            return "fail_zz0", (0,)
        if abs(par + 1) < 1e-9:
            return "fail_zz1", (1,)
    return "fail", ()


def _best_correction(psi: ComplexArray, target: ComplexArray, n: int) -> tuple[ComplexArray, float]:
    """在局部修正（X^s、第二軌相位 i^φ）中找最高保真度 / best local correction."""
    best_c, best_f = np.eye(2**n, dtype=np.complex128), -1.0
    for swaps in itertools.product((0, 1), repeat=n):
        for phases in itertools.product(range(4), repeat=n):
            c = _local_correction(n, swaps, phases)
            f = float(abs(np.vdot(target, c @ psi)) ** 2)
            if f > best_f + 1e-12:
                best_c, best_f = c, f
    return best_c, best_f


def _decode_table(sim0: _Simulation, prim: PrimitiveRef) -> _DecodeTable:
    """由 L0 名義模擬產生解碼表 / decoding table from the nominal L0 simulation."""
    labels: dict[tuple[int, ...], str] = {}
    bits: dict[str, tuple[int, ...]] = {"erased": (), "invalid": ()}
    corr: dict[tuple[int, ...], ComplexArray] = {}
    counts = []
    out_corr: ComplexArray | None = None
    for r, (choi, eff) in sim0.grouped(lambda r: r).items():
        e = _effect_from_blocks(choi, eff, sim0.d_out, sim0.n_in)
        if float(np.trace(e).real) < _EPS:
            continue
        counts.append(sum(r))
        if prim.rule == "bell":
            got = _classify_bell(e)
            if got is not None:
                labels[r] = got[0]
                bits[got[0]] = got[1]
        elif prim.rule == "codespace":
            labels[r] = "success"
            bits["success"] = ()
            bits["fail"] = ()
            # 對角相位修正：使 d00 = d01 = d10 為正實數 / diagonal phase correction
            ks = choi_to_kraus(choi, sim0.d_out, sim0.n_in)
            if ks:
                d = np.diag(ks[0])
                ph = [0.0] * len(d)
                if len(d) == 4 and abs(d[0]) > _EPS:
                    a0 = np.angle(d[0])
                    beta = a0 - np.angle(d[1])
                    alpha = a0 - np.angle(d[2])
                    ph = [-a0, -a0 + beta, -a0 + alpha, -a0 + alpha + beta]
                out_corr = np.diag(np.exp(1j * np.array(ph))).astype(np.complex128)
        else:
            n = len(prim.qubits_out)
            target = _target_state(prim.target or "ghz", n)
            ks = choi_to_kraus(choi, sim0.d_out, sim0.n_in)
            if not ks:
                labels[r] = "no_herald"
                continue
            rho = sum((k @ k.conj().T for k in ks), np.zeros((sim0.d_out, sim0.d_out), dtype=np.complex128))
            if float(np.trace(rho).real) < 0.999 * float(np.trace(e).real):
                labels[r] = "no_herald"  # 部分落在 codespace 外 / partly outside the codespace
                continue
            w, v = np.linalg.eigh(rho)
            psi = v[:, -1]
            c, f = _best_correction(psi, target, n)
            if f > 1 - 1e-9 and w[-1] > (1 - 1e-9) * float(np.trace(rho).real):
                labels[r] = "herald"
                corr[r] = c
            else:
                labels[r] = "no_herald"
    bits.setdefault("fail", ())
    return _DecodeTable(labels, bits, min(counts) if counts else 0, corr, out_corr)


def _label_of(table: _DecodeTable, r: tuple[int, ...], prim: PrimitiveRef) -> str:
    if r in table.labels:
        return table.labels[r]
    if prim.kind == "preparation":
        return "no_herald"
    return "erased" if sum(r) < table.min_count else "invalid"


# ----------------------------------------------------------------------------------- extraction
#: 單光子基元（§9.4）由光路埠給定，另有自己的萃取函式 / the single-photon primitives of §9.4 are given by their
#: ports and have extraction functions of their own
_SINGLE_PHOTON = {
    "dr_measure": "extract_measurement",
    "pol_measure": "extract_measurement",
    "dr_rotate": "extract_rotation",
}


def _primitive(ref: PrimitiveRef | str) -> PrimitiveRef:
    """基元的名稱或定義 → 定義 / a primitive's name or definition → its definition.

    Raises:
        ValueError: 未知的名稱 / unknown name.
    """
    if not isinstance(ref, str):
        return ref
    if ref in P1_PRIMITIVES:
        return P1_PRIMITIVES[ref]
    if ref in _SINGLE_PHOTON:
        fn = _SINGLE_PHOTON[ref]
        raise ValueError(f"{ref} 是單光子基元，請用 {fn} / is a single-photon primitive; use {fn}")
    near = difflib.get_close_matches(ref, P1_PRIMITIVES, 3) or sorted(P1_PRIMITIVES)
    raise ValueError(f"未知的基元 / unknown primitive {ref!r}; 可用 / known: {', '.join(near)}")


def _check_inputs(
    rd: RealizedDevice,
    prim: PrimitiveRef,
    control: Mapping[str, float] | None,
    overrides: Mapping[str, Mapping[str, float]] | None,
    engine: FockEngine | None,
    *,
    purity: Sequence[float] | None = None,
    transmission: float = 1.0,
    photon_g2: float | None = None,
    window_s: float = 0.0,
    gram: ComplexArray | None = None,
) -> None:
    """公開萃取入口的輸入檢查：機率在 [0, 1]、長度相符、控制與覆寫的名稱存在、視窗 ≥ 0、Gram 矩陣可由光子態實現 /
    input checks of the public extraction entry points: probabilities within [0, 1], matching lengths,
    existing control and override names, a window ≥ 0, a Gram matrix that photon states can have.

    Raises:
        TypeError: ``engine`` 不是 :class:`FockEngine`（控制用 ``control=`` 給定）/ ``engine`` is not a
            FockEngine (controls go in ``control=``).
        ValueError: 任一項不合法 / on any invalid input.
    """
    if engine is not None and not isinstance(engine, FockEngine):
        raise TypeError(
            f"engine 必須是 FockEngine（控制值請用 control=）/ engine must be a FockEngine (pass controls as "
            f"control=), got {type(engine).__name__}"
        )
    check_overrides(rd, overrides)
    if purity is not None:
        if len(purity) > prim.n_photons:
            raise ValueError(
                f"{prim.name} 有 {prim.n_photons} 個光子，卻給了 {len(purity)} 個純度 / "
                f"has {prim.n_photons} photons but got {len(purity)} purities"
            )
        for x in purity:
            if not 0.0 <= float(x) <= 1.0:
                raise ValueError(f"光子純度必須在 [0, 1]：{x!r} / photon purity must be within [0, 1]")
    if not 0.0 <= float(transmission) <= 1.0:
        raise ValueError(f"transmission 必須在 [0, 1]：{transmission!r} / must be within [0, 1]")
    if photon_g2 is not None and not 0.0 <= float(photon_g2) <= 1.0:
        raise ValueError(f"photon_g2 必須在 [0, 1]：{photon_g2!r} / must be within [0, 1]")
    if not 0.0 <= float(window_s) < math.inf:
        raise ValueError(f"window_s 必須是 ≥ 0 的有限秒數：{window_s!r} / must be a finite time ≥ 0")
    if gram is not None:
        n_in, n_ph = len(prim.qubits_in), prim.n_photons
        if gram.shape not in ((n_in, n_in), (n_ph, n_ph)):
            raise ValueError(
                f"{prim.name} 的 input_gram 形狀須為 ({n_in}, {n_in}) 或含輔助光子的 ({n_ph}, {n_ph})，得到 "
                f"{gram.shape} / input_gram must be ({n_in}, {n_in}), or ({n_ph}, {n_ph}) with the ancilla "
                f"photons, got {gram.shape}"
            )
        internal_coordinates(gram)
        if n_in < n_ph and gram.shape == (n_in, n_in):
            try:
                internal_coordinates(_full_gram(gram, n_ph))
            except ValueError as e:
                raise ValueError(
                    f"{prim.name} 有 {n_ph - n_in} 個輔助光子，不可能同時與彼此不同的輸入光子完全相同；請給含輔助"
                    f"光子的 ({n_ph}, {n_ph}) Gram 矩陣（輸入在前）/ the {n_ph - n_in} ancilla photons cannot be "
                    f"identical to input photons that differ from each other; give the ({n_ph}, {n_ph}) Gram "
                    "matrix with the ancilla photons after the inputs"
                ) from e
    for key, value in (control or {}).items():
        cid, _, name = key.partition(".")
        problem = override_error(rd, cid, [name])
        if problem is not None:
            raise ValueError(f"未知的控制 / unknown control {key!r}: {problem}")
        if not math.isfinite(float(value)):
            raise ValueError(f"控制值必須有限 / control {key!r} must be finite, got {value!r}")


def _full_gram(gram: ComplexArray, n_photons: int) -> ComplexArray:
    """只給輸入光子的 Gram 矩陣時，輔助光子與所有光子相同（重疊 1）/ with a Gram matrix of the input photons
    only, the ancilla photons are identical to every photon (overlap 1)."""
    g = np.ones((n_photons, n_photons), dtype=np.complex128)
    g[: gram.shape[0], : gram.shape[1]] = gram
    return g


def _runtime(rd: RealizedDevice, control: Mapping[str, float] | None) -> RuntimeState:
    base = dict(rd.device.runtime_state().snapshot())
    base.update({k: float(v) for k, v in (control or {}).items()})
    return RuntimeState(base)


def _l0_table(
    rd: RealizedDevice, prim: PrimitiveRef, control: Mapping[str, float] | None, wavelength_m: float
) -> _DecodeTable:
    sim0 = _simulate(
        rd.known(), prim, _runtime(rd, control), NOMINAL_ENVIRONMENT, wavelength_m, None,
        dict.fromkeys(_all_components(rd), "L0"), None, None, 1e-9, True, 0.0,
    )  # fmt: skip
    return _decode_table(sim0, prim)


def readout_decoder(
    rd: RealizedDevice,
    primitive: PrimitiveRef | str,
    control: Mapping[str, float] | None = None,
    wavelength_m: float | None = None,
) -> Callable[[tuple[int, ...]], str]:
    """讀數（每個探測器的計數）→ outcome 標籤的解碼器（由 L0 名義裝置產生）。
    Decoder from read-outs (counts per detector) to outcome labels, built from the nominal L0 device."""
    prim = _primitive(primitive)
    table = _l0_table(rd, prim, control, _wavelength(rd, prim, wavelength_m, None))
    return lambda r: _label_of(table, tuple(int(x) for x in r), prim)


def _wavelength(
    rd: RealizedDevice,
    prim: PrimitiveRef,
    wavelength_m: float | None,
    overrides: Mapping[str, Mapping[str, float]] | None,
) -> float:
    """工作波長：給定值，否則為供應此基元光子的光源的波長 / the working wavelength: the given one, else that of
    the source that feeds the primitive."""
    return wavelength_m if wavelength_m is not None else source_wavelength(rd, prim.source, overrides)


def _cache_key(kind: str, rd: RealizedDevice, prim: PrimitiveRef, **kw: Any) -> str:
    def norm(x: Any) -> Any:
        if isinstance(x, np.ndarray):
            return {"re": [float(v) for v in x.real.ravel()], "im": [float(v) for v in x.imag.ravel()]}
        if isinstance(x, EnvironmentSample):
            return {k: [float(v) for v in np.ravel(val)] for k, val in sorted(x.values.items())}
        if isinstance(x, Mapping):
            return {str(k): norm(v) for k, v in sorted(x.items())}
        if isinstance(x, list | tuple):
            return [norm(v) for v in x]
        return x

    return sha256_of(
        {
            "kind": kind,
            "device": rd.simulation_hash(),
            "fidelity": dict(rd.device.fidelity_levels()),
            "primitive": norm(asdict(prim)),  # 全部欄位：自訂基元可與內建同名 / names may collide
            "version": qcsope_version(),
            "code": code_fingerprint(),
            **{k: norm(v) for k, v in kw.items()},
        }
    )


def _approximations(
    sim: _Simulation, extra_bound: float = 0.0, *, sampled: bool = False
) -> tuple[ApproximationStep, ...]:
    """T0 → T1 的近似；抽樣層析時 ``extra_bound`` 是重建與精確機率的最大總變差距離。
    The T0 → T1 approximation; with sampled tomography ``extra_bound`` is the largest total
    variation distance between the reconstructed and exact outcome distributions."""
    bound = sim.truncated_weight + sim.multiphoton_bound + extra_bound
    return (
        ApproximationStep(
            "T0",
            "T1",
            "instrument_extraction_sampled_tomography" if sampled else "instrument_extraction",
            ("internal_spectral_modes", "fine_grained_timing_correlations", *sim.extra_discarded),
            bound,
        ),
    )


def extract_instrument(
    rd: RealizedDevice,
    primitive: PrimitiveRef | str,
    control: Mapping[str, float] | None = None,
    engine: FockEngine | None = None,
    tomography: Literal["exact", "sampled"] = "exact",
    shots: int | None = None,
    *,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    wavelength_m: float | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    input_purity: Sequence[float] | None = None,
    input_gram: ComplexArray | None = None,
    window_s: float = 1e-9,
    seed: int = 0,
    cache_dir: CacheDir = None,
    actuators: Mapping[str, float] | None = None,
) -> Instrument:
    """萃取多光子基元的 instrument（spec §9.3）/ extract a multi-photon primitive's instrument.

    Args:
        primitive: :data:`P1_PRIMITIVES` 的名稱或定義 / name or definition.
        control: runtime 控制值（``元件.參數``）/ runtime control values.
        actuators: 控制系統實際送出的控制值（已扣除它所知的靜態相位），只作用在物理模擬；解碼表仍用 ``control``
            的目標值 / the values the control system really sends (the static phases it knows subtracted).
            They act on the physical simulation only; the decoding table keeps the targets of ``control``.
        overrides: 元件 → 參數 → 值（SI）；名稱必須存在 / component → parameter → value (SI); the names must
            exist.
        input_purity: 每個光子的純度 x（正交雜質模型，M = x_a x_b）；順序為輸入 qubit 光子、
            輔助光子 / per-photon purity x; order: input-qubit photons, then ancillas.
        input_gram: 光子內部態的 Gram 矩陣 ⟨ξ_i|ξ_j⟩，順序同 ``input_purity``：全部光子，或只有輸入光子
            （此時輔助光子與輸入光子完全相同，所以輸入光子也必須彼此相同）/ Gram matrix ⟨ξ_i|ξ_j⟩ of the
            photons' internal states, in the order of ``input_purity``: of all photons, or of the input
            photons only (the ancillas are then identical to the inputs, so the inputs must be identical
            to each other).
        window_s: 暗計數視窗 / dark-count window.
        wavelength_m: 工作波長；None = 光源的中心波長 / working wavelength; None = the source's.
        cache_dir: 快取目錄（鍵 = 全部輸入的 SHA-256）；None = 預設 ``~/.qcsope/cache/channels/``
            （:func:`~qcsope.channels.extraction.channel_cache_dir`），False = 不快取 / cache
            directory; None = the default, False = off.
        engine: T0 引擎；給定時套用其 ``max_photons``／``max_modes``（SIM-E001）與 ``w_min``
            （低於它的雜質分支被截斷並回報）/ T0 engine; its photon/mode caps and ``w_min`` apply.
        tomography: ``"exact"`` 直接由 T0 機率得到 Choi；``"sampled"`` 模擬有限次數的層析實驗
            （見 :func:`_sampled_tomography`）/ exact Choi from T0, or a finite-shot tomography run.
        shots: ``"sampled"`` 時每個設定（輸入態 × 輸出量測基底）的 shot 數 / shots per setting.

    Raises:
        ValueError: 未知的基元、控制或覆寫名稱，``tomography`` 不合法，``"sampled"`` 沒有給正的 ``shots``，或輸入
            不合物理（純度、Gram 矩陣、視窗、控制、覆寫）/ an unknown primitive, control or override name, a bad
            ``tomography``, ``"sampled"`` without positive ``shots``, or unphysical inputs (purity, Gram
            matrix, window, controls, overrides).
        SimulationError: SIM-E001（超過引擎上限 / engine limits）。
    """
    if tomography not in ("exact", "sampled"):
        raise ValueError(f"tomography must be 'exact' or 'sampled', got {tomography!r}")
    if tomography == "sampled" and (shots is None or shots < 1):
        raise ValueError("tomography='sampled' needs shots ≥ 1 / 抽樣層析需要 shots ≥ 1")
    prim = _primitive(primitive)
    if prim.kind != "instrument":
        raise ValueError(f"{prim.name} is a preparation; use extract_preparation / 請用 extract_preparation")
    if input_gram is not None:
        input_gram = np.asarray(input_gram, dtype=np.complex128)
    _check_inputs(
        rd, prim, control, overrides, engine, purity=input_purity, window_s=window_s, gram=input_gram
    )
    wavelength_m = _wavelength(rd, prim, wavelength_m, overrides)
    key = _cache_key(
        "instrument", rd, prim, control=dict(control or {}), actuators=dict(actuators or {}), env=env, wavelength_m=wavelength_m,
        overrides={k: dict(v) for k, v in (overrides or {}).items()},
        input_purity=list(input_purity or []), input_gram=input_gram if input_gram is not None else [],
        window_s=window_s, seed=seed, tomography=tomography, shots=shots if tomography == "sampled" else None,
        engine=None if engine is None else [engine.max_photons, engine.max_modes, engine.w_min],
    )  # fmt: skip
    cache_file = cache_file_for(key, cache_dir)
    cached = read_cache(cache_file, _load_instrument)
    if cached is not None:
        return cached
    table = _l0_table(rd, prim, control, wavelength_m)
    sim = _simulate(
        rd, prim, _runtime(rd, {**(control or {}), **(actuators or {})}), env, wavelength_m, overrides, None,
        input_purity, input_gram, window_s, False, 0.0, engine, commands=_runtime(rd, control),
    )  # fmt: skip
    nq_in, nq_out = len(prim.qubits_in), len(prim.qubits_out)
    d_out, n_in = sim.d_out, sim.n_in
    chois: dict[str, ComplexArray] = {}
    fails: dict[str, ComplexArray] = {}
    for lab, (choi, eff) in sim.grouped(lambda r: _label_of(table, r, prim)).items():
        if table.output_correction is not None:
            cfull = np.kron(table.output_correction, np.eye(n_in))
            choi = cfull @ choi @ cfull.conj().T
        if lab not in ("erased", "invalid"):
            chois[lab] = chois.get(lab, 0) + choi
            if nq_out > 0 and float(np.abs(eff).max(initial=0.0)) > 0:
                fails["fail"] = fails.get("fail", 0) + eff
            elif nq_out == 0:
                chois[lab] = chois[lab] + eff.T  # 2→0：effect 即 Choi（d_out = 1）/ effect is the Choi
        else:
            e = _effect_from_blocks(choi, eff, d_out, n_in)
            fails[lab] = fails.get(lab, 0) + e
    outcomes: dict[str, tuple[ComplexArray, ...]] = {}
    labels = sorted(set(table.bits) | set(chois) | set(fails))
    for lab in labels:
        ks: list[ComplexArray] = []
        if lab in chois:
            ks.extend(choi_to_kraus(np.asarray(chois[lab]), d_out, n_in))
        if lab in fails:
            e = np.asarray(fails[lab])
            w, v = np.linalg.eigh(0.5 * (e + e.conj().T))
            for lam, vec in zip(w, v.T, strict=True):
                if lam > 1e-15:
                    k = np.zeros((d_out, n_in), dtype=np.complex128)
                    k[0, :] = math.sqrt(lam) * vec.conj()
                    ks.append(k)
        outcomes[lab] = tuple(ks)
    # 預告的 erasure：bell 規則只有 erased；後選 CZ 的失敗（codespace 外）也是 erasure /
    # heralded erasures: only "erased" for the bell rule; the postselected CZ failure is one too
    erasure = (
        frozenset({"erased", "fail"} & set(outcomes)) if prim.rule == "codespace" else frozenset({"erased"})
    )
    extra_bound = 0.0
    if tomography == "sampled":
        classical = frozenset(fails) if nq_out > 0 else frozenset(outcomes)
        outcomes, extra_bound = _sampled_tomography(
            outcomes, nq_in, nq_out, classical, int(shots or 0), make_generator(int(seed))
        )
    prov = Provenance(
        rd.hash(),
        sim.network_components,
        {k: float(v) for k, v in {**(control or {}), **(actuators or {})}.items()},
        sim.fidelity,
        sim.model_versions,
        qcsope_version(),
        seed,
    )
    probs = {
        "".join(map(str, _bits(i, nq_in))): {
            m: float(sum(np.real(np.vdot(k[:, i], k[:, i])) for k in ks)) for m, ks in outcomes.items()
        }
        for i in range(2**nq_in)
    }
    instr = Instrument(
        nq_in,
        nq_out,
        outcomes,
        erasure,
        {m: table.bits.get(m, ()) for m in outcomes},
        prov,
        probs,
        sim.effects,
        sim.params,
        _approximations(sim, extra_bound, sampled=tomography == "sampled"),
        prim.name,
    )
    if cache_file is not None:
        _save_instrument(cache_file, instr)
        return retry_sharing(
            lambda: _load_instrument(cache_file)
        )  # 與快取命中位元相同 / bit-identical to a cache hit
    return instr


def _heralded_state(
    sim: _Simulation, table: _DecodeTable, prim: PrimitiveRef
) -> tuple[ComplexArray, float, float, list[tuple[int, ...]]]:
    """預告後態（套用局部修正）、預告機率、codespace 內機率、預告樣式 / heralded state (corrected),
    herald probability, in-codespace probability and herald patterns."""
    d = 2 ** len(prim.qubits_out)
    rho = np.zeros((d, d), dtype=np.complex128)
    p_herald = 0.0
    p_code = 0.0
    patterns = []
    heralded = sim.grouped(lambda r: r if _label_of(table, r, prim) == "herald" else None)
    for r, (choi, eff) in heralded.items():
        patterns.append(r)
        c = table.corrections[r]
        rho_r = choi.reshape(d, d)  # n_in = 1：J = Σ K K†（d × d）/ single input
        rho += c @ rho_r @ c.conj().T
        tr = float(np.trace(rho_r).real)
        p_code += tr
        p_herald += tr + float(np.trace(eff).real)
    state: ComplexArray = np.asarray(rho / p_code if p_code > 0 else rho, dtype=np.complex128)
    return state, p_herald, p_code, patterns


def _same_value(a: object, b: object) -> bool:
    """dataclass 欄位逐值相等（陣列逐元素、映射與序列遞迴）/ field-wise equality of nested values."""
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        x, y = np.asarray(a), np.asarray(b)
        return x.shape == y.shape and bool(np.array_equal(x, y))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_same_value(a[k], b[k]) for k in a)
    if isinstance(a, tuple | list) and isinstance(b, tuple | list):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b, strict=True))
    if is_dataclass(a) and is_dataclass(b) and not isinstance(a, type) and not isinstance(b, type):
        return type(a) is type(b) and _same_value(astuple(a), astuple(b))
    return bool(a == b)


def _primitive_actions(
    rd: RealizedDevice,
    prim: PrimitiveRef,
    control: Mapping[str, float] | None,
    env: EnvironmentSample,
    wavelength_m: float,
    overrides: Mapping[str, Mapping[str, float]] | None,
) -> dict[str, object]:
    """萃取時會用到的每個元件動作（光路、光源、探測器，含糾纏輔助態的產生器）/ every component action
    an extraction uses (network, source, detectors, and the entangled ancilla's generator)."""
    nb = NetworkBuilder(rd, _runtime(rd, control), env, wavelength_m, overrides, None)
    starts = [PortMode(p) for pair in prim.qubits_in for p in pair] + [PortMode(p) for p in prim.ancillas]
    out_ports = [p for pair in prim.qubits_out for p in pair]
    nb.network(
        starts, [(d, "") for d in prim.detectors] + [(p, "") for p in out_ports], open_outputs=out_ports
    )
    for cid in (*((prim.source,) if prim.source else ()), *prim.detectors):
        nb.action(cid)
    out: dict[str, object] = dict(nb._actions)
    if prim.ancilla_state is not None:
        anc = _primitive_actions(rd, P1_PRIMITIVES[prim.ancilla_state], control, env, wavelength_m, overrides)
        out.update({f"ancilla:{k}": v for k, v in anc.items()})
    return out


def environment_changes_primitive(
    rd: RealizedDevice,
    generator: PrimitiveRef | str,
    env: EnvironmentSample,
    *,
    reference: EnvironmentSample = NOMINAL_ENVIRONMENT,
    control: Mapping[str, float] | None = None,
    wavelength_m: float | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    actuators: Mapping[str, float] | None = None,
) -> bool:
    """``env`` 是否改變基元萃取用到的任何元件動作。萃取只經由這些動作讀取環境，所以 False 表示在兩個
    環境下的萃取結果逐位元相同，不必真的萃取（環境網格的軸篩選用）/ whether ``env`` changes any
    component action the primitive's extraction uses. Extractions read the environment only through
    these actions, so False means the two extractions are bit-identical without running them (used to
    screen environment-grid axes)."""
    prim = _primitive(generator)
    wavelength_m = _wavelength(rd, prim, wavelength_m, overrides)
    control = {**(control or {}), **(actuators or {})}
    a = _primitive_actions(rd, prim, control, env, wavelength_m, overrides)
    b = _primitive_actions(rd, prim, control, reference, wavelength_m, overrides)
    return a.keys() != b.keys() or not all(_same_value(a[k], b[k]) for k in a)


def extract_preparation(
    rd: RealizedDevice,
    generator: PrimitiveRef | str,
    engine: FockEngine | None = None,
    *,
    control: Mapping[str, float] | None = None,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    wavelength_m: float | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    photon_purity: float | None = None,
    window_s: float = 1e-9,
    branch_min_weight: float = 1e-3,
    seed: int = 0,
    photon_g2: float | None = None,
    transmission: float = 1.0,
    cache_dir: CacheDir = None,
    actuators: Mapping[str, float] | None = None,
) -> PreparationInstrument:
    """萃取預告態製備（spec §9.3）/ extract a heralded state preparation.

    Args:
        photon_purity: 覆寫每個光子的純度 x（預設由光源的不可區分性 √M）/ override purity x.
        photon_g2: 每個光源的 g2(0)：加入「某光源多發一個可區分光子」的分支（權重 g2/2，最多兩個光源
            同時）；與損耗並存時，多出的光子可補上遺失的光子而通過預告 / each source's g2(0): adds
            branches where a source emits one extra, distinguishable photon (weight g2/2, up to two
            sources at once); with loss the extra photon can replace a lost one and pass the herald.
        transmission: 每個光子從量子點到探測器的總傳輸率（均勻，與光路對易）/ total per-photon
            transmission from the dot to the detectors (uniform, commutes with the network).
        branch_min_weight: 低於此權重的雜質分支被截斷並回報 / impurity branches below this weight
            are truncated and reported.
        wavelength_m: 工作波長；None = 光源的中心波長 / working wavelength; None = the source's.
        engine: T0 引擎：套用 ``max_photons``／``max_modes``（SIM-E001）與 ``w_min`` / T0 engine limits.
        cache_dir: 快取目錄（同 :func:`extract_instrument`）/ cache directory (as for instruments).
        actuators: 實際送出的控制值（同 :func:`extract_instrument`）/ the control values really sent (as for
            instruments).

    Raises:
        TypeError: ``engine`` 不是 :class:`FockEngine` / ``engine`` is not a FockEngine.
        ValueError: 未知的產生器、控制或覆寫名稱，或輸入不合物理 / an unknown generator, control or override
            name, or unphysical inputs.
        SimulationError: SIM-E001（超過引擎上限 / engine limits）。
    """
    prim = _primitive(generator)
    if prim.kind != "preparation":
        raise ValueError(f"{prim.name} is not a preparation / 不是製備基元")
    _check_inputs(
        rd,
        prim,
        control,
        overrides,
        engine,
        purity=None if photon_purity is None else [photon_purity],
        transmission=transmission,
        photon_g2=photon_g2,
        window_s=window_s,
    )
    wavelength_m = _wavelength(rd, prim, wavelength_m, overrides)
    key = _cache_key(
        "preparation", rd, prim, control=dict(control or {}), actuators=dict(actuators or {}), env=env, wavelength_m=wavelength_m,
        overrides={k: dict(v) for k, v in (overrides or {}).items()}, photon_purity=photon_purity,
        window_s=window_s, branch_min_weight=branch_min_weight, seed=seed, photon_g2=photon_g2,
        transmission=transmission,
        engine=None if engine is None else [engine.max_photons, engine.max_modes, engine.w_min],
    )  # fmt: skip
    cache_file = cache_file_for(key, cache_dir)
    cached = read_cache(cache_file, _load_preparation)
    if cached is not None:
        return cached
    table = _l0_table(rd, prim, control, wavelength_m)
    purity = [photon_purity] * prim.n_photons if photon_purity is not None else None
    sim = _simulate(
        rd, prim, _runtime(rd, {**(control or {}), **(actuators or {})}), env, wavelength_m, overrides, None,
        purity, None, window_s, False, branch_min_weight, engine,
        photon_g2=photon_g2, transmission=transmission,
    )  # fmt: skip
    n = len(prim.qubits_out)
    state, p_herald, p_code, patterns = _heralded_state(sim, table, prim)
    prov = Provenance(
        rd.hash(), sim.network_components,
        {k: float(v) for k, v in {**(control or {}), **(actuators or {})}.items()},
        sim.fidelity, sim.model_versions, qcsope_version(), seed,
    )  # fmt: skip
    prep = PreparationInstrument(
        n,
        p_herald,
        state,
        1.0 - p_code / p_herald if p_herald > 0 else 0.0,
        prov,
        tuple(sorted(patterns)),
        sim.truncated_weight,
        sim.effects,
        sim.params,
        _approximations(sim),
        prim.name,
    )
    if cache_file is not None:
        prep.save_npz(cache_file)
        return retry_sharing(
            lambda: _load_preparation(cache_file)
        )  # 與快取命中位元相同 / bit-identical to a cache hit
    return prep


# ------------------------------------------------------------------------------------- twirling
def _sqrtm_psd(a: ComplexArray) -> ComplexArray:
    w, v = np.linalg.eigh(0.5 * (a + a.conj().T))
    out: ComplexArray = (v * np.sqrt(np.clip(w, 0.0, None))) @ v.conj().T
    return out


def _uhlmann(a: ComplexArray, b: ComplexArray) -> float:
    """F(ρ, σ) = (Tr √(√ρ σ √ρ))² / Uhlmann fidelity."""
    sa = _sqrtm_psd(a)
    m = sa @ b @ sa
    w = np.linalg.eigvalsh(0.5 * (m + m.conj().T))
    return float(np.sum(np.sqrt(np.clip(w, 0.0, None))) ** 2)


def _ideal_basis(n_bits: int) -> dict[tuple[int, ...], ComplexArray]:
    if n_bits == 2:
        return {tuple(k): v for k, v in _BELL.items()}
    if n_bits == 1:
        return {(0,): np.array([1, 0], dtype=np.complex128), (1,): np.array([0, 1], dtype=np.complex128)}
    raise ValueError("twirl supports 1- or 2-bit measurements / 只支援 1 或 2 位元量測")


def twirl_to_pauli_erasure(instr: Instrument, ideal_label_map: Mapping[str, str]) -> PauliErasureModel:
    """把量測 instrument（n_out = 0）投影為 Pauli ⊕ erasure 模型 / Pauli-erasure twirl of a measurement.

    Args:
        ideal_label_map: outcome → 理想結果位元字串（例如 ``"01"``）或 ``"erased"`` /
            outcome → ideal result bits (e.g. ``"01"``) or ``"erased"``.

    定義 / definition::

        p(b'|b) = Tr(E_{b'} |b⟩⟨b|)，b 為理想基底（Bell 或計算基底），erasure 類合併
        p_err(e) = (1/d) Σ_b p(b ⊕ e | b)，p_erasure = (1/d) Σ_b p(erased | b)
        E'_{b'} = Σ_b p_err(b ⊕ b') |b⟩⟨b|，E'_erased = p_erasure I
        twirl_infidelity = 1 − F(J/d, J'/d)，J = Σ_m E_mᵀ ⊗ |m⟩⟨m|（依理想標籤合併）
    """
    if instr.n_qubits_out != 0:
        raise ValueError("twirl_to_pauli_erasure needs a measurement (n_out = 0) / 需要量測 instrument")
    d = 2**instr.n_qubits_in
    groups: dict[str, ComplexArray] = {}
    for m in instr.outcomes:
        lab = ideal_label_map.get(m, "erased")
        groups[lab] = groups.get(lab, np.zeros((d, d), dtype=np.complex128)) + instr.effect(m)
    bit_labels = sorted(x for x in groups if x != "erased")
    n_bits = len(bit_labels[0]) if bit_labels else instr.n_qubits_in
    basis = _ideal_basis(n_bits)
    keys = sorted(basis)
    zero = np.zeros((d, d), dtype=np.complex128)
    p_err: dict[tuple[int, ...], float] = dict.fromkeys(keys, 0.0)
    p_erasure = 0.0
    for b in keys:
        vb = basis[b]
        p_erasure += float(np.real(vb.conj() @ groups.get("erased", zero) @ vb)) / d
        for b2 in keys:
            e = groups.get("".join(map(str, b2)), zero)
            flip = tuple(x ^ y for x, y in zip(b, b2, strict=True))
            p_err[flip] += float(np.real(vb.conj() @ e @ vb)) / d
    twirled: dict[str, ComplexArray] = {"erased": p_erasure * np.eye(d, dtype=np.complex128)}
    for b2 in keys:
        e2 = np.zeros((d, d), dtype=np.complex128)
        for b in keys:
            flip = tuple(x ^ y for x, y in zip(b, b2, strict=True))
            e2 += p_err[flip] * np.outer(basis[b], basis[b].conj())
        twirled["".join(map(str, b2))] = e2
    labs = sorted(set(groups) | set(twirled))
    j1 = np.zeros((d * len(labs), d * len(labs)), dtype=np.complex128)
    j2 = np.zeros_like(j1)
    for k, lab in enumerate(labs):
        sl = slice(k * d, (k + 1) * d)
        j1[sl, sl] = groups.get(lab, zero).T / d
        j2[sl, sl] = twirled.get(lab, zero).T / d
    infid = max(0.0, 1.0 - _uhlmann(j1, j2))
    if n_bits == 2:
        px, py, pz = p_err[(0, 1)], p_err[(1, 1)], p_err[(1, 0)]
    else:
        px, py, pz = p_err[(1,)], 0.0, 0.0
    steps = (
        *instr.approximations,
        ApproximationStep("T1", "T2", "pauli_twirl", ("coherent_error_components",), infid),
    )
    return PauliErasureModel(p_erasure, px, py, pz, infid, instr.provenance, steps)


# ------------------------------------------------------------------------- environment families
@dataclass(frozen=True, slots=True)
class InstrumentFamily:
    """環境條件化的 instrument（spec §9.6）/ environment-conditioned instrument.

    Attributes:
        axes: 環境鍵 → 網格點（遞增）/ environment key → grid (increasing).
        grid: 網格上的 instrument（C 順序展平）/ instruments on the grid (flattened, C order).
        interpolation_error: 中點內插與直接萃取的最大 Choi 差 / max Choi difference at midpoints.
    """

    axes: Mapping[str, NDArray[np.float64]]
    grid: tuple[Instrument, ...]
    interpolation_error: float
    base_env: EnvironmentSample = NOMINAL_ENVIRONMENT
    #: 各結果在網格上的 Choi 矩陣 [G, d, d]（:meth:`build` 預先計算）/ per-outcome Choi stacks on the
    #: grid, precomputed by :meth:`build`
    chois: Mapping[str, ComplexArray] = field(default_factory=dict, compare=False, repr=False)
    #: 網格上每個 instrument 都已確認 CP-TNI／TP（:meth:`build`）/ every grid instrument was checked
    #: CP-TNI/TP by :meth:`build`
    grid_checked: bool = field(default=False, compare=False, repr=False)

    @classmethod
    def build(
        cls,
        axes: Mapping[str, NDArray[np.float64]],
        grid: tuple[Instrument, ...],
        interpolation_error: float,
        base_env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    ) -> InstrumentFamily:
        """建立 family 並預先計算每個結果的 Choi 堆疊 / build a family with every outcome's Choi stack."""
        chois = {m: np.stack([g.choi(m) for g in grid]) for m in grid[0].outcomes} if grid else {}
        checked = all(
            g.tp_error() <= 1e-9 and all(g.max_effect_eigenvalue(m) <= 1 + 1e-9 for m in g.outcomes)
            for g in grid
        )
        return cls(axes, grid, interpolation_error, base_env, chois, checked)

    def _choi_stack(self, m: str) -> ComplexArray:
        """各網格點的 Choi 矩陣 [G, d, d] / Choi matrices of every grid point."""
        hit = self.chois.get(m)
        return hit if hit is not None else np.stack([g.choi(m) for g in self.grid])

    def _weights(self, env: EnvironmentSample) -> list[tuple[int, float]]:
        return _grid_weights(self.axes, self.base_env, env)

    def at(self, env: EnvironmentSample, t_s: float = 0.0) -> Instrument:
        """多線性內插（Choi 的凸組合），重新檢查 CP-TNI／TP；網格、內插誤差與夾到網格端點的軸記入近似步驟。
        網格外的環境以 ``RuntimeWarning`` 警告並取端點值 / multilinear interpolation; the grid, its
        interpolation error and any axis clamped to its end go into the approximation step. An environment
        outside the grid gives a ``RuntimeWarning`` and the end-point value."""
        del t_s  # 慢變環境由 env 給定 / slow variables come in through env
        ws = self._weights(env)
        ref = self.grid[0]
        d_in, d_out = 2**ref.n_qubits_in, 2**ref.n_qubits_out
        outcomes: dict[str, tuple[ComplexArray, ...]] = {}
        for m in ref.outcomes:
            stack = self._choi_stack(m)
            j = np.zeros((d_in * d_out,) * 2, dtype=np.complex128)
            for i, w in ws:
                j += w * stack[i]
            outcomes[m] = choi_to_kraus(j, d_out, d_in)
        steps = (
            *ref.approximations,
            _interpolation_step(
                self.axes, self.interpolation_error, _warn_outside(self.axes, self.base_env, env)
            ),
        )
        out = replace(ref, outcomes=outcomes, approximations=steps, probabilities_by_input={})
        # 權重非負且總和為 1（環境值夾在網格內）且網格已在 build() 檢查過：CP-TNI／TP instrument 的凸組合
        # 必然也是，不必每次做特徵值檢查；否則完整檢查 / with non-negative weights summing to one (the
        # environment is clamped to the grid) and a grid checked by build(), a convex combination of
        # CP-TNI/TP instruments is CP-TNI/TP by construction; otherwise run the full check
        convex = all(w >= 0.0 for _, w in ws) and abs(math.fsum(w for _, w in ws) - 1.0) <= 1e-12
        if convex and self.grid_checked:
            return out
        if out.tp_error() > 1e-9 or any(out.max_effect_eigenvalue(m) > 1 + 1e-9 for m in outcomes):
            raise SimulationError(
                "SIM-E004",
                f"內插後的 instrument 違反 CP-TNI／TP（TP 誤差 {out.tp_error():.3g}）",
                f"the interpolated instrument violates CP-TNI/TP (TP error {out.tp_error():.3g})",
                "以 InstrumentFamily.build() 由每個網格點都是 CP-TNI／TP 的 instrument 重新建立 family；手"
                "動給的 chois 或網格是錯誤來源",
                "build the family again with InstrumentFamily.build() from grid instruments that are all "
                "CP-TNI/TP; hand-made chois or grid entries are the source of this error",
            )
        return out


def _env_value(
    name: str, xs: NDArray[np.float64], base_env: EnvironmentSample, env: EnvironmentSample
) -> float:
    """環境樣本在一個網格軸上的值（缺少時取基準環境，再取第一個網格點）/ the sample's value on a grid axis,
    else the base environment's, else the first grid point."""
    return float(env.scalar(name, float(base_env.scalar(name, float(xs[0])))))


def _warn_outside(
    axes: Mapping[str, NDArray[np.float64]], base_env: EnvironmentSample, env: EnvironmentSample
) -> tuple[str, ...]:
    """環境值落在網格外的軸，每個軸警告一次 / the axes on which the environment lies outside the grid, with a
    warning for each (its text holds no sample value, so the default filter shows it once per axis)."""
    out = []
    for name, xs in axes.items():
        lo, hi = float(xs[0]), float(xs[-1])
        slack = 1e-9 * max(abs(lo), abs(hi), hi - lo)
        if not lo - slack <= _env_value(name, xs, base_env, env) <= hi + slack:
            out.append(name)
            warnings.warn(
                f"{name} 在內插網格 [{lo:g}, {hi:g}] 之外，取端點值 / {name} lies outside the interpolation grid "
                f"[{lo:g}, {hi:g}]; the end-point value is used",
                RuntimeWarning,
                stacklevel=3,
            )
    return tuple(out)


def _interpolation_step(
    axes: Mapping[str, NDArray[np.float64]], error: float, outside: Sequence[str]
) -> ApproximationStep:
    """內插的近似步驟，含網格（spec §9.6：網格與內插誤差記入 trace）/ the interpolation step with its grid
    (spec §9.6: grid and interpolation error are recorded in the trace)."""
    grid = "; ".join(f"{name} = {', '.join(f'{x:.6g}' for x in xs)}" for name, xs in axes.items())
    notes = [f"grid: {grid}" if grid else "no axis: the nominal environment"]
    if outside:
        notes.append(f"outside the grid, end point used: {', '.join(outside)}")
    return ApproximationStep(
        "T1", "T1", "interpolation", ("environment_fast_fluctuations_averaged",), error, "; ".join(notes)
    )


def _grid_weights(
    axes: Mapping[str, NDArray[np.float64]], base_env: EnvironmentSample, env: EnvironmentSample
) -> list[tuple[int, float]]:
    """多線性內插權重（網格索引為 C 順序展平）/ multilinear weights over a C-order flattened grid."""
    names = list(axes)
    shape = [len(axes[n]) for n in names]
    per_axis: list[list[tuple[int, float]]] = []
    for name in names:
        xs = axes[name]
        x = min(max(_env_value(name, xs, base_env, env), float(xs[0])), float(xs[-1]))
        k = int(np.clip(np.searchsorted(xs, x, side="right") - 1, 0, len(xs) - 2)) if len(xs) > 1 else 0
        if len(xs) == 1:
            per_axis.append([(0, 1.0)])
            continue
        t = (x - float(xs[k])) / (float(xs[k + 1]) - float(xs[k]))
        per_axis.append([(k, 1.0 - t), (k + 1, t)])
    out = []
    for combo in itertools.product(*per_axis):
        idx = int(np.ravel_multi_index([c[0] for c in combo], shape)) if shape else 0
        w = math.prod(c[1] for c in combo)
        if w > 0:
            out.append((idx, w))
    return out


@dataclass(frozen=True, slots=True)
class PreparationFamily:
    """環境條件化的預告製備（spec §9.6）：網格上的製備以聯合量內插 / environment-conditioned heralded
    preparation, interpolated in the joint quantities.

    內插的是 P(預告)、P(預告且在 codespace) 與未正規化的 P(預告, codespace)·ρ——這是網格點的凸組合，
    所以內插後 ρ 仍是密度矩陣、機率仍在 [0, 1]。
    Interpolated are P(herald), P(herald and codespace) and the unnormalized P(herald, codespace)·ρ —
    convex combinations of grid points, so ρ stays a density matrix and probabilities stay in [0, 1].

    Attributes:
        axes: 環境鍵 → 網格點（遞增）/ environment key → grid (increasing).
        grid: 網格上的製備（C 順序展平）/ preparations on the grid (flattened, C order).
        interpolation_error: 中點直接萃取與內插的最大差（ρ 元素與預告機率）/ max difference between a
            direct extraction at a midpoint and the interpolation (ρ entries and herald probability).
    """

    axes: Mapping[str, NDArray[np.float64]]
    grid: tuple[PreparationInstrument, ...]
    interpolation_error: float
    base_env: EnvironmentSample = NOMINAL_ENVIRONMENT

    def at(self, env: EnvironmentSample) -> PreparationInstrument:
        """多線性內插；網格記錄與網格外的處理同 :meth:`InstrumentFamily.at` / multilinear interpolation; the
        grid record and environments outside the grid as in :meth:`InstrumentFamily.at`."""
        ws = _grid_weights(self.axes, self.base_env, env)
        ref = self.grid[0]
        p_h = 0.0
        p_code = 0.0
        joint = np.zeros_like(ref.state_given_herald)
        for i, w in ws:
            g = self.grid[i]
            pc = g.herald_prob * (1.0 - g.false_herald_fraction)
            p_h += w * g.herald_prob
            p_code += w * pc
            joint = joint + (w * pc) * g.state_given_herald
        rho = joint / p_code if p_code > 0 else ref.state_given_herald
        steps = (
            *ref.approximations,
            _interpolation_step(
                self.axes, self.interpolation_error, _warn_outside(self.axes, self.base_env, env)
            ),
        )
        return replace(
            ref,
            herald_prob=p_h,
            state_given_herald=np.asarray(rho, dtype=np.complex128),
            false_herald_fraction=1.0 - p_code / p_h if p_h > 0 else 0.0,
            approximations=steps,
        )


def preparation_interpolation_error(
    fam: PreparationFamily, direct: PreparationInstrument, env: EnvironmentSample
) -> float:
    """內插與直接萃取（同一環境）之差 / difference between the interpolation and a direct extraction."""
    got = fam.at(env)
    return float(
        max(
            np.abs(got.state_given_herald - direct.state_given_herald).max(),
            abs(got.herald_prob - direct.herald_prob),
            abs(got.false_herald_fraction - direct.false_herald_fraction),
        )
    )


def instrument_interpolation_error(
    fam: InstrumentFamily, direct: Instrument, env: EnvironmentSample
) -> float:
    """內插與直接萃取（同一環境）的 Choi 最大差 / max Choi difference between the interpolation and a
    direct extraction in the same environment."""
    interp = fam.at(env)
    return max(
        (float(np.max(np.abs(direct.choi(m) - interp.choi(m)))) for m in direct.outcomes),
        default=0.0,
    )


def extract_instrument_family(
    rd: RealizedDevice,
    primitive: PrimitiveRef | str,
    control: Mapping[str, float] | None,
    env_axes: Mapping[str, Sequence[float] | NDArray[np.float64]],
    engine: FockEngine | None = None,
    *,
    base_env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    extractor: Callable[..., Instrument] = extract_instrument,
    **kwargs: Any,
) -> InstrumentFamily:
    """在環境網格上萃取並估計內插誤差（spec §9.6）/ extract on an environment grid.

    內插誤差：每個軸相鄰網格點的中點（其他軸取網格點）直接萃取，與內插結果比較 Choi 的最大差。
    Interpolation error: direct extraction at the midpoints between neighbouring grid points of each
    axis (other axes on the grid), compared with the interpolation (max Choi difference).

    Args:
        engine: T0 引擎（給定時傳給 ``extractor``）/ T0 engine, passed to ``extractor`` when given.
    """
    if engine is not None:
        kwargs["engine"] = engine
    # 排序並去掉重複的格點 / sorted, repeated grid points dropped
    axes = {k: np.unique(np.asarray([float(x) for x in v], dtype=np.float64)) for k, v in env_axes.items()}
    for axis, points in axes.items():
        if points.size == 0 or not np.isfinite(points).all():
            raise ValueError(
                f"環境軸 {axis} 需要至少一個有限值 / axis {axis} needs at least one finite value"
            )
    names = list(axes)

    def env_at(vals: Mapping[str, float]) -> EnvironmentSample:
        merged = {k: np.asarray(v) for k, v in base_env.values.items()}
        merged.update({k: np.asarray(v) for k, v in vals.items()})
        return EnvironmentSample.of({k: float(np.ravel(v)[0]) for k, v in merged.items()})

    grid = []
    for combo in itertools.product(*(axes[n] for n in names)):
        grid.append(
            extractor(rd, primitive, control, env=env_at(dict(zip(names, combo, strict=True))), **kwargs)
        )
    fam = InstrumentFamily.build(axes, tuple(grid), 0.0, base_env)
    err = 0.0
    for a, name in enumerate(names):
        xs = axes[name]
        for k in range(len(xs) - 1):
            others = [axes[n][0] for n in names]
            others[a] = 0.5 * (xs[k] + xs[k + 1])
            vals = dict(zip(names, others, strict=True))
            e = env_at(vals)
            direct = extractor(rd, primitive, control, env=e, **kwargs)
            err = max(err, instrument_interpolation_error(fam, direct, e))
    return InstrumentFamily.build(axes, tuple(grid), err, base_env)


# ------------------------------------------------------------------------------------- caching
_TOMO_STATES = (
    np.array([1.0, 0.0], dtype=np.complex128),
    np.array([0.0, 1.0], dtype=np.complex128),
    np.array([1.0, 1.0], dtype=np.complex128) / math.sqrt(2.0),
    np.array([1.0, 1.0j], dtype=np.complex128) / math.sqrt(2.0),
)
_PAULI_EIGEN = (
    (np.array([1.0, 1.0]) / math.sqrt(2.0), np.array([1.0, -1.0]) / math.sqrt(2.0)),
    (np.array([1.0, 1.0j]) / math.sqrt(2.0), np.array([1.0, -1.0j]) / math.sqrt(2.0)),
    (np.array([1.0, 0.0]), np.array([0.0, 1.0])),
)


def _kron_all(mats: Sequence[ComplexArray]) -> ComplexArray:
    out: ComplexArray = np.ones((1, 1), dtype=np.complex128)
    for m in mats:
        out = np.asarray(np.kron(out, m), dtype=np.complex128)
    return out


def _sampled_tomography(
    outcomes: Mapping[str, tuple[ComplexArray, ...]],
    nq_in: int,
    nq_out: int,
    classical: frozenset[str],
    shots: int,
    rng: np.random.Generator,
    max_iter: int = 20000,
    tol: float = 1e-12,
) -> tuple[dict[str, tuple[ComplexArray, ...]], float]:
    """有限次數的 instrument 層析（spec §9.3 步驟 2–3）/ finite-shot instrument tomography.

    實驗：輸入 {|0⟩, |1⟩, |+⟩, |+i⟩}^⊗n_in，每個 qubit 輸出以 X／Y／Z 量測，每個設定 ``shots`` 次；
    次數由精確 instrument 的 Born 機率（等於 T0 的偵測機率）以多項分布抽出。erasure／失敗等沒有
    輸出 qubit 的 outcome 只記錄 outcome 本身。重建：整體 instrument 的最大概似（Fiurášek–Hradil
    的 RρR 迭代推廣到 instrument：J_m ← (I⊗Λ^{−1/2}) R_m J_m R_m (I⊗Λ^{−1/2})，Λ = Σ_m Tr_out
    R_m J_m R_m），因此每個 J_m 半正定、各 outcome 只是 TNI、而總和正好 TP；不會把單一 outcome
    投影成 CPTP。
    Experiment: inputs {|0⟩, |1⟩, |+⟩, |+i⟩}^⊗n_in, every output qubit measured in X/Y/Z, ``shots``
    per setting; counts are multinomial draws from the exact instrument's Born probabilities (the
    T0 detection probabilities). Outcomes without output qubits (erasure, failure) record only the
    outcome. Reconstruction: maximum likelihood over the whole instrument (the Fiurášek–Hradil RρR
    iteration extended to instruments), so each J_m is PSD, each outcome only TNI and the sum
    exactly TP; no single outcome is projected to CPTP.

    Returns:
        (重建的 Kraus 算符, 各設定中重建與精確機率的最大總變差距離) / reconstructed Kraus operators
        and the largest total-variation distance to the exact probabilities over the settings.
    """
    n_in = 2**nq_in
    d_out = 2**nq_out
    labels = sorted(outcomes)
    dims = {m: 1 if m in classical else d_out for m in labels}

    def exact_choi(m: str) -> ComplexArray:
        ks = outcomes[m]
        if m in classical:
            e = sum((k.conj().T @ k for k in ks), np.zeros((n_in, n_in), dtype=np.complex128))
            return np.asarray(e.T, dtype=np.complex128)
        vs = [k.reshape(-1) for k in ks]
        return sum((np.outer(v, v.conj()) for v in vs), np.zeros((d_out * n_in,) * 2, dtype=np.complex128))

    rhos = [
        _kron_all([np.outer(_TOMO_STATES[i], _TOMO_STATES[i].conj()) for i in idx])
        for idx in itertools.product(range(4), repeat=nq_in)
    ]
    bases: list[list[ComplexArray]] = []
    for idx in itertools.product(range(3), repeat=nq_out):
        projs = []
        for bits in itertools.product((0, 1), repeat=nq_out):
            vec = _kron_all(
                [
                    _PAULI_EIGEN[b][o].astype(np.complex128).reshape(-1, 1)
                    for b, o in zip(idx, bits, strict=True)
                ]
            )
            projs.append(vec @ vec.conj().T)
        bases.append(projs)
    if nq_out == 0:
        bases = [[np.ones((1, 1), dtype=np.complex128)]]
    truth = {m: exact_choi(m) for m in labels}
    ops: dict[str, list[ComplexArray]] = {m: [] for m in labels}
    freq: dict[str, list[float]] = {m: [] for m in labels}
    setting_cells: list[list[tuple[str, int]]] = []
    for rho in rhos:
        for projs in bases:
            cells: list[tuple[str, ComplexArray]] = []
            for m in labels:
                if m in classical:
                    cells.append((m, rho.T.astype(np.complex128)))
                else:
                    cells.extend((m, np.asarray(np.kron(pr, rho.T), dtype=np.complex128)) for pr in projs)
            p = np.array([float(np.real(np.trace(truth[m] @ op))) for m, op in cells])
            p = np.clip(p, 0.0, None)
            counts = rng.multinomial(shots, p / p.sum())
            index: list[tuple[str, int]] = []
            for (m, op), c in zip(cells, counts, strict=True):
                index.append((m, len(ops[m])))
                ops[m].append(op)
                freq[m].append(c / shots)
            setting_cells.append(index)
    stacks = {m: np.array(ops[m]) for m in labels}
    fvec = {m: np.array(freq[m]) for m in labels}

    def probs(j: Mapping[str, ComplexArray]) -> dict[str, NDArray[np.float64]]:
        return {m: np.real(np.einsum("cij,ji->c", stacks[m], j[m])) for m in labels}

    def ptrace_out(a: ComplexArray, d: int) -> ComplexArray:
        return np.asarray(np.einsum("aiaj->ij", a.reshape(d, n_in, d, n_in)), dtype=np.complex128)

    def loglik(j: Mapping[str, ComplexArray]) -> float:
        pn = probs(j)
        return sum(float(np.sum(fvec[m] * np.log(np.maximum(pn[m], 1e-300)))) for m in labels)

    def normalize(a: Mapping[str, ComplexArray]) -> dict[str, ComplexArray]:
        """J_m ← (I⊗Λ^{−1/2}) A_m (I⊗Λ^{−1/2})，Λ = Σ_m Tr_out A_m：總和 TP / makes the sum TP."""
        lam = sum((ptrace_out(a[m], dims[m]) for m in labels), np.zeros((n_in, n_in), dtype=np.complex128))
        w, v = np.linalg.eigh(0.5 * (lam + lam.conj().T))
        inv_sqrt = (v / np.sqrt(np.maximum(w, 1e-300))) @ v.conj().T
        out_j = {}
        for m in labels:
            left = np.kron(np.eye(dims[m]), inv_sqrt)
            jm = left @ a[m] @ left.conj().T
            out_j[m] = np.asarray(0.5 * (jm + jm.conj().T), dtype=np.complex128)
        return out_j

    # 起點：線性反演（最小平方）→ 半正定截斷（保留滿秩）→ TP 正規化
    # start: linear inversion (least squares) → PSD clipping (kept full rank) → TP normalization
    start: dict[str, ComplexArray] = {}
    n_set = len(setting_cells)
    for m in labels:
        dm = dims[m] * n_in
        amat = stacks[m].transpose(0, 2, 1).reshape(len(fvec[m]), dm * dm)
        x = np.linalg.lstsq(amat, fvec[m].astype(np.complex128), rcond=None)[0].reshape(dm, dm)
        w, v = np.linalg.eigh(0.5 * (x + x.conj().T))
        floor = 1e-3 / (dm * len(labels) * max(n_set, 1))
        start[m] = np.asarray((v * np.maximum(w, floor)) @ v.conj().T, dtype=np.complex128)
    j_est = normalize(start)
    # 稀釋的 RρR（Řeháček 2007）：步長 ε 自適應，只接受使概似增加的步 /
    # diluted RρR with an adaptive step ε; only likelihood-increasing steps are accepted
    eps, cur = 1.0, loglik(j_est)
    for _ in range(max_iter):
        p_now = probs(j_est)
        trial: dict[str, ComplexArray] = {}
        for m in labels:
            ratio = np.where(fvec[m] > 0, fvec[m] / np.maximum(p_now[m], 1e-300), 0.0)
            r = np.einsum("c,cij->ij", ratio, stacks[m]) / n_set
            step = (np.eye(r.shape[0]) + eps * r) / (1.0 + eps)
            trial[m] = step @ j_est[m] @ step.conj().T
        cand = normalize(trial)
        new = loglik(cand)
        if new >= cur:
            gain = new - cur
            j_est, cur = cand, new
            eps = min(eps * 2.0, 1e6)
            if gain < tol:
                break
        else:
            eps *= 0.5
            if eps < 1e-12:
                break
    # 與精確機率的距離 / distance to the exact probabilities
    p_rec, p_true = probs(j_est), probs(truth)
    tvd = max(0.5 * sum(abs(p_rec[m][k] - p_true[m][k]) for m, k in cells) for cells in setting_cells)
    out: dict[str, tuple[ComplexArray, ...]] = {}
    for m in labels:
        j = 0.5 * (j_est[m] + j_est[m].conj().T)
        if m in classical:
            wk, vk = np.linalg.eigh(j.T)
            ks = []
            for lamk, vec in zip(wk, vk.T, strict=True):
                if lamk > 1e-15:
                    k = np.zeros((d_out, n_in), dtype=np.complex128)
                    k[0, :] = math.sqrt(lamk) * vec.conj()
                    ks.append(k)
            out[m] = tuple(ks)
        else:
            out[m] = choi_to_kraus(j, d_out, n_in)
    return out, float(tvd)


def _save_instrument(path: Path, instr: Instrument) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    d_out, d_in = 2**instr.n_qubits_out, 2**instr.n_qubits_in
    arrays: dict[str, Any] = {f"choi_{m}": instr.choi(m) for m in instr.outcomes}
    meta = {
        "n": [instr.n_qubits_in, instr.n_qubits_out, d_out, d_in],
        "outcomes": sorted(instr.outcomes),
        "erasure": sorted(instr.erasure_outcomes),
        "bits": {m: list(b) for m, b in instr.classical_bits.items()},
        "provenance": _provenance_json(instr.provenance),
        "probabilities": {k: dict(v) for k, v in instr.probabilities_by_input.items()},
        "effects": list(instr.effects_included),
        "params": [
            [p.path, p.value_si, p.uncertainty_si, p.source_layer, p.source_ref] for p in instr.params
        ],
        "approximations": [a.to_json() for a in instr.approximations],
        "name": instr.name,
    }
    arrays["meta"] = np.array(json.dumps(meta, sort_keys=True))
    atomic_savez(path, **arrays)


def _load_instrument(path: Path) -> Instrument:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        chois = {m: np.asarray(z[f"choi_{m}"], dtype=np.complex128) for m in meta["outcomes"]}
    nq_in, nq_out, d_out, d_in = meta["n"]
    pv = meta["provenance"]
    prov = Provenance(
        pv["device_hash"], tuple(pv["component_ids"]), pv["control"], pv["fidelity_levels"],
        pv["model_versions"], pv["qcsope_version"], int(pv["seed"]),
    )  # fmt: skip
    steps = tuple(
        ApproximationStep(
            a["from_tier"],
            a["to_tier"],
            a["method"],
            tuple(a["discarded"]),
            a["error_bound"],
            a["justification"],
        )
        for a in meta["approximations"]
    )
    return Instrument(
        nq_in,
        nq_out,
        {m: choi_to_kraus(c, d_out, d_in) for m, c in chois.items()},
        frozenset(meta["erasure"]),
        {m: tuple(b) for m, b in meta["bits"].items()},
        prov,
        meta["probabilities"],
        tuple(meta["effects"]),
        tuple(ResolvedParam(p[0], p[1], p[2], p[3], p[4]) for p in meta["params"]),
        steps,
        meta["name"],
    )


def _load_preparation(path: Path) -> PreparationInstrument:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        rho = np.asarray(z["rho"], dtype=np.complex128)
    if meta.get("kind") != "preparation":
        raise ValueError(f"{path} is not a preparation / 不是製備快取")
    pv = meta["provenance"]
    prov = Provenance(
        pv["device_hash"], tuple(pv["component_ids"]), pv["control"], pv["fidelity_levels"],
        pv["model_versions"], pv["qcsope_version"], int(pv["seed"]),
    )  # fmt: skip
    steps = tuple(
        ApproximationStep(
            a["from_tier"], a["to_tier"], a["method"], tuple(a["discarded"]), a["error_bound"], a["justification"]
        )
        for a in meta["approximations"]
    )  # fmt: skip
    return PreparationInstrument(
        int(meta["n_qubits"]),
        float(meta["herald_prob"]),
        rho,
        float(meta["false_herald_fraction"]),
        prov,
        tuple(tuple(int(x) for x in r) for r in meta["herald_patterns"]),
        float(meta["truncated_weight"]),
        tuple(meta["effects"]),
        tuple(ResolvedParam(q[0], q[1], q[2], q[3], q[4]) for q in meta.get("params", [])),
        steps,
        meta["name"],
    )


# ------------------------------------------------------------------------------------- quality summaries
def preparation_quality(prep: PreparationInstrument) -> tuple[float, float, float]:
    """(預告機率, 假預告比例, 對目標態的保真度) / (herald probability, false-herald fraction, fidelity
    with the primitive's target state). 目標態為標籤語意 / the target is label semantics."""
    prim = P1_PRIMITIVES.get(prep.name)
    target = _target_state(prim.target if prim is not None and prim.target else "ghz", prep.n_qubits)
    return prep.herald_prob, prep.false_herald_fraction, prep.fidelity(target)


def fusion_quality(instr: Instrument) -> tuple[float, float, float]:
    """fusion 的 (成功機率, erasure 機率, 成功時解碼正確的機率)。
    (success probability, erasure probability, probability the decoded Bell label is right given
    success) of a fusion instrument.

    成功與 erasure 機率以最大混合輸入 I/4（GHZ 葉的約化態）計算；正確率以四個 Bell 態輸入的平均計算。
    Success and erasure use the maximally mixed input I/4 (the reduced state of GHZ leaves); the
    correctness averages over the four Bell-state inputs.
    """
    mixed = np.eye(4, dtype=np.complex128) / 4.0
    succ = [m for m in instr.outcomes if m.startswith("success")]
    p_s = sum(instr.probability(m, mixed) for m in succ)
    p_e = sum(instr.probability(m, mixed) for m in instr.erasure_outcomes if m in instr.outcomes)
    right = total = 0.0
    for (xx, zz), b in _BELL.items():
        rho = np.outer(b, b.conj())
        for m in succ:
            p = instr.probability(m, rho)
            total += p
            if tuple(instr.classical_bits.get(m, ())) == (xx, zz):
                right += p
    return float(p_s), float(p_e), float(right / total) if total > 0 else 0.0


def xy_measurement_quality(instr: Instrument, angle: float) -> tuple[float, float]:
    """XY 平面量測的 (erasure 機率, 點擊時的錯誤率)；本徵態 (|0⟩ ± e^{iθ}|1⟩)/√2 為標籤語意。
    (erasure probability, error rate given a click) of an XY-plane measurement; the eigenstates are
    label semantics."""
    err = tot = p_er = 0.0
    for bit, sign in ((0, 1.0), (1, -1.0)):
        v = np.array([1.0, sign * np.exp(1j * angle)], dtype=np.complex128) * _S2
        rho = np.outer(v, v.conj())
        p0, p1 = instr.probability("0", rho), instr.probability("1", rho)
        err += p1 if bit == 0 else p0
        tot += p0 + p1
        p_er += 1.0 - p0 - p1
    return float(p_er / 2.0), float(err / tot) if tot > 0 else 1.0
