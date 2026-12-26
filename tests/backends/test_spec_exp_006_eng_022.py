"""SPEC-EXP-006／ENG-022：plugin 執行套用 ExecutionSettings、重要性抽樣的 bootstrap、bundle 重跑沿用
編譯選項；``VirtualBackend.compile`` 經頂層路由、直接路徑檢查限制與古典條件。

SPEC-EXP-006 / ENG-022: plug-in runs apply ExecutionSettings, the importance-sampling bootstrap,
bundle re-runs keep the compile options; ``VirtualBackend.compile`` goes through the top-level
router, and the direct path checks constraints and classical conditions (spec §10.1, §10.6, §17).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from qcsope.analysis.noise_budget import _evaluate
from qcsope.analysis.what_if import load_bundle_run
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.compiler import CompiledProgram, CompileOptions, compile
from qcsope.errors import BackendError, CompileError
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.results import DecodedShots, Result
from qcsope.results.result import weighted_bootstrap

ROOT = Path(__file__).resolve().parents[2]
P1 = ROOT / "devices/photonic/p1_small.qhdl.yaml"
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"


def _x_measure(n: int = 1) -> QuantumCircuit:
    qc = QuantumCircuit(n, n, name="x")
    qc.x(0)
    qc.measure(0, 0)
    return qc


# -- EXP-006 (1)：plugin 的 settings / plug-in settings ------------------------------------------------
def test_spec_exp_006_plugin_passes_environment_and_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("qcsope_trapped_ion")
    import qcsope.backends.virtual as virtual
    from qcsope.physics.environment import EnvironmentSample

    seen: list[object] = []
    real = virtual.run_architecture

    def spy(*a: Any, **k: Any) -> Result:
        seen.append(a[5] if len(a) > 5 else k.get("env"))
        return real(*a, **k)

    monkeypatch.setattr(virtual, "run_architecture", spy)
    be = VirtualBackend(ION, preset="literature_2026", fabrication="known")
    env = EnvironmentSample.of({"trap.temperature": 3e4})
    res = be.run(_x_measure(2), 20, seed=1, settings=ExecutionSettings(environment=env)).result()
    assert seen == [env]  # 以前被靜默丟棄 / used to be silently dropped
    assert "trap.temperature" in res.manifest["execution_settings"]["environment"]
    assert res.rerun is not None
    res.rerun(3)
    assert seen[-1] is env
    # plugin override 通道（spec §5.5）：overrides 交給萃取器並改變物理 / the plug-in override channel
    # hands overrides to the extractor and they change the physics
    blind = ExecutionSettings(overrides={"pmt0": {"collection_efficiency": 1e-9}})
    full = be.exact(_x_measure(2))
    dim = be.exact(_x_measure(2), settings=blind)
    assert full.get("10", 0.0) > 0.9  # X 後讀到 1 / reads 1 after X
    assert dim.get("00", 0.0) > 0.99  # 幾乎收不到光 → 讀成 0 / almost no light → reads 0
    res = be.run(_x_measure(2), 20, seed=1, settings=blind).result()
    assert res.manifest["execution_settings"]["overrides"] == {"pmt0": {"collection_efficiency": 1e-9}}
    assert res.counts.get("00", 0) == 20
    assert be.exact(_x_measure(2)) == full  # 不寫回裝置 / never written back to the device
    # 未知元件與不支援的欄位仍明確拒絕 / unknown components and unsupported fields still raise
    for bad in (
        ExecutionSettings(overrides={"no_such": {"x": 1.0}}),
        ExecutionSettings(spectral_bins=3),
    ):
        with pytest.raises(BackendError) as ei:
            be.run(_x_measure(2), 10, settings=bad)
        assert ei.value.code == "BACK-E003"


@pytest.mark.slow
def test_spec_exp_006_plugin_environment_changes_the_physics() -> None:
    """L2：加熱率 ∝ (T/T_ref)^β，3×10⁴ K 的電極讓 MS 閘明顯變差（名義 l2 的 Bell 同位約 0.999）。
    At L2 the heating rate scales as (T/T_ref)^β; 3×10⁴ K electrodes clearly degrade the MS gate
    (nominal l2 Bell parity ≈ 0.999)."""
    pytest.importorskip("qcsope_trapped_ion")
    from fbqc_helpers import bell

    from qcsope.physics.environment import EnvironmentSample

    be = VirtualBackend(ION, preset="l2", fabrication="known")
    prog = be.compile(bell())
    base = be.run(prog, 10, seed=1).result().exact or {}
    hot_env = ExecutionSettings(environment=EnvironmentSample.of({"trap.temperature": 3e4}))
    hot = be.run(prog, 10, seed=1, settings=hot_env).result().exact or {}
    assert base["00"] + base["11"] > 0.97
    assert hot["00"] + hot["11"] < base["00"] + base["11"] - 0.1


# -- EXP-006 (2)：重要性抽樣的 bootstrap / importance-sampling bootstrap --------------------------------
def _weighted_result(acc: float = 1e-5) -> Result:
    rng = np.random.default_rng(0)
    n = 2000
    bits = np.array([[0, 0]] * 1000 + [[1, 1]] * 1000, dtype=np.int8)
    w = rng.uniform(0.8, 1.2, n)
    weights = {
        "00": (float(w[:1000].sum()), float((w[:1000] ** 2).sum())),
        "11": (float(w[1000:].sum()), float((w[1000:] ** 2).sum())),
    }
    return Result(
        DecodedShots(np.zeros(n, dtype=np.int8), bits),
        {"accepted_fraction": acc, "shots": n},
        weights=weights,
    )


class _Stub:
    def __init__(self, res: Result) -> None:
        self.res = res

    def run(self, *_a: Any, **_k: Any) -> Any:
        res = self.res

        class _Job:
            def result(self) -> Result:
                return res

        return _Job()


def test_spec_exp_006_weighted_bootstrap_resamples_shots() -> None:
    res = _weighted_result()
    rows = weighted_bootstrap(res, np.random.default_rng(1), 200)
    accepted = np.array([r["00"] + r["11"] for r in rows])
    assert np.all(accepted > 0)  # 每次重抽都還有被接受的 shot / every replicate keeps accepted mass
    assert abs(accepted.mean() / 1e-5 - 1.0) < 0.01
    for r in rows:
        assert sum(r.values()) == pytest.approx(1.0)

    def metric(r: Result) -> float:
        return r.probabilities(include_rejected=True).get("00", 0.0)

    est = _evaluate(_Stub(res), _x_measure(), metric, ExecutionSettings(), 2000, 0)  # type: ignore[arg-type]
    assert est.value == pytest.approx(0.5e-5, rel=0.05)
    # 2000 個 shot、權重散布 ±20 %：相對誤差約 2–3 %；舊作法（對 1e-5 的機率做 multinomial）≈ 1000 %
    # 2000 shots with ±20 % weight spread: ~2–3 % relative error; the old multinomial over a 1e-5
    # probability gave ~1000 %
    assert 0.005 < est.std_error / est.value < 0.1


# -- EXP-006 (3)：bundle 沿用編譯選項 / bundles keep the compile options ------------------------------
def test_spec_exp_006_bundle_rerun_uses_recorded_compile_options(tmp_path: Path) -> None:
    be = VirtualBackend(P1, preset="ideal", tier="T0", seed=2)
    qc = QuantumCircuit(1, 1, name="ry")
    qc.ry(0.7, 0)
    qc.measure(0, 0)
    opts = CompileOptions(detection_window_s=3e-9, max_synthesis_residual=0.05)
    prog = be.compile(qc, opts)
    res = be.run(prog, 200, seed=1).result()
    path = res.save(tmp_path / "bundle")
    run = load_bundle_run(path)
    assert run.options == opts
    rebuilt = run.program
    assert isinstance(rebuilt, CompiledProgram)
    assert rebuilt.options == opts
    assert rebuilt.physical_ir.dumps() == prog.physical_ir.dumps()


# -- ENG-022 -------------------------------------------------------------------------------------------
def test_spec_eng_022_virtual_compile_uses_top_level_router() -> None:
    be = VirtualBackend(P1, preset="ideal", seed=2)
    qc = QuantumCircuit(1, 1)
    qc.ry(0.4, 0)
    qc.measure(0, 0)
    rd = be.model
    assert be.compile(qc).physical_ir.dumps() == compile(qc, rd).physical_ir.dumps()


def test_spec_eng_022_direct_path_checks_constraints() -> None:
    rd = load_device(P1, preset="literature_2026").realize(1)  # ideal 沒有損耗可超標 / ideal has no loss
    qc = QuantumCircuit(1, 1)
    qc.ry(0.4, 0)
    qc.measure(0, 0)
    ok = compile(qc, rd, CompileOptions(route="direct"))
    assert isinstance(ok, CompiledProgram)
    assert ok.cost is not None
    assert ok.cost.photon_loss > 0
    tight = ok.cost.photon_loss / 2
    for opts in (
        CompileOptions(route="direct", max_photon_loss=tight),
        CompileOptions(max_photon_loss=tight),  # P4.5 自動路徑（p1_small 只有直接路徑）/ P4.5 auto
    ):
        with pytest.raises(CompileError) as ei:
            compile(qc, rd, opts)
        assert ei.value.code == "COMP-E060"


def test_spec_eng_022_direct_path_refuses_classical_conditions() -> None:
    rd = load_device(P1, preset="ideal").realize(1)
    qc = QuantumCircuit(1, 2)
    with qc.if_bit(1, 1):
        qc.x(0)
    qc.measure(0, 0)
    with pytest.raises(CompileError) as ei:
        compile(qc, rd, CompileOptions(route="direct"))
    assert ei.value.code == "COMP-E041"


def test_ion_ms_side_does_not_depend_on_rounding(monkeypatch: pytest.MonkeyPatch) -> None:
    """紅藍兩側的校正不保真度平手：±1e-8 的捨入差不改變選擇（曾使 nightly 在不同 CPU 上得到不同物理結果）。

    The red and blue MS calibrations tie: a ±1e-8 round-off must not flip the choice (it used to give
    different physics on different CPUs in the nightly run)."""
    pytest.importorskip("qcsope_trapped_ion")
    import dataclasses

    import qcsope_trapped_ion.compiler as ion
    from fbqc_helpers import bell

    real = ion.calibrate_ms
    rd = load_device(ION, preset="l2").realize(0).known()
    chosen = set()
    for favoured in (1, -1):

        def nudged(*a: Any, _s: int = favoured, **k: Any) -> Any:
            cal = real(*a, **k)
            shift = -1e-8 if k["detuning_sign"] == _s else 1e-8
            return dataclasses.replace(cal, infidelity=cal.infidelity + shift)

        monkeypatch.setattr(ion, "calibrate_ms", nudged)
        monkeypatch.setattr(ion, "_CACHE", {})
        prog = ion.TrappedIonPathGenerator().compile(bell().to_ir(), rd)
        chosen.add(next(p["path"] for p in prog.plan["paths"] if p["kind"] == "cz"))
    assert len(chosen) == 1
