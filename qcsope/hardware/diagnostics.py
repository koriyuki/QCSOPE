"""QHDL 診斷訊息（spec §6.6）。

QHDL diagnostics (spec §6.6).

錯誤碼對應 / Error-code mapping used by the loader:

* QHDL-E001 unknown component type · E002 duplicate id · E003 missing connection endpoint
* E004 port direction/kind mismatch
* E005 more than one connection into an input port, or one optical output feeding several inputs
* E006 non-physical value (outside a field's physical range, invalid enum choice)
* E007 unsupported fidelity level · E008 include cycle · E009 dangling template / component reference
  (also an unmatched preset or override path)
* E010 unit dimension mismatch · E011 missing required field or malformed structure
* E012 calibration (or any overlay) targets an unknown component/field
* E013 field placed in the wrong state layer (also an unknown field)
* E014 overlay design_hash / instance_id does not match
* W001 unconnected optical output · W002 outside typical literature range · W003 stale calibration
* W004 outside model validity domain (spec §7.17)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from qcsope.errors import QHDLError

__all__ = ["Diagnostic", "DiagnosticList", "QHDLValidationError"]

Severity = Literal["error", "warning"]


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """一則診斷 / one diagnostic.

    Attributes:
        code: 例如 ``"QHDL-E006"`` / e.g. ``"QHDL-E006"``.
        message_zh / message_en: 中英訊息 / bilingual message.
        location: ``檔案:路徑``，例如 ``p1.qhdl.yaml:components[wg_003].design.length`` /
            ``file:path``.
        hint_zh / hint_en: 修正建議 / fix hint.
    """

    code: str
    message_zh: str
    message_en: str
    location: str = ""
    hint_zh: str = ""
    hint_en: str = ""

    @property
    def severity(self) -> Severity:
        """``error`` 或 ``warning``（由錯誤碼的 E/W 決定）/ from the E/W letter of the code."""
        return "warning" if "-W" in self.code else "error"

    def render(self) -> str:
        """單行中英文字 / single-line bilingual text."""
        loc = f"{self.location}: " if self.location else ""
        text = f"[{self.code}] {loc}{self.message_zh} / {self.message_en}"
        if self.hint_zh or self.hint_en:
            text += f" (修正建議 Hint: {self.hint_zh} / {self.hint_en})"
        return text


class DiagnosticList:
    """收集診斷的容器 / collector of diagnostics."""

    def __init__(self) -> None:
        self.items: list[Diagnostic] = []

    def add(
        self,
        code: str,
        message_zh: str,
        message_en: str,
        location: str = "",
        hint_zh: str = "",
        hint_en: str = "",
    ) -> None:
        """新增一則 / add one."""
        self.items.append(Diagnostic(code, message_zh, message_en, location, hint_zh, hint_en))

    def extend(self, other: Sequence[Diagnostic]) -> None:
        """合併 / merge."""
        self.items.extend(other)

    @property
    def errors(self) -> list[Diagnostic]:
        """錯誤 / errors."""
        return [d for d in self.items if d.severity == "error"]

    @property
    def warnings(self) -> list[Diagnostic]:
        """警告 / warnings."""
        return [d for d in self.items if d.severity == "warning"]

    def raise_if_errors(self) -> None:
        """有錯誤時拋出 QHDLValidationError / raise if any error."""
        if self.errors:
            raise QHDLValidationError(tuple(self.items))


class QHDLValidationError(QHDLError):
    """QHDL 驗證失敗；``diagnostics`` 含全部診斷（錯誤碼取第一個錯誤）。
    QHDL validation failed; ``diagnostics`` holds all of them (code = first error's code)."""

    def __init__(self, diagnostics: tuple[Diagnostic, ...]) -> None:
        self.diagnostics = diagnostics
        errors = [d for d in diagnostics if d.severity == "error"]
        first = errors[0] if errors else diagnostics[0]
        more = f" (+{len(errors) - 1} more errors / 另有 {len(errors) - 1} 個錯誤)" if len(errors) > 1 else ""
        super().__init__(
            first.code,
            first.message_zh,
            first.message_en + more,
            first.hint_zh,
            first.hint_en,
        )
        self.location = first.location

    @property
    def codes(self) -> list[str]:
        """所有診斷的錯誤碼 / codes of all diagnostics."""
        return [d.code for d in self.diagnostics]
