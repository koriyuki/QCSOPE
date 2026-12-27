"""Temporary: every process compares its T1 chunks with the first process that ran the same chunk."""

import hashlib
import os
import pathlib
import pickle
import sys

import bits
import numpy as np

OUT = pathlib.Path(os.environ["BITS_DIR"])


def about():
    from numpy._core._multiarray_umath import __cpu_features__ as f

    on = ",".join(k for k, v in f.items() if v)
    return f"pid {os.getpid()} child {'--multiprocessing-fork' in sys.argv or 'spawn' in repr(sys.argv)} features {hashlib.md5(on.encode()).hexdigest()[:6]} threads {os.environ.get('OPENBLAS_NUM_THREADS')}"


def install(e):
    bits.install()
    real = e.T1Engine.run_pattern

    def run_pattern(self, pattern, shots, *a, **k):
        test = os.environ.get("PYTEST_CURRENT_TEST", "").split("::")[-1].split(" ")[0]
        key = repr((test, repr(self.rng.bit_generator.state), shots))
        file = OUT / (hashlib.sha256(key.encode()).hexdigest()[:20] + ".pkl")
        bits.TRACE.clear()
        r = real(self, pattern, shots, *a, **k)
        got = [(repr(sorted((r.weights or {}).items())), list(bits.TRACE))]
        me = about()
        if file.exists():
            first, ref = pickle.loads(file.read_bytes())
            lines = bits.diff("chunk", ref, got)
            with (OUT / f"log{os.getpid()}.txt").open("a", encoding="utf-8") as f:
                if lines[0].startswith("DIFF"):
                    f.write("\n".join([f"{test} | now {me} | first {first}", *lines, ""]))
                else:
                    f.write("same\n")
        else:
            tmp = file.with_suffix(f".{os.getpid()}")
            tmp.write_bytes(pickle.dumps((me, got)))
            try:
                tmp.rename(file)
            except OSError:
                tmp.unlink(missing_ok=True)
        return r

    e.T1Engine.run_pattern = run_pattern
    assert np is not None
