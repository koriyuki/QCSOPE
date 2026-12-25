"""亂數串流管理：所有隨機性都由單一 ``SeedSequence`` 衍生（spec §3 P7、§23.5 規則 5）。

Random-stream management: all randomness derives from one ``SeedSequence``
(spec §3 P7, §23.5 rule 5).

規則 / Rules:

* 同一 seed、同一 spawn key → 位元相同的亂數。
  Same seed and spawn key → bit-identical random numbers.
* 子串流以 ``spawn`` 衍生，彼此統計獨立；長時間執行的續跑依靠 spawn key 重建（spec §12.2）。
  Child streams come from ``spawn`` and are statistically independent; resuming long runs
  rebuilds streams from their spawn keys (spec §12.2).
* Kernel 不自行產生亂數，由呼叫端傳入 ``Generator`` 或預先抽好的陣列。
  Kernels never draw their own randomness; callers pass a ``Generator`` or pre-drawn arrays.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

__all__ = ["RandomStreams", "check_seed", "child_seed", "make_generator"]


def check_seed(seed: int) -> int:
    """非負整數的 seed；不強制轉型，否則 1.7 與 1 會得到相同的亂數 / a non-negative integer seed, never coerced:
    otherwise 1.7 and 1 would give the same random numbers.

    Raises:
        ValueError: ``seed`` 不是非負整數 / ``seed`` is no non-negative integer.
    """
    if isinstance(seed, bool) or not isinstance(seed, int | np.integer) or seed < 0:
        raise ValueError(f"seed must be a non-negative integer / seed 必須為非負整數 (got {seed!r})")
    return int(seed)


def make_generator(seed: int, spawn_key: tuple[int, ...] = ()) -> np.random.Generator:
    """由 seed 與 spawn key 建立 PCG64 ``Generator``。
    Build a PCG64 ``Generator`` from a seed and a spawn key.

    Args:
        seed: 非負整數 seed / non-negative integer seed.
        spawn_key: SeedSequence 的 spawn key（根串流為空）/ SeedSequence spawn key (empty for root).
    Returns:
        ``numpy.random.Generator``。
    Raises:
        ValueError: ``seed`` 不是非負整數 / ``seed`` is no non-negative integer.
    """
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(check_seed(seed), spawn_key=spawn_key)))


def child_seed(seed: int, *key: int) -> int:
    """由 ``seed`` 與 ``key`` 決定的獨立 seed，給一次執行中的各個子執行使用。``seed + k`` 會讓相鄰的 seed 共用子執行
    （seed 2 的第 2 次就是 seed 3 的第 1 次），對多個 seed 取平均時不獨立。
    An independent seed determined by ``seed`` and ``key``, for the sub-runs of one run. With ``seed + k``
    neighbouring seeds share sub-runs (the 2nd of seed 2 is the 1st of seed 3), and averages over seeds are
    not independent.

    Returns:
        [0, 2⁵³) 的整數，JSON 與 JavaScript 可精確表示 / an integer in [0, 2⁵³), exact in JSON and JavaScript.
    """
    return int(make_generator(seed, key).integers(0, 2**53))


class _SpawnCounter:
    """已衍生的子串流數（可變計數器；明確型別，spec §23.5 規則 2）/ number of spawned children (a mutable
    counter, explicitly typed)."""

    __slots__ = ("n",)

    def __init__(self) -> None:
        self.n = 0


@dataclass(frozen=True, slots=True)
class RandomStreams:
    """一個可序列化、可衍生子串流的亂數節點。
    A serializable random-stream node that can spawn child streams.

    Attributes:
        seed: 根 seed / root seed.
        spawn_key: 此節點在 spawn 樹中的位置 / position in the spawn tree.
    """

    seed: int
    spawn_key: tuple[int, ...] = ()
    _spawned: _SpawnCounter = field(default_factory=lambda: _SpawnCounter(), repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.seed < 0:
            raise ValueError("seed must be non-negative / seed 必須為非負整數")

    def generator(self) -> np.random.Generator:
        """回傳此節點的新 Generator（每次呼叫都從頭開始）。
        Return a fresh Generator for this node (restarts the stream on every call)."""
        return make_generator(self.seed, self.spawn_key)

    def child(self, index: int) -> RandomStreams:
        """依索引取得子串流，與 ``spawn`` 的第 index 個結果相同（可用於續跑）。
        Child stream by index; identical to the index-th result of ``spawn`` (used for resume)."""
        if index < 0:
            raise ValueError("index must be non-negative / index 必須為非負整數")
        return RandomStreams(self.seed, (*self.spawn_key, index))

    def spawn(self, n: int) -> tuple[RandomStreams, ...]:
        """衍生 n 個新的、彼此獨立的子串流（連續呼叫不重複）。
        Spawn n new, mutually independent child streams (successive calls never repeat)."""
        if n < 0:
            raise ValueError("n must be non-negative / n 必須為非負整數")
        start = self._spawned.n
        self._spawned.n = start + n
        return tuple(self.child(start + i) for i in range(n))

    def to_json(self) -> dict[str, object]:
        """序列化為 JSON 物件（寫入 run manifest）/ Serialize for the run manifest."""
        return {"seed": self.seed, "spawn_key": list(self.spawn_key), "n_children": self._spawned.n}

    @staticmethod
    def from_json(obj: dict[str, object]) -> RandomStreams:
        """由 ``to_json`` 的輸出還原 / Restore from ``to_json`` output."""
        seed = obj["seed"]
        key = obj.get("spawn_key", [])
        n_children = obj.get("n_children", 0)
        if not isinstance(seed, int) or not isinstance(key, list) or not isinstance(n_children, int):
            raise ValueError("malformed RandomStreams JSON / RandomStreams JSON 格式錯誤")
        rs = RandomStreams(seed, tuple(int(k) for k in key))
        rs._spawned.n = n_children
        return rs
