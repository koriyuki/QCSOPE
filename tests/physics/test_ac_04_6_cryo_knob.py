"""AC-04.6：ε 旋鈕（spec §7.13）。ε 從 0.01 K 到 20 K，M 與 B² 皆單調下降。

AC-04.6: the ε knob. From ε = 0.01 K to 20 K both M and B² decrease monotonically. The value goes
through the QHDL cryostat stage, the environment model and the QD model.
"""

from __future__ import annotations

import itertools

import pytest
from cp3_helpers import P1

from qcsope.hardware import load_device
from qcsope.physics import build_component, component_params
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.sources.qd import QuantumDotSource

EPS = [0.01, 0.1, 0.5, 1.0, 2.0, 4.0, 8.0, 12.0, 20.0]


def _props(eps: float, level: str, extra: dict[str, object]) -> tuple[float, float, float]:
    ov = {"cryo0.design.epsilon": {"value": eps, "unit": "K"}, "qd0.fidelity": level, **extra}
    rd = load_device(P1, preset=None, overrides=ov).realize(seed=0)
    env = EnvironmentModel.from_device(rd).nominal()
    assert env.scalar("cryo_temperature", -1.0) == pytest.approx(eps)
    qd = build_component(rd, "qd0")
    assert isinstance(qd, QuantumDotSource)
    p = qd.properties(component_params(rd, "qd0"), env)
    return p.indistinguishability, p.zpl_fraction, p.temperature_k


@pytest.mark.platform_p1
@pytest.mark.parametrize("level", ["L1", "L2"])
@pytest.mark.parametrize(
    "extra",
    [{}, {"qd0.design.pure_dephasing_temperature_coefficient": {"value": 5, "unit": "MHz/K"}}],
    ids=["phonon_sideband_only", "with_dephasing_slope"],
)
def test_ac_04_6_epsilon_knob_monotonic(level: str, extra: dict[str, object]) -> None:
    vals = [_props(e, level, extra) for e in EPS]
    ms = [v[0] for v in vals]
    b2 = [v[1] for v in vals]
    assert [v[2] for v in vals] == pytest.approx(EPS)
    assert all(a > b for a, b in itertools.pairwise(ms))
    assert all(a > b for a, b in itertools.pairwise(b2))
    assert 0.0 < b2[-1] < b2[0] <= 1.0
