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

import numpy as np

from qcsope.errors import BackendError
from qcsope.hardware import Device
from qcsope.results import Result

__all__ = [
    "BackendCapabilities",
    "Job",
    "QuantumBackend",
    "checked_count",
    "checked_interval",
    "checked_seed",
    "checked_shots",
]


def _integer(value: Any, low: int) -> bool:
    return isinstance(value, int | np.integer) and not isinstance(value, bool) and int(value) >= low


def checked_count(name: str, value: Any) -> int:
    """正整數的引數；不強制轉型 / an argument that must be a positive integer, never coerced.

    Raises:
        BackendError: BACK-E003。
    """
    if not _integer(value, 1):
        raise BackendError(
            "BACK-E003",
            f"{name} 必須為正整數（得到 {value!r}）",
            f"{name} must be a positive integer (got {value!r})",
            f"給 {name}=1000 之類的整數；浮點數先以 int() 轉換",
            f"give an integer such as {name}=1000; convert a float with int()",
        )
    return int(value)


def checked_interval(value: Any) -> float:
    """存檔間隔（秒）：≥ 0，可為無限大（從不存檔）/ a checkpoint interval in seconds: ≥ 0, infinity for never.

    Raises:
        BackendError: BACK-E003。
    """
    if isinstance(value, bool) or not isinstance(value, int | float | np.number) or not value >= 0:  # NaN
        raise BackendError(
            "BACK-E003",
            f"checkpoint_every_s 必須 ≥ 0（得到 {value!r}）",
            f"checkpoint_every_s must be ≥ 0 (got {value!r})",
            "給以秒計的間隔，例如 600；math.inf 表示從不存檔",
            "give an interval in seconds, e.g. 600; math.inf means never",
        )
    return float(value)


def checked_shots(shots: Any) -> int:
    """正整數的 shots；不強制轉型 / shots as a positive integer, never coerced.

    Raises:
        BackendError: BACK-E003。
    """
    return checked_count("shots", shots)


def checked_seed(seed: Any) -> int:
    """非負整數的 seed；不強制轉型，否則 1.7 與 1 會得到相同的亂數 / a non-negative integer seed, never coerced:
    otherwise 1.7 and 1 would give the same random numbers.

    Raises:
        BackendError: BACK-E003。
    """
    if not _integer(seed, 0):
        raise BackendError(
            "BACK-E003",
            f"seed 必須為非負整數（得到 {seed!r}）",
            f"seed must be a non-negative integer (got {seed!r})",
            "給 0 以上的整數，例如 seed=0；同一個 seed 得到相同的亂數",
            "give an integer ≥ 0 such as seed=0; the same seed gives the same random numbers",
        )
    return int(seed)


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
        #: 每次執行都不同；與結果無關，所以不用根 seed / unique per run and no part of the result, hence not seeded
        self.id = uuid.uuid4().hex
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
