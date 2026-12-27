"""Temporary diagnosis of bit differences on Windows (removed before merging)."""

import gc
import multiprocessing as mp
import random
import sys

import numpy as np

sys.path[:0] = ["tests"]
TRACE = []


def install():
    import qcsope.engines.t1.engine as e

    cls = e.T1Engine
    real_apply, real_purif, real_assembly = cls.apply_instrument, cls._purification, cls._assembly_success

    def apply(self, qubits, instr, allow=None, credit=None):
        _labels, k = self._stacked(instr, len(qubits))
        st = self.state
        TRACE.append(("psi", st.psi.tobytes()))
        if not any(int(q) in st.erased for q in qubits):
            axes = [st.labels.index(int(q)) for q in qubits]
            mat = np.moveaxis(st.tensor(), axes, list(range(len(qubits)))).reshape(2 ** len(qubits), -1)
            rho = mat @ mat.conj().T
            probs = np.einsum("rij,jk,rik->r", k, rho, k.conj())
            TRACE.append((f"kraus{k.shape}", k.tobytes()))
            TRACE.append((f"rho{mat.shape}", rho.tobytes()))
            TRACE.append((f"probs{k.shape}", probs.tobytes()))
        out = real_apply(self, qubits, instr, allow, credit)
        TRACE.append((f"weight{k.shape}", np.float64(out.weight).tobytes()))
        TRACE.append((f"post{k.shape}", self.state.psi.tobytes()))
        return out

    def purif(self, prep):
        w, v = real_purif(self, prep)
        TRACE.append(("prep", np.asarray(prep.state_given_herald).tobytes()))
        TRACE.append(("eigh w", w.tobytes()))
        TRACE.append(("eigh v", v.tobytes()))
        return w, v

    def assembly(self, *a):
        r = real_assembly(self, *a)
        TRACE.append(("assembly", np.array(r).tobytes()))
        return r

    cls.apply_instrument, cls._purification, cls._assembly_success = apply, purif, assembly


def chunks(rd, known, prog, n):
    from qcsope.backends.fbqc import executable_pattern
    from qcsope.backends.longrun import _chunk_seed_rng
    from qcsope.compiler.modules import ModuleInstruments
    from qcsope.engines.t1 import T1Engine

    if not TRACE:
        install()
    m = ModuleInstruments(rd, known=known)
    out = []
    for c in range(n):
        TRACE.clear()
        exe, _ = executable_pattern(prog, rd, m)
        r = T1Engine(64, _chunk_seed_rng(5, c)).run_pattern(
            exe, 4, condition_on_heralds=True, condition_on_fusions=True
        )
        out.append((repr(sorted(r.weights.items())), list(TRACE)))
        TRACE.append(("x", b""))
    return out


def job(a):
    return chunks(*a)


def compare(tag, x, y):
    for c, ((wa, ta), (wb, tb)) in enumerate(zip(x, y, strict=True)):
        bad = [i for i, (p, q) in enumerate(zip(ta, tb, strict=False)) if p != q]
        if bad or wa != wb:
            i = bad[0] if bad else -1
            p, q = np.frombuffer(ta[i][1]), np.frombuffer(tb[i][1])
            print(
                "DIFF", tag, "chunk", c, "first", i, ta[i][0], tb[i][0], "of", len(bad), "weights", wa == wb
            )
            if p.shape == q.shape:
                j = np.nonzero(p != q)[0]
                print("   at", j[:8], p[j][:4], q[j][:4], "previous", ta[i - 1][0], flush=True)
            return
    print("same", tag, flush=True)


if __name__ == "__main__":
    from fbqc_helpers import p2_backend

    from qcsope.algorithms import shor_circuit
    from qcsope.compiler.compile import CompileOptions

    vb = p2_backend("ideal", seed=3)
    prog = vb.compile(shor_circuit(15, 7, "compiled").to_ir(), CompileOptions(multiplexing=64))
    a = (vb.realized, vb.model, prog, 6)
    ref = chunks(*a)
    keep = []
    for i in range(25):
        for _ in range(3000):
            keep.append(bytearray(random.randrange(1, 9000)))
        random.shuffle(keep)
        del keep[: len(keep) // 2]
        gc.collect()
        compare(f"process {i}", ref, chunks(*a))
    with mp.get_context("spawn").Pool(4) as pool:
        for i, r in enumerate(pool.map(job, [a] * 12, chunksize=1)):
            compare(f"worker {i}", ref, r)
