"""CP8（FBQC）測試共用工具 / shared helpers for the CP8 (FBQC) tests."""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.frontend import QuantumCircuit
from qcsope.hardware import RealizedDevice, device_from_mapping
from qcsope.hardware.yamlio import safe_load

ROOT = Path(__file__).resolve().parent.parent
P2 = ROOT / "devices/photonic/p2_fbqc_small.qhdl.yaml"


#: P2 的時序電子學設為 L1：ideal 預設下 L0 電子學是瞬時的（§4.4），測試 feed-forward 延遲時需要真實的鏈 /
#: P2 timing electronics at L1: under the ideal preset L0 electronics are instantaneous (§4.4), so
#: feed-forward latency tests need the real chain
REAL_ELECTRONICS: dict[str, Any] = {"tt0.fidelity": "L1", "fpga0.fidelity": "L1", "dec0.fidelity": "L1"}


@cache
def _doc() -> dict[str, Any]:
    return dict(safe_load(P2.read_text(encoding="utf-8")))


def p2_device(
    preset: str | None = "ideal",
    *,
    edit: Callable[[dict[str, Any]], None] | None = None,
    overrides: dict[str, Any] | None = None,
    seed: int = 1,
) -> RealizedDevice:
    """P2 FBQC 裝置的一個實體，可修改 QHDL 文件 / one P2 instance, optionally editing the QHDL document."""
    doc = copy.deepcopy(_doc())
    if edit is not None:
        edit(doc)
    return device_from_mapping(doc, preset=preset, overrides=overrides, base_dir=P2.parent).realize(seed)


@cache
def p2_cached(preset: str | None = "ideal", seed: int = 1) -> RealizedDevice:
    """未修改的 P2 實體（快取）/ the unmodified P2 instance (cached)."""
    return p2_device(preset, seed=seed)


def bell() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def ghz3() -> QuantumCircuit:
    qc = QuantumCircuit(3, 3, name="ghz3")
    qc.h(0)
    qc.cx(0, 1)
    qc.cx(1, 2)
    for q in range(3):
        qc.measure(q, q)
    return qc


def grover2() -> QuantumCircuit:
    """2-qubit Grover，標記 |11⟩ / 2-qubit Grover marking |11⟩."""
    qc = QuantumCircuit(2, 2, name="grover2")
    for gate in ("h", "cz", "h", "x", "cz", "x", "h"):
        if gate == "cz":
            qc.cz(0, 1)
        else:
            for q in (0, 1):
                getattr(qc, gate)(q)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def ry_wires(n: int, theta: float = 0.7) -> QuantumCircuit:
    """每條線一個 ry(θ)（需要 feed-forward 鏈）/ one ry(θ) per wire (needs a feed-forward chain)."""
    qc = QuantumCircuit(n, n, name=f"ry{n}")
    for q in range(n):
        qc.ry(theta, q)
        qc.measure(q, q)
    return qc


_ONE_Q = ("h", "x", "y", "z", "s", "sdg", "t", "tdg")
_ROT = ("rx", "ry", "rz")
_TWO_Q = ("cx", "cz", "swap")
_THREE_Q = ("ccx", "ccz", "cswap")


def random_circuit(rng: np.random.Generator, n: int, depth: int, measure: bool = False) -> QuantumCircuit:
    """隨機電路（含 u、旋轉、2/3-qubit 閘）/ a random circuit with u, rotations and 2/3-qubit gates."""
    qc = QuantumCircuit(n, n, name=f"rand{n}x{depth}")
    for _ in range(depth):
        r = rng.random() if n > 1 else 0.65 * rng.random()
        if r < 0.3:
            getattr(qc, str(rng.choice(_ONE_Q)))(int(rng.integers(n)))
        elif r < 0.5:
            getattr(qc, str(rng.choice(_ROT)))(float(rng.uniform(-math.pi, math.pi)), int(rng.integers(n)))
        elif r < 0.65:
            a, b, c = (float(x) for x in rng.uniform(-math.pi, math.pi, 3))
            qc.u(a, b, c, int(rng.integers(n)))
        elif r < 0.9 or n < 3:
            q = rng.permutation(n)[:2]
            getattr(qc, str(rng.choice(_TWO_Q)))(int(q[0]), int(q[1]))
        else:
            q = rng.permutation(n)[:3]
            getattr(qc, str(rng.choice(_THREE_Q)))(int(q[0]), int(q[1]), int(q[2]))
    if measure:
        for q in range(n):
            qc.measure(q, q)
    return qc


def binomial_sigma(p: float, n: int) -> float:
    return math.sqrt(max(p * (1.0 - p), 1e-12) / n)


def p2_backend(
    preset: str | None = "ideal",
    *,
    overrides: dict[str, Any] | None = None,
    seed: int = 1,
    sampling: str = "auto",
) -> Any:
    """P2 裝置上的 VirtualBackend（T1）/ a VirtualBackend (T1) on the P2 device."""
    from qcsope.backends import VirtualBackend

    dev = device_from_mapping(copy.deepcopy(_doc()), preset=preset, overrides=overrides, base_dir=P2.parent)
    return VirtualBackend(dev, tier="T1", seed=seed, sampling=sampling)  # type: ignore[arg-type]
