"""共用的後端介面（spec §12.1）：所有架構與真實／虛擬後端共用。

The shared backend interface (spec §12.1), common to every architecture and to real and virtual
backends.

這個介面不得含架構專屬的概念（AC-15.4，``tools/lint_shared_interfaces.py`` 檢查）。
This interface MUST NOT contain architecture-specific concepts (AC-15.4, checked by
``tools/lint_shared_interfaces.py``).
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from qcsope.hardware import Device
from qcsope.results import Result
from qcsope.rng import make_generator

__all__ = ["BackendCapabilities", "Job", "QuantumBackend"]


@dataclass(frozen=True, slots=True)
class BackendCapabilities:
    """後端能力 / backend capabilities.

    Attributes:
        n_qubits: 可用 qubit 數 / usable qubits.
        encoding: qubit 的物理編碼（由裝置描述，例如 QHDL ``device.encoding``）/ physical encoding.
        tiers: 可用的模擬層級 / available simulation tiers.
        platform: 平台標籤 / platform label.
        notes: 附註 / notes.
        architecture: QHDL ``device.architecture``。
    """

    n_qubits: int
    encoding: str
    tiers: tuple[str, ...]
    platform: str
    notes: tuple[str, ...] = field(default_factory=tuple)
    architecture: str = ""


class Job:
    """一次執行（同步完成）/ one run (completes synchronously)."""

    def __init__(self, result: Result) -> None:
        self.id = uuid.UUID(int=int(make_generator(0).integers(0, 2**63)) ^ id(result)).hex
        self._result = result

    def status(self) -> Literal["queued", "running", "done", "failed", "cancelled"]:
        return "done"

    def progress(self) -> float:
        return 1.0

    def result(self, timeout_s: float | None = None) -> Result:
        del timeout_s
        return self._result

    def cancel(self) -> None:
        """已完成的工作無法取消 / a finished job cannot be cancelled."""


class QuantumBackend(ABC):
    """spec §12.1 的共同介面 / the spec §12.1 common interface."""

    @abstractmethod
    def configure(self, device: Device | str | Path, preset: str | None = None) -> None:
        """設定裝置 / set the device."""

    @abstractmethod
    def calibrate(self, routines: Sequence[str] | Literal["all"] = "all", **options: Any) -> Any:
        """執行校正流程 / run calibration routines."""

    @abstractmethod
    def compile(self, circuit: Any, options: Any = None) -> Any:
        """把電路編譯成該架構的程式 / compile a circuit into this architecture's program."""

    @abstractmethod
    def run(self, program: Any, shots: int, seed: int | None = None) -> Job:
        """執行程式（量測是 Physical IR 的一部分）/ run a program (measurement is part of the PIR)."""

    def get_results(self, job: Job) -> Result:
        """取得結果 / fetch results."""
        return job.result()

    @abstractmethod
    def experiment(self) -> Any:
        """實驗模式（spec §18）/ experiment mode."""

    @property
    @abstractmethod
    def capabilities(self) -> BackendCapabilities:
        """後端能力 / capabilities."""
