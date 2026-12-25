"""C-03：損壞的萃取快取檔要重算，不是當掉（spec §9.3 步驟 5）/ a damaged extraction-cache file is recomputed."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.channels import extract_instrument, extract_measurement, extract_preparation, extract_rotation
from qcsope.channels.extraction import read_cache
from qcsope.hardware import load_device

ROOT = Path(__file__).parents[2]
PRIMITIVES = ROOT / "devices" / "photonic" / "p1_primitives.qhdl.yaml"


def _damage(data: bytes) -> dict[str, bytes]:
    """寫入中斷、磁碟滿或壞軌留下的檔案 / what an interrupted write, a full disk or a bad sector leaves."""
    flipped = bytearray(data)
    for i in range(len(data) // 3, len(data) // 3 + 40):
        flipped[i] ^= 0xFF
    return {
        "empty": b"",
        "truncated": data[: len(data) // 2],
        "no_directory": data[:-10],
        "flipped": bytes(flipped),
        "zeros": bytes(len(data)),
        "text": b"not a zip file",
    }


def _choi(x: Any) -> np.ndarray:
    return np.concatenate([np.ravel(k) for lab in sorted(x.outcomes) for k in x.outcomes[lab]])


@pytest.mark.parametrize("damage", ["empty", "truncated", "no_directory", "flipped", "zeros", "text"])
@pytest.mark.parametrize("kind", ["instrument", "preparation"])
def test_r2_c_03_damaged_files_are_recomputed(kind: str, damage: str, tmp_path: Path) -> None:
    rd = load_device(PRIMITIVES, preset="ideal").realize(0)

    def run() -> np.ndarray:
        if kind == "instrument":
            return _choi(extract_instrument(rd, "fusion_II", cache_dir=tmp_path))
        return np.asarray(
            extract_preparation(rd, "bell_pair_heralded", cache_dir=tmp_path).state_given_herald
        )

    good = run()
    (file,) = tmp_path.rglob("*.npz")
    data = file.read_bytes()
    file.write_bytes(_damage(data)[damage])
    assert np.array_equal(run(), good)
    # 損壞的檔案被重寫，下次直接命中 / the damaged file was rewritten, so the next call hits it
    assert read_cache(file, lambda p: np.load(p, allow_pickle=False)["meta"].item()) is not None


@pytest.mark.parametrize("name", ["measurement", "rotation"])
def test_r2_c_03_single_photon_extractions_recompute_too(name: str, tmp_path: Path) -> None:
    rd = load_device(ROOT / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml", preset="ideal").realize(0)
    ports = (("mzi_q0.in0", ""), ("mzi_q0.in1", ""))
    run: Callable[[], Any]
    if name == "measurement":

        def run() -> Any:
            return extract_measurement(rd, ports, ("det_r0", "det_r1"), None, cache_dir=tmp_path)

    else:

        def run() -> Any:
            return extract_rotation(rd, ports, ("mzi_q0.out0", "mzi_q0.out1"), None, cache_dir=tmp_path)

    good = _choi(run())
    (file,) = tmp_path.rglob("*.npz")
    file.write_bytes(file.read_bytes()[: file.stat().st_size // 2])
    assert np.array_equal(_choi(run()), good)
