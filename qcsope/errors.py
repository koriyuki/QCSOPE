"""QCSOPE 例外類別：每個錯誤都有錯誤碼、中英訊息與修正建議（spec §19.1、§27.B）。

QCSOPE exception classes: every error carries an error code, a bilingual message and a fix hint
(spec §19.1, §27.B).
"""

from __future__ import annotations

__all__ = [
    "IdealLeakError",
    "KernelNotFoundError",
    "PhysicsError",
    "QCSOPEError",
    "QHDLError",
    "QHDLUnitError",
]


class QCSOPEError(Exception):
    """所有 QCSOPE 錯誤的基底類別。
    Base class of all QCSOPE errors.

    Args:
        code: 錯誤碼，例如 ``"QHDL-E010"`` / error code, e.g. ``"QHDL-E010"``.
        message_zh: 中文訊息 / Chinese message.
        message_en: 英文訊息 / English message.
        hint_zh: 中文修正建議 / Chinese fix hint.
        hint_en: 英文修正建議 / English fix hint.
    """

    def __init__(
        self,
        code: str,
        message_zh: str,
        message_en: str,
        hint_zh: str = "",
        hint_en: str = "",
    ) -> None:
        self.code = code
        self.message_zh = message_zh
        self.message_en = message_en
        self.hint_zh = hint_zh
        self.hint_en = hint_en
        super().__init__(self._render())

    def _render(self) -> str:
        text = f"[{self.code}] {self.message_zh} / {self.message_en}"
        if self.hint_zh or self.hint_en:
            text += f" (修正建議 Hint: {self.hint_zh} / {self.hint_en})"
        return text


class QHDLError(QCSOPEError):
    """QHDL 解析或驗證錯誤（spec §6.6）。
    QHDL parse or validation error (spec §6.6)."""


class QHDLUnitError(QHDLError):
    """單位錯誤：維度不符或無法解析（QHDL-E010，spec §6.2）。
    Unit error: dimension mismatch or unparseable unit (QHDL-E010, spec §6.2)."""

    def __init__(self, message_zh: str, message_en: str, hint_zh: str = "", hint_en: str = "") -> None:
        super().__init__("QHDL-E010", message_zh, message_en, hint_zh, hint_en)


class KernelNotFoundError(QCSOPEError):
    """要求的 kernel 或後端不存在（spec §8.6、§23.5）。
    The requested kernel or kernel backend does not exist (spec §8.6, §23.5)."""

    def __init__(self, message_zh: str, message_en: str, hint_zh: str = "", hint_en: str = "") -> None:
        super().__init__("KERNEL-E001", message_zh, message_en, hint_zh, hint_en)


class IdealLeakError(QCSOPEError):
    """物理層呼叫了理想閘（spec §24.3）。
    An ideal gate was called from a physical tier (spec §24.3)."""

    def __init__(self, message_zh: str, message_en: str, hint_zh: str = "", hint_en: str = "") -> None:
        super().__init__("IdealLeakError", message_zh, message_en, hint_zh, hint_en)


class PhysicsError(QCSOPEError):
    """物理模型無法求值：缺少參數、材料資料或模式（PHYS-E0xx，spec §7）。
    A physics model cannot be evaluated: missing parameter, material data or mode (PHYS-E0xx, spec §7).

    錯誤碼 / codes: PHYS-E001 缺少參數 missing parameter; PHYS-E002 不支援的材料或精度層級
    unsupported material or fidelity; PHYS-E003 找不到導模 no guided mode; PHYS-E004 參數值不合理
    invalid parameter value.
    """
