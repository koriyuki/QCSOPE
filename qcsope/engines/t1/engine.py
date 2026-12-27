"""T1 qubit 軌跡引擎（spec §8.3）/ T1 qubit trajectory engine (spec §8.3).

狀態是「活著的」qubit 的態向量（按需配置、量測後移除）；每條軌跡依 Kraus 機率抽樣。所有作用都是
外部提供的 instrument（由 T0 萃取，§9）：資源態製備、fusion、單光子適應性量測——引擎不含任何閘定義。
The state is a state vector over live qubits (allocated on demand, removed after measurement);
each trajectory samples Kraus branches by probability. Every action is an externally supplied
instrument (T0-extracted, §9): resource-state preparation, fusion, adaptive single-photon
measurement — the engine contains no gate definitions.

分層 / layering：引擎位於 channels 與 compiler 之下，因此以 duck typing 接受 instrument：
The engine sits below channels and the compiler, so instruments are duck-typed:

* 製備 / preparation: ``herald_prob``、``false_herald_fraction``、``state_given_herald``（ρ）。
* instrument：``outcomes``（label → Kraus 元組）、``erasure_outcomes``、``classical_bits``。

混合的資源態以「純化取樣」處理：ρ 的本徵分解，每條軌跡依權重抽一個純態分量。
Mixed resource states use purification sampling: eigendecompose ρ, draw one pure component per
trajectory by weight.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import SimulationError
from qcsope.kernels import kernel
from qcsope.physics.environment import EnvironmentSample
from qcsope.rng import make_generator

__all__ = [
    "AssemblyStep",
    "ExecutablePattern",
    "FuseStep",
    "MeasStep",
    "Outcome",
    "PauliFrame",
    "PrepStep",
    "T1Engine",
    "T1Result",
    "TrajectoryState",
]

ComplexArray = NDArray[np.complex128]


class KrausInstrument(Protocol):
    @property
    def outcomes(self) -> Mapping[str, tuple[ComplexArray, ...]]: ...
    @property
    def erasure_outcomes(self) -> frozenset[str]: ...
    @property
    def classical_bits(self) -> Mapping[str, tuple[int, ...]]: ...


class Preparation(Protocol):
    @property
    def herald_prob(self) -> float: ...
    @property
    def false_herald_fraction(self) -> float: ...
    @property
    def state_given_herald(self) -> ComplexArray: ...


@dataclass(frozen=True, slots=True)
class Outcome:
    """一次 instrument 作用的結果 / outcome of one instrument application."""

    label: str
    bits: tuple[int, ...]
    probability: float
    erased: bool
    #: 條件化抽樣時，允許結果的總機率（重要性權重因子）/ total probability of the allowed outcomes
    #: under conditioned sampling (importance-weight factor); 1 otherwise.
    weight: float = 1.0


@dataclass(frozen=True, slots=True)
class PauliFrame:
    """一條軌跡結束時的古典 signal 記錄（量測原始結果與 fusion 位元；``record=True`` 時放在
    ``records[i]["frame"]``）/ a trajectory's classical signal record at its end."""

    raw: Mapping[str, int] = field(default_factory=dict)

    def get(self, name: str) -> int:
        return self.raw[name]


@dataclass(frozen=True, slots=True)
class TrajectoryState:
    """一條軌跡的量子態（spec §8.3）；每次作用產生新的狀態 / the quantum state of one trajectory;
    every operation produces a new state.

    Attributes:
        psi: complex128[2**n_live]；``labels[0]`` 為最高位元 / ``labels[0]`` is the most significant bit.
        labels: 每個位元的全域 qubit id / global qubit id of each bit.
        erased: 被標為 erasure 的 qubit / qubits flagged erased.
        frame: 到目前為止的古典 X/Z 副產物記錄 / the classical X/Z byproduct record so far.
    """

    psi: ComplexArray = field(default_factory=lambda: np.ones(1, dtype=np.complex128))
    labels: tuple[int, ...] = ()
    erased: frozenset[int] = frozenset()
    frame: PauliFrame = field(default_factory=PauliFrame)

    def __post_init__(self) -> None:
        if self.psi.ndim != 1 or self.psi.shape[0] != 2 ** len(self.labels):
            raise ValueError(
                f"psi 必須是 complex128[2**{len(self.labels)}] / psi must be complex128[2**n_live], "
                f"got shape {self.psi.shape}"
            )

    @property
    def n_live(self) -> int:
        return len(self.labels)

    def tensor(self) -> ComplexArray:
        """以活著的 qubit 為軸的檢視（每軸維度 2）/ view with one axis of dimension 2 per live qubit."""
        return self.psi.reshape((2,) * len(self.labels))


# ------------------------------------------------------------------------------------- program
@dataclass(frozen=True, slots=True)
class PrepStep:
    """預告資源態製備 / heralded resource-state preparation.

    Attributes:
        key: 製備 instrument 的鍵 / key of the preparation instrument.
        success_prob: 多工後的有效預告機率 1 − (1 − p_h)^M（名義環境）/ multiplexed herald
            probability in the nominal environment.
        loss: 每個輸出 qubit 的額外 erasure 機率（開關樹、延遲線）/ extra erasure per output qubit.
        multiplexing: M；> 0 時每條軌跡以該軌跡環境下製備的 p_h 重算 1 − (1 − p_h)^M（§7.16、§9.6），
            0 時一律用 ``success_prob`` / when > 0 each trajectory recomputes 1 − (1 − p_h)^M from the
            preparation in its own environment; 0 always uses ``success_prob``.
    """

    qubits: tuple[int, ...]
    key: str
    success_prob: float
    loss: tuple[float, ...]
    multiplexing: int = 0


@dataclass(frozen=True, slots=True)
class FuseStep:
    """兩 qubit 破壞性 fusion；成功時記錄 (xx, zz) 位元 / destructive two-qubit fusion."""

    qubits: tuple[int, int]
    key: str
    signals: tuple[str, str]


@dataclass(frozen=True, slots=True)
class AssemblyStep:
    """以重試多工的節點組裝（spec §10.5 ``FusionSlot.retries``）：新鮮片段的製備與其間的合併 fusion 為一個
    單位；預告失敗、被 fusion 的光子遺失（預告的 erasure）或任一 fusion 失敗時，丟棄這些片段、以新的片段
    重來，最多 ``retries`` 次，全失敗才中止。
    A node assembly retried by multiplexing: the preparation of fresh pieces and the merge fusions
    between them form one unit; on a failed herald, a lost fused photon (a heralded erasure) or any
    failed fusion the pieces are discarded and fresh ones tried, up to ``retries`` times; the shot aborts
    only when all fail.

    片段中未被 fusion 的光子遺失不會被預告，仍是 shot 層級的事件；假預告亦同 / losses of the pieces'
    un-fused photons are not heralded and stay shot-level events, as do false heralds.
    """

    preps: tuple[PrepStep, ...]
    fusions: tuple[FuseStep, ...]
    retries: int

    @property
    def fused_qubits(self) -> frozenset[int]:
        return frozenset(q for f in self.fusions for q in f.qubits)


