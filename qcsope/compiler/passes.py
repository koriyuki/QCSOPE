"""編譯 pass 的共同介面（spec §10.1）/ the common compiler-pass interface (spec §10.1).

每個 pass 把一種中間表示轉成下一種；``CompileContext`` 帶著裝置、校正、選項與累積的診斷。
:func:`run_passes` 依序執行一串 pass，並記錄每個 pass 的輸出供檢視。
Each pass turns one intermediate representation into the next; ``CompileContext`` carries the
device, calibration, options and accumulated diagnostics. :func:`run_passes` runs a pass sequence in
order and keeps every pass's output for inspection.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from qcsope.hardware import RealizedDevice

if TYPE_CHECKING:
    from qcsope.compiler.compile import CompileOptions


class DiagnosticLog:
    """pass 累積的診斷訊息（只能附加；明確型別，spec §23.5 規則 2）/ diagnostics accumulated by the
    passes (append-only, explicitly typed)."""

    __slots__ = ("_items",)

    def __init__(self) -> None:
        self._items: list[str] = []

    def append(self, message: str) -> None:
        self._items.append(str(message))

    @property
    def items(self) -> tuple[str, ...]:
        return tuple(self._items)


__all__ = ["CompileContext", "CompilerPass", "run_passes"]


@dataclass(frozen=True, slots=True)
class CompileContext:
    """編譯上下文（spec §10.1）/ compile context.

    Attributes:
        device: 實際裝置；pass 只使用它的已知部分 ``known`` / the device; passes use only ``known``.
        known: ``device.known()``：控制系統所知的模型 / the control system's model.
        options: :class:`~qcsope.compiler.CompileOptions`。
        calibration: 編譯模型中的 calibration 來源（``known`` 已套用）/ calibration sources (already
            applied to ``known``).
        diagnostics: pass 累積的診斷訊息 / diagnostics accumulated by the passes.
    """

    device: RealizedDevice
    known: RealizedDevice
    options: CompileOptions
    calibration: tuple[str, ...] = ()
    diagnostics: DiagnosticLog = field(default_factory=DiagnosticLog)

    @classmethod
    def create(cls, device: RealizedDevice, options: CompileOptions) -> CompileContext:
        known = device.known()
        return cls(device, known, options, tuple(known.calibration_sources))


class CompilerPass(ABC):
    """一個編譯 pass（spec §10.1）/ one compiler pass."""

    name: ClassVar[str]

    @abstractmethod
    def run(self, ir: Any, ctx: CompileContext) -> Any:
        """把輸入表示轉成輸出表示 / turn the input representation into the output one."""


def run_passes(ir: Any, ctx: CompileContext, passes: Sequence[CompilerPass]) -> tuple[Any, dict[str, Any]]:
    """依序執行 ``passes`` / run ``passes`` in order.

    Returns:
        (最後的輸出, {pass 名稱: 該 pass 的輸出}) / (final output, {pass name: its output}).
    """
    stages: dict[str, Any] = {}
    for p in passes:
        ir = p.run(ir, ctx)
        stages[p.name] = ir
    return ir, stages
