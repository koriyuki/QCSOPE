"""Temporary pytest plug-in: compare every T1 chunk with the first run on the same random stream."""

import os
import pathlib

import bits
import numpy as np

SEEN = {}


def pytest_configure(config):
    import qcsope.engines.t1.engine as e

    bits.install()
    real = e.T1Engine.run_pattern

    def run_pattern(self, pattern, shots, *a, **k):
        key = (repr(self.rng.bit_generator.state), shots, sorted(k))
        key = repr(key)
        bits.TRACE.clear()
        r = real(self, pattern, shots, *a, **k)
        got = [(repr(r.weights), list(bits.TRACE))]
        if key in SEEN:
            lines = bits.diff("chunk rerun", SEEN[key], got)
            if lines[0].startswith("DIFF"):
                with pathlib.Path("diag.txt").open("a", encoding="utf-8") as f:
                    f.write("\n".join([f"pid {os.getpid()}", *lines, ""]))
        else:
            SEEN[key] = got
        return r

    e.T1Engine.run_pattern = run_pattern
    assert np is not None