@dataclass(frozen=True, slots=True)
class MeasStep:
    """單光子量測 / single-photon measurement.

    ``angle`` 為 XY 平面的基底角；實際角度 = (−1)^{⊕x} angle（Z 依賴只在古典上翻轉結果）。
    ``basis`` 為 ``Z`` 時 ``angle`` 不使用。signal 值 = raw ⊕ z_const ⊕ (⊕ z_signals)。
    ``angle`` is the XY base angle; the applied angle is (−1)^{⊕x} angle (Z-dependencies only flip
    the outcome classically). The signal value is raw ⊕ z_const ⊕ (⊕ z_signals).
    """

    qubit: int
    module: str
    basis: str
    angle: float
    x_signals: tuple[str, ...]
    z_signals: tuple[str, ...]
    z_const: int
    signal: str
    clbit: int | None = None
    copy: int = 0
    #: 古典項 (clbit, θ)：角度 = (−1)^{⊕x}(angle + Σ θ·b_clbit)（PIR feed-forward）/ classical terms.
    c_terms: tuple[tuple[int, float], ...] = ()


class InstrumentProvider(Protocol):
    """量測 instrument：(模組, 角度, 環境樣本, 副本) → instrument / measurement instruments."""

    def __call__(
        self, module: str, angle: float, env: EnvironmentSample | None, copy: int, /
    ) -> KrausInstrument: ...


class PrepProvider(Protocol):
    """製備：(種類, 環境樣本) → preparation / preparations."""

    def __call__(self, kind: str, env: EnvironmentSample | None, /) -> Preparation: ...


class FusionProvider(Protocol):
    """fusion instrument：(種類, 環境樣本) → instrument / fusion instruments."""

    def __call__(self, kind: str, env: EnvironmentSample | None, /) -> KrausInstrument: ...


class EnvSampler(Protocol):
    """每條軌跡的環境樣本 / one environment draw per trajectory."""

    def __call__(self, rng: np.random.Generator, /) -> EnvironmentSample: ...


@dataclass(frozen=True, slots=True)
class TrajectoryRecord:
    """一條被模擬軌跡的紀錄（``record=True``）/ the record of one simulated trajectory.

    Attributes:
        env: 環境樣本（None = 名義）/ the environment draw (None = nominal).
        measurements: signal → (模組, 副本, 角度, instrument) / signal → (module, copy, angle, instrument).
        frame: 結束時的 Pauli frame / the final Pauli frame.
        log_weight: ln w（重要性抽樣）/ ln of the importance weight.
    """

    env: EnvironmentSample | None
    measurements: Mapping[str, tuple[str, int, float, KrausInstrument]]
    frame: PauliFrame | None
    log_weight: float = 0.0

    @property
    def weight(self) -> float:
        return math.exp(self.log_weight)


@dataclass(frozen=True, slots=True)
class ExecutablePattern:
    """T1 可執行的 MBQC 程式 / an MBQC program T1 can execute.

    Attributes:
        steps: 依序執行的步驟 / steps in execution order.
        n_clbits: 古典位元數；``MeasStep.clbit`` ≥ 此數者為內部位元，不出現在計數中 / number of classical
            bits; a ``MeasStep.clbit`` at or above it is an internal bit that never shows in the counts.
        preparation / fusion / measurement: instrument 提供者（第二個參數為該軌跡的
            ``EnvironmentSample`` 或 None）/ instrument providers (the environment sample of the
            trajectory, or None).
        sample_env: 每條軌跡抽一個環境樣本（None = 名義）/ one environment draw per trajectory.
        independence_assumption: True 時每個基元各自抽環境（i.i.d. 近似，須宣告）/ each primitive
            draws its own environment (i.i.d. approximation, must be declared).
    """

    steps: tuple[PrepStep | FuseStep | MeasStep | AssemblyStep, ...]
    n_clbits: int
    preparation: PrepProvider
    fusion: FusionProvider
    measurement: InstrumentProvider
    sample_env: EnvSampler | None = None
    independence_assumption: bool = False
    name: str = "pattern"


@dataclass(frozen=True, slots=True)
class T1Result:
    """T1 執行結果 / T1 run result.

    Attributes:
        counts: 被接受 shot 的位元字串計數（clbit 0 在左）/ counts of accepted shots (clbit 0 first).
        aborts: 預告中止的原因 → 次數 / heralded-abort reasons → counts.
        records: ``record=True`` 時每個被模擬軌跡的環境與 instrument 設定 / per-trajectory records.
        presurvival: 條件化抽樣時，與態無關事件的解析存活機率（否則 1）/ analytic survival probability
            of the state-independent events under conditioned sampling (1 otherwise).
        max_live: 執行中最多同時活著的 qubit 數 / peak number of live qubits.
    """

    counts: Mapping[str, int]
    shots: int
    aborts: Mapping[str, int]
    max_live: int
    records: tuple[TrajectoryRecord, ...] = ()
    presurvival: float = 1.0
    #: 重要性權重（``condition_on_fusions``）：位元字串 → Σw；None 表示每條軌跡權重 1 /
    #: importance weights (``condition_on_fusions``): key → Σw; None means unit weights.
    weights: Mapping[str, float] | None = None
    weight_sq_sum: float = 0.0
    #: 每個位元字串的 Σw²（加權比例的誤差）/ Σw² per key (errors of weighted proportions)
    weights_sq: Mapping[str, float] | None = None
    #: ln(presurvival)；presurvival 在深電路下會下溢為 0，對數值仍正確 / ln of the presurvival, which
    #: stays exact when the float underflows for deep circuits
    log_presurvival: float = 0.0
    #: 權重以 exp(log_weight_scale) 為單位儲存（真實權重 = 儲存值 × e^scale），避免約 2000 個 fusion
    #: 的乘積下溢；比例估計量與單位無關 / weights are stored in units of exp(log_weight_scale) so that
    #: products over ~2000 fusions do not underflow; ratio estimators are unit-free
    log_weight_scale: float = 0.0
    #: 每個基元各自抽環境的 i.i.d. 近似（§7.16 規則 5；須寫入 manifest 與 provenance）/ the per-primitive
    #: i.i.d. environment approximation (recorded in the manifest and provenance).
    independence_assumption: bool = False

    @property
    def accepted(self) -> int:
        return int(sum(self.counts.values()))

    @property
    def conditioned(self) -> bool:
        return self.presurvival < 1.0 or self.weights is not None

    @property
    def weighted(self) -> bool:
        return self.weights is not None

    @property
    def accepted_fraction(self) -> float:
        """被接受的比例（條件化時乘上 presurvival 與平均權重）/ accepted fraction (times the presurvival
        and the mean importance weight when conditioned)."""
        if not self.shots:
            return 0.0
        if self.weights is not None:
            return math.exp(self.log_accepted_fraction())
        return self.presurvival * self.accepted / self.shots

    def log_accepted_fraction(self) -> float:
        """ln(被接受的比例)，接受率小到浮點下溢時仍可用 / ln of the accepted fraction, usable when the
        fraction itself underflows."""
        tot = sum(self.weights.values()) if self.weights is not None else float(self.accepted)
        if not self.shots or tot <= 0:
            return -math.inf
        scale = self.log_weight_scale if self.weights is not None else 0.0
        return self.log_presurvival + scale + math.log(tot / self.shots)

    def accepted_fraction_sigma(self) -> float:
        """標準差（二項，或加權估計的樣本標準差）/ standard error (binomial, or of the weighted mean)."""
        if not self.shots:
            return 0.0
        n = self.shots
        if self.weights is not None:
            mean = sum(self.weights.values()) / n
            var = max(self.weight_sq_sum / n - mean * mean, 0.0)
            if var <= 0:
                return 0.0
            return math.exp(self.log_presurvival + self.log_weight_scale + 0.5 * math.log(var / n))
        q = self.accepted / n
        return self.presurvival * math.sqrt(max(q * (1.0 - q), 1e-300) / n)

    def conditional(self, keys: Iterable[str]) -> tuple[float, float]:
        """P(key ∈ keys | accepted) 與標準差（加權時用比例估計量的 delta 方法）/ the conditional
        probability of a key set and its standard error (delta method for the weighted ratio)."""
        sel = set(keys)
        if self.weights is None:
            n = self.accepted
            if not n:
                return 0.0, 0.0
            k = sum(v for key, v in self.counts.items() if key in sel)
            p = k / n
            return p, math.sqrt(max(p * (1 - p), 1e-300) / n)
        tot = sum(self.weights.values())
        if tot <= 0:
            return 0.0, 0.0
        p = sum(v for key, v in self.weights.items() if key in sel) / tot
        sq = self.weights_sq or {}
        var = sum(((1.0 if key in sel else 0.0) - p) ** 2 * w2 for key, w2 in sq.items()) / (tot * tot)
        return p, math.sqrt(max(var, 0.0))

    def effective_samples(self) -> float:
        """加權估計的有效樣本數 (Σw)²/Σw² / effective sample size of the weighted estimate."""
        if self.weights is None:
            return float(self.accepted)
        tot = sum(self.weights.values())
        return tot * tot / self.weight_sq_sum if self.weight_sq_sum > 0 else 0.0

    @property
    def abort_rate(self) -> float:
        return 1.0 - self.accepted_fraction

    def probabilities(self) -> dict[str, float]:
        """被接受 shot 的條件分布（加權時以權重）/ distribution over accepted shots (weighted if so)."""
        if self.weights is not None:
            tot = sum(self.weights.values())
            return {k: v / tot for k, v in sorted(self.weights.items())} if tot > 0 else {}
        n = self.accepted
        return {k: v / n for k, v in sorted(self.counts.items())} if n else {}


