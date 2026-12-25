"""R2-F-06、H-07、H-15：CLI 顯示警告、接受率與 p_L 對 p 曲線 / the CLI shows warnings, the accepted fraction and
the p_L against p curve."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qcsope.cli import main
from qcsope.results import Result

DEV = Path(__file__).resolve().parents[2] / "devices/photonic"
P2 = DEV / "p2_fbqc_small.qhdl.yaml"

H = "from qcsope.frontend import QuantumCircuit\nqc = QuantumCircuit(1, 1)\nqc.h(0)\nqc.measure(0, 0)\n"


def _qec(out: Path, *more: str, preset: str = "literature_2026") -> list[str]:
    argv = ["qec", "--device", str(P2), "--preset", preset, "--d", "2", "--rounds", "2", "--shots", "10"]
    return [*argv, "--detail-shots", "2", *more, "--out", str(out)]


def test_r2_f_06_qec_says_that_the_device_is_above_threshold(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """spec §14.1：文獻參數高於閾值時必須回報 / the system must report a device above threshold."""
    out = tmp_path / "runs" / "q"
    assert main(_qec(out)) == 0
    text = capsys.readouterr().out
    man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    (coded,) = [w for w in man["warnings"] if w.startswith("QEC-W001")]
    assert coded in text
    assert "resource-state assembly assumed ideal" in text
    assert "[verify]" in " ".join(man["warnings"])  # 逐項記錄留在 manifest / records stay in the manifest
    assert "[verify]" not in text
    doc = json.loads((out / "qec.json").read_text(encoding="utf-8"))
    assert coded in doc["result"]["warnings"]
    assert doc["result"]["erasure_threshold"] == 0.1198
    assert doc["curve"] == []


def test_r2_h_15_qec_curve(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "runs" / "c"
    assert main(_qec(out, "--curve", "0,1", "--curve-shots", "10", preset="ideal")) == 0
    doc = json.loads((out / "qec.json").read_text(encoding="utf-8"))
    assert [(p["label"], p["d"]) for p in doc["curve"]] == [
        ("x = 0", 3),
        ("x = 0", 5),
        ("x = 1", 3),
        ("x = 1", 5),
    ]
    text = capsys.readouterr().out
    assert "x = 1, d = 5: p = " in text
    assert "QEC-W001" not in text  # 理想裝置低於閾值 / the ideal device is below threshold


@pytest.mark.parametrize("bad", ["", "a", "0,1.5", "0,,1", "nan", "-1"])
def test_r2_h_15_bad_curves_are_usage_errors(
    bad: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "runs" / "b"
    assert main(_qec(out, f"--curve={bad}")) == 2
    assert "--curve" in capsys.readouterr().err
    assert not out.exists()


def test_r2_h_15_bad_curve_shots(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "runs" / "b"
    assert main(_qec(out, "--curve", "0", "--curve-shots", "0")) == 2
    assert "--curve-shots" in capsys.readouterr().err
    assert not out.exists()


@pytest.mark.platform_b1
def test_r2_h_07_run_shows_the_accepted_fraction(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """機率是「被接受的 shot 之中」的；以前不顯示接受率，而沒有任何 shot 被接受時只印空的一行 / the
    probabilities are among accepted shots; the fraction was not shown, and without an accepted shot the
    command printed an empty line."""
    circ = tmp_path / "h.py"
    circ.write_text(H, encoding="utf-8")
    for name, some in (("p1_single_qubit", True), ("b1_polarization", False)):
        dev, out = str(DEV / f"{name}.qhdl.yaml"), tmp_path / "runs" / name
        assert main(["run", str(circ), "--device", dev, "--shots", "20", "--out", str(out)]) == 0
        text = capsys.readouterr().out
        res = Result.load(out)
        assert f"accepted_fraction = {res.accepted_fraction:.4g}" in text
        assert (res.accepted_fraction > 0.0) == some  # 前提 / the premise
        assert ("P(" in text) == some
        assert ("no shot was accepted, so there are no probabilities" in text) != some
