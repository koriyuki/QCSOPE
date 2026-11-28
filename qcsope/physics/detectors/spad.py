"""SPAD（spec §7.12）：門檻式 POVM；L2 加入 dead time（非癱瘓或癱瘓）與 afterpulse。

SPAD: threshold POVM; L2 adds dead time (non-paralyzable or paralyzable) and afterpulsing::

    η(t) = 0 for t − t0 < t_dead, then η0;   afterpulse density p_ap e^{−(t−t0)/τ_ap} / τ_ap
"""

from __future__ import annotations

from typing import ClassVar

from qcsope.physics.base import ParamMap
from qcsope.physics.detectors.threshold import ThresholdDetector

__all__ = ["SPAD"]


class SPAD(ThresholdDetector):
    """矽單光子雪崩二極體 / silicon single-photon avalanche diode."""

    type_name: ClassVar[str] = "spad"
    memory_kind: ClassVar[str] = "non_paralyzable"

    def memory_parameters(self, params: ParamMap) -> dict[str, float | str]:
        t_dead = self._opt(params, "dead_time") or 0.0
        model = self.settings.get("dead_time_model", "non_paralyzable")
        return {
            "memory": model if t_dead > 0 else "none",
            "recovery_time_s": t_dead,
            "afterpulse_probability": self._opt(params, "afterpulse_probability") or 0.0,
            "afterpulse_time_s": self._opt(params, "afterpulse_time_constant") or 0.0,
        }