class _Abort(Exception):  # noqa: N818
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class _LazyEnv:
    """記號：軌跡開始時再抽環境 / marker: draw the environment when the trajectory starts."""


_LAZY_ENV = _LazyEnv()


# ------------------------------------------------------------------------------------- engine
#: CP-TNI／TP 檢查的容差（萃取與內插的數值誤差遠小於此）/ tolerance of the CP-TNI / TP check
INSTRUMENT_TOL = 1e-6


def _check_instrument(labels: Sequence[str], stack: ComplexArray) -> None:
    """spec §9.2：每個結果 CP-TNI（effect Σ K†K ≤ I）、所有結果總和 TP（= I），否則 SIM-E004。CP 由 Kraus
    形式保證。Each outcome CP-TNI and the whole instrument TP, else SIM-E004 (CP holds by the Kraus form).
    """
    d_in = stack.shape[2]
    eye = np.eye(d_in)
    total = np.einsum("rji,rjk->ik", stack.conj(), stack)
    tp_err = float(np.max(np.abs(total - eye))) if stack.size else 1.0
    worst, worst_label = 0.0, ""
    for label in dict.fromkeys(labels):
        sel = stack[[i for i, x in enumerate(labels) if x == label]]
        eff = np.einsum("rji,rjk->ik", sel.conj(), sel)
        top = float(np.linalg.eigvalsh(0.5 * (eff + eff.conj().T))[-1])
        if top > worst:
            worst, worst_label = top, label
    if tp_err > INSTRUMENT_TOL or worst > 1.0 + INSTRUMENT_TOL:
        raise SimulationError(
            "SIM-E004",
            f"instrument 違反 CP-TNI／TP（TP 誤差 {tp_err:.3g}，結果 {worst_label!r} 的 effect 最大特徵值 "
            f"{worst:.6g}）",
            f"the instrument violates CP-TNI/TP (TP error {tp_err:.3g}, outcome {worst_label!r} effect max "
            f"eigenvalue {worst:.6g})",
            "使每個結果的 effect E = Σ K†K 的特徵值 ≤ 1，且所有結果的 E 加總為單位矩陣（容許 "
            f"{INSTRUMENT_TOL:g}）；少掉的機率請另設一個損失結果",
            "give every outcome an effect E = Σ K†K with eigenvalues ≤ 1 and make the effects of all "
            f"outcomes sum to the identity (within {INSTRUMENT_TOL:g}); put missing probability into a "
            "loss outcome of its own",
        )


