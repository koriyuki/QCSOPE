"""C-08、C-09、C-11：萃取函式的名稱檢查、§9.3／§9.6 的簽章、內插網格的紀錄 / name checks of the extraction
functions, the signatures of §9.3/§9.6 and the record of the interpolation grid."""

from __future__ import annotations

import inspect
import warnings
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.channels import (
    extract_instrument,
    extract_instrument_family,
    extract_measurement,
    extract_preparation,
    extract_rotation,
)
from qcsope.channels.primitives import InstrumentFamily, PreparationFamily
from qcsope.engines.t0.fock import FockEngine
from qcsope.engines.t0.network import FIBER_CONNECTIONS
from qcsope.errors import SimulationError
from qcsope.hardware import RealizedDevice, load_device
from qcsope.physics.environment import EnvironmentSample

DEVICES = Path(__file__).parents[2] / "devices" / "photonic"


@cache
def _p1(preset: str = "literature_2026") -> RealizedDevice:
    return load_device(DEVICES / "p1_primitives.qhdl.yaml", preset=preset).realize(seed=0)


@cache
def _single() -> RealizedDevice:
    return load_device(DEVICES / "p1_single_qubit.qhdl.yaml", preset="literature_2026").realize(seed=0)


_RAILS = (("rail0.in", ""), ("rail1.in", ""))


def _instrument(**kw: Any) -> object:
    return extract_instrument(_p1(), "cz_postselected", cache_dir=False, **kw)


def _preparation(**kw: Any) -> object:
    return extract_preparation(_p1(), "bell_pair_heralded", cache_dir=False, **kw)


def _measurement(**kw: Any) -> object:
    return extract_measurement(_single(), _RAILS, ("det_r0", "det_r1"), cache_dir=False, **kw)


def _rotation(**kw: Any) -> object:
    return extract_rotation(_single(), _RAILS, ("mzi_q0.out0", "mzi_q0.out1"), cache_dir=False, **kw)


# ------------------------------------------------------------------------------------- C-08
@pytest.mark.parametrize(
    ("extract", "component"),
    [(_instrument, "cz_ac"), (_preparation, "gb_p0"), (_measurement, "mzi_q0"), (_rotation, "mzi_q0")],
)
def test_r2_c_08_misspelt_overrides_are_refused(extract: Callable[..., object], component: str) -> None:
    with pytest.raises(ValueError, match="no such component"):
        extract(overrides={component + "X": {"loss": 0.1}})
    with pytest.raises(ValueError, match=r"no such parameter; close: .*waveguide\.loss"):
        extract(overrides={component: {"waveguide.losss": 0.1}})
    with pytest.raises(ValueError, match="invalid overrides"):
        extract(overrides={component: {"waveguide.loss": float("nan")}})


def test_r2_c_08_fiber_connections_remain_a_valid_override() -> None:
    _measurement(overrides={FIBER_CONNECTIONS: {"loss": 0.0}})
    with pytest.raises(ValueError, match="invalid overrides"):
        _measurement(overrides={FIBER_CONNECTIONS: {"loss": -1.0}})


# ------------------------------------------------------------------------------------- C-09
@pytest.mark.parametrize(
    ("fn", "names"),
    [
        (extract_instrument, ["primitive", "control", "engine", "tomography", "shots"]),
        (extract_preparation, ["generator", "engine"]),
        (extract_instrument_family, ["primitive", "control", "env_axes", "engine"]),
    ],
)
def test_r2_c_09_positional_parameters_follow_the_spec(fn: Callable[..., object], names: list[str]) -> None:
    kinds = [p for p in inspect.signature(fn).parameters.values() if p.kind is p.POSITIONAL_OR_KEYWORD]
    assert [p.name for p in kinds[1:]] == names  # 第一個是裝置 / the first one is the device


