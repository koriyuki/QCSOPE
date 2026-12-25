"""只記住寫入值的實驗室：驅動符合性測試的儀器端 / a lab that only remembers what was written: the instrument
side of the driver conformance tests.

點擊由 shot 編號決定（不是物理模擬），只用來檢查時間標記有沒有原樣送達。
Clicks follow from the shot number (no physics); they only check that time tags arrive unchanged.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

import numpy as np
from numpy.typing import NDArray

from qcsope.backends.drivers import (
    DelayStageDriver,
    DriverSet,
    EODriver,
    FFRule,
    HeaterDriver,
    LaserDriver,
    PhotonDetectorDriver,
    SourceTuningDriver,
    SwitchDriver,
    TimeTagStream,
    TimingController,
    WaveplateDriver,
)
from qcsope.compiler.pir import PhysicalIR
from qcsope.results.events import CAUSE_UNKNOWN, EventBatch

__all__ = ["MemoryLab"]


class MemoryLab:
    """記憶體中的儀器 / in-memory instruments.

    Attributes:
        values: ``種類:通道`` → 最後寫入的值 / ``kind:channel`` → the last value written.
        sequences: 開關時序 / switch patterns.
        pir, rules, shots: 序列器收到的內容 / what the sequencer received.
    """

    def __init__(self, detectors: Iterable[str] = (), waveplates: Iterable[str] = ()) -> None:
        self.values: dict[str, float] = {}
        self.sequences: dict[str, tuple[NDArray[np.int64], NDArray[np.float64]]] = {}
        self.pir: PhysicalIR | None = None
        self.rules: tuple[FFRule, ...] = ()
        self.shots = 0
        self.waited_s = 0.0
        self.detectors = tuple(detectors)
        self.recording = False
        self.drivers = DriverSet(
            timing=_Timing(self),
            detectors=_Detectors(self),
            heater=_Power(self, "heater"),
            switch=_Switch(self),
            eo=_Voltage(self, "eo"),
            tuning=_Voltage(self, "tuning"),
            delay=_Delay(self),
            waveplates={w: _Mount(self, w) for w in waveplates},
            laser=_Laser(self),
        )

    def stream(self) -> EventBatch:
        """目前的時間標記 / the current time tags."""
        slot = self.pir.slot_s if self.pir is not None else 12.5e-9
        shots = [np.arange(j, self.shots, j + 2) for j in range(len(self.detectors))]
        det = np.concatenate([np.full(len(s), j) for j, s in enumerate(shots)]) if shots else np.zeros(0)
        shot = np.concatenate(shots) if shots else np.zeros(0)
        return EventBatch(
            shot.astype(np.int64),
            det.astype(np.int32),
            (shot + 0.25 + 0.01 * det) * slot,
            np.full(len(shot), CAUSE_UNKNOWN, np.int8),
            self.detectors,
            self.shots,
            slot,
        )


class _Part:
    def __init__(self, lab: MemoryLab, kind: str = "") -> None:
        self._lab = lab
        self._kind = kind

    def _set(self, channel: str, value: float) -> None:
        self._lab.values[f"{self._kind}:{channel}"] = float(value)

    def _get(self, channel: str) -> float:
        return self._lab.values.get(f"{self._kind}:{channel}", 0.0)


class _Power(_Part, HeaterDriver):
    def connect(self, address: str) -> None:
        del address

    def set_power(self, channel: str, watts: float) -> None:
        self._set(channel, watts)

    def get_power(self, channel: str) -> float:
        return self._get(channel)


class _Laser(_Part, LaserDriver):
    def set_power(self, channel: str, watts: float) -> None:
        self._lab.values[f"laser:{channel}"] = float(watts)

    def get_power(self, channel: str) -> float:
        return self._lab.values.get(f"laser:{channel}", 0.0)

    def set_emission(self, channel: str, on: bool) -> None:
        self._lab.values[f"emission:{channel}"] = float(on)

    def get_emission(self, channel: str) -> bool:
        return bool(self._lab.values.get(f"emission:{channel}", 0.0))


class _Voltage(_Part, EODriver, SourceTuningDriver):
    def set_voltage(self, channel: str, volts: float) -> None:
        self._set(channel, volts)

    def get_voltage(self, channel: str) -> float:
        return self._get(channel)


class _Delay(_Part, DelayStageDriver):
    def __init__(self, lab: MemoryLab) -> None:
        super().__init__(lab, "delay")

    def set_position(self, channel: str, meters: float) -> None:
        self._set(channel, meters)

    def get_position(self, channel: str) -> float:
        return self._get(channel)


class _Mount(_Part, WaveplateDriver):
    def __init__(self, lab: MemoryLab, plate: str) -> None:
        super().__init__(lab, "angle")
        self._plate = plate

    def connect(self, port: str) -> None:
        del port

    def set_angle(self, rad: float) -> None:
        self._set(self._plate, rad)

    def get_angle(self) -> float:
        return self._get(self._plate)

    def move_to(self, rad: float) -> None:
        self._set(self._plate, rad)

    def wait_until_ready(self, timeout_s: float) -> None:
        del timeout_s


class _Switch(_Part, SwitchDriver):
    def load_sequence(self, channel: str, slots: NDArray[np.int64], states: NDArray[np.float64]) -> None:
        self._lab.sequences[channel] = (np.array(slots, np.int64), np.array(states, float))


class _Detectors(_Part, PhotonDetectorDriver):
    def start(self) -> None:
        self._lab.recording = True
        self._lab.shots = 0

    def stop(self) -> None:
        self._lab.recording = False

    def get_counts(self) -> Mapping[str, int]:
        ev = self._lab.stream()
        return {d: int(np.count_nonzero(ev.detector == j)) for j, d in enumerate(ev.detector_table)}

    def get_timestamps(self) -> TimeTagStream:
        return self._lab.stream()


class _Timing(_Part, TimingController):
    def configure_sequence(self, pir: PhysicalIR) -> None:
        self._lab.pir = pir

    def load_feedforward(self, rules: Sequence[FFRule]) -> None:
        self._lab.rules = tuple(rules)

    def trigger(self, n_shots: int = 1) -> None:
        if self._lab.recording:
            self._lab.shots += int(n_shots)

    def synchronize(self) -> None:
        return None

    def wait(self, seconds: float) -> None:
        self._lab.waited_s += float(seconds)

    def identify(self) -> Mapping[str, str]:
        return {"lab": "MemoryLab"}
