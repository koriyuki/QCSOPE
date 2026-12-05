"""SPEC-ENG-009（spec §9.3、§27.B）：違反 CP／TNI／TP 的內插 instrument 拋出 SIM-E004；
``extract_instrument`` 的 ``engine``、``tomography="sampled"`` 與 ``shots``。

SPEC-ENG-009 (spec §9.3, §27.B): an interpolated instrument that violates CP/TNI/TP raises
SIM-E004; ``extract_instrument`` takes ``engine``, ``tomography="sampled"`` and ``shots``.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import numpy as np
import pytest

from qcsope.channels.extraction import Instrument, Provenance
from qcsope.channels.primitives import InstrumentFamily, extract_instrument
from qcsope.engines.t0.fock import FockEngine
from qcsope.errors import SimulationError
from qcsope.experiment.presets import device_path
from qcsope.hardware import RealizedDevice, load_device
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


# -- 抽樣層析與 engine 參數 / sampled tomography and the engine parameter ------------------------
@cache
def _rd() -> RealizedDevice:
    return load_device(device_path("p1_primitives"), preset="literature_2026").realize(seed=0)


@cache
def _exact() -> Instrument:
    return extract_instrument(_rd(), "fusion_II")


def _tvd(a: Instrument, b: Instrument) -> float:
    return max(
        0.5
        * sum(
            abs(a.probabilities_by_input[k][m] - b.probabilities_by_input[k].get(m, 0.0)) for m in a.outcomes
        )
        for k in a.probabilities_by_input
    )


def test_spec_eng_009_sampled_tomography_is_a_physical_instrument() -> None:
    sm = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=2000, seed=4)
    assert set(sm.outcomes) == set(_exact().outcomes)
    assert sm.erasure_outcomes == _exact().erasure_outcomes
    # CP（Kraus 形式自動成立）、各 outcome TNI、總和 TP / CP by construction, TNI per outcome, TP sum
    assert sm.tp_error() < 1e-9
    assert all(sm.max_effect_eigenvalue(m) <= 1 + 1e-9 for m in sm.outcomes)
    # Born 機率 = Kraus 給出的機率 / the stored probabilities are the Kraus Born probabilities
    for k, row in sm.probabilities_by_input.items():
        rho = np.zeros((4, 4), dtype=np.complex128)
        rho[int(k, 2), int(k, 2)] = 1.0
        for m, p in row.items():
            assert sm.probability(m, rho) == pytest.approx(p, abs=1e-12)
    assert sm.approximations[0].method == "instrument_extraction_sampled_tomography"


def test_spec_eng_009_sampled_tomography_converges_with_shots() -> None:
    errs = []
    bounds = []
    for shots in (300, 30000):
        sm = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=shots, seed=9)
        errs.append(_tvd(sm, _exact()))
        bounds.append(
            (sm.approximations[0].error_bound or 0.0) - (_exact().approximations[0].error_bound or 0.0)
        )
        # 上界 ≥ 計算基底輸入上的實際距離（上界取所有 16 個設定的最大值）/ bound ≥ actual distance
        assert bounds[-1] + 1e-12 >= errs[-1]
    assert errs[1] < errs[0]
    assert errs[1] < 0.01
    assert bounds[1] < bounds[0]


def test_spec_eng_009_sampled_tomography_is_seeded_and_cached_separately(tmp_path: Path) -> None:
    a = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=500, seed=1, cache_dir=tmp_path)
    hit = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=500, seed=1, cache_dir=tmp_path)
    assert hit.instrument_hash() == a.instrument_hash()  # 快取命中位元相同 / bit-identical cache hit
    # 同一 seed 不經快取也重現 / the same seed reproduces without the cache
    b1 = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=500, seed=1)
    b2 = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=500, seed=1)
    assert b1.instrument_hash() == b2.instrument_hash()
    for m in a.outcomes:
        np.testing.assert_allclose(a.choi(m), b1.choi(m), atol=1e-14)
    c = extract_instrument(_rd(), "fusion_II", tomography="sampled", shots=500, seed=2, cache_dir=tmp_path)
    assert c.instrument_hash() != a.instrument_hash()
    exact = extract_instrument(_rd(), "fusion_II", cache_dir=tmp_path)
    for m in exact.outcomes:
        np.testing.assert_allclose(exact.choi(m), _exact().choi(m), atol=1e-14)
    assert len(list(tmp_path.iterdir())) == 3


def test_spec_eng_009_extract_instrument_argument_checks() -> None:
    with pytest.raises(ValueError, match="shots"):
        extract_instrument(_rd(), "fusion_II", tomography="sampled")
    with pytest.raises(ValueError, match="tomography"):
        extract_instrument(_rd(), "fusion_II", tomography="mle")  # type: ignore[arg-type]


def test_spec_eng_009_engine_limits_apply() -> None:
    with pytest.raises(SimulationError) as e:
        extract_instrument(_rd(), "fusion_II", engine=FockEngine(max_photons=1))
    assert e.value.code == "SIM-E001"
    with pytest.raises(SimulationError) as e:
        extract_instrument(_rd(), "fusion_II", engine=FockEngine(max_modes=2))
    assert e.value.code == "SIM-E001"
    ok = extract_instrument(_rd(), "fusion_II", engine=FockEngine())
    assert ok.instrument_hash() != ""
    for m, row in _exact().probabilities_by_input["00"].items():
        assert ok.probabilities_by_input["00"][m] == pytest.approx(row, abs=1e-6)