def test_r2_c_09_the_spec_calls_run() -> None:
    engine = FockEngine()
    a = extract_instrument(_p1(), "cz_postselected", {}, engine, "exact", None, cache_dir=False)
    b = extract_instrument(_p1(), "cz_postselected", cache_dir=False)
    for m in a.outcomes:
        assert np.array_equal(a.choi(m), b.choi(m))
    prep = extract_preparation(_p1(), "bell_pair_heralded", engine, cache_dir=False)
    # w_min 只能截掉更多分支 / w_min can only truncate more branches
    assert prep.herald_prob == pytest.approx(
        extract_preparation(_p1(), "bell_pair_heralded", cache_dir=False).herald_prob, rel=1e-3
    )
    fam = extract_instrument_family(
        _p1(), "cz_postselected", {}, {"chip_temperature": np.array([300.0])}, engine, cache_dir=False
    )
    assert len(fam.grid) == 1


def test_r2_c_09_the_engine_reaches_every_grid_point() -> None:
    with pytest.raises(SimulationError) as e:
        extract_instrument_family(
            _p1(), "fusion_II", {}, {"chip_temperature": [300.0]}, FockEngine(max_photons=1), cache_dir=False
        )
    assert e.value.code == "SIM-E001"


def test_r2_c_09_wrong_names_and_types_say_what_to_do() -> None:
    with pytest.raises(ValueError, match="extract_measurement"):
        extract_instrument(_p1(), "dr_measure", {})
    with pytest.raises(ValueError, match="extract_rotation"):
        extract_instrument(_p1(), "dr_rotate", {})
    with pytest.raises(ValueError, match="fusion_II"):
        extract_instrument(_p1(), "fusionII", {})
    with pytest.raises(ValueError, match="ghz3_heralded"):
        extract_preparation(_p1(), "ghz3_herald")
    with pytest.raises(TypeError, match="control="):
        extract_preparation(_p1(), "bell_pair_heralded", {"gb_ps.phase": 0.0})  # type: ignore[arg-type]


# ------------------------------------------------------------------------------------- C-11
GRID = (295.0, 298.0, 301.0)


def _env(t: float) -> EnvironmentSample:
    return EnvironmentSample.of({"chip_temperature": t})


@cache
def _family() -> InstrumentFamily:
    return extract_instrument_family(
        _p1(), "cz_postselected", None, {"chip_temperature": GRID}, cache_dir=False
    )


@cache
def _prep_family() -> PreparationFamily:
    preps = tuple(
        extract_preparation(_p1(), "bell_pair_heralded", env=_env(t), cache_dir=False) for t in GRID
    )
    return PreparationFamily({"chip_temperature": np.array(GRID)}, preps, 0.0)


@pytest.mark.parametrize("family", [_family, _prep_family])
def test_r2_c_11_grid_is_in_the_trace_step(
    family: Callable[[], InstrumentFamily | PreparationFamily],
) -> None:
    fam = family()
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        for t in (295.0, 299.1, 301.0):  # 端點也在網格內 / the end points are inside
            (step,) = [s for s in fam.at(_env(t)).approximations if s.method == "interpolation"]
            assert step.justification == "grid: chip_temperature = 295, 298, 301"
            assert step.error_bound == fam.interpolation_error


@pytest.mark.parametrize("family", [_family, _prep_family])
def test_r2_c_11_outside_the_grid_warns_and_uses_the_end_point(
    family: Callable[[], InstrumentFamily | PreparationFamily],
) -> None:
    fam = family()
    for t, end in ((400.0, 301.0), (100.0, 295.0)):
        with pytest.warns(RuntimeWarning, match=r"chip_temperature lies outside .*\[295, 301\]"):
            out = fam.at(_env(t))
        ref = fam.at(_env(end))
        assert out.approximations[-1].justification.endswith("end point used: chip_temperature")
        if isinstance(fam, InstrumentFamily):
            assert all(np.array_equal(out.choi(m), ref.choi(m)) for m in ref.outcomes)  # type: ignore[union-attr]
        else:
            assert np.array_equal(out.state_given_herald, ref.state_given_herald)  # type: ignore[union-attr]
