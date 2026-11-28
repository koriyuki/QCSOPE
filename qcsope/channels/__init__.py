"""通道萃取：物理 → 雜訊 instrument（spec §9）。CP3：單光子量測基元；多光子基元於 CP6 加入。

Channel extraction: physics -> noise instruments (spec §9). CP3: single-photon measurement
primitives; multi-photon primitives arrive in CP6.
"""

from qcsope.channels.extraction import (
    MEASUREMENT_OUTCOMES,
    Instrument,
    Provenance,
    effects_from_probabilities,
    extract_measurement,
    kraus_from_effect,
)

__all__ = [
    "MEASUREMENT_OUTCOMES",
    "Instrument",
    "Provenance",
    "effects_from_probabilities",
    "extract_measurement",
    "kraus_from_effect",
]
