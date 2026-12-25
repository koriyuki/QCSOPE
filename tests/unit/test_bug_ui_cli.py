"""命令列引數與電路檔（bug.md UI-17、UI-18、UI-19）。

Command-line arguments and circuit files (bug.md UI-17, UI-18, UI-19).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from qcsope.analysis.what_if import bundle_what_if
from qcsope.cli import load_circuit, main
from qcsope.experiment.presets import device_path

P1 = str(device_path("p1_single_qubit"))
H = """from qcsope import QuantumCircuit
circuit = QuantumCircuit(1, 2, name="h").h(0).measure(0, 0)
"""


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("cli")
    (root / "h.py").write_text(H, encoding="utf-8")
    out = root / "runs" / "h"
    assert main(["run", str(root / "h.py"), "--device", P1, "--shots", "100", "--out", str(out)]) == 0
    return out


@pytest.mark.parametrize("key", ["zz", "0", "000", "0 1", "２１"])
def test_bug_ui_17_impossible_metric_is_refused(
    key: str, bundle: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["budget", str(bundle), "--metric", key]) == 2
    assert "must be 2 characters of 0 and 1" in capsys.readouterr().err
    assert not (bundle / "noise_budget.json").exists()
    with pytest.raises(ValueError, match="must be 2 characters"):
        bundle_what_if(bundle, {"detector_efficiency": 0.6}, metric_key=key)


def test_bug_ui_17_possible_metric_is_used(bundle: Path) -> None:
    # 沒出現過的結果也可以問 / an outcome that never occurred may be asked for
    assert "01" not in json.loads((bundle / "results.json").read_text(encoding="utf-8"))["counts"]
    out = bundle_what_if(bundle, {"detector_efficiency": 0.6}, metric_key="01")
    assert out["metric"] == "P(01)"
    assert out["baseline"]["value"] == 0.0


@pytest.mark.parametrize(
    "argv",
    [
        ["loop", "run", "--device", P1, "--auto", "--max-loops", "0"],
        ["suggest", "--device", P1, "--top", "-1"],
        ["dashboard", "--port", "99999"],
    ],
)
def test_bug_ui_18_numbers_out_of_range_are_refused(
    argv: list[str], capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as err:
        main(argv)
    assert err.value.code == 2
    assert "must be an integer" in capsys.readouterr().err


def test_bug_ui_19_circuit_file_imports_its_neighbours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "bug_ui_19_helper.py").write_text(
        "def name() -> str:\n    return 'from helper'\n", encoding="utf-8"
    )
    (tmp_path / "circuit.py").write_text(
        "from bug_ui_19_helper import name\nfrom qcsope import QuantumCircuit\n"
        "circuit = QuantumCircuit(1, name=name())\n",
        encoding="utf-8",
    )
    monkeypatch.delitem(sys.modules, "bug_ui_19_helper", raising=False)
    before = list(sys.path)
    assert load_circuit(tmp_path / "circuit.py").name == "from helper"
    monkeypatch.chdir(tmp_path)
    monkeypatch.delitem(sys.modules, "bug_ui_19_helper")
    assert load_circuit("circuit.py").name == "from helper"
    assert sys.path == before
    (tmp_path / "broken.py").write_text("raise RuntimeError('x')\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        load_circuit("broken.py")
    assert sys.path == before
