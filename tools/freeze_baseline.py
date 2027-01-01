"""凍結替換前的基準輸出（spec §23.6）/ freeze the outputs from before the replacements (spec §23.6).

以開源套件替換自製模組之前，先把一組代表性工作負載的輸出存成 ``tests/golden/be0f5ff.json``。之後每個替換 PR
都與同一份檔案比對；檔案只能在有物理理由時以 ``--write`` 更新，並在 PR 說明原因。

Before in-house modules are replaced by open-source packages, the outputs of a set of representative workloads
are stored in ``tests/golden/be0f5ff.json``. Every replacement PR is compared with that one file; it may be
rewritten (``--write``) only for a stated physical reason.

用法 Usage: python tools/freeze_baseline.py [--write] [--only h,bell]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "be0f5ff.json"
DEVICES = ROOT / "devices" / "photonic"
BASELINE_COMMIT = "be0f5ff61c160d5317f09d64fc8932d1d8cbc114"
#: 浮點數的相對與絕對容差：跨平台的最後一位捨入 / float tolerances: last-digit rounding across platforms
RTOL, ATOL = 1e-9, 1e-12
#: 校正後的 TVD 經過非線性擬合：SciPy ``least_squares`` 停在 1e-8 並以有限差分求 Jacobian，所以同一份程式換一種
#: OpenBLAS 核心就差至多 2e-9 / the TVD after calibration went through nonlinear fits: SciPy's ``least_squares`` stops
#: at 1e-8 on a finite-difference Jacobian, so the same code on another OpenBLAS kernel moves it by up to 2e-9
FIT_ATOL = 1e-8
#: 低於閾值的裝置（AC-11.6）/ the below-threshold device of AC-11.6
NEAR_THRESHOLD = {"bf_d*.fidelity": "L1", "bf_d*.system_efficiency": 0.995}


def _p1_backend() -> Any:
    from qcsope.backends import VirtualBackend
    from qcsope.hardware import load_device

    return VirtualBackend(
        load_device(DEVICES / "p1_single_qubit.qhdl.yaml", preset="literature_2026"), seed=0
    )


def _h_circuit() -> Any:
    from qcsope.frontend import QuantumCircuit

    qc = QuantumCircuit(1, 1, name="h")
    qc.h(0)
    qc.measure(0, 0)
    return qc


def golden_h() -> dict[str, Any]:
    return {"counts": dict(_p1_backend().run(_h_circuit(), 10_000, 1).result().counts)}


def _fbqc(circuit: Any, shots: int) -> dict[str, Any]:
    from qcsope.backends import VirtualBackend
    from qcsope.compiler.compile import CompileOptions
    from qcsope.hardware import load_device

    dev = load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset="literature_2026")
    vb = VirtualBackend(dev, tier="T1", seed=3)
    res = vb.run(vb.compile(circuit, CompileOptions(multiplexing=64)), shots, 1).result()
    return {"counts": dict(res.counts), "probabilities": res.probabilities()}


def golden_bell() -> dict[str, Any]:
    from qcsope.frontend import QuantumCircuit

    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return _fbqc(qc, 1000)


def golden_grover2() -> dict[str, Any]:
    from qcsope.algorithms import grover

    return _fbqc(grover(2, "11"), 300)


def golden_shor15() -> dict[str, Any]:
    from qcsope.algorithms import shor_circuit

    return _fbqc(shor_circuit(15, 7, "iterative"), 5)


def _memory(d: int, decoder: str, shots: int) -> dict[str, Any]:
    from qcsope.hardware import load_device
    from qcsope.qec import MWPMDecoder, UnionFindDecoder, memory_experiment

    dev = load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset="ideal", overrides=NEAR_THRESHOLD)
    dec = MWPMDecoder() if decoder == "mwpm" else UnionFindDecoder()
    res = memory_experiment(dev.realize(1), d, d, shots, decoder=dec, resource="ring6_encoded22", seed=d)
    doc = res.to_json()
    lat = {k: v for k, v in doc["decoder_latency"].items() if "wall" not in k and "software" not in k}
    return {
        "shots": shots,
        "failures": round(res.p_logical.value * shots),
        "p_logical": res.p_logical.value,
        "physical_summary": doc["physical_summary"],
        "decoder_latency": lat,
    }


def golden_noise_budget() -> dict[str, Any]:
    from qcsope.analysis import noise_budget, probability_metric

    metric = probability_metric(lambda p: p.get("0", 0.0) + p.get("1", 0.0))
    nb = noise_budget(_p1_backend(), _h_circuit(), metric, shots=None, metric_name="accepted")
    return {
        "total": nb.total.value,
        "ideal": nb.ideal.value,
        "contributions": {k: v.value for k, v in nb.contributions.items()},
    }


def golden_mocklab_tvd() -> dict[str, Any]:
    from qcsope.backends import MockLab, RealBackend
    from qcsope.frontend import QuantumCircuit
    from qcsope.hardware import load_device

    dev = load_device(DEVICES / "p1_single_qubit.qhdl.yaml", preset="literature_2026")
    lab = MockLab(dev, seed=3)
    rb = RealBackend(dev, lab.drivers)

    def tvds() -> list[float]:
        twin: Any = rb.twin()
        out = []
        for t in np.linspace(0.1, math.pi - 0.1, 4):
            qc = QuantumCircuit(1, 1, name=f"ry_{t:.3f}")
            qc.ry(float(t), 0)
            qc.measure(0, 0)
            prog = rb.compile(qc)
            a = rb.run(prog, 100_000).result().probabilities(include_rejected=True)
            b = twin.exact(prog)
            out.append(0.5 * sum(abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in set(a) | set(b)))
        return out

    before = tvds()
    rb.calibrate("all")
    return {"before": before, "after": tvds()}


def golden_files() -> dict[str, Any]:
    """期刊比對結果與 conformance 向量的內容指紋（換行統一為 LF）/ content digests of the journal comparison
    and the conformance vectors (line endings normalised to LF)."""
    text = (ROOT / "data/journal/results.json").read_text(encoding="utf-8").replace("\r\n", "\n")
    return {
        "data/journal/results.json": hashlib.sha256(text.encode()).hexdigest(),
        "conformance": {p.stem: _npz_digest(p) for p in sorted((ROOT / "tests/conformance").glob("*.npz"))},
    }


def _npz_digest(path: Path) -> str:
    h = hashlib.sha256()
    with np.load(path, allow_pickle=False) as z:
        for k in sorted(z.files):
            h.update(k.encode() + str(z[k].dtype.str).encode() + str(z[k].shape).encode() + z[k].tobytes())
    return h.hexdigest()


WORKLOADS: dict[str, Callable[[], dict[str, Any]]] = {
    "h": golden_h,
    "bell": golden_bell,
    "grover2": golden_grover2,
    "shor15": golden_shor15,
    "qec_d3_union_find": lambda: _memory(3, "union_find", 2000),
    "qec_d5_union_find": lambda: _memory(5, "union_find", 1000),
    "qec_d3_mwpm": lambda: _memory(3, "mwpm", 2000),
    "qec_d5_mwpm": lambda: _memory(5, "mwpm", 100),
    "noise_budget": golden_noise_budget,
    "mocklab_tvd": golden_mocklab_tvd,
    "files": golden_files,
}


def differences(got: Any, want: Any, path: str = "", *, atol: float = ATOL) -> list[str]:
    """兩份輸出不同的地方；計數與文字須完全相同，浮點數在容差內；``after``（校正後的 TVD）用 ``FIT_ATOL`` /
    where two outputs differ: counts and strings exactly, floats within the tolerance, which is ``FIT_ATOL``
    for ``after`` (the TVD after calibration)."""
    if isinstance(want, dict) and isinstance(got, dict):
        out = [f"{path}/{k}: {'missing' if k not in got else 'new'}" for k in sorted(set(got) ^ set(want))]
        for k in sorted(set(got) & set(want)):
            out += differences(got[k], want[k], f"{path}/{k}", atol=FIT_ATOL if k == "after" else atol)
        return out
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [
            d
            for i, (a, b) in enumerate(zip(got, want, strict=True))
            for d in differences(a, b, f"{path}[{i}]", atol=atol)
        ]
    numbers = all(isinstance(x, int | float) and not isinstance(x, bool) for x in (got, want))
    if numbers and (isinstance(got, float) or isinstance(want, float)):
        same = math.isclose(got, want, rel_tol=RTOL, abs_tol=atol) or (math.isnan(got) and math.isnan(want))
    else:
        same = bool(got == want)
    return [] if same else [f"{path}: {got!r} != {want!r}"]


def compute(name: str) -> dict[str, Any]:
    """一個工作負載的輸出，經 JSON 往返 / one workload's output after a JSON round trip."""
    out: dict[str, Any] = json.loads(json.dumps(WORKLOADS[name]()))
    return out


def load() -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(GOLDEN.read_text(encoding="utf-8"))
    return doc


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--write", action="store_true", help="覆寫基準檔 / rewrite the golden file")
    ap.add_argument("--only", default="", help="逗號分隔 / comma-separated workloads")
    a = ap.parse_args(argv)
    names = [n for n in a.only.split(",") if n] or list(WORKLOADS)
    doc: dict[str, Any] = load() if GOLDEN.exists() else {"baseline_commit": BASELINE_COMMIT, "workloads": {}}
    bad = 0
    for n in names:
        got = compute(n)
        if a.write:
            doc["workloads"][n] = got
            print(f"{n}: frozen")
            continue
        diff = differences(got, doc["workloads"][n])
        bad += bool(diff)
        print(f"{n}: {'same' if not diff else 'DIFFERENT'}", *diff[:10], sep="\n  " if diff else "")
    if a.write:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
        GOLDEN.write_text(text, encoding="utf-8", newline="\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