class T1Engine:
    """T1 軌跡引擎 / T1 trajectory engine.

    Args:
        max_live: 同時活著的 qubit 上限；超過時 SIM-E003（不得悄悄截斷）/ live-qubit limit;
            exceeding it raises SIM-E003 (never silently truncating).
        rng: 亂數產生器 / random generator.
    """

    def __init__(self, max_live: int = 24, rng: np.random.Generator | None = None) -> None:
        self.max_live = int(max_live)
        self.rng = rng if rng is not None else make_generator(0)
        self.state = TrajectoryState()
        self.peak_live = 0
        # 鍵為 id(prep)，但值保留 prep 本身並在命中時比對身分：快取持有強參照，id 不會被回收重用 /
        # keyed by id(prep), but the entry keeps prep itself and hits are identity-checked: the cache
        # holds a strong reference, so the id cannot be recycled while cached
        self._purif: dict[int, tuple[Preparation, NDArray[np.float64], ComplexArray]] = {}
        self._stack: dict[int, tuple[Any, list[str], ComplexArray]] = {}
        self._assembly: dict[tuple[int, ...], tuple[tuple[Any, ...], float, float]] = {}

    # -- state management ------------------------------------------------------------------------
    def reset(self) -> None:
        self.state = TrajectoryState()

    def _purification(self, prep: Preparation) -> tuple[NDArray[np.float64], ComplexArray]:
        key = id(prep)
        hit = self._purif.get(key)
        if hit is not None and hit[0] is prep:
            return hit[1], hit[2]
        rho = np.asarray(prep.state_given_herald, dtype=np.complex128)
        w, v = np.linalg.eigh(0.5 * (rho + rho.conj().T))
        w = np.clip(w.real, 0.0, None)
        keep = w > 1e-14
        w, v = w[keep], v[:, keep]
        w = w / w.sum()
        if len(self._purif) > 4096:
            self._purif.clear()
        self._purif[key] = (prep, w, v)
        return w, v

    def _add(self, qubits: Sequence[int], vec: ComplexArray) -> None:
        st = self.state
        new = [int(q) for q in qubits]
        if len(set(new) | set(st.labels)) != len(new) + st.n_live:
            raise ValueError(
                f"qubit id {new} 重複或仍活著（{list(st.labels)}）/ qubit ids {new} repeat or are still live "
                f"({list(st.labels)})"
            )
        if st.n_live + len(qubits) > self.max_live:
            raise SimulationError(
                "SIM-E003",
                f"活著的 qubit 數 {st.n_live + len(qubits)} 超過 max_live = {self.max_live}",
                f"live qubits {st.n_live + len(qubits)} exceed max_live = {self.max_live}",
                "提高 max_live（記憶體 ∝ 2^n）或改變量測順序",
                "raise max_live (memory ∝ 2^n) or change the measurement order",
            )
        self.state = TrajectoryState(
            np.asarray(
                np.kron(st.psi, np.asarray(vec, dtype=np.complex128).reshape(-1)), dtype=np.complex128
            ),
            (*st.labels, *new),
            st.erased - set(new),  # 新的光子沒有 erasure 記錄 / fresh photons carry no erasure flag
            st.frame,
        )
        self.peak_live = max(self.peak_live, self.state.n_live)

    def prepare(self, qubits: Sequence[int], instr: Preparation, success_prob: float | None = None) -> int:
        """預告製備；回傳 1（預告且在 codespace）或 0（無預告）。假預告的 qubit 標為 erasure。
        Heralded preparation; returns 1 (herald, in the codespace) or 0 (no herald). Qubits of a false
        herald are flagged erased.

        Raises:
            ValueError: qubit id 重複，或該 id 仍活著 / a repeated qubit id, or an id that is still live.
        """
        p = float(instr.herald_prob if success_prob is None else success_prob)
        if self.rng.random() >= p:
            return 0
        w, v = self._purification(instr)
        k = int(self.rng.choice(len(w), p=w)) if len(w) > 1 else 0
        self._add(qubits, v[:, k])
        if self.rng.random() < float(instr.false_herald_fraction):
            st = self.state
            self.state = replace(st, erased=st.erased | {int(q) for q in qubits})
        return 1

    def _assembly_success(
        self,
        a: AssemblyStep,
        preps: Sequence[Preparation],
        fusions: Sequence[KrausInstrument],
        ideal_fusion: bool,
    ) -> tuple[float, float]:
        """一次嘗試中所有合併 fusion 都成功的精確機率 Tr[(⊗ρ_片段)(⊗E_fusion)]，E = Σ_成功 K†K；第二個值是計入
        權重的機率（``ideal_fusion`` 時 E 為「未 erasure」）。
        The exact probability that every merge fusion of one attempt succeeds, Tr[(⊗ρ_piece)(⊗E_fusion)]
        with E = Σ_success K†K; the second value is the credited probability (E of "not erased" with
        ``ideal_fusion``)."""
        parts = (*preps, *fusions)
        key = (*(id(x) for x in parts), int(ideal_fusion))
        hit = self._assembly.get(key)
        if hit is not None and all(x is y for x, y in zip(hit[0], parts, strict=True)):
            return hit[1], hit[2]
        pieces = []
        for st, prep in zip(a.preps, preps, strict=True):
            w, v = self._purification(prep)
            pieces.append((st.qubits, np.asarray((v * w) @ v.conj().T, dtype=np.complex128)))

        def probability(rule: Callable[[KrausInstrument], Callable[[str], bool]]) -> float:
            tests = []
            for f, fi in zip(a.fusions, fusions, strict=True):
                labels, k = self._stacked(fi, len(f.qubits))
                ok = np.array([rule(fi)(lab) for lab in labels], dtype=bool)
                tests.append((f.qubits, np.asarray(np.einsum("rji,rjk->ik", k[ok].conj(), k[ok]))))
            return _joint_probability(pieces, tests)

        p_s = probability(_fusion_success)
        p_c = probability(_not_erased) if ideal_fusion else p_s
        if len(self._assembly) > 4096:
            self._assembly.clear()
        self._assembly[key] = (parts, p_s, p_c)
        return p_s, p_c

    def _contract(self, qubits: Sequence[int], k: ComplexArray) -> ComplexArray:
        st = self.state
        axes = [st.labels.index(int(q)) for q in qubits]
        n = len(qubits)
        kr = np.asarray(k, dtype=np.complex128)
        d_out = kr.shape[0]
        kt = kr.reshape((d_out,) + (2,) * n)
        out = np.tensordot(kt, st.tensor(), axes=(list(range(1, n + 1)), axes))
        return np.asarray(out, dtype=np.complex128)

    def _stacked(self, instr: KrausInstrument, n: int) -> tuple[list[str], ComplexArray]:
        """把所有 Kraus 算符堆成 (R, d_out, 2^n)（快取）。d_out = 1 為破壞性；d_out = 2^m（m ≤ n）為
        非破壞性（例如 1→1、2→2），輸出 qubit 沿用前 m 個輸入的 id。
        Stack every Kraus operator into (R, d_out, 2^n) (cached). d_out = 1 is destructive;
        d_out = 2^m (m ≤ n) is non-destructive (e.g. 1→1, 2→2) and the outputs keep the ids of the
        first m inputs."""
        hit = self._stack.get(id(instr))
        if hit is not None and hit[0] is instr:
            return hit[1], hit[2]
        labels: list[str] = []
        mats: list[ComplexArray] = []
        d_out: int | None = None
        for label, ks in instr.outcomes.items():
            for k in ks:
                kr = np.asarray(k, dtype=np.complex128)
                kr = kr.reshape(kr.shape[0], -1)
                m = round(math.log2(kr.shape[0]))
                if kr.shape[1] != 2**n or 2**m != kr.shape[0] or m > n or d_out not in (None, kr.shape[0]):
                    raise ValueError(
                        f"Kraus 形狀 {kr.shape} 不符 {n} 個輸入 qubit（需 (2^m, 2^n)、m ≤ n、各結果一致）/ "
                        f"Kraus shape {kr.shape} does not fit {n} input qubits (need (2^m, 2^n), m ≤ n, "
                        "the same for every outcome)"
                    )
                d_out = kr.shape[0]
                labels.append(label)
                mats.append(kr)
        stack = np.array(mats, dtype=np.complex128)
        _check_instrument(labels, stack)
        if len(self._stack) > 4096:
            self._stack.clear()
        self._stack[id(instr)] = (instr, labels, stack)
        return labels, stack

    def apply_instrument(
        self,
        qubits: Sequence[int],
        instr: KrausInstrument,
        allow: Callable[[str], bool] | None = None,
        credit: Callable[[str], bool] | None = None,
    ) -> Outcome:
        """依 Kraus 機率抽樣並作用 / sample and apply an instrument.

        破壞性 instrument（Kraus (1, 2^n)）移除輸入 qubit；非破壞性（Kraus (2^m, 2^n)）把結果態放回
        前 m 個 qubit id（1→1、2→2 留在原位置，其餘排在活著的 qubit 最後）。erasure 結果的輸出 qubit 標為
        erased。1 個 qubit 的破壞性量測與 1→1、2→2 經由狀態向量 kernel（spec §8.6）。
        A destructive instrument (Kraus (1, 2^n)) removes its inputs; a non-destructive one
        (Kraus (2^m, 2^n)) puts the post-measurement state back on the first m qubit ids (in place for
        1→1 and 2→2, otherwise appended after the other live qubits). Output qubits of an erasure
        outcome are flagged erased. Single-qubit destructive readouts and 1→1 / 2→2 instruments go
        through the state-vector kernels (spec §8.6).

        任一輸入 qubit 已 erasure 時結果為 ``"erased"``：輸入全部移除，輸出 qubit（破壞性時沒有）都標為
        erased，之後對它們的操作也得到 ``"erased"``；被消耗的 qubit 不再有記錄。
        With an erased input the outcome is ``"erased"``: every input is removed and the output qubits
        (none if destructive) are all flagged erased, so later operations on them also return
        ``"erased"``; consumed qubits keep no flag.

        ``allow`` 給定時只在允許的結果中抽樣，``Outcome.weight`` 為允許結果的總機率（重要性抽樣，
        對任何輸入態都無偏）。``credit`` 給定時權重改為 ``credit`` 結果的總機率（反事實：把
        ``credit`` 中不被允許的結果當作允許的結果，例如 noise budget 的 ``fusion_failure`` 理想化）。
        With ``allow`` only allowed outcomes are sampled and ``Outcome.weight`` is their total
        probability (importance sampling, unbiased for any input state). With ``credit`` the weight is
        the total probability of the ``credit`` outcomes instead (counterfactual: credited outcomes
        outside ``allow`` count as allowed, e.g. the noise budget's ``fusion_failure`` idealization).
        """
        labels, kstack = self._stacked(instr, len(qubits))
        st = self.state
        if any(int(q) in st.erased for q in qubits):
            self._lose(qubits, kstack.shape[1])
            return Outcome("erased", (), 0.0, True)
        axes = [st.labels.index(int(q)) for q in qubits]
        n = len(qubits)
        mat = np.moveaxis(st.tensor(), axes, list(range(n))).reshape(2**n, -1)
        # 先以約化密度矩陣求各 Kraus 機率，只對抽中的那一個作用（R × d_out × 4^n，而非作用在整個態）/
        # outcome probabilities from the reduced density matrix; only the sampled operator is applied
        # 不用 BLAS：OpenBLAS 的 zgemm 在部分 CPU（Windows 上的 EPYC 9V74）對相同輸入偶爾差最後一位，續跑與多
        # worker 就不再位元相同（spec §12.2）/ not BLAS: on some CPUs (EPYC 9V74 on Windows) OpenBLAS's zgemm now
        # and then differs in the last bit for the same input, so resumed and multi-worker runs were not
        # bit-identical (spec §12.2)
        rho = np.einsum("ik,jk->ij", mat, mat.conj())
        probs = np.maximum(np.einsum("rij,jk,rik->r", kstack, rho, kstack.conj()).real, 0.0)
        total = float(probs.sum())
        weight = 1.0
        mask = probs > 0.0
        if allow is not None:
            ok = np.array([allow(lab) for lab in labels], dtype=bool)
            mass = float(probs[ok & mask].sum())
            if mass <= 0.0:
                self._lose(qubits, kstack.shape[1])
                return Outcome("none_allowed", (), 0.0, True, 0.0)
            weight = mass / total
            if credit is not None:
                cr = np.array([credit(lab) for lab in labels], dtype=bool)
                weight = float(probs[cr & (probs > 0.0)].sum()) / total
            mask &= ok
            total = mass
        ps = np.where(mask, probs, 0.0)
        idx = int(self.rng.choice(len(ps), p=ps / total))
        label = labels[idx]
        p = float(probs[idx])
        prob = float(sum(ps[j] for j in range(len(ps)) if labels[j] == label)) / total
        k_sel = kstack[idx]
        d_out = k_sel.shape[0]
        n_out = round(math.log2(d_out))
        outs = tuple(int(q) for q in qubits[:n_out])
        erased = label in instr.erasure_outcomes or label == "invalid"
        new_erased = st.erased | frozenset(outs) if erased else st.erased
        if n == 1 and d_out == 1:
            # 破壞性單光子量測：秩 1 的 |0⟩⟨k| 經 sv_measure_project 移除 qubit（spec §8.6）/ destructive
            # single-photon readout: the rank-1 |0⟩⟨k| removes the qubit via sv_measure_project
            k2 = np.zeros((2, 2), dtype=np.complex128)
            k2[0] = k_sel[0]
            rest, _p = kernel("sv_measure_project")(st.psi, axes[0], k2)
            # kernel 回傳 w·ψ，w = u†K 帶有 u 的相位；乘回去使後態 = Kψ/‖Kψ‖ / the kernel's w = u†K carries
            # u's phase; restore it so the post-state equals Kψ/‖Kψ‖
            kc = k_sel[0, 0] if abs(k_sel[0, 0]) >= abs(k_sel[0, 1]) else k_sel[0, 1]
            self.state = TrajectoryState(
                np.asarray(rest, dtype=np.complex128) * (kc / abs(kc)),
                tuple(lab for i, lab in enumerate(st.labels) if i not in axes),
                new_erased,
                st.frame,
            )
        elif (n, d_out) in ((1, 2), (2, 4)):
            # 非破壞性 1→1、2→2：sv_apply_1q / sv_apply_2q 原地作用，qubit 保持原位置 / non-destructive
            # 1→1 and 2→2 act in place via the state-vector kernels; the qubits keep their positions
            kk = np.ascontiguousarray(k_sel, dtype=np.complex128)
            if n == 1:
                out = kernel("sv_apply_1q")(st.psi, axes[0], kk)
            else:
                out = kernel("sv_apply_2q")(st.psi, axes[0], axes[1], kk)
            out = np.asarray(out, dtype=np.complex128)
            p = float(np.vdot(out, out).real)
            self.state = TrajectoryState(out / math.sqrt(p), st.labels, new_erased, st.frame)
        else:
            post = k_sel @ mat  # (d_out, rest)
            p = float(np.vdot(post, post).real)
            rest_labels = tuple(lab for i, lab in enumerate(st.labels) if i not in axes)
            self.state = TrajectoryState(
                np.asarray(np.ascontiguousarray(post.T).reshape(-1) / math.sqrt(p), dtype=np.complex128),
                (*rest_labels, *outs),
                new_erased,
                st.frame,
            )
        return Outcome(label, tuple(instr.classical_bits.get(label, ())), prob, erased, weight)

    def _lose(self, qubits: Sequence[int], d_out: int) -> None:
        """移除 instrument 的全部輸入，並把它的輸出 qubit（前 log2(d_out) 個 id）標為 erased / remove every
        input of an instrument and flag its output qubits (the first log2(d_out) ids) erased."""
        ids = [int(q) for q in qubits]
        for q in ids:
            self._drop(q)
        outs = ids[: round(math.log2(d_out))]
        self.state = replace(self.state, erased=(self.state.erased - set(ids)) | set(outs))

    def _drop(self, q: int) -> None:
        """移除一個 erasure qubit（對其求跡：以 Z 基底抽樣投影）/ remove an erased qubit."""
        st = self.state
        if q not in st.labels:
            return
        i = st.labels.index(q)
        t = st.tensor()
        p1 = float(np.sum(np.abs(np.take(t, 1, axis=i)) ** 2))
        b = int(self.rng.random() < p1)
        proj = np.zeros((2, 2), dtype=np.complex128)
        proj[b, b] = 1.0
        rest, _p = kernel("sv_measure_project")(st.psi, i, proj)  # 正規化的剩餘態 / normalized rest
        self.state = TrajectoryState(
            np.asarray(rest, dtype=np.complex128),
            st.labels[:i] + st.labels[i + 1 :],
            st.erased,
            st.frame,
        )

    def measure(self, qubit: int, instr: KrausInstrument, frame_adjusted_setting: float) -> Outcome:
        """單光子量測（instrument 已依 frame 調整後的設定萃取）/ single-photon measurement with an
        instrument extracted at the frame-adjusted setting."""
        del frame_adjusted_setting  # 設定已含在 instrument 中 / already part of the instrument
        return self.apply_instrument((qubit,), instr)

    # -- pattern execution ------------------------------------------------------------------------
    def run_pattern(
        self,
        pattern: ExecutablePattern,
        shots: int,
        *,
        record: bool = False,
        condition_on_heralds: bool = False,
        condition_on_fusions: bool = False,
        ideal_fusion: bool = False,
    ) -> T1Result:
        """執行 shots 條軌跡 / run ``shots`` trajectories.

        與量子態無關的事件（多工預告、假預告、開關與延遲損耗）先以向量化抽樣，只模擬存活的軌跡——
        統計上完全相同。``condition_on_heralds=True`` 時改為條件化：所有軌跡都假設這些事件成功，
        其機率以解析值 ``presurvival`` 記錄（變異數縮減；被接受比例 = presurvival × 條件接受比例）。
        State-independent events (multiplexed heralds, false heralds, switch and delay loss) are
        pre-sampled in vectorized form and only survivors are simulated, which is statistically
        identical. With ``condition_on_heralds=True`` every trajectory is conditioned on those events
        and their probability is recorded analytically as ``presurvival`` (variance reduction).

        ``condition_on_fusions=True``（需搭配 ``condition_on_heralds``）另外只抽樣 fusion 成功與量測未被
        erasure 的分支，每條軌跡帶重要性權重 w = Π P(允許結果)；被接受比例 = presurvival × 平均 w，
        條件分布以 w 加權。對任何輸入態都無偏，用於成功率極小（例如 10⁻²⁰）的深電路。
        ``condition_on_fusions=True`` (with ``condition_on_heralds``) additionally samples only fusion
        successes and non-erased measurements, giving each trajectory an importance weight
        w = Π P(allowed); accepted fraction = presurvival × mean w and the conditional distribution is
        w-weighted. Unbiased for any input state; meant for deep circuits with tiny success rates.

        重試的組裝：每次嘗試的成功機率 Q 是對片段的完整（混合）態精確算出的，權重為
        [1 − (1 − Q)^R]·w/E[w]，w 是這條軌跡抽到的純態分量的成功機率 / a retried assembly: the success
        probability Q of one attempt is computed exactly from the pieces' full (mixed) states and the
        weight is [1 − (1 − Q)^R]·w/E[w], with w the success probability of the pure components this
        trajectory drew.

        ``ideal_fusion=True``（需搭配 ``condition_on_fusions``）是 noise budget ``fusion_failure`` 群組
        （spec §17，固有失敗）的反事實：fusion 權重改為「未 erasure」的機率，即把線性光學 Bell 量測的
        固有失敗當作成功；損耗、雜訊與輸出狀態的模型不變。``ideal_fusion=True`` (with
        ``condition_on_fusions``) is the counterfactual of the noise budget's ``fusion_failure`` group
        (spec §17, intrinsic failure): the fusion weight becomes the probability of "not erased", i.e.
        the intrinsic failure of the linear-optics Bell measurement counts as success; the loss, noise
        and output-state models are unchanged.
        """
        if ideal_fusion and not condition_on_fusions:
            raise ValueError(
                "ideal_fusion 需要 condition_on_fusions=True / ideal_fusion requires condition_on_fusions=True"
            )
        if condition_on_fusions and not condition_on_heralds:
            # 參數誤用，不是模擬失敗（§27.B 沒有對應錯誤碼）/ argument misuse, not a simulation failure
            raise ValueError(
                "condition_on_fusions 需要 condition_on_heralds=True / "
                "condition_on_fusions requires condition_on_heralds=True"
            )
        # 每條軌跡的環境先抽好：與態無關的事件（預告、假預告）也在該環境下計算（§7.16、§9.6）/
        # one environment per trajectory, drawn first, so the state-independent events (heralds,
        # false heralds) are evaluated in that trajectory's environment too
        prep_steps = [st for st in pattern.steps if isinstance(st, PrepStep)]
        assemblies = [st for st in pattern.steps if isinstance(st, AssemblyStep)]
        env_dependent = pattern.sample_env is not None and any(
            st.multiplexing > 0 for st in (*prep_steps, *(p for a in assemblies for p in a.preps))
        )
        # 預告與環境無關時，環境在軌跡開始時才抽（只為存活的軌跡，與先前的亂數序列相同）/ when the
        # heralds do not depend on the environment it is drawn at the start of each surviving trajectory
        envs: list[Any] = (
            [pattern.sample_env(self.rng) for _ in range(shots)]
            if env_dependent and pattern.sample_env is not None
            else [_LAZY_ENV if pattern.sample_env is not None else None] * int(shots)
        )

        def events_for(env: Any) -> list[tuple[str, float]]:
            ev: list[tuple[str, float]] = []
            for st in prep_steps:
                prep = pattern.preparation(st.key, env)
                p_h = st.success_prob
                if st.multiplexing > 0 and env is not None:
                    p_h = 1.0 - (1.0 - float(prep.herald_prob)) ** st.multiplexing
                ev.append(("herald", p_h))
                ev.append(("false_herald", 1.0 - float(prep.false_herald_fraction)))
                ev.extend(("loss", 1.0 - p) for p in st.loss if p > 0.0)
            # 組裝內：預告與被 fusion 光子的遺失在軌跡中隨重試抽樣 / inside assemblies the heralds and the
            # fused photons' losses are drawn in the trajectory, with the retries
            for a in assemblies:
                fused = a.fused_qubits
                for st in a.preps:
                    prep = pattern.preparation(st.key, env)
                    ev.append(("false_herald", 1.0 - float(prep.false_herald_fraction)))
                    ev.extend(
                        ("loss", 1.0 - p)
                        for q, p in zip(st.qubits, st.loss, strict=True)
                        if p > 0.0 and q not in fused
                    )
            return ev

        nominal = events_for(None)
        aborts: dict[str, int] = {}
        presurvival = 1.0
        log_pre = 0.0
        # 條件化時每條軌跡的存活機率 s_i 以「稀疏化」（以 s_i / max s 接受）或權重 ln(s_i / max s) 帶入，
        # presurvival = max s，使被接受比例仍等於 E[s] × 條件接受比例 / under conditioning the per-
        # trajectory survival s_i enters by thinning (accept with s_i / max s) or as the weight
        # ln(s_i / max s), with presurvival = max s, so the accepted fraction stays E[s] × conditional
        log_thin: list[float] = [0.0] * int(shots)
        if condition_on_heralds:
            if env_dependent:
                logs = []
                for env in envs:
                    ls = sum(math.log(p) if p > 0 else -math.inf for _r, p in events_for(env))
                    logs.append(ls)
                top = max(logs, default=0.0)
                log_pre = top
                presurvival = math.exp(top)
                if not math.isfinite(top):
                    # 沒有任何軌跡能被預告：全部中止，不讓 −inf − (−inf) = NaN 進入權重 / no trajectory
                    # can be heralded: all abort, instead of NaN (−inf − −inf) entering the weights
                    aborts["herald_environment"] = len(envs)
                    envs = []
                    logs = []
                    presurvival = 0.0
                log_thin = [ls - top for ls in logs]
                if not condition_on_fusions:
                    keep = [self.rng.random() < math.exp(lt) for lt in log_thin]
                    n_thin = int(len(keep) - sum(keep))
                    if n_thin:
                        aborts["herald_environment"] = n_thin
                    envs = [e for e, k in zip(envs, keep, strict=True) if k]
                    log_thin = [0.0] * len(envs)
            else:
                for _r, p in nominal:
                    presurvival *= p
                    log_pre += math.log(p) if p > 0 else -math.inf
        else:
            survive = np.ones(shots, dtype=bool)
            if env_dependent:
                for i, env in enumerate(envs):
                    for reason, p in events_for(env):
                        if self.rng.random() >= p:
                            aborts[reason] = aborts.get(reason, 0) + 1
                            survive[i] = False
                            break
            else:
                for reason, p in nominal:
                    ok = self.rng.random(shots) < p
                    n_fail = int(np.sum(survive & ~ok))
                    if n_fail:
                        aborts[reason] = aborts.get(reason, 0) + n_fail
                    survive &= ok
            envs = [e for e, k in zip(envs, survive, strict=True) if k]
            log_thin = [0.0] * len(envs)
        counts: dict[str, int] = {}
        log_ws: list[tuple[str, float]] = []
        records: list[TrajectoryRecord] = []
        for env, lt in zip(envs, log_thin, strict=True):
            try:
                bits, rec = self._trajectory(pattern, record, condition_on_fusions, ideal_fusion, env, lt)
            except _Abort as a:
                aborts[a.reason] = aborts.get(a.reason, 0) + 1
                continue
            key = "".join(str(b) for b in bits)
            counts[key] = counts.get(key, 0) + 1
            if condition_on_fusions:
                log_ws.append((key, rec.log_weight))
            if record:
                records.append(rec)
        # 權重以最大的 ln w 為單位 / weights in units of the largest ln w
        scale = max((lw for _k, lw in log_ws), default=0.0)
        if not math.isfinite(scale):
            scale = 0.0
        weights: dict[str, float] = {}
        weights_sq: dict[str, float] = {}
        w2 = 0.0
        for key, lw in log_ws:
            w = math.exp(lw - scale)
            weights[key] = weights.get(key, 0.0) + w
            weights_sq[key] = weights_sq.get(key, 0.0) + w * w
            w2 += w * w
        return T1Result(
            dict(sorted(counts.items())), int(shots), aborts, self.peak_live, tuple(records), presurvival,
            dict(sorted(weights.items())) if condition_on_fusions else None, w2,
            dict(sorted(weights_sq.items())) if condition_on_fusions else None,
            log_pre, scale if condition_on_fusions else 0.0, pattern.independence_assumption,
        )  # fmt: skip

    def _trajectory(
        self,
        pattern: ExecutablePattern,
        record: bool,
        conditioned: bool = False,
        ideal_fusion: bool = False,
        env_in: EnvironmentSample | _LazyEnv | None = None,
        log_weight0: float = 0.0,
    ) -> tuple[list[int], TrajectoryRecord]:
        self.reset()
        env: EnvironmentSample | None
        if isinstance(env_in, _LazyEnv):
            env = pattern.sample_env(self.rng) if pattern.sample_env is not None else None
        else:
            env = env_in

        def env_for() -> EnvironmentSample | None:
            if pattern.independence_assumption and pattern.sample_env is not None:
                return pattern.sample_env(self.rng)
            return env

        raw: dict[str, int] = {}  # 這條軌跡的 Pauli frame（signal）/ this trajectory's frame signals
        steps_by_signal: dict[str, MeasStep] = {s.signal: s for s in pattern.steps if isinstance(s, MeasStep)}

        resolved: dict[str, int] = {}

        def value(name: str) -> int:
            hit = resolved.get(name)
            if hit is not None:
                return hit
            if name not in raw:
                raise AssertionError(f"signal {name} not yet available / signal 尚未取得")
            s = steps_by_signal.get(name)
            v = raw[name]
            if s is not None and s.basis != "Z":
                v ^= s.z_const
                for z in s.z_signals:
                    v ^= value(z)
            resolved[name] = v
            return v

        log_weight = log_weight0

        def note_frame() -> None:
            self.state = replace(self.state, frame=PauliFrame(dict(raw)))

        # ≥ n_clbits 的是內部位元（同一 clbit 之後又被改寫），只供條件讀取 / bits ≥ n_clbits are internal
        # (their clbit is overwritten later) and only feed classical conditions
        bits = [0] * pattern.n_clbits
        inner: dict[int, int] = {}
        known: set[int] = set()
        measurements: dict[str, tuple[str, int, float, KrausInstrument]] = {}

        def assemble(a: AssemblyStep) -> float:
            """執行一個組裝；回傳加到 ln w 的量 / run one assembly; returns its ln-weight term."""
            fused = a.fused_qubits
            preps = [(st, pattern.preparation(st.key, env_for())) for st in a.preps]
            q_pre = 1.0  # 預告 × 被 fusion 光子存活 / heralds × fused photons surviving
            for st, prep in preps:
                p_h = st.success_prob
                if st.multiplexing > 0 and env is not None:
                    p_h = 1.0 - (1.0 - float(prep.herald_prob)) ** st.multiplexing
                q_pre *= p_h
                for q, loss in zip(st.qubits, st.loss, strict=True):
                    if q in fused:
                        q_pre *= 1.0 - loss

            def make_pieces() -> None:
                for st, prep in preps:
                    w, v = self._purification(prep)
                    k = int(self.rng.choice(len(w), p=w)) if len(w) > 1 else 0
                    self._add(st.qubits, v[:, k])

            def discard() -> None:
                for st, _prep in preps:
                    for q in st.qubits:
                        self._drop(q)
                cur = self.state
                self.state = replace(cur, erased=cur.erased - {q for st, _ in preps for q in st.qubits})

            if conditioned:
                # 以成功為條件。1 − (1 − Q)^R 對 w 不是線性：Q 必須用 w 對所有純態分量的平均（單次嘗試的
                # 真實成功機率），不能用抽到的分量；分量的條件分布則由 w/E[w] 給出 / conditioned on
                # success. 1 − (1 − Q)^R is not linear in w, so Q needs w averaged over all pure components
                # (the true success of one attempt), not the drawn one; w/E[w] gives the components their
                # conditional distribution
                n_try = max(1, a.retries)
                # 每次嘗試有自己的環境時，逐次計算並抽出成功的是哪一次 / when each attempt has its own
                # environment, evaluate them all and draw which one succeeds
                n_env = n_try if pattern.independence_assumption and pattern.sample_env is not None else 1
                tries = []
                for _ in range(n_env):
                    fis = [pattern.fusion(f.key, env_for()) for f in a.fusions]
                    tries.append(
                        (fis, *self._assembly_success(a, [p for _st, p in preps], fis, ideal_fusion))
                    )
                if n_env == 1:
                    fis, p_s, p_c = tries[0]
                    p_any = assembly_probability(q_pre * p_c, n_try)
                else:
                    log_fail, first = 0.0, []  # P(前面都失敗)·P(這次成功) / P(all before fail)·P(this one)
                    for _f, _s, c in tries:
                        p_one = min(q_pre * c, 1.0)
                        first.append(math.exp(log_fail) * p_one)
                        log_fail += math.log1p(-p_one) if p_one < 1.0 else -math.inf
                    p_any = sum(first)
                    if p_any > 0.0:
                        chosen = int(self.rng.choice(n_env, p=np.array(first) / p_any))
                        fis, p_s, p_c = tries[chosen]
                if p_any <= 0.0 or p_s <= 0.0:
                    raise _Abort("fusion_failed")
                make_pieces()
                w_f = 1.0
                for f, fi in zip(a.fusions, fis, strict=True):
                    out = self.apply_instrument(f.qubits, fi, _fusion_success(fi))
                    if out.erased:  # 抽到的分量不可能成功：權重 0 / the drawn component cannot succeed
                        raise _Abort("fusion_failed")
                    w_f *= out.weight
                    raw[f.signals[0]], raw[f.signals[1]] = out.bits[0], out.bits[1]
                note_frame()
                return _log(p_any) + _log(w_f) - _log(p_s)
            for _attempt in range(max(1, a.retries)):
                if self.rng.random() >= q_pre:
                    continue  # 預告失敗或被 fusion 的光子遺失（預告的）/ heralded failure
                make_pieces()
                ok = True
                for f in a.fusions:
                    fi = pattern.fusion(f.key, env_for())
                    out = self.apply_instrument(f.qubits, fi, None, _not_erased(fi) if ideal_fusion else None)
                    if out.erased or not out.label.startswith("success"):
                        ok = False
                        break
                    raw[f.signals[0]], raw[f.signals[1]] = out.bits[0], out.bits[1]
                if ok:
                    note_frame()
                    return 0.0
                discard()
            raise _Abort("fusion_failed")

        for s in pattern.steps:
            if isinstance(s, PrepStep):
                prep = pattern.preparation(s.key, env_for())
                # 預告與損耗已在 run_pattern 中抽樣；這裡只取 codespace 內的態 / heralds and loss
                # were pre-sampled; take the state given the herald
                w, v = self._purification(prep)
                k = int(self.rng.choice(len(w), p=w)) if len(w) > 1 else 0
                self._add(s.qubits, v[:, k])
            elif isinstance(s, AssemblyStep):
                log_weight += assemble(s)
            elif isinstance(s, FuseStep):
                fi = pattern.fusion(s.key, env_for())
                out = self.apply_instrument(
                    s.qubits,
                    fi,
                    _fusion_success(fi) if conditioned else None,
                    _not_erased(fi) if ideal_fusion else None,
                )
                log_weight += _log(out.weight)
                if out.erased:
                    raise _Abort("fusion_erased")
                if not out.label.startswith("success"):
                    raise _Abort("fusion_failed")
                raw[s.signals[0]], raw[s.signals[1]] = out.bits[0], out.bits[1]
                note_frame()
            else:
                if s.basis == "Z":
                    angle = 0.0
                else:
                    sx = 0
                    for x in s.x_signals:
                        sx ^= value(x)
                    base = s.angle
                    for c, th in s.c_terms:
                        if c not in known:
                            raise AssertionError(f"clbit {c} not yet measured / clbit 尚未量測")
                        base += th * (bits[c] if c < len(bits) else inner[c])
                    angle = -base if sx else base
                instr = pattern.measurement(s.module, angle, env_for(), s.copy)
                out = self.apply_instrument((s.qubit,), instr, _not_erased(instr) if conditioned else None)
                log_weight += _log(out.weight)
                if out.erased:
                    raise _Abort("measurement_erased")
                raw[s.signal] = out.bits[0]
                note_frame()
                if record:
                    measurements[s.signal] = (s.module, s.copy, angle, instr)
                if s.clbit is not None:
                    if s.basis == "Z":
                        b = out.bits[0]
                        for x in s.x_signals:
                            b ^= value(x)
                    else:  # X 量測的輸出：Z frame 與副產物翻轉 / X-measured output: Z frame flips
                        b = value(s.signal)
                    if s.clbit < len(bits):
                        bits[s.clbit] = b
                    else:
                        inner[s.clbit] = b
                    known.add(s.clbit)
        return bits, TrajectoryRecord(env, measurements, self.state.frame if record else None, log_weight)


