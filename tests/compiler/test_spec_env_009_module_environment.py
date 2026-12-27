"""SPEC-ENV-009（spec §7.4、§7.16、§9.6）：FBQC 模組 instrument 跟著環境走。

1. 熱串擾：量測模組萃取時加入 ``thermal`` 區塊造成的溫升（:func:`with_crosstalk`）。獨立的熱光相移器
   （``<元件>``，不是 ``<元件>.<相移器>``）也可以是串擾目標。
2. 泵浦漂移：給定環境樣本時，資源態製備在泵浦功率網格上內插（:class:`PreparationFamily`），並帶內插誤差
   的 ApproximationStep；不再丟棄 ``env``。

SPEC-ENV-009: FBQC module instruments follow the environment. Measurement modules include the
thermal-crosstalk temperature rises of the ``thermal`` block (a standalone thermo-optic shifter can
be a target), and resource-state preparations are interpolated on a pump-power grid when given an
environment sample, with an interpolation ApproximationStep, instead of dropping ``env``.
"""

from __future__ import annotations

from functools import cache
from typing import Any

import numpy as np
import pytest
from fbqc_helpers import p2_device

from qcsope.channels.primitives import P1_PRIMITIVES, extract_preparation
from qcsope.compiler.modules import ModuleInstruments
from qcsope.errors import QHDLError
from qcsope.hardware import RealizedDevice
from qcsope.physics.env_model import with_crosstalk

L2 = {"mxt0_mzi.fidelity": "L2", "mxt0_ps.fidelity": "L2"}
# K/W：MZI 內部加熱器 → 相鄰的 rail-1 相移器；故意取得很強 / internal heater → neighbouring shifter, strong on
# purpose
R_TH = 2000.0


def _thermal(target: str) -> Any:
    def edit(doc: dict[str, Any]) -> None:
        doc["thermal"] = {
            "crosstalk": [
                {
                    "heater": "mxt0_mzi.internal_phase",
                    "target": target,
                    "r_th": {"value": R_TH, "unit": "K/W"},
                }
            ]
        }

    return edit


def _probs(rd: RealizedDevice) -> dict[str, float]:
    inst = ModuleInstruments(rd).measurement("mx_static", 0.0)
    plus = np.array([1.0, 1.0]) / np.sqrt(2.0)
    return {
        k: sum(float(np.linalg.norm(K.reshape(K.shape[0], -1) @ plus) ** 2) for K in ks)
        for k, ks in inst.outcomes.items()
    }


def test_spec_env_009_crosstalk_reaches_standalone_shifter_and_measurement() -> None:
    base = p2_device("ideal", overrides=L2)
    hot = p2_device("ideal", edit=_thermal("mxt0_ps"), overrides=L2)
    (link,) = hot.crosstalk_links()
    assert (link.heater, link.target) == ("mxt0_mzi.internal_phase", "mxt0_ps")
    # X 基底需要內部加熱器通電：溫升 = R_th × P / the X basis powers the internal heater
    mi = ModuleInstruments(hot)
    ctrl = mi.controls("mx_static", 0.0, 0)
    power = ctrl["mxt0_mzi.internal_phase.power"]
    assert power > 1e-3
    rt = hot.device.runtime_state()
    for k, v in ctrl.items():
        rt.set(k, v, 0.0)
    env = with_crosstalk(hot, rt, mi._env_nominal)
    assert float(np.ravel(env.values["mxt0_ps.crosstalk_delta_T"])[0]) == pytest.approx(
        R_TH * power, rel=1e-9
    )
    # 相移器多出的相位讓 |+> 的 X 量測出錯（無串擾時 P(1) ≈ 1.6 %，有串擾時 > 10 %）/ the extra phase
    # on the shifter flips the X measurement of |+>
    p0, p1 = _probs(base), _probs(hot)
    assert p0["1"] < 0.03
    assert p1["1"] > 0.10
    assert p1["erased"] == pytest.approx(p0["erased"], abs=1e-12)  # 損耗不變 / loss unchanged


def _cross(doc: dict[str, Any]) -> None:
    # 另一個模組（mxt1）的 MZI 加熱器 → mxt0 的相移器 / another module's heater → mxt0's shifter
    doc["thermal"] = {
        "crosstalk": [
            {"heater": "mxt1_mzi.internal_phase", "target": "mxt0_ps", "r_th": {"value": R_TH, "unit": "K/W"}}
        ]
    }


