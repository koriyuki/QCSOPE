"""QCSOPE 例外類別：每個錯誤都有錯誤碼、中英訊息與修正建議（spec §19.1、§27.B）。

QCSOPE exception classes: every error carries an error code, a bilingual message and a fix hint
(spec §19.1, §27.B).
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable
from typing import Any

__all__ = [
    "CRITICAL",
    "BackendError",
    "CircuitError",
    "CompileError",
    "HardwareError",
    "IdealLeakError",
    "KernelNotFoundError",
    "PIRError",
    "PhysicsError",
    "QASMUnsupported",
    "QCSOPEError",
    "QHDLError",
    "QHDLUnitError",
    "SimulationError",
    "choices",
    "coded_warning",
    "critical_first",
    "is_critical",
]

#: 嚴重警告的開頭：工作繼續，但結果可能不能用。manifest 的 ``warnings``、報告與命令列都帶著它，儀表板以紅色橫幅顯示 /
#: how a critical warning begins: the work goes on, but its results may be unusable. The ``warnings`` of a
#: manifest, the reports and the command line carry it, and the dashboard shows it in a red banner
CRITICAL = "[CRITICAL]"


def is_critical(warning: str) -> bool:
    """是否為嚴重警告 / whether a warning is critical."""
    return warning.startswith(CRITICAL)


def critical_first(warnings: Iterable[str]) -> tuple[str, ...]:
    """去除重複，嚴重警告排在最前面 / without repeats, the critical ones first."""
    return tuple(sorted(dict.fromkeys(warnings), key=lambda w: not is_critical(w)))


def choices(options: Iterable[object], wanted: object = "", limit: int = 8) -> str:
    """修正建議中的可用名稱：最接近 ``wanted`` 的在前，最多 ``limit`` 個；沒有時為 ``-``。
    The available names, for a fix hint: the closest to ``wanted`` first, at most ``limit``; ``-`` for none."""
    names = sorted({str(o) for o in options})
    near = difflib.get_close_matches(str(wanted), names, n=3)
    names = near + [n for n in names if n not in near]
    more = f", … ({len(names)})" if len(names) > limit else ""
    return (", ".join(names[:limit]) + more) or "-"


def coded_warning(code: str, message_zh: str, message_en: str, hint_zh: str, hint_en: str) -> str:
    """以純文字傳遞的警告（編譯診斷、manifest），格式為 ``代碼: 中文 / English (修正建議 Hint: …)``。
    A warning handed on as plain text (compiler diagnostics, manifests), as ``code: zh / en (Hint: …)``."""
    return f"{code}: {message_zh} / {message_en} (修正建議 Hint: {hint_zh} / {hint_en})"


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

    def __reduce__(self) -> tuple[Any, ...]:
        """讓錯誤能由工作行程傳回；預設做法以訊息重新呼叫 ``__init__``，會失敗，而 ``multiprocessing.Pool`` 就永遠
        等待 / lets an error travel back from a worker process: the default calls ``__init__`` with the
        rendered message, which fails and leaves a ``multiprocessing.Pool`` waiting for ever."""
        return _blank, (type(self), self.args), *super().__reduce__()[2:]

    def _render(self) -> str:
        text = f"[{self.code}] {self.message_zh} / {self.message_en}"
        if self.hint_zh or self.hint_en:
            text += f" (修正建議 Hint: {self.hint_zh} / {self.hint_en})"
        return text


def _blank(cls: type[QCSOPEError], args: tuple[Any, ...]) -> QCSOPEError:
    """還原用：不呼叫 ``__init__`` 的錯誤，屬性由 pickle 補上 / for unpickling: an error made without
    ``__init__``; pickle then restores its attributes."""
    return cls.__new__(cls, *args)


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


class CircuitError(QCSOPEError):
    """電路建構錯誤（qubit 索引、參數數目）/ circuit construction error (CIRC-E0xx).

    錯誤碼 / codes: CIRC-E001 qubit 或 clbit 索引超出範圍 index out of range; CIRC-E002 參數錯誤
    wrong parameters.
    """


class QASMUnsupported(CircuitError):  # noqa: N818 - spec §19.2 名稱 / name fixed by spec §19.2
    """OpenQASM 3 子集以外的語法（spec §19.2；錯誤碼 CIRC-E002）。
    OpenQASM 3 syntax outside the supported subset (spec §19.2; code CIRC-E002)."""


class CompileError(QCSOPEError):
    """編譯錯誤（spec §10.9 的 COMP-E0xx）/ compile error (spec §10.9 COMP-E0xx codes)."""


class PIRError(QCSOPEError):
    """Physical IR 錯誤（spec §11、附錄 B）/ Physical IR error.

    錯誤碼 / codes: PIR-E001 不符合 schema schema violation; PIR-E002 目標不存在 target missing;
    PIR-E003 超出致動器範圍 actuator out of range; PIR-E004 版本不符 version mismatch;
    PIR-E005 device hash 不符 device hash mismatch.
    """


class SimulationError(QCSOPEError):
    """模擬引擎錯誤（SIM-E0xx，附錄 B）/ simulation-engine error.

    錯誤碼 / codes: SIM-E001 T0 光子數或模式數超出上限 photon/mode limit exceeded; SIM-E002 主方程式
    積分失敗 master-equation integration failed.
    """


class BackendError(QCSOPEError):
    """後端執行錯誤（BACK-E0xx）/ backend execution error.

    錯誤碼 / codes（PIR 與裝置不符見 ``PIRError`` / PIR mismatches use ``PIRError``）: BACK-E002 光路無法組裝
    optical network cannot be assembled; BACK-E003 執行參數錯誤 invalid run arguments.
    """


class HardwareError(QCSOPEError):
    """真實硬體整合層的錯誤（HW-E0xx，spec §12.6）/ real-hardware integration error (spec §12.6).

    錯誤碼 / codes: HW-E001 超出安全限制 safety limit; HW-E002 driver API 版本不符 driver API version;
    HW-E003 transport 失敗 transport failure; HW-E004 零件綁定無法解析 unresolvable part binding;
    HW-E005 零件不符 capability profile part does not match its profile; HW-E006 零件檔格式錯誤 malformed
    part file; HW-E007 PDK、版圖或機械組裝 PDK, layout or mechanical assembly; HW-E008 量測資料集
    measurement dataset; HW-E009 未經人工確認 missing human approval; HW-E010 資料包 data pack.
    """
