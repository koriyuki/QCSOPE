"""錯誤訊息中英並列並附錯誤碼與修正建議（spec §19.1）/ bilingual error messages."""

from __future__ import annotations

from qcsope.errors import IdealLeakError, QCSOPEError, QHDLError, QHDLUnitError


def test_error_rendering() -> None:
    e = QHDLError("QHDL-E001", "未知元件", "unknown component", "檢查 type", "check type")
    text = str(e)
    assert text.startswith("[QHDL-E001] 未知元件 / unknown component")
    assert "檢查 type / check type" in text


def test_error_without_hint() -> None:
    assert str(QCSOPEError("X-1", "中", "en")) == "[X-1] 中 / en"


def test_subclass_codes() -> None:
    assert QHDLUnitError("a", "b").code == "QHDL-E010"
    assert isinstance(QHDLUnitError("a", "b"), QHDLError)
    assert IdealLeakError("a", "b").code == "IdealLeakError"
