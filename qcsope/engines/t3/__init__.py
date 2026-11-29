"""T3 邏輯引擎（spec §8.5，CP12）。抽象層：理想邏輯動作 ∘ 邏輯錯誤通道。

T3 logical engine (spec §8.5, CP12). Abstract tier: ideal logical action ∘ logical error channel.

此套件只匯出 :class:`PauliChannel`；使用理想閘的引擎在 :mod:`qcsope.engines.t3.engine`，必須明確匯入
（import 合約只允許後端的 T3 入口匯入它）。This package exports only :class:`PauliChannel`; the
engine, which uses ideal gates, lives in :mod:`qcsope.engines.t3.engine` and must be imported
explicitly (the import contract lets only the backend's T3 entry point import it).
"""

from qcsope.engines.t3.pauli import PAULI_LABELS, PauliChannel

__all__ = ["PAULI_LABELS", "PauliChannel"]
