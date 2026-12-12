"""通道萃取：物理 → 雜訊 instrument（spec §9）。CP3：單光子量測基元；CP6：多光子糾纏基元、
twirl 與環境條件化的 instrument family。

Channel extraction: physics -> noise instruments (spec §9). CP3: single-photon measurement
primitives; CP6: multi-photon entangling primitives, twirling and environment-conditioned families.
"""

from qcsope.channels.extraction import (
    MEASUREMENT_OUTCOMES,
    ROTATION_OUTCOMES,
    Instrument,
    Provenance,
    effects_from_probabilities,
    extract_measurement,
    extract_rotation,
    kraus_from_effect,
)
from qcsope.channels.primitives import (
    P1_PRIMITIVES,
    InstrumentFamily,
    PauliErasureModel,
    PreparationFamily,
    PreparationInstrument,
    PrimitiveRef,
    choi_to_kraus,
    extract_instrument,
    extract_instrument_family,
    extract_preparation,
    twirl_to_pauli_erasure,
)

__all__ = [
    "MEASUREMENT_OUTCOMES",
    "P1_PRIMITIVES",
    "ROTATION_OUTCOMES",
    "Instrument",
    "InstrumentFamily",
    "PauliErasureModel",
    "PreparationFamily",
    "PreparationInstrument",
    "PrimitiveRef",
    "Provenance",
    "choi_to_kraus",
    "effects_from_probabilities",
    "extract_instrument",
    "extract_instrument_family",
    "extract_measurement",
    "extract_preparation",
    "extract_rotation",
    "kraus_from_effect",
    "twirl_to_pauli_erasure",
]
