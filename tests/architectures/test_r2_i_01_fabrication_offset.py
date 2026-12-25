"""R2-I-01：L0 不受製程偏差影響；較高層級的頻率偏移會有警告，而且警告給的辦法有效。

R2-I-01: fabrication deviations do not act at L0 (spec §4.4: L0 is the ideal spec); at the other levels
an actual frequency away from the one the control system knows is reported, and the remedy it names works.
AC-15.3 (``test_ac_15_3_l0_bell_is_ideal``) checks the ideal Bell state with the default arguments.
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Mapping
from pathlib import Path

import pytest
from fbqc_helpers import bell

from qcsope.backends import VirtualBackend
from qcsope.channels.extractors import MAX_OFFSET_CYCLES, uncalibrated_frequency_warning
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device
from qcsope.hardware.overlays import load_overlay
from qcsope.physics.models import component_params
from qcsope.provenance.manifest import notable_warnings

pytest.importorskip("qcsope_superconducting")
pytest.importorskip("qcsope_trapped_ion")

ROOT = Path(__file__).resolve().parents[2]
SC = ROOT / "devices/superconducting/sc_minimal.qhdl.yaml"
ION = ROOT / "devices/trapped_ion/ion_minimal.qhdl.yaml"


def _flip() -> QuantumCircuit:
    qc = QuantumCircuit(2, 2, name="flip")
    qc.x(0)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _overlay(tmp_path: Path, vb: VirtualBackend, path: str) -> Path:
    """以實體的真實值寫成的校正 / a calibration holding the instance's true value."""
    cid, param = path.split(".")
    true = vb.realized.params(cid)[param].value_si
    out = tmp_path / f"{cid}.cal.yaml"
    out.write_text(
        "layer: calibration\n"
        f'applies_to: {{design_hash: "{vb.device.design_hash()}"}}\n'
        "entries:\n"
        f"  {path}: {{value: {true!r}, unit: Hz, uncertainty: 1.0, "
        'calibrated_at: "2026-12-01T00:00:00Z", routine: ramsey}\n',
        encoding="utf-8",
    )
    return out


@pytest.mark.parametrize("path", sorted((ROOT / "devices").rglob("*.qhdl.yaml")), ids=lambda p: p.name)
def test_r2_i_01_no_l0_component_takes_a_fabrication_sample(path: Path) -> None:
    """每個架構的每個 L0 元件：參數與控制系統所知的相同；L1 仍有抽樣值 / every L0 component of every
    architecture has the parameters the control system knows; at L1 the samples are still there."""
    rd = load_device(path, preset="ideal").realize(5)
    known = rd.known()
    for cid, comp in rd.device.components.items():
        assert comp.fidelity == "L0"
        got, want = component_params(rd, cid), component_params(known, cid)
        assert {k: v.value_si for k, v in got.items()} == {k: v.value_si for k, v in want.items()}
    if path == SC:
        l1 = load_device(path, preset="literature_2026").realize(5)
        assert component_params(l1, "q0")["max_frequency"].source_layer == "fabrication_sampled"


@pytest.mark.parametrize(
    ("path", "param", "seed", "circuit", "good"),
    [
        (SC, "q0.max_frequency", 5, _flip(), {"10"}),  # 單 qubit，不需校正 CZ / one qubit, no CZ to calibrate
        (ION, "trap.axial_frequency", 0, bell(), {"00", "11"}),
    ],
    ids=["superconducting", "trapped_ion"],
)
def test_r2_i_01_offset_is_reported_and_the_named_remedy_works(
    path: Path, param: str, seed: int, circuit: QuantumCircuit, good: set[str], tmp_path: Path
) -> None:
    vb = VirtualBackend(path, preset="literature_2026", seed=seed)
    with pytest.warns(RuntimeWarning, match="calibrate\\(\\) has no routine"):
        res = vb.run(circuit, 100).result()
    # CLI 與儀表板會列出它：不是只留在 manifest 的逐項記錄 / the CLI and the dashboard list it: it is none of the
    # per-item records that stay in the manifest
    lines = [w for w in notable_warnings(res.manifest) if w.startswith("[uncalibrated]") and param in w]
    assert len(lines) == 1
    for remedy in ("calibration overlay", 'fabrication="known"'):
        assert remedy in lines[0]
    # 兩個辦法都有效：沒有警告，錯誤變小，而且兩者一致 / both remedies work: no warning, a smaller error, and
    # they agree
    cal = load_overlay(_overlay(tmp_path, vb, param))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        p = VirtualBackend(path, preset="literature_2026", seed=seed, calibration=[cal]).exact(circuit)
        # 離子裝置每次求解約 7 s，數位分身只查超導裝置 / an ion solve takes ~7 s: the twin on SC only
        twin = VirtualBackend(path, preset="literature_2026", seed=seed, fabrication="known")
        q = twin.exact(circuit) if path == SC else p
    assert res.exact is not None

    def error(dist: Mapping[str, float]) -> float:
        return 1.0 - sum(v for k, v in dist.items() if k in good)

    assert error(p) < 0.5 * error(res.exact)
    assert math.isclose(error(p), error(q), abs_tol=1e-4)


def test_r2_i_01_undriven_parts_do_not_warn() -> None:
    """沒有 MS 閘就不用聲子模，沒有脈衝的 qubit 停在本徵態：偏移沒有作用，不警告 / without an MS gate the
    phonon mode is not used, and a qubit without pulses stays in an eigenstate: the offset does nothing."""
    qc = QuantumCircuit(2, 2, name="flip1")
    qc.x(1)  # q1 固定頻率，偏移的是 q0 / q1 has a fixed frequency; q0 is the one that is off
    qc.measure(0, 0)
    qc.measure(1, 1)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        VirtualBackend(ION, preset="literature_2026", seed=0).exact(_flip())
        VirtualBackend(SC, preset="literature_2026", seed=5).exact(qc)
    with pytest.warns(RuntimeWarning, match="q0"):
        VirtualBackend(SC, preset="literature_2026", seed=5).exact(_flip())


def test_r2_i_01_threshold() -> None:
    """門檻是累積相位 2π·0.01 rad，即錯誤機率上限 sin²(π·0.01) ≈ 1e-3 / the limit is a phase of 2π·0.01 rad,
    an error of at most sin²(π·0.01) ≈ 1e-3."""
    assert math.isclose(math.sin(math.pi * MAX_OFFSET_CYCLES) ** 2, 1e-3, rel_tol=0.02)
    t = 1e-6
    f = MAX_OFFSET_CYCLES / t
    assert uncalibrated_frequency_warning("q", "max_frequency", 5e9 + 0.99 * f, 5e9, t) is None
    for sign in (1.0, -1.0):
        text = uncalibrated_frequency_warning("q", "max_frequency", 5e9 + sign * 1.01 * f, 5e9, t)
        assert text is not None
        assert "q.max_frequency" in text
