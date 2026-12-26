"""Shor 分解 15（spec §16.2，CP10）。

Shor factoring of 15 (spec §16.2, CP10).

三種變體 / three variants:

* ``textbook``：n_count 個計數 qubit + 4 個工作 qubit；受控模乘 C-U^{2^k} 由可逆合成（TBS）產生，
  只用排列 y ↦ a^{2^k}·y mod N（不需要週期）；最後是相干的逆 QFT。
  Counting + 4 work qubits; controlled modular multiplication from reversible synthesis of the
  permutation alone (no period); coherent inverse QFT at the end.
* ``iterative``（預設）：Kitaev 迭代相位估計／半古典 QFT（Griffiths & Niu 1996）。共 5 個 qubit：
  1 個控制 qubit（qubit 0）每輪量測後 ``reset`` 重用（光量子硬體上即新光子）+ 4 個工作 qubit；量測後的
  相位修正是**古典控制**的 ``rz_if``，由 PIR 的 feed-forward 規則執行。
  Kitaev iterative phase estimation / semiclassical QFT on 5 qubits: one control qubit (qubit 0),
  measured and ``reset`` every round (a fresh photon on photonic hardware), plus 4 work qubits; the
  phase corrections are classically controlled ``rz_if`` gates executed by PIR feed-forward rules.
* ``compiled``：利用已知週期 r 把工作暫存器換成 log₂ r 個 qubit 的指數暫存器（U^{2^k} 變成加 2^k mod r），
  只作對照；結果標示 ``compiled_with_known_answer = True``（Smolin, Smith & Vargo 2013）。
  Uses the known period r (work register replaced by a log₂ r index register, U^{2^k} becomes
  "add 2^k mod r"); comparison only, labelled ``compiled_with_known_answer = True``.

位元慣例：計數結果 x = Σ_j x_j 2^j，x_j 寫入 clbit j（位元串的第 j 個字元）。
Bit convention: x = Σ_j x_j 2^j with x_j in clbit j (character j of the bitstring).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Any, Literal

from scipy.optimize import brentq
from scipy.special import bdtr

from qcsope.algorithms.revsynth import append_mct, modmul_permutation, tbs
from qcsope.frontend import QuantumCircuit
from qcsope.jsontypes import JSONObject, as_float
from qcsope.results import Result
from qcsope.rng import child_seed, make_generator
from qcsope.validation.ideal import ideal_distribution

__all__ = [
    "SUPPORTED_A",
    "FactorReport",
    "ShorOutcome",
    "bits_to_int",
    "shor_circuit",
    "shor_factor",
    "shor_postprocess",
    "shor_success_keys",
]

#: 與 15 互質且非平凡的底數 / bases coprime with 15 that are non-trivial.
SUPPORTED_A = (2, 4, 7, 8, 11, 13)
_WORK = 4
_VARIANTS = ("iterative", "textbook", "compiled")
#: qcsope.rng 子串流鍵（選底數）/ qcsope.rng spawn key for choosing the base
_SHOR_STREAM = 1016


def bits_to_int(key: str) -> int:
    """位元串（clbit 0 在左）→ x = Σ_j bit_j 2^j / bitstring (clbit 0 first) → integer."""
    return sum(int(b) << j for j, b in enumerate(key))


def _period(a: int, n_mod: int) -> int:
    """古典求週期（只供 compiled 變體與測試）/ classical period (compiled variant and tests only)."""
    r, y = 1, a % n_mod
    while y != 1:
        y = (y * a) % n_mod
        r += 1
    return r


def _check(n_mod: int, a: int, n_count: int) -> None:
    if n_mod != 15:
        raise ValueError("目前只支援 N = 15 / only N = 15 is supported")
    if a not in SUPPORTED_A:
        raise ValueError(f"a 必須是 {SUPPORTED_A} 之一 / a must be one of {SUPPORTED_A}")
    if n_count < 1:
        raise ValueError("n_count ≥ 1")


def _controlled_modmul(qc: QuantumCircuit, ctrl: int, work: Sequence[int], factor: int, n_mod: int) -> None:
    """C-U：|y⟩ → |factor·y mod N⟩（TBS 合成後加上控制）/ controlled multiplication via TBS."""
    for g in tbs(modmul_permutation(factor, n_mod, len(work))):
        append_mct(qc, [ctrl, *(work[c] for c in g.controls)], work[g.target])


def _controlled_add(qc: QuantumCircuit, ctrl: int, index: Sequence[int], amount: int, r: int) -> None:
    """compiled：指數暫存器加 amount mod r（r 為 2 的冪）/ add ``amount`` mod r to the index register."""
    m = len(index)
    amount %= r
    for _ in range(amount):  # 重複的受控加一 / repeated controlled increments
        for b in reversed(range(m)):  # 由高位到低位的進位鏈 / carry chain from the top bit down
            append_mct(qc, [ctrl, *(index[c] for c in range(b))], index[b])


def _cphase(qc: QuantumCircuit, a: int, b: int, theta: float) -> None:
    """受控相位 diag(1,1,1,e^{iθ})（差全域相位）/ controlled phase up to a global phase."""
    qc.rz(theta / 2, a)
    qc.rz(theta / 2, b)
    qc.cx(a, b)
    qc.rz(-theta / 2, b)
    qc.cx(a, b)


def shor_circuit(
    N: int = 15,  # noqa: N803 - 規格的名稱 / the spec's name
    a: int = 7,
    variant: Literal["iterative", "textbook", "compiled"] = "iterative",
    n_count: int = 3,
) -> QuantumCircuit:
    """Shor 相位估計電路 / the Shor phase-estimation circuit.

    Raises:
        ValueError: N ≠ 15、a 不支援或變體未知 / unsupported N, a or variant.
    """
    _check(N, a, n_count)
    if variant not in _VARIANTS:
        raise ValueError(f"未知的變體 / unknown variant {variant!r} ({' | '.join(_VARIANTS)})")
    n = n_count
    if variant == "compiled":
        r = _period(a, N)
        m = max(1, (r - 1).bit_length())
        if 2**m != r:
            raise ValueError("compiled 變體需要 r 為 2 的冪 / the compiled variant needs r = 2^m")
        work = list(range(n, n + m))
        qc = QuantumCircuit(n + m, n, name=f"shor{N}_a{a}_compiled")
        qc.metadata.update({"compiled_with_known_answer": True, "period_used": r})
    elif variant == "iterative":
        work = list(range(1, 1 + _WORK))  # qubit 0 為唯一的控制 qubit / qubit 0 is the only control
        qc = QuantumCircuit(1 + _WORK, n, name=f"shor{N}_a{a}_{variant}")
        qc.x(work[0])  # |y = 1⟩
        qc.metadata["compiled_with_known_answer"] = False
    else:
        work = list(range(n, n + _WORK))
        qc = QuantumCircuit(n + _WORK, n, name=f"shor{N}_a{a}_{variant}")
        qc.x(work[0])  # |y = 1⟩
        qc.metadata["compiled_with_known_answer"] = False
    qc.metadata.update({"algorithm": "shor", "N": N, "a": a, "variant": variant, "n_count": n})

    def ctrl(k: int) -> int:
        return 0 if variant == "iterative" else k

    def cu(k: int) -> None:
        if variant == "compiled":
            _controlled_add(qc, k, work, 2**k, r)
        else:
            _controlled_modmul(qc, ctrl(k), work, pow(a, 2**k, N), N)

    if variant == "textbook":
        for k in range(n):
            qc.h(k)
        for k in range(n):
            cu(k)
    # 半古典／相干的逆 QFT：控制 qubit k 帶有相位 e^{2πi 2^k φ}，其位元為 x_{n−1−k}
    # semiclassical / coherent inverse QFT: control k carries e^{2πi 2^k φ} and yields x_{n−1−k}
    for k in reversed(range(n)):
        c = ctrl(k)
        if variant != "textbook":
            if variant == "iterative" and k != n - 1:
                qc.reset(c)  # 重用控制 qubit（新光子）/ reuse the control qubit (fresh photon)
            qc.h(c)
            cu(k)
        bit = n - 1 - k
        for j in range(bit):  # 已知的較低位元 x_j / already known lower bits
            theta = -2 * math.pi / 2 ** (bit - j + 1)
            if variant == "textbook":
                _cphase(qc, n - 1 - j, k, theta)
            else:
                qc.rz_if(theta, c, j)
        qc.h(c)
        if variant != "textbook":
            qc.measure(c, bit)
    if variant == "textbook":  # 相干版本：所有量測在末端 / coherent version: all measurements at the end
        for k in range(n):
            qc.measure(k, n - 1 - k)
    return qc


def shor_success_keys(n_count: int = 3, N: int = 15, a: int = 7) -> tuple[str, ...]:  # noqa: N803
    """單一量測值就能求出正確因數的位元串（「r 正確」的事件）/ keys whose single measurement
    already gives the correct factors (the "r correct" event)."""
    keys = []
    for x in range(2**n_count):
        if shor_postprocess([x], n_count, N, a).success:
            keys.append("".join(str((x >> j) & 1) for j in range(n_count)))
    return tuple(sorted(keys))


# ------------------------------------------------------------------------------------- post
@dataclass(frozen=True, slots=True)
class ShorOutcome:
    """後處理結果 / post-processing result.

    Attributes:
        success: 找到非平凡因數 / non-trivial factors found.
        period: 由連分數得到並驗證的週期（失敗時 None）/ verified period (None on failure).
        factors: 非平凡因數（升序）/ non-trivial factors (ascending).
        reason: 失敗原因 / why it failed.
    """

    measured: tuple[int, ...]
    success: bool
    period: int | None = None
    factors: tuple[int, ...] = ()
    reason: str = ""


def _candidate_period(x: int, n_count: int, n_mod: int) -> int | None:
    if x == 0:
        return None
    frac = Fraction(x, 2**n_count).limit_denominator(n_mod)
    return frac.denominator if frac.numerator else None


def shor_postprocess(measured: Sequence[int], n_count: int, N: int, a: int) -> ShorOutcome:  # noqa: N803
    """連分數求週期並驗證 a^r ≡ 1，再以 gcd(a^{r/2} ± 1, N) 求因數；每個量測值獨立嘗試。
    Continued fractions for the period, verified by a^r ≡ 1, then gcd(a^{r/2} ± 1, N); each measured
    value is tried on its own."""
    reason = "沒有量測值 / no measurements"
    for x in measured:
        r = _candidate_period(int(x), n_count, N)
        if r is None:
            reason = f"x = {x} 不含週期資訊 / x = {x} carries no period information"
            continue
        if pow(a, r, N) != 1:
            reason = f"候選週期 {r} 不滿足 a^r ≡ 1 / candidate {r} fails a^r ≡ 1"
            continue
        if r % 2:
            reason = f"週期 {r} 為奇數 / odd period {r}"
            continue
        h = pow(a, r // 2, N)
        if h == N - 1:
            reason = "a^{r/2} ≡ −1"
            continue
        fs = tuple(sorted({math.gcd(h - 1, N), math.gcd(h + 1, N)} - {1, N}))
        if fs:
            return ShorOutcome(tuple(measured), True, r, fs)
        reason = "gcd 為平凡因數 / trivial gcd"
    return ShorOutcome(tuple(measured), False, None, (), reason)


@dataclass(frozen=True, slots=True)
class FactorReport:
    """``shor_factor`` 的結果（spec §16.2）/ result of ``shor_factor``.

    兩種成功必須分開（EDR DEF-PHYS-002）/ the two kinds of success are kept apart:

    * ``success``：實際（無條件）抽到的 shot 中有一個分解成功。條件化（重要性）抽樣的計數不是實際的
      shot，因此 ``conditioned`` 為 True 時 ``success`` 一律為 False。
      A really (unconditionally) sampled shot factored N. Importance-sampled counts are not real shots,
      so ``success`` is always False when ``conditioned`` is True.
    * ``conditional_success``：在「shot 被接受」條件下的樣本中找到因數（後驗）。
      Factors found among the samples conditioned on acceptance (posterior).

    Attributes:
        p_success_given_accepted: P(分解成功 | 接受) 的估計 / estimate of P(factored | accepted).
        accepted_fraction: 每 shot 被接受（無預告中止）的機率 / per-shot acceptance probability.
        log10_accepted_fraction: 同上的 log10（接受率可能下溢為 0）/ its log10 (it may underflow).
        p_success_per_shot: 每個 shot 分解成功的經驗比例 = 接受率 × P(成功 | 接受)，以「第一次成功之前
            （含）」的執行計算（spec §19.1），所以偏高：``shots_per_run=1``、真值 0.5 時平均為 ln 2 ≈ 0.69，
            第一次就成功則為 1。``p_success_given_accepted`` 與 ``p_correct_r_given_accepted`` 也一樣。
            要判讀請用 ``*_interval``，或以較大的 ``shots_per_run`` 減小偏差。
            Empirical per-shot fraction of factoring = acceptance × P(success | accepted), taken over
            the runs up to and including the first success (spec §19.1) and therefore biased upwards:
            with ``shots_per_run=1`` and a true value of 0.5 its mean is ln 2 ≈ 0.69, and it is 1 when
            the first run succeeds. ``p_success_given_accepted`` and ``p_correct_r_given_accepted``
            share this. Read the ``*_interval`` fields instead, or raise ``shots_per_run``.
        p_success_per_shot_interval / p_success_given_accepted_interval: 真實機率的 95 % 區間（精確的
            二項式尾機率，已計入「成功就停」的規則）；沒有被接受的 shot 或結果帶權重時為 None / 95 %
            interval of the true probability (exact binomial tails that account for stopping at the
            first success); None without accepted shots or for weighted results.
        log10_p_success_per_shot: 同上的 log10 / its log10.
        shots: 用於估計的樣本數 / samples behind the estimates.
        p_correct_r_given_accepted: P(r 正確 | 接受)：連分數得到真實週期 r 的機率質量（spec §16.2；
            真實週期只在回報時以古典方式計算，不用於電路）/ probability mass of outcomes whose continued
            fraction gives the true period r (computed classically for reporting only).
        tvd_to_ideal: 各次執行（等量 shot）平均的條件分布與理想分布的總變異距離；shot 少時含抽樣雜訊 /
            total-variation distance between the run-averaged conditional distribution and the ideal one
            (includes sampling noise when shots are few).
        abstraction_level: 執行的抽象層級（physical / logical …）/ abstraction level of the runs.
        tier: 執行的模擬層級 / simulation tier of the runs.
        resources: 資源估算：T3 為 QEC 硬體資源估算（§15 ``HardwareResourceReport``），實體層級為編譯後
            程式的資源 / resource estimate: on T3 the QEC hardware estimate (§15
            ``HardwareResourceReport``), on physical tiers the compiled program's resources.
        threshold_verdict: T3 的 QEC 閾值判定（其他層級為 None）/ T3 QEC threshold verdict.
        warnings: 執行 manifest 的警告（含 QEC-W001）/ warnings of the run manifests (incl. QEC-W001).
    """

    N: int
    a: int
    variant: str
    success: bool
    factors: tuple[int, ...]
    runs: int
    measured: tuple[int, ...]
    outcomes: tuple[ShorOutcome, ...] = field(default=(), repr=False)
    compiled_with_known_answer: bool = False
    p_success_per_shot: float | None = None
    #: 執行使用條件化（重要性）抽樣：計數是「fusion 都成功」條件下的分布，不是實際接受的 shot /
    #: the runs used conditioned (importance) sampling: counts are conditional on fusion success
    conditioned: bool = False
    conditional_success: bool = False
    p_success_given_accepted: float | None = None
    accepted_fraction: float | None = None
    log10_accepted_fraction: float | None = None
    log10_p_success_per_shot: float | None = None
    shots: int = 0
    p_correct_r_given_accepted: float | None = None
    tvd_to_ideal: float | None = None
    abstraction_level: str | None = None
    tier: str | None = None
    resources: JSONObject = field(default_factory=dict)
    threshold_verdict: str | None = None
    warnings: tuple[str, ...] = ()
    p_success_per_shot_interval: tuple[float, float] | None = None
    p_success_given_accepted_interval: tuple[float, float] | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "accepted_fraction": self.accepted_fraction,
            "log10_accepted_fraction": self.log10_accepted_fraction,
            "p_correct_r_given_accepted": self.p_correct_r_given_accepted,
            "tvd_to_ideal": self.tvd_to_ideal,
            "abstraction_level": self.abstraction_level,
            "tier": self.tier,
            "resources": dict(self.resources),
            "threshold_verdict": self.threshold_verdict,
            "warnings": list(self.warnings),
            "p_success_per_shot": self.p_success_per_shot,
            "p_success_per_shot_interval": _json_interval(self.p_success_per_shot_interval),
            "p_success_given_accepted_interval": _json_interval(self.p_success_given_accepted_interval),
            "log10_p_success_per_shot": self.log10_p_success_per_shot,
            "p_success_given_accepted": self.p_success_given_accepted,
            "conditioned": self.conditioned,
            "conditional_success": self.conditional_success,
            "N": self.N,
            "a": self.a,
            "variant": self.variant,
            "success": self.success,
            "factors": list(self.factors),
            "runs": self.runs,
            "shots": self.shots,
            "measured": list(self.measured),
            "compiled_with_known_answer": self.compiled_with_known_answer,
        }


def _json_interval(x: tuple[float, float] | None) -> list[float] | None:
    return None if x is None else list(x)


def _stopped_interval(trials: Sequence[int], successes: int, alpha: float = 0.05) -> tuple[float, float]:
    """「每批 n_i 次試驗，某批有成功就停」時每次試驗成功機率的精確區間（Clopper–Pearson 型）。
    Exact (Clopper–Pearson type) interval of the per-trial success probability when batches of n_i trials
    run until one contains a success.

    結果依（停在第幾批，該批的成功數）排序：P(更早停或同批成功 ≥ k) 與 P(更晚停或同批成功 ≤ k) 各取 α/2 /
    outcomes are ordered by (stopping batch, successes in it); each tail gets α/2.

    Args:
        trials: 各批的試驗數；最後一批之前都沒有成功 / trials per batch, all but the last without success.
        successes: 最後一批的成功數 k / successes k in the last batch.
    """
    before, last = sum(trials[:-1]), trials[-1]

    def tail(p: float, k: int) -> float:  # P(前面都失敗，最後一批成功 ≤ k) / all before fail, last ≤ k
        return float((1.0 - p) ** before * bdtr(k, last, p))

    lo, hi = 0.0, 1.0
    if successes > 0:
        lo = float(brentq(lambda p: 1.0 - tail(p, successes - 1) - alpha / 2, 0.0, 1.0))
    if before > 0 or successes < last:
        hi = float(brentq(lambda p: tail(p, successes) - alpha / 2, 0.0, 1.0))
    return lo, hi


def _merge_weights(log10_acceptance: Sequence[float]) -> list[float]:
    """多次執行合併的權重：與各執行的接受量（等 shot 時 ∝ 接受率）成正比，總和為 1；全部為 0 時退回等權
    （SPEC-QEC-008）。Weights for merging runs: proportional to each run's accepted mass (∝ the
    acceptance at equal shots), normalized to 1; equal weights when every acceptance is 0.
    """
    if not log10_acceptance:
        return []
    top = max(log10_acceptance)
    if top == -math.inf:
        return [1.0 / len(log10_acceptance)] * len(log10_acceptance)
    raw = [10 ** (x - top) for x in log10_acceptance]
    tot = math.fsum(raw)
    return [x / tot for x in raw]


def _log10_acceptance(res: Result, shots: int) -> float:
    """一次執行的 log10 接受率：manifest 的值優先（可能下溢），否則以接受的 shot 數計算。
    log10 acceptance of one run: the manifest's value first (it may underflow), else accepted / shots."""
    manifest = res.manifest
    if "log10_accepted_fraction" in manifest:
        return as_float(manifest["log10_accepted_fraction"])
    if "accepted_fraction" in manifest:
        acc = as_float(manifest["accepted_fraction"])
    else:
        acc = sum(res.counts.values()) / shots
    return math.log10(acc) if acc > 0 else -math.inf


