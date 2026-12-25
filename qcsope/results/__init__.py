"""事件串流、解碼與 Result 物件（spec §13）。

Event stream, decoding and the Result object (spec §13).
"""

from qcsope.results.decode import SHOT_CLASSES, DecodedShots, classify_clicks, decode_events
from qcsope.results.events import (
    CAUSE_AFTERPULSE,
    CAUSE_DARK,
    CAUSE_MULTI,
    CAUSE_PHOTON,
    CAUSE_UNKNOWN,
    EventBatch,
)
from qcsope.results.result import (
    B1_LABEL_EN,
    B1_LABEL_ZH,
    Estimate,
    ModelUncertainty,
    Result,
    classical_fidelity,
    platform_label_for,
    total_variation,
    wilson_interval,
)

__all__ = [
    "B1_LABEL_EN",
    "B1_LABEL_ZH",
    "CAUSE_AFTERPULSE",
    "CAUSE_DARK",
    "CAUSE_MULTI",
    "CAUSE_PHOTON",
    "CAUSE_UNKNOWN",
    "SHOT_CLASSES",
    "DecodedShots",
    "Estimate",
    "EventBatch",
    "ModelUncertainty",
    "Result",
    "classical_fidelity",
    "classify_clicks",
    "decode_events",
    "platform_label_for",
    "total_variation",
    "wilson_interval",
]
