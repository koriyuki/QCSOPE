"""README「真實零件」段落的命令可以照順序執行（bug.md UI-16）。

The commands of the README block "Real parts and the one-step switch" work in the order given (bug.md UI-16).
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from qcsope.cli import main

ROOT = Path(__file__).resolve().parents[2]


def _commands() -> list[list[str]]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    block = re.search(r"^### [^\n]*one-step switch.*?```bash\n(.*?)```", text, re.S | re.M)
    assert block is not None
    return [shlex.split(line, comments=True) for line in block.group(1).splitlines()]


def test_bug_ui_16_readme_hardware_block_runs_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("QCSOPE_HOME", str(tmp_path / "home"))
    for name in ("QCSOPE_DATAPACK", "QCSOPE_DATAPACKS"):
        monkeypatch.delenv(name, raising=False)
    commands = _commands()
    assert len(commands) == 11
    for program, *args in commands:
        assert program == "qcsope"
        argv = [str(ROOT / a) if a.startswith("devices/") else a for a in args]
        if argv[:2] == ["layout", "export"]:
            continue  # 需要 qcsope[layout] / needs qcsope[layout]
        if argv[0] in ("calibrate", "loop"):  # 縮短 / shorter
            argv += ["--routines", "mzi_fringe"]
        if argv[:2] == ["loop", "run"]:  # 不詢問 / without questions
            argv += ["--auto", "--shots", "1000", "--max-loops", "1"]
        code = main(argv)
        err = capsys.readouterr().err
        # 縮短的循環不一定達到門檻（1）/ the shortened loop need not reach the threshold (1)
        assert code == 0 or (argv[0] == "loop" and code == 1 and "✗" not in err), f"{argv}: {err}"
    assert (tmp_path / "bom.csv").is_file()
    assert (tmp_path / "datapacks/my_lab").is_dir()
