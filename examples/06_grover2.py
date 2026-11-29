"""06 — Grover-2（無 QEC，T1）與報告。

06 — Grover-2 without QEC on the FBQC device (T1), with its report.

**[中]** ``fbqc_report`` 比較 P(success | accepted)、接受率與理想分布的 TVD，並列出資源。
**[EN]** ``fbqc_report`` compares P(success | accepted), the accepted fraction and the TVD to the ideal
distribution, and lists the resources.
"""

from __future__ import annotations

from _common import DEVICES, shots

from qcsope.algorithms import grover
from qcsope.analysis import fbqc_report
from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions

vb = VirtualBackend(DEVICES / "photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T1", seed=3)
rep = fbqc_report(vb, grover(2, "11"), shots=shots(10_000, 200), options=CompileOptions(multiplexing=64))
print(rep.show())
