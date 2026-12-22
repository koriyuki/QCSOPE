"""SPEC-ENG-010：``workers="auto"`` 只在 spawn 安全時平行（spec §12.2）。

SPEC-ENG-010: ``workers="auto"`` goes parallel only when spawning is safe: a script without an
``if __name__ == "__main__":`` guard would re-run from the top in every spawned worker, so ``"auto"``
stays serial there; guarded scripts, modules and ``-c`` may spawn.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = "from qcsope.backends.executor import resolve_workers, spawn_safe\n"


def _run(code: list[str], tmp_path: Path) -> str:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), os.environ.get("PYTHONPATH", "")])}
    return subprocess.run(
        [sys.executable, *code], capture_output=True, text=True, check=True, env=env, cwd=tmp_path
    ).stdout.strip()


def test_spec_eng_010_unguarded_script_stays_serial(tmp_path: Path) -> None:
    f = tmp_path / "script.py"
    f.write_text(PROBE + "print(spawn_safe(), resolve_workers('auto', 8, 10.0))\n", encoding="utf-8")
    assert _run([str(f)], tmp_path) == "False 1"


def test_spec_eng_010_guarded_script_and_c_may_spawn(tmp_path: Path) -> None:
    f = tmp_path / "script.py"
    f.write_text(PROBE + "if __name__ == '__main__':\n    print(spawn_safe())\n", encoding="utf-8")
    assert _run([str(f)], tmp_path) == "True"
    assert _run(["-c", PROBE + "print(spawn_safe())"], tmp_path) == "True"
