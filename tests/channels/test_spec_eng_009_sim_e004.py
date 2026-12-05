"""SPEC-ENG-009（spec §9、§27.B）：違反 CP／TNI／TP 的內插 instrument 拋出 SIM-E004。

SPEC-ENG-009 (spec §9, §27.B): an interpolated instrument that violates CP/TNI/TP raises SIM-E004.
"""

from __future__ import annotations

import numpy as np
import pytest

from qcsope.channels.extraction import Instrument, Provenance
from qcsope.channels.primitives import InstrumentFamily
from qcsope.errors import SimulationError
from qcsope.physics.environment import NOMINAL_ENVIRONMENT


def _instr(scale: float) -> Instrument:
    """1→0 量測；``scale`` > 1 時總和不是 TP / a 1→0 measurement; not TP when ``scale`` > 1."""
    k0 = np.sqrt(scale) * np.array([[1.0, 0.0]], dtype=np.complex128)
    k1 = np.array([[0.0, 1.0]], dtype=np.complex128)
    prov = Provenance("sha256:x", ("c",), {}, {}, {}, "0", 0)
    return Instrument(1, 0, {"0": (k0,), "1": (k1,)}, frozenset(), {"0": (0,), "1": (1,)}, prov)


def test_spec_eng_009_family_interpolation_violation_is_sim_e004() -> None:
    axes = {"chip_temperature": np.array([290.0, 300.0])}
    ok = InstrumentFamily(axes, (_instr(1.0), _instr(1.0)), 0.0)
    assert ok.at(NOMINAL_ENVIRONMENT).tp_error() < 1e-12
    bad = InstrumentFamily(axes, (_instr(1.5), _instr(1.5)), 0.0)
    with pytest.raises(SimulationError) as e:
        bad.at(NOMINAL_ENVIRONMENT)
    assert e.value.code == "SIM-E004"