def _p_success(res: Any, n_count: int, N: int, a: int) -> float:  # noqa: N803
    """P(分解成功 | 接受)：以結果的（含權重的）條件機率逐鍵後處理 / P(success | accepted) from the
    result's (weighted) conditional probabilities, post-processing each key."""
    probs = res.probabilities()
    return float(
        sum(p for k, p in probs.items() if shor_postprocess([bits_to_int(k)], n_count, N, a).success)
    )


def _p_correct_r(probs: Mapping[str, float], n_count: int, N: int, a: int) -> float:  # noqa: N803
    """P(r 正確)：連分數候選週期等於真實週期的機率質量 / mass of keys whose candidate period is the
    true period."""
    r = _period(a, N)
    return float(math.fsum(p for k, p in probs.items() if _candidate_period(bits_to_int(k), n_count, N) == r))


def _tvd(p: Mapping[str, float], q: Mapping[str, float]) -> float:
    return 0.5 * math.fsum(abs(float(p.get(k, 0.0)) - float(q.get(k, 0.0))) for k in set(p) | set(q))


def shor_factor(
    backend: Any,
    N: int = 15,  # noqa: N803
    a: int | None = None,
    max_runs: int = 20,
    shots_per_run: int = 1,
    *,
    variant: Literal["iterative", "textbook", "compiled"] = "iterative",
    n_count: int = 3,
    seed: int = 0,
    options: Any = None,
) -> FactorReport:
    """反覆執行直到找到因數，並回報每 shot 的經驗成功率與其 95 % 區間（spec §16.2）。
    Run until factors are found; report the empirical per-shot success and its 95 % interval.

    條件化抽樣（``manifest["sampling"] == "fusions"``）時，計數只描述「被接受」條件下的分布：找到因數只
    記為 ``conditional_success``，``success`` 維持 False，``p_success_per_shot`` 為接受率 ×
    P(成功 | 接受)。With conditioned sampling the counts describe the accepted branch only: factors
    found there count as ``conditional_success``, ``success`` stays False, and
    ``p_success_per_shot`` = acceptance × P(success | accepted).

    Args:
        backend: 有 ``compile`` 與 ``run`` 的後端 / a backend with ``compile`` and ``run``.
        a: None 時由 ``seed``（:mod:`qcsope.rng`）從支援的底數中選 / chosen from the supported bases
            with ``seed`` (via :mod:`qcsope.rng`) when None.
        shots_per_run: 每次執行的 shot 數；越大，成功率的估計偏差與區間越小 / shots per run: more shots
            give a smaller bias and a narrower interval of the success probability.

    Raises:
        ValueError: N、a、變體不支援，或 ``max_runs``、``shots_per_run`` < 1 / unsupported N, a or
            variant, or ``max_runs`` or ``shots_per_run`` < 1.
    """
    if max_runs < 1 or shots_per_run < 1:
        raise ValueError(
            "max_runs 與 shots_per_run 必須是正整數 / max_runs and shots_per_run must be positive integers"
        )
    rng = make_generator(seed, (_SHOR_STREAM,))
    base = a if a is not None else SUPPORTED_A[int(rng.integers(len(SUPPORTED_A)))]
    qc = shor_circuit(N, base, variant, n_count)
    prog = backend.compile(qc, options)
    measured: list[int] = []
    outcomes: list[ShorOutcome] = []
    log_acc: list[float] = []
    p_cond: list[float] = []
    p_r: list[float] = []
    # 每個有接受 shot 的執行的 log10 接受率：合併時的權重（SPEC-QEC-008）/ log10 acceptance of each
    # run with accepted shots: the merge weight
    w_log: list[float] = []
    mixed: dict[str, list[float]] = {}
    # 每次執行的 (接受的 shot, 其中分解成功的)；帶權重的結果不能以次數求區間 / per run: (accepted shots,
    # those that factor N); weighted results have no count-based interval
    hits: list[tuple[int, int]] = []
    weighted = False
    manifests: list[Mapping[str, Any]] = []
    conditioned = False
    ideal = ideal_distribution(qc.to_ir())

    def report(found: bool, factors: tuple[int, ...], runs: int) -> FactorReport:
        rep = replace(_report(found, factors, runs), **_honest())
        return replace(rep, **_intervals(rep.accepted_fraction))

    def _intervals(acceptance: float | None) -> dict[str, Any]:
        accepted = [n for n, _ in hits if n > 0]
        if weighted or not accepted:
            return {}
        given = _stopped_interval(accepted, hits[-1][1])
        if conditioned or max(accepted) > shots_per_run:
            # 計數只描述被接受的分支，不是 shots_per_run 個實際 shot：乘上接受率 / the counts describe the
            # accepted branch, not shots_per_run real shots: times the acceptance
            acc = acceptance or 0.0
            shot = (given[0] * acc, given[1] * acc)
        else:
            shot = _stopped_interval([shots_per_run] * len(hits), hits[-1][1])
        return {"p_success_given_accepted_interval": given, "p_success_per_shot_interval": shot}

    def _honest() -> dict[str, Any]:
        """spec §16.2、§3 P8 的如實回報欄位 / the honest-reporting fields of §16.2 and §3 P8."""
        last = manifests[-1] if manifests else {}
        n_runs = len(p_r)
        w = _merge_weights(w_log)
        warns = dict.fromkeys(str(w) for m in manifests for w in (m.get("warnings") or ()))
        return {
            "p_correct_r_given_accepted": math.fsum(x * y for x, y in zip(w, p_r, strict=True))
            if n_runs
            else None,
            "tvd_to_ideal": (
                _tvd(
                    {k: math.fsum(x * y for x, y in zip(w, v, strict=True)) for k, v in mixed.items()}, ideal
                )
                if n_runs
                else None
            ),
            "abstraction_level": last.get("abstraction_level"),
            "tier": last.get("tier"),
            "resources": dict(last.get("resources") or {}),
            "threshold_verdict": last.get("threshold_verdict"),
            "warnings": tuple(warns),
        }

    def _report(found: bool, factors: tuple[int, ...], runs: int) -> FactorReport:
        if not log_acc:
            return FactorReport(N, base, variant, False, (), runs, tuple(measured), tuple(outcomes),
                                variant == "compiled", conditioned=conditioned)  # fmt: skip
        # 各次執行等量 shot：接受率取線性平均（以 log 計算避免下溢）/ equal shots per run: the
        # acceptance is the linear mean, computed in log space against underflow
        top = max(log_acc)
        l10_acc = (
            top + math.log10(sum(10 ** (x - top) for x in log_acc) / len(log_acc)) if top > -math.inf else top
        )
        # 只對有被接受 shot 的執行合併（沒有接受的執行條件機率未定義，不可當 0），並以各執行的接受量
        # 加權：P(成功 | 接受) = Σ_i acc_i·p_i / Σ_i acc_i（SPEC-QEC-008）/ merged over runs with
        # accepted shots only (undefined otherwise, never 0), weighted by each run's accepted mass
        ps: float | None = (
            math.fsum(x * y for x, y in zip(_merge_weights(w_log), p_cond, strict=True)) if p_cond else None
        )
        if ps is None:
            l10_ps = math.nan
        elif ps > 0 and l10_acc > -math.inf:
            l10_ps = l10_acc + math.log10(ps)
        else:
            l10_ps = -math.inf
        return FactorReport(
            N, base, variant,
            found and not conditioned,
            factors, runs, tuple(measured), tuple(outcomes), variant == "compiled",
            None if math.isnan(l10_ps) else (10**l10_ps if l10_ps > -math.inf else 0.0),
            conditioned,
            found and conditioned,
            ps,
            10**l10_acc if l10_acc > -math.inf else 0.0,
            l10_acc,
            None if math.isnan(l10_ps) else l10_ps,
            len(measured),
        )  # fmt: skip

    for run in range(1, max_runs + 1):
        res = backend.run(prog, shots_per_run, child_seed(seed, _SHOR_STREAM, run)).result()
        manifest = res.manifest
        manifests.append(manifest)
        conditioned = conditioned or manifest.get("sampling") == "fusions"
        log_acc.append(_log10_acceptance(res, shots_per_run))
        weighted = weighted or (isinstance(res, Result) and res.weights is not None)
        hits.append((
            sum(res.counts.values()),
            sum(
                v
                for k, v in res.counts.items()
                if shor_postprocess([bits_to_int(k)], n_count, N, base).success
            ),
        ))  # fmt: skip
        if res.counts:  # 沒有被接受的 shot 時條件分布未定義 / undefined without accepted shots
            p_cond.append(_p_success(res, n_count, N, base))
            w_log.append(log_acc[-1])
            probs = res.probabilities()
            p_r.append(_p_correct_r(probs, n_count, N, base))
            for v in mixed.values():
                v.append(0.0)
            for k, v in probs.items():
                mixed.setdefault(k, [0.0] * len(p_r))[-1] = float(v)
        xs = [bits_to_int(k) for k, v in sorted(res.counts.items()) for _ in range(v)]
        measured.extend(xs)
        out = shor_postprocess(xs, n_count, N, base)
        outcomes.append(out)
        if out.success:
            return report(True, out.factors, run)
    return report(False, (), max_runs)
