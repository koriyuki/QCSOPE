"""SPEC-ENG-015（spec §9.3 步驟 5、§9.6）：內插誤差與預設磁碟快取。

1. 模組 instrument family（泵浦漂移的 fusion、晶片溫度的量測模組）的內插誤差由網格中點的直接萃取
   估計，不再硬寫 0；``at(env)`` 的 interpolation ApproximationStep 帶這個上界。
2. 萃取預設快取到 ``~/.qcsope/cache/channels/``（可由 ``QCSOPE_CACHE_DIR`` 改變或關閉）；
   ``extract_preparation`` 也接受 ``engine`` 與 ``cache_dir``，命中時位元相同。

1. Module instrument families (pump-drift fusions, chip-temperature measurement modules) estimate
   their interpolation error from a direct extraction at a grid midpoint instead of hard-coding 0.
2. Extractions cache to ``~/.qcsope/cache/channels/`` by default (``QCSOPE_CACHE_DIR`` moves or
   disables it); ``extract_preparation`` also takes ``engine`` and ``cache_dir`` and cache hits are
   bit-identical.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_device

from qcsope.channels import extract_preparation
from qcsope.channels.extraction import channel_cache_dir
from qcsope.compiler.modules import ModuleInstruments
from qcsope.engines.t0.fock import FockEngine
from qcsope.errors import SimulationError
from qcsope.hardware import load_device
from qcsope.physics import EnvironmentSample

P1 = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_primitives.qhdl.yaml"


def _interp_bound(instr: Any) -> float:
    (step,) = [s for s in instr.approximations if s.method == "interpolation"]
    return float(step.error_bound)


def test_spec_eng_015_fusion_family_interpolation_error_is_estimated() -> None:
    def pump(doc: dict[str, Any]) -> None:
        doc["environment"]["pump_drift"] = {"std": 0.05, "correlation_time": {"value": 1.0, "unit": "s"}}

    mi = ModuleInstruments(p2_device(None, edit=pump), env_points=3, cache_dir=False)
    fam = mi.fusion_family("II_boosted")
    assert fam is not None
    assert 0.0 < fam.interpolation_error < 1e-2
    assert _interp_bound(fam.at(mi.pump_env(0.9))) == fam.interpolation_error


def test_spec_eng_015_temperature_family_interpolation_error_is_estimated() -> None:
    def warm(doc: dict[str, Any]) -> None:
        doc["environment"]["chip_temperature"]["residual_std"] = {"value": 2.0, "unit": "K"}

    rd = p2_device("ideal", edit=warm, overrides={"mxt0_mzi.fidelity": "L2", "mxt0_ps.fidelity": "L2"})
    mi = ModuleInstruments(rd, env_points=3, cache_dir=False)
    vals = {k: float(np.ravel(v)[0]) for k, v in mi._env_nominal.values.items()}
    vals["chip_temperature"] += 1.3
    inst = mi.measurement("mx_static", 0.0, EnvironmentSample.of(vals))
    assert 0.0 < _interp_bound(inst) < 1e-2


def test_spec_eng_015_default_cache_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("QCSOPE_CACHE_DIR", raising=False)
    assert channel_cache_dir() == Path.home() / ".qcsope" / "cache" / "channels"
    monkeypatch.setenv("QCSOPE_CACHE_DIR", str(tmp_path))
    assert channel_cache_dir() == tmp_path
    monkeypatch.setenv("QCSOPE_CACHE_DIR", "off")
    assert channel_cache_dir() is None
    assert channel_cache_dir(False) is None
    assert channel_cache_dir(tmp_path / "x") == tmp_path / "x"


def test_spec_eng_015_preparation_cache_and_engine(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("QCSOPE_CACHE_DIR", str(tmp_path))
    rd = load_device(P1).realize(seed=0)
    a = extract_preparation(rd, "bell_pair_heralded")  # 預設目錄（此處 = tmp_path）/ default dir
    files = list(tmp_path.glob("*.npz"))
    assert len(files) == 1
    b = extract_preparation(rd, "bell_pair_heralded")
    assert np.array_equal(a.state_given_herald, b.state_given_herald)
    assert a.herald_prob == b.herald_prob
    assert a.preparation_hash() == b.preparation_hash()
    assert a.params == b.params
    assert a.approximations == b.approximations
    # 不快取時結果相同（數值）/ same values without caching
    c = extract_preparation(rd, "bell_pair_heralded", cache_dir=False)
    assert np.allclose(c.state_given_herald, a.state_given_herald, atol=1e-14)
    # 引擎上限（SIM-E001）/ engine limits
    with pytest.raises(SimulationError) as exc:
        extract_preparation(rd, "bell_pair_heralded", engine=FockEngine(max_photons=3), cache_dir=False)
    assert exc.value.code == "SIM-E001"
