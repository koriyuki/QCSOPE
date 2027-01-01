"""記憶實驗的規模量測（spec §23.6 規模目標）：時間、記憶體與 p_L，錯誤率全部由裝置的物理模型推導。
Scale of the memory experiment (spec §23.6 scale target): time, memory and p_L, with every error rate derived
from the device's physical models.

    python tools/qec_scale.py 3 5 7 11 15 --check

每個距離在自己的行程中執行，所以記憶體峰值互不影響 / every distance runs in its own process, so the memory peaks
do not mix.
"""

from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

DEVICE = Path(__file__).resolve().parents[1] / "devices/photonic/p2_fbqc_small.qhdl.yaml"
#: 每個距離的上限 / the limits of every distance
MAX_SECONDS, MAX_BYTES = 30.0, 1e9


def peak_memory_bytes() -> int | None:
    """行程的記憶體峰值；Windows 沒有 ``resource`` 模組時為 None / the process's peak memory, None where the
    ``resource`` module is missing (Windows)."""
    try:
        import resource
    except ImportError:
        return None
    scale = 1 if sys.platform == "darwin" else 1024
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * scale


def measure(d: int, shots: int, decoder: str, efficiency: float) -> dict[str, Any]:
    from qcsope.hardware import load_device
    from qcsope.qec import (
        MWPMDecoder,
        UnionFindDecoder,
        build_fbqc_lattice,
        device_qec_model,
        lattice_model,
    )
    from qcsope.qec.experiment import run_memory
    from qcsope.rng import make_generator

    overrides = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": efficiency}
    device = load_device(DEVICE, preset="ideal", overrides=overrides).realize(1)
    lattice = build_fbqc_lattice(d, d, "ring6_encoded22")
    lem = lattice_model(lattice, device_qec_model(device), 0.0)
    dec = MWPMDecoder() if decoder == "mwpm" else UnionFindDecoder()
    t0 = time.perf_counter()
    fails, _, _, _ = run_memory(lattice, lem, dec, shots, make_generator(d))
    seconds = time.perf_counter() - t0
    p_erase, p_flip = (float(x.mean()) for x in lem.marginals())
    return {
        "d": d,
        "shots": shots,
        "decoder": decoder,
        "p_erase": p_erase,
        "p_flip": p_flip,
        "failures": int(fails.sum()),
        "p_logical": float(fails.mean()),
        "seconds": round(seconds, 2),
        "peak_memory_bytes": peak_memory_bytes(),
    }


def missed(results: list[dict[str, Any]]) -> list[str]:
    """沒達到的目標 / the targets that were missed."""
    out = []
    for r in results:
        if r["seconds"] >= MAX_SECONDS:
            out.append(f"d = {r['d']}: {r['seconds']} s >= {MAX_SECONDS:g} s")
        if r["peak_memory_bytes"] is not None and r["peak_memory_bytes"] >= MAX_BYTES:
            out.append(f"d = {r['d']}: {r['peak_memory_bytes'] / 1e9:.2f} GB >= {MAX_BYTES / 1e9:g} GB")
    for a, b in itertools.pairwise(results):
        if b["p_logical"] >= a["p_logical"]:
            out.append(f"p_L(d = {b['d']}) = {b['p_logical']} >= p_L(d = {a['d']}) = {a['p_logical']}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("distances", type=int, nargs="+")
    ap.add_argument("--shots", type=int, default=100_000)
    ap.add_argument("--decoder", choices=["mwpm", "union_find"], default="mwpm")
    ap.add_argument("--efficiency", type=float, default=0.98, help="SNSPD system efficiency")
    ap.add_argument("--check", action="store_true", help="fail if a target of spec §23.6 is missed")
    a = ap.parse_args(argv)
    if len(a.distances) == 1 and not a.check:
        print(json.dumps(measure(a.distances[0], a.shots, a.decoder, a.efficiency)), flush=True)
        return 0
    options = ["--shots", str(a.shots), "--decoder", a.decoder, "--efficiency", str(a.efficiency)]
    results = []
    for d in a.distances:
        command = [sys.executable, __file__, str(d), *options]
        line = subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout
        print(line, end="", flush=True)
        results.append(json.loads(line))
    problems = missed(results) if a.check else []
    print("\n".join(problems), end="\n" if problems else "", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
