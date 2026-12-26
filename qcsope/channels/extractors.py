"""架構專屬的結果萃取（spec §5.5 ``qcsope.channel_extractors``；CP15）。

Architecture-specific outcome extraction (spec §5.5 ``qcsope.channel_extractors``; CP15).

萃取器以裝置的物理模型（Hamiltonian + Lindblad）執行一個 PIR 方言程式，回傳 :class:`ProgramOutcome`：
古典位元串的機率（讀出 POVM 之後）與納入的物理效應。後端只負責抽樣與 manifest。
An extractor runs a dialect program on the device physics (Hamiltonian + Lindblad) and returns a
:class:`ProgramOutcome`: probabilities of classical bitstrings (after the readout POVM) and the
effects included. The backend only samples and writes the manifest.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from qcsope.errors import SimulationError, choices
from qcsope.hardware.registry.plugins import plugin_objects

__all__ = [
    "CHANNEL_EXTRACTORS",
    "MAX_OFFSET_CYCLES",
    "ProgramOutcome",
    "channel_extractor",
    "load_extractor_plugins",
    "uncalibrated_frequency_warning",
]

#: 頻率偏移 Δ 在脈衝序列時間 T 內累積的相位 2πΔT 造成的錯誤機率不超過 sin²(πΔT)；|Δ|·T 超過 0.01
#: （錯誤可達 1e-3）才警告 / a frequency offset Δ accumulates the phase 2πΔT over a pulse sequence of length
#: T and causes an error of at most sin²(πΔT); warn above |Δ|·T = 0.01 (an error of up to 1e-3)
MAX_OFFSET_CYCLES = 0.01


@dataclass(frozen=True, slots=True)
class ProgramOutcome:
    """程式的精確結果 / exact outcome of a program.

    Attributes:
        probabilities: 位元串（clbit 0 在左）→ 機率；總和為 1 / bitstring (clbit 0 first) → probability.
        effects: 納入的物理效應詞彙 / physical-effect terms included.
        populations: 量測前每個子系統在計算子空間外的機率等診斷量 / diagnostics such as the
            population outside the computational subspace before readout.
        details: 其他純量（例如總時間）/ other scalars (e.g. total duration).
        warnings: 使用者必須知道的事（寫入 manifest 的 ``warnings`` 並發出 RuntimeWarning）/ what the user
            must know (written to the manifest's ``warnings`` and issued as a RuntimeWarning).
    """

    probabilities: Mapping[str, float]
    effects: tuple[str, ...] = ()
    populations: Mapping[str, float] = field(default_factory=dict)
    details: Mapping[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


def uncalibrated_frequency_warning(
    component: str, parameter: str, actual_hz: float, known_hz: float, duration_s: float
) -> str | None:
    """實際頻率與脈衝所假設的頻率相差太多時的警告，否則為 None / the warning for an actual frequency too far
    from the one the pulses assume, else None.

    Args:
        component: 元件 id / component id.
        parameter: 決定此頻率的參數（使用者可提供其量測值）/ the parameter that sets the frequency, whose
            measured value the user can supply.
        actual_hz: 被模擬實體的頻率 / the simulated instance's frequency.
        known_hz: 編譯器假設的頻率 / the frequency the compiler assumed.
        duration_s: 脈衝序列的長度 / length of the pulse sequence.
    """
    offset = actual_hz - known_hz
    if abs(offset) * duration_s <= MAX_OFFSET_CYCLES:
        return None
    phase = 2.0 * math.pi * abs(offset) * duration_s
    path = f"{component}.{parameter}"
    return (
        f"[uncalibrated] {component}：實際頻率與控制系統所知的相差 {offset:+.3g} Hz，在 {duration_s:.3g} s 的脈衝"
        f"序列中累積 {phase:.2g} rad 的相位誤差，結果含此未校正的失諧。calibrate() 沒有量測它的流程：請以"
        f' calibration overlay 提供 {path} 的量測值，或以 fabrication="known" 執行 / '
        f"{component}: the actual frequency differs by {offset:+.3g} Hz from the one the control system knows, "
        f"a phase error of {phase:.2g} rad over the {duration_s:.3g} s pulse sequence; the results contain this "
        f"uncalibrated detuning. calibrate() has no routine that measures it: give the measured {path} in a "
        f'calibration overlay, or run with fabrication="known"'
    )


#: 架構 → 萃取器 (program, RealizedDevice, EnvironmentSample) → ProgramOutcome
CHANNEL_EXTRACTORS: dict[str, Callable[..., ProgramOutcome]] = {}
_LOADED = False


def load_extractor_plugins() -> None:
    """載入 ``qcsope.channel_extractors``（只做一次）/ load the plug-in group once."""
    global _LOADED
    if _LOADED:
        return
    for name, fn in plugin_objects("qcsope.channel_extractors").items():
        CHANNEL_EXTRACTORS.setdefault(name, fn)
    _LOADED = True


def channel_extractor(architecture: str) -> Callable[..., ProgramOutcome]:
    """架構的結果萃取器 / the outcome extractor of an architecture.

    Raises:
        SimulationError: SIM-E010，沒有已安裝的 plugin / no installed plug-in.
    """
    if architecture not in CHANNEL_EXTRACTORS:
        load_extractor_plugins()
    if architecture not in CHANNEL_EXTRACTORS:
        raise SimulationError(
            "SIM-E010",
            f"架構 '{architecture}' 沒有已安裝的結果萃取 plugin",
            f"no channel-extractor plug-in is installed for architecture '{architecture}'",
            f"安裝提供 qcsope.channel_extractors 進入點 '{architecture}' 的套件（例如 pip install -e "
            f"plugins/qcsope-superconducting）；已安裝：{choices(CHANNEL_EXTRACTORS, architecture)}",
            f"install the package that provides the entry point '{architecture}' in "
            "qcsope.channel_extractors (e.g. pip install -e plugins/qcsope-superconducting); installed: "
            f"{choices(CHANNEL_EXTRACTORS, architecture)}",
        )
    return CHANNEL_EXTRACTORS[architecture]
