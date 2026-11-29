"""Shor 分解 15（spec §16.2，CP10）。

Shor factoring of 15 (spec §16.2, CP10).

三種變體 / three variants:

* ``textbook``：n_count 個計數 qubit + 4 個工作 qubit；受控模乘 C-U^{2^k} 由可逆合成（TBS）產生，
  只用排列 y ↦ a^{2^k}·y mod N（不需要週期）；最後是相干的逆 QFT。
  Counting + 4 work qubits; controlled modular multiplication from reversible synthesis of the
  permutation alone (no period); coherent inverse QFT at the end.
* ``iterative``（預設）：Kitaev 迭代相位估計／半古典 QFT（Griffiths & Niu 1996）。每輪使用一個新的
  控制 qubit（光量子硬體上即新光子），量測後的相位修正是**古典控制**的 ``rz_if``，由 PIR 的
  feed-forward 規則執行。
  Kitaev iterative phase estimation / semiclassical QFT. Each round uses a fresh control qubit (a fresh
  photon); the phase corrections after each measurement are classically controlled ``rz_if`` gates,
  executed by PIR feed-forward rules.
* ``compiled``：利用已知週期 r 把工作暫存器換成 log₂ r 個 qubit 的指數暫存器（U^{2^k} 變成加 2^k mod r），
  只作對照；結果標示 ``compiled_with_known_answer = True``（Smolin, Smith & Vargo 2013）。
  Uses the known period r (work register replaced by a log₂ r index register, U^{2^k} becomes
  "add 2^k mod r"); comparison only, labelled ``compiled_with_known_answer = True``.

位元慣例：計數結果 x = Σ_j x_j 2^j，x_j 寫入 clbit j（位元串的第 j 個字元）。
Bit convention: x = Σ_j x_j 2^j with x_j in clbit j (character j of the bitstring).
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Literal

from qcsope.algorithms.revsynth import append_mct, modmul_permutation, tbs
from qcsope.frontend import QuantumCircuit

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
    n = n_count
    if variant == "compiled":
        r = _period(a, N)
        m = max(1, (r - 1).bit_length())
        if 2**m != r:
            raise ValueError("compiled 變體需要 r 為 2 的冪 / the compiled variant needs r = 2^m")
        work = list(range(n, n + m))
        qc = QuantumCircuit(n + m, n, name=f"shor{N}_a{a}_compiled")
        qc.metadata.update({"compiled_with_known_answer": True, "period_used": r})
    else:
        work = list(range(n, n + _WORK))
        qc = QuantumCircuit(n + _WORK, n, name=f"shor{N}_a{a}_{variant}")
        qc.x(work[0])  # |y = 1⟩
        qc.metadata["compiled_with_known_answer"] = False
    qc.metadata.update({"algorithm": "shor", "N": N, "a": a, "variant": variant, "n_count": n})

    def cu(k: int) -> None:
        if variant == "compiled":
            _controlled_add(qc, k, work, 2**k, r)
        else:
            _controlled_modmul(qc, k, work, pow(a, 2**k, N), N)

    if variant == "textbook":
        for k in range(n):
            qc.h(k)
        for k in range(n):
            cu(k)
    # 半古典／相干的逆 QFT：控制 qubit k 帶有相位 e^{2πi 2^k φ}，其位元為 x_{n−1−k}
    # semiclassical / coherent inverse QFT: control k carries e^{2πi 2^k φ} and yields x_{n−1−k}
    for k in reversed(range(n)):
        if variant != "textbook":
            qc.h(k)
            cu(k)
        bit = n - 1 - k
        for j in range(bit):  # 已知的較低位元 x_j / already known lower bits
            theta = -2 * math.pi / 2 ** (bit - j + 1)
            if variant == "textbook":
                _cphase(qc, n - 1 - j, k, theta)
            else:
                qc.rz_if(theta, k, j)
        qc.h(k)
        if variant != "textbook":
            qc.measure(k, bit)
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
    """``shor_factor`` 的結果 / result of ``shor_factor``."""

    N: int
    a: int
    variant: str
    success: bool
    factors: tuple[int, ...]
    runs: int
    measured: tuple[int, ...]
    outcomes: tuple[ShorOutcome, ...] = field(default=(), repr=False)
    compiled_with_known_answer: bool = False
    #: 每個 shot 被接受（沒有預告中止）的機率，取各次執行 manifest 的平均 / probability that a shot
    #: is accepted (no heralded abort), averaged over the runs' manifests
    p_success_per_shot: float | None = None
    #: 執行使用條件化（重要性）抽樣：計數是「fusion 都成功」條件下的分布，不是實際接受的 shot /
    #: the runs used conditioned (importance) sampling: counts are conditional on fusion success
    conditioned: bool = False

    def to_json(self) -> dict[str, Any]:
        return {
            "p_success_per_shot": self.p_success_per_shot,
            "conditioned": self.conditioned,
            "N": self.N,
            "a": self.a,
            "variant": self.variant,
            "success": self.success,
            "factors": list(self.factors),
            "runs": self.runs,
            "measured": list(self.measured),
            "compiled_with_known_answer": self.compiled_with_known_answer,
        }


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
    """反覆執行直到找到因數（每次只看被接受的 shot）/ run until factors are found.

    Args:
        backend: 有 ``compile`` 與 ``run`` 的後端 / a backend with ``compile`` and ``run``.
        a: None 時由 ``seed`` 從支援的底數中選 / chosen from the supported bases when None.
    """
    rng = random.Random(seed)
    base = a if a is not None else rng.choice(SUPPORTED_A)
    qc = shor_circuit(N, base, variant, n_count)
    prog = backend.compile(qc, options)
    measured: list[int] = []
    outcomes: list[ShorOutcome] = []
    accepted: list[float] = []
    conditioned = False

    def report(ok: bool, factors: tuple[int, ...], runs: int) -> FactorReport:
        p = sum(accepted) / len(accepted) if accepted else None
        return FactorReport(
            N, base, variant, ok, factors, runs, tuple(measured), tuple(outcomes), variant == "compiled",
            p, conditioned,
        )  # fmt: skip

    for run in range(1, max_runs + 1):
        res = backend.run(prog, shots_per_run, seed + run).result()
        manifest = getattr(res, "manifest", {}) or {}
        if "accepted_fraction" in manifest:
            accepted.append(float(manifest["accepted_fraction"]))
        conditioned = conditioned or manifest.get("sampling") == "fusions"
        xs = [bits_to_int(k) for k, v in sorted(res.counts.items()) for _ in range(v)]
        measured.extend(xs)
        out = shor_postprocess(xs, n_count, N, base)
        outcomes.append(out)
        if out.success:
            return report(True, out.factors, run)
    return report(False, (), max_runs)
