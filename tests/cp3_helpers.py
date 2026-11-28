"""CP3 測試共用工具 / shared helpers for the CP3 tests."""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device

ROOT = Path(__file__).resolve().parent.parent
P1 = ROOT / "devices/photonic/p1_single_qubit.qhdl.yaml"
B1 = ROOT / "devices/photonic/b1_polarization.qhdl.yaml"
DEVICES = {"p1": P1, "b1": B1}


def backend(
    platform: str,
    preset: str | None = "literature_2026",
    seed: int = 0,
    overrides: dict[str, Any] | None = None,
) -> VirtualBackend:
    """建立後端（每次新建，避免測試間共享狀態）/ a fresh backend."""
    dev = load_device(DEVICES[platform], preset=preset, overrides=overrides)
    return VirtualBackend(dev, seed=seed)


@cache
def cached_backend(platform: str, preset: str | None = "literature_2026", seed: int = 0) -> VirtualBackend:
    """唯讀用途的共享後端 / shared backend for read-only use."""
    return backend(platform, preset, seed)


def circuit(*gates: tuple[str, tuple[float, ...]]) -> QuantumCircuit:
    """單 qubit 電路 / single-qubit circuit from (gate, params) pairs."""
    qc = QuantumCircuit(1, 1)
    for name, p in gates:
        qc.append(name, (0,), p)
    qc.measure(0, 0)
    return qc


def h_circuit() -> QuantumCircuit:
    return circuit(("h", ()))


def five_sigma(p: float, n: int) -> float:
    """5σ 容差（spec §24.2）/ 5σ tolerance."""
    return 5.0 * math.sqrt(max(p * (1.0 - p), 1e-12) / n)


def accepted_p1(probs: dict[str, float]) -> float:
    """accepted shot 中 P(1) / P(1) among accepted outcomes."""
    acc = probs.get("0", 0.0) + probs.get("1", 0.0)
    return probs.get("1", 0.0) / acc


def random_u3(rng: np.random.Generator) -> tuple[float, float, float]:
    """Haar 隨機 U3 角度 / Haar-random U3 angles."""
    theta = float(2 * math.acos(math.sqrt(rng.random())))
    return theta, float(rng.uniform(-math.pi, math.pi)), float(rng.uniform(-math.pi, math.pi))
