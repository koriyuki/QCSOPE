"""03 — Hong–Ou–Mandel 干涉：延遲掃描（T0 多光子引擎）。

03 — Hong–Ou–Mandel interference: a delay scan with the T0 multi-photon engine.

**[中]** 兩個 Lorentzian 單光子（輻射壽命 τ = 150 ps）進入 50:50 分光器；符合機率 P(1,1)(Δ) =
(1 − e^{−|Δ|/τ})/2 由永久式與波包重疊（Gram 矩陣）算出，不使用任何理想閘。
**[EN]** Two Lorentzian photons (τ = 150 ps) meet on a 50:50 beam splitter; the coincidence probability
comes from permanents and wavepacket overlaps (the Gram matrix), with no ideal gate.
"""

from __future__ import annotations

import math

import numpy as np
from _common import shots

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork
from qcsope.engines.t0.wavepacket import ExponentialWavepacket, gram_matrix

S2 = 1 / math.sqrt(2)
net = LinearOpticalNetwork(np.array([[S2, 1j * S2], [1j * S2, S2]]), ("a", "b"), ("c", "d"))
ports = [np.eye(2, dtype=np.complex128)[k] for k in range(2)]
tau = 150e-12
eng = FockEngine()
for delay in np.linspace(-600e-12, 600e-12, shots(13, 5)):  # 掃描點數 / scan points
    g = gram_matrix([ExponentialWavepacket(1 / tau, 0.0), ExponentialWavepacket(1 / tau, float(delay))])
    p11 = eng.output_distribution(net, ports, g).get((1, 1), 0.0)
    bar = "#" * round(60 * p11)
    print(f"Δ = {delay * 1e12:7.1f} ps  P(1,1) = {p11:.4f}  {bar}")
