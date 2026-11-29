"""AC-15.4：共用介面（§6.5 PhysicalComponent、§12.1 QuantumBackend）沒有光子專屬欄位（lint 規則）。

AC-15.4: the shared interfaces carry no photonic-only fields (a lint rule).
"""

from __future__ import annotations

import importlib.util
import inspect
import subprocess
import sys
from pathlib import Path
from types import ModuleType

from qcsope.backends.base import BackendCapabilities, Job, QuantumBackend
from qcsope.backends.virtual import VirtualBackend
from qcsope.physics.base import PhysicalComponent

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/lint_shared_interfaces.py"


def _lint() -> ModuleType:
    spec = importlib.util.spec_from_file_location("lint_shared_interfaces", TOOL)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_ac_15_4_shared_interfaces_are_neutral() -> None:
    assert _lint().check() == []


def test_ac_15_4_cli_exit_code() -> None:
    out = subprocess.run(
        [sys.executable, str(TOOL)], capture_output=True, text=True, encoding="utf-8", check=False
    )
    assert out.returncode == 0, out.stdout + out.stderr


def test_ac_15_4_rule_catches_photonic_names() -> None:
    lint = _lint()
    src = """
class QuantumBackend:
    n_photons: int
    def run(self, program, shots, herald_pattern=None): ...
    def fusionRate(self) -> float: ...
    def _private_mzi(self): ...
"""
    errs = lint.check_source(src, "QuantumBackend")
    joined = "\n".join(errs)
    assert "n_photons" in joined
    assert "herald_pattern" in joined
    assert "fusionRate" in joined
    assert "_private_mzi" not in joined  # 私有名稱不屬於介面 / private names are not the interface
    assert lint.offending_terms("trail_length") == []  # 字詞邊界 / word boundaries
    assert lint.offending_terms("dual_rail_pairs") == ["dual_rail", "rail"]


def test_ac_15_4_the_backend_abc_is_what_virtual_backend_implements() -> None:
    assert issubclass(VirtualBackend, QuantumBackend)
    assert inspect.isabstract(QuantumBackend)
    assert QuantumBackend.__abstractmethods__ >= {"configure", "calibrate", "compile", "run", "capabilities"}
    fields = set(BackendCapabilities.__dataclass_fields__)
    assert fields == {"n_qubits", "encoding", "tiers", "platform", "notes", "architecture"}
    assert callable(Job.result)
    assert "derive_dynamics" in PhysicalComponent.__abstractmethods__
