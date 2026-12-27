"""Temporary diagnosis of bit differences on Windows (removed before merging)."""
import collections, copy, hashlib, multiprocessing as mp, os, pathlib, random, sys, tempfile, time
import numpy as np
sys.path[:0] = ["tests"]
from fbqc_helpers import p2_backend
from qcsope.algorithms import shor_circuit
from qcsope.backends import resume, run_resumable
from qcsope.backends.fbqc import executable_pattern
from qcsope.backends.longrun import _chunk_seed_rng
from qcsope.compiler.compile import CompileOptions
from qcsope.compiler.modules import ModuleInstruments as M
from qcsope.engines.t1 import T1Engine

OPTS = CompileOptions(multiplexing=64)


def arrays(m):
    out = {}
    for k in m._meas:
        for o, v in m._meas[k].outcomes.items():
            for i, a in enumerate(v):
                out[repr(("meas", k, o, i))] = np.array(a)
    for name in ("_ctrl", "_fus", "_prep"):
        d = getattr(m, name, None)
        if isinstance(d, dict):
            for k, v in d.items():
                if name == "_ctrl":
                    out[repr((name, k))] = np.array(list(v.values()), dtype=float)
                elif hasattr(v, "outcomes"):
                    for o, ks in v.outcomes.items():
                        for i, a in enumerate(ks):
                            out[repr((name, k, o, i))] = np.array(a)
                elif hasattr(v, "state_given_herald"):
                    out[repr((name, k))] = np.array(v.state_given_herald)
    return out


def chunks(rd, known, prog, n, fresh):
    m = M(rd, known=known)
    ws = []
    for c in range(n):
        if fresh:
            m = M(rd, known=known)
        exe, _ = executable_pattern(prog, rd, m)
        r = T1Engine(64, _chunk_seed_rng(5, c)).run_pattern(exe, 4, condition_on_heralds=True, condition_on_fusions=True)
        ws.append(repr(sorted(r.weights.items())))
    return ws, arrays(m)


def job(a):
    return chunks(*a)


def cmp(tag, x, y):
    dw = [c for c, (p, q) in enumerate(zip(x[0], y[0])) if p != q]
    da = [(k, float(np.abs(x[1][k] - y[1][k]).max())) for k in x[1] if k in y[1] and not np.array_equal(x[1][k], y[1][k])]
    print(tag, "chunks", dw, "arrays", da[:6], len(da), flush=True)


if __name__ == "__main__":
    t0 = time.time()
    np.show_config() if len(sys.argv) > 1 else None
    vb = p2_backend("ideal", seed=3)
    q = shor_circuit(15, 7, "compiled").to_ir()
    prog = vb.compile(q, OPTS)
    ref = chunks(vb.realized, vb.model, prog, 6, False)
    keep = []
    for i in range(8):
        for _ in range(500):
            keep.append(bytearray(random.randrange(1, 4000)))
        random.shuffle(keep); del keep[: len(keep) // 2]
        cmp(f"same process {i}", ref, chunks(vb.realized, vb.model, prog, 6, bool(i % 2)))
    vb2 = p2_backend("ideal", seed=3)
    cmp("second backend", ref, chunks(vb2.realized, vb2.model, vb2.compile(q, OPTS), 6, False))
    with mp.get_context("spawn").Pool(4) as pool:
        for i, r in enumerate(pool.map(job, [(vb.realized, vb.model, prog, 6, False)] * 8, chunksize=1)):
            cmp(f"worker {i}", ref, r)
    base = None
    for w in (1, 4, 1, 4):
        v = copy.copy(vb); v.workers = w
        full = run_resumable(v, q, 24, pathlib.Path(tempfile.mkdtemp()), seed=5, options=OPTS, chunk_shots=4).weights
        d = pathlib.Path(tempfile.mkdtemp())
        run_resumable(v, q, 24, d, seed=5, options=OPTS, chunk_shots=4, stop_after_chunks=3)
        res = resume(d).weights
        base = base or full
        print("workers", w, full == base, res == base, full if full != base else "", res if res != base else "", flush=True)
    print("s", time.time() - t0)
