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
from qcsope.rng import make_generator

__all__ = [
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
        psi: 以活著的 qubit 為軸的張量（每軸維度 2）/ tensor over live qubits (dimension 2 each).
        labels: 每個軸的全域 qubit id / global qubit id of each axis.
        erased: 被標為 erasure 的 qubit / qubits flagged erased.
    """

    psi: ComplexArray = field(default_factory=lambda: np.ones((), dtype=np.complex128))
    labels: tuple[int, ...] = ()
    erased: frozenset[int] = frozenset()

    @property
    def n_live(self) -> int:
        return len(self.labels)


# ------------------------------------------------------------------------------------- program
@dataclass(frozen=True, slots=True)
class PrepStep:
    """預告資源態製備 / heralded resource-state preparation.

    Attributes:
        key: 製備 instrument 的鍵 / key of the preparation instrument.
        success_prob: 多工後的有效預告機率 1 − (1 − p_h)^M / multiplexed herald probability.
        loss: 每個輸出 qubit 的額外 erasure 機率（開關樹、延遲線）/ extra erasure per output qubit.
    """

    qubits: tuple[int, ...]
    key: str
    success_prob: float
    loss: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class FuseStep:
    """兩 qubit 破壞性 fusion；成功時記錄 (xx, zz) 位元 / destructive two-qubit fusion."""

    qubits: tuple[int, int]
    key: str
    signals: tuple[str, str]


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


InstrumentProvider = Callable[[str, float, Any, int], KrausInstrument]
PrepProvider = Callable[[str, Any], Preparation]
FusionProvider = Callable[[str, Any], KrausInstrument]


@dataclass(frozen=True, slots=True)
class ExecutablePattern:
    """T1 可執行的 MBQC 程式 / an MBQC program T1 can execute.

    Attributes:
        steps: 依序執行的步驟 / steps in execution order.
        n_clbits: 古典位元數 / number of classical bits.
        preparation / fusion / measurement: instrument 提供者（第二個參數為該軌跡的
            ``EnvironmentSample`` 或 None）/ instrument providers (the environment sample of the
            trajectory, or None).
        sample_env: 每條軌跡抽一個環境樣本（None = 名義）/ one environment draw per trajectory.
        independence_assumption: True 時每個基元各自抽環境（i.i.d. 近似，須宣告）/ each primitive
            draws its own environment (i.i.d. approximation, must be declared).
    """

    steps: tuple[PrepStep | FuseStep | MeasStep, ...]
    n_clbits: int
    preparation: PrepProvider
    fusion: FusionProvider
    measurement: InstrumentProvider
    sample_env: Callable[[np.random.Generator], Any] | None = None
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
    records: tuple[Mapping[str, Any], ...] = ()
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


# ------------------------------------------------------------------------------------- engine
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
        self._purif: dict[int, tuple[NDArray[np.float64], ComplexArray]] = {}
        self._stack: dict[int, tuple[Any, list[str], ComplexArray]] = {}

    # -- state management ------------------------------------------------------------------------
    def reset(self) -> None:
        self.state = TrajectoryState()

    def _purification(self, prep: Preparation) -> tuple[NDArray[np.float64], ComplexArray]:
        key = id(prep)
        hit = self._purif.get(key)
        if hit is None:
            rho = np.asarray(prep.state_given_herald, dtype=np.complex128)
            w, v = np.linalg.eigh(0.5 * (rho + rho.conj().T))
            w = np.clip(w.real, 0.0, None)
            keep = w > 1e-14
            w, v = w[keep], v[:, keep]
            hit = (w / w.sum(), v)
            self._purif[key] = hit
        return hit

    def _add(self, qubits: Sequence[int], vec: ComplexArray) -> None:
        st = self.state
        if st.n_live + len(qubits) > self.max_live:
            raise SimulationError(
                "SIM-E003",
                f"活著的 qubit 數 {st.n_live + len(qubits)} 超過 max_live = {self.max_live}",
                f"live qubits {st.n_live + len(qubits)} exceed max_live = {self.max_live}",
                "提高 max_live（記憶體 ∝ 2^n）或改變量測順序",
                "raise max_live (memory ∝ 2^n) or change the measurement order",
            )
        self.state = TrajectoryState(
            np.multiply.outer(st.psi, vec.reshape((2,) * len(qubits))),
            (*st.labels, *(int(q) for q in qubits)),
            st.erased,
        )
        self.peak_live = max(self.peak_live, self.state.n_live)

    def prepare(self, qubits: Sequence[int], instr: Preparation, success_prob: float | None = None) -> int:
        """預告製備；回傳 1（預告且在 codespace）或 0（無預告）。假預告的 qubit 標為 erasure。
        Heralded preparation; returns 1 (herald, in the codespace) or 0 (no herald). Qubits of a false
        herald are flagged erased.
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

    def _contract(self, qubits: Sequence[int], k: ComplexArray) -> ComplexArray:
        st = self.state
        axes = [st.labels.index(int(q)) for q in qubits]
        n = len(qubits)
        kr = np.asarray(k, dtype=np.complex128)
        d_out = kr.shape[0]
        kt = kr.reshape((d_out,) + (2,) * n)
        out = np.tensordot(kt, st.psi, axes=(list(range(1, n + 1)), axes))
        return np.asarray(out, dtype=np.complex128)

    def _stacked(self, instr: KrausInstrument, n: int) -> tuple[list[str], ComplexArray]:
        """把所有 Kraus 列向量堆成一個矩陣（快取）/ stack every Kraus row into one matrix (cached)."""
        hit = self._stack.get(id(instr))
        if hit is not None and hit[0] is instr:
            return hit[1], hit[2]
        labels: list[str] = []
        rows: list[ComplexArray] = []
        for label, ks in instr.outcomes.items():
            for k in ks:
                kr = np.asarray(k, dtype=np.complex128)
                if kr.shape[0] != 1:
                    # 不是 CP／TNI／TP 違規（SIM-E004），而是 T1 不支援的 instrument 形狀 /
                    # not a CP/TNI/TP violation (SIM-E004) but an instrument shape T1 does not support
                    raise ValueError(
                        "T1 只支援破壞性 instrument（輸出 0 個 qubit）/ "
                        "T1 supports destructive instruments only (zero output qubits)"
                    )
                labels.append(label)
                rows.append(kr.reshape(2**n))
        stack = np.array(rows, dtype=np.complex128)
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
        """依 Kraus 機率抽樣並作用（輸出 qubit 數為 0：破壞性）/ sample and apply a destructive instrument.

        ``allow`` 給定時只在允許的結果中抽樣，``Outcome.weight`` 為允許結果的總機率（重要性抽樣，
        對任何輸入態都無偏）。``credit`` 給定時權重改為 ``credit`` 結果的總機率（反事實：把
        ``credit`` 中不被允許的結果當作允許的結果，例如 noise budget 的 ``fusion_failure`` 理想化）。
        With ``allow`` only allowed outcomes are sampled and ``Outcome.weight`` is their total
        probability (importance sampling, unbiased for any input state). With ``credit`` the weight is
        the total probability of the ``credit`` outcomes instead (counterfactual: credited outcomes
        outside ``allow`` count as allowed, e.g. the noise budget's ``fusion_failure`` idealization).
        """
        st = self.state
        if any(int(q) in st.erased for q in qubits):
            for q in qubits:
                self._drop(int(q))
            return Outcome("erased", (), 0.0, True)
        labels, kstack = self._stacked(instr, len(qubits))
        axes = [st.labels.index(int(q)) for q in qubits]
        n = len(qubits)
        rest_shape = tuple(d for i, d in enumerate(st.psi.shape) if i not in axes)
        mat = np.moveaxis(st.psi, axes, list(range(n))).reshape(2**n, -1)
        # 先以約化密度矩陣求各 Kraus 機率，只對抽中的那一列作用（R × 4^n，而非 R × 2^n × rest）/
        # outcome probabilities from the reduced density matrix; only the sampled row is applied
        # (R · 4^n work instead of R · 2^n · rest)
        rho = mat @ mat.conj().T
        probs = np.maximum(np.einsum("ij,ij->i", kstack @ rho, kstack.conj()).real, 0.0)
        total = float(probs.sum())
        weight = 1.0
        mask = probs > 0.0
        if allow is not None:
            ok = np.array([allow(lab) for lab in labels], dtype=bool)
            mass = float(probs[ok & mask].sum())
            if mass <= 0.0:
                for q in qubits:
                    self._drop(int(q))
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
        row = kstack[idx] @ mat
        p = float(np.vdot(row, row).real)
        self.state = TrajectoryState(
            row.reshape(rest_shape) / math.sqrt(p),
            tuple(lab for i, lab in enumerate(st.labels) if i not in axes),
            st.erased,
        )
        erased = label in instr.erasure_outcomes or label == "invalid"
        return Outcome(label, tuple(instr.classical_bits.get(label, ())), prob, erased, weight)

    def _drop(self, q: int) -> None:
        """移除一個 erasure qubit（對其求跡：以 Z 基底抽樣投影）/ remove an erased qubit."""
        st = self.state
        if q not in st.labels:
            return
        i = st.labels.index(q)
        p1 = float(np.sum(np.abs(np.take(st.psi, 1, axis=i)) ** 2))
        b = int(self.rng.random() < p1)
        sl = np.take(st.psi, b, axis=i)
        nrm = math.sqrt(p1 if b else 1.0 - p1)
        self.state = TrajectoryState(
            sl / nrm if nrm > 0 else sl, st.labels[:i] + st.labels[i + 1 :], st.erased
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
            raise SimulationError(
                "SIM-E005",
                "condition_on_fusions 需要 condition_on_heralds=True",
                "condition_on_fusions requires condition_on_heralds=True",
            )
        events: list[tuple[str, float]] = []
        for s in pattern.steps:
            if isinstance(s, PrepStep):
                prep = pattern.preparation(s.key, None)
                events.append(("herald", s.success_prob))
                events.append(("false_herald", 1.0 - float(prep.false_herald_fraction)))
                events.extend(("loss", 1.0 - p) for p in s.loss if p > 0.0)
        aborts: dict[str, int] = {}
        presurvival = 1.0
        log_pre = 0.0
        if condition_on_heralds:
            for _r, p in events:
                presurvival *= p
                log_pre += math.log(p) if p > 0 else -math.inf
            n_sim = int(shots)
        else:
            survive = np.ones(shots, dtype=bool)
            for reason, p in events:
                ok = self.rng.random(shots) < p
                n_fail = int(np.sum(survive & ~ok))
                if n_fail:
                    aborts[reason] = aborts.get(reason, 0) + n_fail
                survive &= ok
            n_sim = int(np.sum(survive))
        counts: dict[str, int] = {}
        log_ws: list[tuple[str, float]] = []
        records: list[dict[str, Any]] = []
        for _ in range(n_sim):
            try:
                bits, rec = self._trajectory(pattern, record, condition_on_fusions, ideal_fusion)
            except _Abort as a:
                aborts[a.reason] = aborts.get(a.reason, 0) + 1
                continue
            key = "".join(str(b) for b in bits)
            counts[key] = counts.get(key, 0) + 1
            if condition_on_fusions:
                log_ws.append((key, float(rec["log_weight"])))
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
        self, pattern: ExecutablePattern, record: bool, conditioned: bool = False, ideal_fusion: bool = False
    ) -> tuple[list[int], dict[str, Any]]:
        self.reset()
        env = pattern.sample_env(self.rng) if pattern.sample_env is not None else None

        def env_for() -> Any:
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

        log_weight = 0.0

        bits = [0] * pattern.n_clbits
        known: set[int] = set()
        rec: dict[str, Any] = {"env": env, "measurements": {}}
        for s in pattern.steps:
            if isinstance(s, PrepStep):
                prep = pattern.preparation(s.key, env_for())
                # 預告與損耗已在 run_pattern 中抽樣；這裡只取 codespace 內的態 / heralds and loss
                # were pre-sampled; take the state given the herald
                w, v = self._purification(prep)
                k = int(self.rng.choice(len(w), p=w)) if len(w) > 1 else 0
                self._add(s.qubits, v[:, k])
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
                        base += th * bits[c]
                    angle = -base if sx else base
                instr = pattern.measurement(s.module, angle, env_for(), s.copy)
                out = self.apply_instrument((s.qubit,), instr, _not_erased(instr) if conditioned else None)
                log_weight += _log(out.weight)
                if out.erased:
                    raise _Abort("measurement_erased")
                raw[s.signal] = out.bits[0]
                if record:
                    rec["measurements"][s.signal] = (s.module, s.copy, angle, instr)
                if s.clbit is not None:
                    b = out.bits[0]
                    for x in s.x_signals:
                        b ^= value(x)
                    bits[s.clbit] = b
                    known.add(s.clbit)
        if record:
            rec["frame"] = PauliFrame(dict(raw))
        rec["log_weight"] = log_weight
        rec["weight"] = math.exp(log_weight)
        return bits, rec


def _log(w: float) -> float:
    return math.log(w) if w > 0 else -math.inf


def _fusion_success(instr: KrausInstrument) -> Callable[[str], bool]:
    erased = instr.erasure_outcomes
    return lambda label: label.startswith("success") and label not in erased


def _not_erased(instr: KrausInstrument) -> Callable[[str], bool]:
    erased = instr.erasure_outcomes
    return lambda label: label not in erased and label != "invalid"
