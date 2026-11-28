"""SNSPD（spec §7.12）：L1 門檻式 POVM；reset 恢復曲線於 CP4 加入。

SNSPD: L1 threshold POVM; the reset recovery curve arrives in CP4.
"""

from __future__ import annotations

from typing import ClassVar

from qcsope.physics.detectors.threshold import ThresholdDetector

__all__ = ["SNSPD"]


class SNSPD(ThresholdDetector):
    """超導奈米線單光子探測器 / superconducting nanowire single-photon detector."""

    type_name: ClassVar[str] = "snspd"