def test_spec_env_009_crosstalk_from_another_module() -> None:
    """跨模組熱串擾：萃取 mxt0 時，mxt1 的 MZI 加熱器維持在 X 基底偏壓並加熱 mxt0 的相移器。
    Cross-module crosstalk: while mxt0 is extracted, mxt1's MZI heater stays at its X-basis bias and
    heats mxt0's shifter."""
    base = p2_device("ideal", overrides=L2)
    hot = p2_device("ideal", edit=_cross, overrides=L2)
    mi = ModuleInstruments(hot)
    power = mi.controls("mx_static", 0.0, 1)["mxt1_mzi.internal_phase.power"]
    assert power > 1e-3
    rt = mi._held_runtime("mxt0")
    assert rt.get("mxt1_mzi.internal_phase.power") == pytest.approx(power, rel=1e-12)
    env = with_crosstalk(hot, rt, mi._env_nominal)
    assert float(np.ravel(env.values["mxt0_ps.crosstalk_delta_T"])[0]) == pytest.approx(
        R_TH * power, rel=1e-9
    )
    # mxt1 的 X 基底功率約 15 mW，溫升約 29 K：P(1) 明顯上升 / mxt1's X-basis power is about 15 mW, so the
    # rise is about 29 K and P(1) clearly goes up
    p0, p1 = _probs(base), _probs(hot)
    assert p0["1"] < 0.03
    assert p1["1"] > 0.10
    # mxt1 自己不受影響（串擾單向）/ mxt1 itself is not a target
    plus = np.array([1.0, 1.0]) / np.sqrt(2.0)
    own = ModuleInstruments(hot).measurement("mx_static", 0.0, copy=1)
    p_own = sum(float(np.linalg.norm(K.reshape(K.shape[0], -1) @ plus) ** 2) for K in own.outcomes["1"])
    assert p_own < 0.03
    # 明確給定其他模組的控制量（例如排程已知）：加熱器關掉就沒有串擾 / explicit held controls
    cold = ModuleInstruments(hot, held_controls={"mxt1_mzi.internal_phase.power": 0.0})
    inst = cold.measurement("mx_static", 0.0)
    p_cold = sum(float(np.linalg.norm(K.reshape(K.shape[0], -1) @ plus) ** 2) for K in inst.outcomes["1"])
    assert p_cold == pytest.approx(p0["1"], abs=1e-9)
    # 同樣的溫升不論來自哪個模組，結果相同 / the same temperature rise gives the same result whichever
    # module it comes from
    own_power = mi.controls("mx_static", 0.0, 0)["mxt0_mzi.internal_phase.power"]
    same = _probs(p2_device("ideal", edit=_thermal("mxt0_ps"), overrides=L2))
    held = ModuleInstruments(hot, held_controls={"mxt1_mzi.internal_phase.power": own_power})
    inst = held.measurement("mx_static", 0.0)
    p_held = sum(float(np.linalg.norm(K.reshape(K.shape[0], -1) @ plus) ** 2) for K in inst.outcomes["1"])
    assert same["1"] > 0.10
    assert p_held == pytest.approx(same["1"], rel=1e-9)


def test_spec_env_009_crosstalk_target_must_exist() -> None:
    with pytest.raises(QHDLError) as exc:  # 載入時就報錯（HW-06）/ refused when loading (HW-06)
        p2_device("ideal", edit=_thermal("no_such_ps"), overrides=L2)
    assert exc.value.code == "QHDL-E012"


@cache
def _drift() -> tuple[RealizedDevice, ModuleInstruments]:
    def pump(doc: dict[str, Any]) -> None:
        doc["environment"]["pump_drift"] = {"std": 0.05, "correlation_time": {"value": 1.0, "unit": "s"}}

    rd = p2_device(None, edit=pump)
    return rd, ModuleInstruments(rd, env_points=3)


def test_spec_env_009_preparation_follows_pump_drift() -> None:
    rd, mi = _drift()
    kind = "ghz3"
    fam = mi.preparation_family(kind)
    assert fam is not None
    assert 0.0 < fam.interpolation_error < 1e-2
    nominal = mi.preparation(kind)
    for f in (0.85, 0.93, 1.1):
        env = mi.pump_env(f)
        got = mi.preparation(kind, env)
        direct = extract_preparation(
            rd, P1_PRIMITIVES[mi.inv.generators[kind][0]], env=env, wavelength_m=mi.wavelength_m
        )
        assert got.herald_prob == pytest.approx(direct.herald_prob, rel=1e-2)
        assert abs(got.herald_prob - nominal.herald_prob) > 1e-4  # 不再是名義值 / no longer nominal
        (step,) = [s for s in got.approximations if s.method == "interpolation"]
        assert step.error_bound == fam.interpolation_error
    # 網格點上精確 / exact on a grid point
    assert mi.preparation(kind, mi.pump_env(1.0)).herald_prob == pytest.approx(nominal.herald_prob, rel=1e-12)
