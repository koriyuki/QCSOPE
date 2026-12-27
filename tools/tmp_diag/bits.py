"""Temporary diagnosis of bit differences on Windows (removed before merging)."""

import os
import pathlib
import subprocess
import sys
import tempfile

sys.path[:0] = ["tests"]

if __name__ == "__main__":
    if len(sys.argv) > 1:
        from fbqc_helpers import p2_backend

        from qcsope.algorithms import shor_circuit
        from qcsope.backends import run_resumable
        from qcsope.compiler.compile import CompileOptions

        r = run_resumable(
            p2_backend("ideal", seed=3),
            shor_circuit(15, 7, "compiled").to_ir(),
            24,
            pathlib.Path(tempfile.mkdtemp()),
            seed=5,
            options=CompileOptions(multiplexing=64),
            chunk_shots=4,
        )
        assert r is not None
        print("SIG", sys.argv[1], sorted((r.weights or {}).items()), flush=True)
    else:
        avx = "AVX512F AVX512CD AVX512_SKX AVX512_CLX AVX512_CNL AVX512_ICL AVX512_SPR"
        for name, env in {
            "cpp": {},
            "numpy": {"QCSOPE_DISABLE_CPP": "1"},
            "threads2": {"OPENBLAS_NUM_THREADS": "2", "OMP_NUM_THREADS": "2"},
            "threads4": {"OPENBLAS_NUM_THREADS": "4", "OMP_NUM_THREADS": "4"},
            "haswell": {"OPENBLAS_CORETYPE": "Haswell"},
            "skylakex": {"OPENBLAS_CORETYPE": "SkylakeX"},
            "zen": {"OPENBLAS_CORETYPE": "Zen"},
            "sandybridge": {"OPENBLAS_CORETYPE": "Sandybridge"},
            "np-no512": {"NPY_DISABLE_CPU_FEATURES": avx},
        }.items():
            subprocess.run([sys.executable, __file__, name], env={**os.environ, **env}, check=False)
