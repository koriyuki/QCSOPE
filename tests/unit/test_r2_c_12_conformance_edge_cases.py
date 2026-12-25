"""C-12：conformance 向量涵蓋 n = 0、n = 1、最大尺寸與接近么正的擴張，且稽核工具會檢查（spec §27.D）。

C-12: the conformance vectors cover n = 0, n = 1, the largest sizes and near-unitary dilations, and the
audit tool checks it (spec §27.D).
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from types import ModuleType

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
VEC = ROOT / "tests" / "conformance"


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("mojo_audit_c12", ROOT / "tools" / "mojo_audit.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _inputs(name: str) -> list[list[np.ndarray]]:
    with np.load(VEC / f"{name}.npz", allow_pickle=False) as z:
        out = []
        for i in range(int(z["n_cases"])):
            keys = sorted(
                (k for k in z.files if k.startswith(f"c{i}.in.")), key=lambda k: int(k.split(".")[2])
            )
            out.append([np.array(z[k]) for k in keys])
        return out


def test_r2_c_12_fock_edges() -> None:
    cases = _inputs("fock_amplitudes")
    assert {0, 1, 64} <= {c[0].shape[0] for c in cases}
    assert any(c[0].shape[0] > 1 and c[1].sum() == 0 for c in cases)  # 真空輸入 / vacuum input
    assert max(int(c[1].sum()) for c in cases) == 8  # §8.1 max_photons


def test_r2_c_12_near_unitary_dilation() -> None:
    gaps = [1.0 - np.linalg.svd(c[0], compute_uv=False) ** 2 for c in _inputs("dilate_lossy") if c[0].size]
    assert any(np.any((g > 1e-13) & (g < 1e-9)) for g in gaps)


def test_r2_c_12_no_shot_frames() -> None:
    assert any(c[0].shape[0] > 0 and c[0].shape[1] == 0 for c in _inputs("frame_cz_layer"))


def test_r2_c_12_audit_reports_missing_edge_cases(tmp_path: Path) -> None:
    pkg = tmp_path / "qcsope"
    shutil.copytree(ROOT / "qcsope/kernels", pkg / "kernels", ignore=shutil.ignore_patterns("__pycache__"))
    dst = tmp_path / "tests/conformance"
    shutil.copytree(VEC, dst, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    shutil.copy(ROOT / "spec.md", tmp_path / "spec.md")
    tool = _tool()
    assert tool.audit(pkg, tmp_path) == []
    # 只留前六個案例（舊的向量）/ keep only the first six cases, as the vectors were before
    with np.load(dst / "dilate_lossy.npz", allow_pickle=False) as z:
        kept = {k: z[k] for k in z.files if k.split(".")[0] in {f"c{i}" for i in range(6)} or "." not in k}
    kept["n_cases"] = np.int64(6)
    np.savez(dst / "dilate_lossy.npz", **kept)
    text = "\n".join(str(v) for v in tool.audit(pkg, tmp_path))
    assert "dilate_lossy.npz" in text
    assert "no conformance case of size 0" in text
    assert "largest conformance case is below 64" in text
