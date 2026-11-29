"""架構專屬的結果萃取（spec §5.5 ``qcsope.channel_extractors``；CP15）。

Architecture-specific outcome extraction (spec §5.5 ``qcsope.channel_extractors``; CP15).

萃取器以裝置的物理模型（Hamiltonian + Lindblad）執行一個 PIR 方言程式，回傳 :class:`ProgramOutcome`：
古典位元串的機率（讀出 POVM 之後）與納入的物理效應。後端只負責抽樣與 manifest。
An extractor runs a dialect program on the device physics (Hamiltonian + Lindblad) and returns a
:class:`ProgramOutcome`: probabilities of classical bitstrings (after the readout POVM) and the
effects included. The backend only samples and writes the manifest.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from qcsope.errors import SimulationError
from qcsope.hardware.registry.plugins import plugin_objects

__all__ = ["CHANNEL_EXTRACTORS", "ProgramOutcome", "channel_extractor", "load_extractor_plugins"]


@dataclass(frozen=True, slots=True)
class ProgramOutcome:
    """程式的精確結果 / exact outcome of a program.

    Attributes:
        probabilities: 位元串（clbit 0 在左）→ 機率；總和為 1 / bitstring (clbit 0 first) → probability.
        effects: 納入的物理效應詞彙 / physical-effect terms included.
        populations: 量測前每個子系統在計算子空間外的機率等診斷量 / diagnostics such as the
            population outside the computational subspace before readout.
        details: 其他純量（例如總時間）/ other scalars (e.g. total duration).
    """

    probabilities: Mapping[str, float]
    effects: tuple[str, ...] = ()
    populations: Mapping[str, float] = field(default_factory=dict)
    details: Mapping[str, float] = field(default_factory=dict)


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
        )
    return CHANNEL_EXTRACTORS[architecture]
