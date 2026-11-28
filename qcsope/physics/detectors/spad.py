"""SPAD（spec §7.12）：L1 門檻式 POVM；dead time 與 afterpulse 於 CP4 加入。

SPAD: L1 threshold POVM; dead time and afterpulsing arrive in CP4.
"""

from __future__ import annotations

from typing import ClassVar

from qcsope.physics.detectors.threshold import ThresholdDetector

__all__ = ["SPAD"]


class SPAD(ThresholdDetector):
    """矽單光子雪崩二極體 / silicon single-photon avalanche diode."""

    type_name: ClassVar[str] = "spad"
