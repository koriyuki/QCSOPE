"""what-if 滑桿只提供有作用的元件（bug.md UI-12）。

What-if sliders are offered only for components on which they have an effect (bug.md UI-12).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qcsope.analysis.what_if import bundle_knobs, bundle_what_if
from qcsope.backends import VirtualBackend
from qcsope.dashboard import write_run_bundle
from qcsope.experiment.presets import device_path
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import load_device


def _bundle(root: Path, run_id: str, **device: object) -> Path:
    qc = QuantumCircuit(1, 1, name="h")
    qc.h(0).measure(0, 0)
    dev = load_device(device_path("p1_single_qubit"), **device)  # type: ignore[arg-type]
    return write_run_bundle(root, VirtualBackend(dev, seed=3).run(qc, 50, seed=1).result(), run_id=run_id)


def test_bug_ui_12_ideal_components_have_no_sliders(tmp_path: Path) -> None:
    d = _bundle(tmp_path, "ideal", preset="ideal")
    info = bundle_knobs(d)
    assert info["knobs"] == []
    assert "ideal (L0)" in info["reason"]
    with pytest.raises(ValueError, match="ideal \\(L0\\)"):
        bundle_what_if(d, {"detector_efficiency": 0.6})


def test_bug_ui_12_sliders_act_on_the_physical_components_only(tmp_path: Path) -> None:
    everything = bundle_knobs(_bundle(tmp_path, "l1", preset="literature_2026"))
    assert everything["reason"] is None
    targets = {k["key"]: k["targets"] for k in everything["knobs"]}["detector_efficiency"]
    assert len(targets) == 2
    ideal = targets[0].split(".")[0]
    mixed = _bundle(tmp_path, "mixed", preset="literature_2026", overrides={f"{ideal}.fidelity": "L0"})
    knobs = {k["key"]: k for k in bundle_knobs(mixed)["knobs"]}
    assert knobs["detector_efficiency"]["targets"] == [targets[1]]
    out = bundle_what_if(mixed, {"detector_efficiency": 0.6})
    assert set(out["overrides"]) == {targets[1].split(".")[0]}
    assert out["what_if"]["value"] != out["baseline"]["value"]
