"""R3：FBQC 模組的 instrument、環境、延遲線與時序都由同一個裝置實體導出。

R3: the instruments, environment, delay lines and timing of the FBQC modules all derive from one instance.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from fbqc_helpers import bell, p2_device, ry_wires

from qcsope.analysis.fbqc import fbqc_noise_budget
from qcsope.backends import ExecutionSettings, VirtualBackend
from qcsope.backends.longrun import resume, run_resumable
from qcsope.channels.primitives import fusion_quality, xy_measurement_quality
from qcsope.compiler import CompileOptions
from qcsope.compiler.modules import ModuleInstruments
from qcsope.physics.environment import EnvironmentSample
from qcsope.qec import device_qec_model

L2_FUSION = {"bf_ps*.fidelity": "L2"}


def _device(edit: Any = None, overrides: dict[str, Any] | None = None) -> Any:
    return p2_device("literature_2026", edit=edit, overrides=overrides).known()


def _mods(rd: Any, **kwargs: Any) -> ModuleInstruments:
    return ModuleInstruments(rd, known=kwargs.pop("known", rd), cache_dir=False, **kwargs)


@pytest.mark.parametrize(
    ("path", "value", "unit"),
    [
        ("dl_1m.absorption", 0.02, "1/m"),  # QHDL 沒有寫的參數 / a parameter the QHDL does not give
        ("dl_1m.length", 2.0, "m"),
        ("sw_proto.insertion_loss", 1.0, "dB"),
        ("qd_gen.stark_tuning_residual", 2.0e8, "Hz"),
        ("tt0.latency", 5e-8, "s"),
    ],
)
def test_r3_02_design_and_override_agree(path: str, value: float, unit: str) -> None:
    base = _device()
    want = _mods(_device(overrides={path: {"value": value, "unit": unit}}), known=base)
    cid, param = path.split(".", 1)
    si = want.rd.resolve(path).value_si
    got = _mods(base, overrides={cid: {param: si}})

    def seen(m: ModuleInstruments) -> list[Any]:
        return [
            m.switch_transmission(),
            *(m.delay_transmission(d.component) for d in m.inv.delay_lines),
            m.buffer_transmission(2e-8),
            m.ff_latency("fpga", "eo"),
            sorted(m.env_model.stds.items()),
            len(m.env_model.processes),
        ]

    assert seen(got) == seen(want)
    assert seen(got) != seen(_mods(base))
    assert got.known.hash() == base.hash()  # 控制系統不知道覆寫 / the control system does not know


def test_r3_02_qec_inputs_follow_the_override() -> None:
    base = _device()
    line = min(_mods(base).inv.delay_lines, key=lambda d: d.length_m).component
    a = device_qec_model(base, overrides={line: {"absorption": 0.05}})
    b = device_qec_model(base)
    assert a.alpha_db_per_m > b.alpha_db_per_m


def _offsets(doc: dict[str, Any]) -> None:
    for c in doc["components"]:
        if c["id"].startswith("bf_ps"):
            entry = {"value": 0.4 + 0.1 * int(c["id"][-1]), "unit": "rad", "uncertainty": 0.01}
            stamp = {"calibrated_at": "2026-12-01T00:00:00Z", "routine": "mzi_fringe"}
            c["calibration"] = {"offset": {**entry, **stamp}}


def test_r3_04_known_offsets_of_fusion_shifters_are_compensated() -> None:
    nominal = fusion_quality(_mods(_device()).fusion("II_boosted"))
    known = fusion_quality(_mods(_device(_offsets)).fusion("II_boosted"))
    assert known == pytest.approx(nominal, abs=1e-6)
    # 控制系統不知道的偏移仍然有害 / an offset the control system does not know still hurts
    unknown = fusion_quality(_mods(_device(_offsets), known=_device()).fusion("II_boosted"))
    assert unknown[2] < nominal[2] - 0.05


def _crosstalk(doc: dict[str, Any]) -> None:
    doc["thermal"] = {
        "crosstalk": [
            {"heater": "mxt0_mzi.internal_phase", "target": t, "r_th": {"value": 800, "unit": "K/W"}}
            for t in ("bf_ps2", "mxt1_mzi.internal_phase", "mxt0_ps")
        ]
    }


def test_r3_03_crosstalk_reaches_fusion_modules() -> None:
    cold = fusion_quality(_mods(_device(overrides=L2_FUSION)).fusion("II_boosted"))
    hot = fusion_quality(_mods(_device(_crosstalk, L2_FUSION)).fusion("II_boosted"))
    assert hot[2] < cold[2] - 0.005
    m = _mods(_device(_crosstalk, L2_FUSION)).measurement("mx_static", 0.3)
    assert xy_measurement_quality(m, 0.3)[1] > 0.0


def test_r3_07_fixed_environment_reaches_the_modules() -> None:
    rd = _device(overrides=L2_FUSION)
    nominal = _mods(rd)
    values = nominal.env_model.nominal().values
    warm = EnvironmentSample({**values, "cryo_temperature": np.array([8.0])}, (1,))
    fixed = _mods(rd, environment=warm)
    assert not fixed.env_model.stochastic
    a = fusion_quality(nominal.fusion("II_boosted"))
    b = fusion_quality(fixed.fusion("II_boosted"))
    assert a != pytest.approx(b, abs=1e-6)


def test_r3_14_budget_uses_the_calibrated_control_model() -> None:
    """noise budget 與 run() 用同一個控制模型 / the noise budget uses the control model of run()."""
    b = VirtualBackend(p2_device("literature_2026").device, tier="T1", seed=1)
    path = "mxt0_mzi.internal_phase.offset"
    b = b.with_realized(b.realized.with_injections({path: 0.5}))
    good = b.with_realized(b.realized)
    good._control = b.realized.with_injections({path: 0.0}).known().with_injections({path: 0.5})
    kw: dict[str, Any] = {"shots": 400, "groups": ["dark_counts"], "options": CompileOptions(multiplexing=64)}
    circuit = ry_wires(1, 0.0)
    plain = fbqc_noise_budget(b, circuit, **kw)
    tuned = fbqc_noise_budget(good, circuit, **kw)
    assert tuned.total.value > plain.total.value


def test_r3_15_resume_takes_the_computer_s_options(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    b = VirtualBackend(p2_device().device, tier="T1", seed=1)
    opts = CompileOptions(multiplexing=64)
    kw: dict[str, Any] = {"seed": 3, "options": opts, "chunk_shots": 24, "stop_after_chunks": 1}
    assert run_resumable(b, ry_wires(1, 0.0), 48, tmp_path / "cut", **kw) is None
    seen: dict[str, Any] = {}
    init = VirtualBackend.__init__

    def spy(self: VirtualBackend, *args: Any, **kwargs: Any) -> None:
        seen.update(kwargs)
        init(self, *args, **kwargs)

    monkeypatch.setattr(VirtualBackend, "__init__", spy)
    assert resume(tmp_path / "cut", workers=1, cache_dir=tmp_path / "cache") is not None
    assert seen["workers"] == 1
    assert seen["cache_dir"] == tmp_path / "cache"


def test_r3_17_fbqc_result_keeps_its_settings() -> None:
    b = VirtualBackend(p2_device().device, tier="T1", seed=1)
    prog = b.compile(bell(), CompileOptions(multiplexing=64))
    ov = {"mz0_d0": {"system_efficiency": 0.5}}
    res = b.run(prog, shots=50, settings=ExecutionSettings(overrides=ov)).result()
    assert res.origin is not None
    again: Any = res.origin.rerun_backend
    assert again.realized.run_overrides == ov
    assert res.manifest["run_settings"]["overrides"] == ov  # type: ignore[index,call-overload]


def test_r3_07_fixed_environment_reaches_the_modules_of_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    b = VirtualBackend(p2_device("literature_2026").device, tier="T1", seed=1)
    prog = b.compile(ry_wires(1, 0.0), CompileOptions(multiplexing=64))
    values = b.module_instruments().env_model.nominal().values
    cold = EnvironmentSample({**values, "cryo_temperature": np.array([8.0])}, (1,))
    made: list[ModuleInstruments] = []
    init = ModuleInstruments.__init__

    def spy(self: ModuleInstruments, *args: Any, **kwargs: Any) -> None:
        init(self, *args, **kwargs)
        made.append(self)

    monkeypatch.setattr(ModuleInstruments, "__init__", spy)
    b.run(prog, shots=20, settings=ExecutionSettings(environment=cold)).result()
    assert made
    for m in made:
        assert m.fixed_environment is not None
        assert m.fixed_environment.key() == cold.key()
