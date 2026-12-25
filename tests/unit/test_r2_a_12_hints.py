"""R2-A-12：修正建議的輔助函式，以及命令列有代碼的訊息（spec §19.1 要求 2、§27.B）。

R2-A-12: the helpers of the fix hints, and the messages of the command line that carry a code (spec §19.1
requirement 2, §27.B).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qcsope.cli import main
from qcsope.errors import choices, coded_warning
from qcsope.units import parse_quantity, unit_example

ROOT = Path(__file__).resolve().parents[2]
P1 = str(ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml")


def test_r2_a_12_choices_put_the_closest_name_first() -> None:
    names = [f"mzi_{i}" for i in range(9)] + ["snspd_a", "snspd_b"]
    text = choices(names, "snspdb", limit=3)
    assert text.startswith("snspd_b, snspd_a, ")
    assert text.endswith("(11)")
    assert choices(["b", "a"]) == "a, b"
    assert choices([]) == "-"


def test_r2_a_12_a_coded_warning_starts_with_its_code() -> None:
    text = coded_warning("COMP-W050", "近似", "approximate", "改 A", "change A")
    assert text == "COMP-W050: 近似 / approximate (修正建議 Hint: 改 A / change A)"


@pytest.mark.parametrize("dimension", ["length", "time", "frequency", "temperature", "power", "attenuation"])
def test_r2_a_12_the_example_unit_is_accepted(dimension: str) -> None:
    unit = unit_example(dimension).split(",")[0].strip()
    assert parse_quantity({"value": 1.0, "unit": unit}, dimension) > 0.0


def _message(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    try:
        status = main(argv)
    except SystemExit as exc:  # argparse
        status = int(exc.code or 0)
    return status, capsys.readouterr().err


def test_r2_a_12_command_line_errors_carry_a_code(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = ["--out", str(tmp_path / "r" / "x")]
    qasm = tmp_path / "h.qasm"
    qasm.write_text('OPENQASM 3;\ninclude "stdgates.inc";\nqubit q;\nbit c;\nh q;\nc = measure q;\n', "utf-8")
    for argv, code, option in (
        (["qec", "--device", P1, "--shots", "0", *out], "BACK-E003", "--shots"),
        (["qec", "--device", P1, "--seed", "-1", *out], "BACK-E003", "--seed"),
        (["compile", str(qasm), "--device", P1, "--multiplexing", "4", *out], "BACK-E003", "--multiplexing"),
    ):
        status, err = _message(argv, capsys)
        assert status == 2
        assert f"[{code}]" in err
        assert option in err
        assert "Hint" in err
    status, err = _message(["data", "use"], capsys)
    assert status == 1
    assert "[HW-E010]" in err
    assert "standin" in err
    assert not (tmp_path / "r").exists()