def _joint_probability(
    pieces: Sequence[tuple[Sequence[int], ComplexArray]], tests: Sequence[tuple[Sequence[int], ComplexArray]]
) -> float:
    """Tr[(⊗ρ)(⊗E)]：片段 ρ 互相獨立，每個 E 作用在不同的 qubit 上。片段在第一次用到時才併入，沒有被作用的
    qubit 先求跡，所以只需同時保留少數 qubit。
    Tr[(⊗ρ)(⊗E)] for independent pieces ρ and effects E on disjoint qubits. A piece joins when it is first
    needed and qubits no effect acts on are traced out, so only a few qubits are held at a time."""
    tested = {int(q) for qs, _e in tests for q in qs}
    waiting: list[tuple[list[int], ComplexArray]] = []
    for qs, rho in pieces:
        ids = [int(q) for q in qs]
        t = np.asarray(rho, dtype=np.complex128).reshape((2,) * (2 * len(ids)))
        for i in reversed(range(len(ids))):
            if ids[i] not in tested:
                t = np.asarray(np.trace(t, axis1=i, axis2=i + len(ids)))
                ids.pop(i)
        waiting.append((ids, t))
    live: list[int] = []
    cur: ComplexArray = np.ones((), dtype=np.complex128)
    for qs, effect in tests:
        for q in map(int, qs):
            if q in live:
                continue
            j = next((j for j, (ids, _t) in enumerate(waiting) if q in ids), None)
            if j is None:
                raise ValueError(
                    f"組裝的 fusion 作用在片段以外的 qubit {q} / assembly fusion on foreign qubit {q}"
                )
            ids, t = waiting.pop(j)
            n, m = len(live), len(ids)
            cur = np.asarray(np.tensordot(cur, t, axes=0))  # (ket, bra, ket', bra') → (ket, ket', bra, bra')
            cur = np.moveaxis(cur, list(range(2 * n, 2 * n + m)), list(range(n, n + m)))
            live += ids
        n, k = len(live), len(qs)
        at = [live.index(int(q)) for q in qs]
        e = np.asarray(effect, dtype=np.complex128).reshape((2,) * (2 * k))
        cur = np.asarray(np.tensordot(e, cur, axes=(list(range(2 * k)), [*(n + i for i in at), *at])))
        live = [q for i, q in enumerate(live) if i not in at]
    return float(min(max(cur.real.item(), 0.0), 1.0))


def assembly_probability(q: float, retries: int) -> float:
    """R 次獨立嘗試至少一次成功 / at least one success in R independent attempts."""
    if q >= 1.0:
        return 1.0
    if q <= 0.0:
        return 0.0
    return float(-math.expm1(max(1, retries) * math.log1p(-q)))


def _log(w: float) -> float:
    return math.log(w) if w > 0 else -math.inf


def _fusion_success(instr: KrausInstrument) -> Callable[[str], bool]:
    erased = instr.erasure_outcomes
    return lambda label: label.startswith("success") and label not in erased


def _not_erased(instr: KrausInstrument) -> Callable[[str], bool]:
    erased = instr.erasure_outcomes
    return lambda label: label not in erased and label != "invalid"
