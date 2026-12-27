"""Temporary diagnosis of bit differences on Windows (removed before merging)."""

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
            TRACE.append((f"blas rho{mat.shape}", rho.tobytes()))
            rho = np.einsum("ik,jk->ij", mat, mat.conj())
            TRACE.append((f"einsum rho{mat.shape}", rho.tobytes()))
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


def loop(n):
    from fbqc_helpers import p2_backend

    from qcsope.algorithms import shor_circuit
    from qcsope.compiler.compile import CompileOptions

    ref, lines = None, []
    keep = []
    for i in range(n):
        if i % 2 == 0:
            vb = p2_backend("ideal", seed=3)
            prog = vb.compile(shor_circuit(15, 7, "compiled").to_ir(), CompileOptions(multiplexing=64))
        for _ in range(2000):
            keep.append(bytearray(random.randrange(1, 9000)))
        random.shuffle(keep)
        del keep[: len(keep) // 2]
        got = chunks(vb.realized, vb.model, prog, 6)
        ref = ref or got
        lines += diff(f"iteration {i}", ref, got)
    return ref, lines


def diff(tag, x, y):
    lines = []
    for c, ((wa, ta), (wb, tb)) in enumerate(zip(x, y, strict=True)):
        bad = [i for i, (p, q) in enumerate(zip(ta, tb, strict=False)) if p != q]
        if not bad and wa == wb:
            continue
        i = bad[0] if bad else -1
        p, q = np.frombuffer(ta[i][1]), np.frombuffer(tb[i][1])
        lines.append(f"DIFF {tag} chunk {c} first {i} {ta[i][0]} of {len(bad)}, same weights {wa == wb}")
        lines.append("   kinds " + ", ".join(sorted({ta[k][0] for k in bad})))
        if p.shape == q.shape:
            j = np.nonzero(p != q)[0]
            lines.append(f"   at {j[:8]} of {p.shape} {p[j][:4]} {q[j][:4]} previous {ta[i - 1][0]}")
    return lines or [f"same {tag}"]


if __name__ == "__main__":
    with mp.get_context("spawn").Pool(4) as pool:
        refs = pool.map(loop, [24] * 4, chunksize=1)
    for k, (ref, lines) in enumerate(refs):
        print("process", k, *lines, sep="\n  ")
        print(*diff(f"process 0 against {k}", refs[0][0], ref), sep="\n")
