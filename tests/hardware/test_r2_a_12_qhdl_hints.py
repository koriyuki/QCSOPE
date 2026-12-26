"""R2-A-12：QHDL 診斷的修正建議說明要改什麼，並使用檔案中的名稱與數值（spec §19.1 要求 2）。

R2-A-12: the hints of QHDL diagnostics say what to change, with the names and values of the file (spec §19.1,
requirement 2).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import qhdl_helpers as qh

from qcsope.errors import QHDLError
from qcsope.hardware import Diagnostic, QHDLValidationError, load_device


def _errors(tmp_path: Path, doc: dict[str, Any]) -> list[Diagnostic]:
    with pytest.raises(QHDLValidationError) as err:
        load_device(qh.write_yaml(tmp_path / "d.qhdl.yaml", doc))
    return [d for d in err.value.diagnostics if d.severity == "error"]


def _hint(tmp_path: Path, doc: dict[str, Any]) -> str:
    (d,) = _errors(tmp_path, doc)
    assert d.hint_zh
    assert d.hint_en
    return d.hint_en


def test_r2_a_12_a_misspelt_key_names_the_closest_ones_first(tmp_path: Path) -> None:
    doc = qh.minimal_doc()
    doc["conections"] = doc.pop("connections")
    hint = _hint(tmp_path, doc)
    assert hint.split(": ")[1].startswith("connections")


def test_r2_a_12_a_missing_key_is_named(tmp_path: Path) -> None:
    doc = qh.minimal_doc()
    del doc["device"]["architecture"]
    assert "architecture" in _hint(tmp_path, doc)


def test_r2_a_12_a_wrong_type_says_how_to_write_it(tmp_path: Path) -> None:
    doc = qh.minimal_doc()
    doc["connections"] = {"from": "wg0.out", "to": "det0.in"}
    hint = _hint(tmp_path, doc)
    assert "list" in hint


def test_r2_a_12_a_unit_error_keeps_the_hint_of_the_parser(tmp_path: Path) -> None:
    """QHDL-E010 在診斷清單中保留單位解析器的建議（之前被丟掉）/ QHDL-E010 keeps the hint of the unit parser in
    the list of diagnostics (it used to be dropped)."""
    doc = qh.minimal_doc()
    qh.component(doc, "wg0")["design"]["length"] = {"value": 10, "unit": "GHz"}
    errs = [d for d in _errors(tmp_path, doc) if d.code == "QHDL-E010"]
    assert errs
    assert all("'length', e.g. m" in d.hint_en and d.hint_zh for d in errs)


def test_r2_a_12_an_unknown_parameter_names_those_of_the_component() -> None:
    rd = load_device(
        Path(__file__).resolve().parents[2] / "devices/photonic/p1_single_qubit.qhdl.yaml"
    ).realize(0)
    cid = next(c for c, x in rd.device.components.items() if x.type == "snspd")
    with pytest.raises(QHDLError) as err:
        rd.resolve(f"{cid}.sytem_efficiency")
    assert err.value.code == "QHDL-E012"
    assert "system_efficiency" in err.value.hint_zh
    assert "system_efficiency" in err.value.hint_en
