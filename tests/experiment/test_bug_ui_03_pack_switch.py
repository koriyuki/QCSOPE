"""UI-03：切換資料包後，實驗旋鈕與預設實驗使用新的資料包。

UI-03: after a data-pack switch the experiment knobs and presets use the new pack.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pack_helpers import use_packs

from qcsope.experiment import presets
from qcsope.integration.datapack import activate


@pytest.mark.parametrize(
    "load",
    [
        lambda: presets._device("p1_small", "literature_2026"),
        presets._e7_bench_device,
        presets._e7_grover_device,
        presets._e8_device,
    ],
    ids=["device", "e7_bench", "e7_grover", "e8"],
)
def test_bug_ui_03_cached_devices_follow_the_active_pack(
    load: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_packs(tmp_path, monkeypatch)
    hashes = {}
    for pack in ("standin", "public", "standin", "public"):
        activate(pack, persist=False)
        dev = load()  # type: ignore[operator]
        assert dev is load()  # type: ignore[operator]  # 同一資料包內仍是快取 / still cached within a pack
        assert hashes.setdefault(pack, dev.hash()) == dev.hash()
    assert hashes["standin"] != hashes["public"]


def test_bug_ui_03_knob_values_follow_the_active_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """儀表板的 ε 旋鈕：先用過的資料包不影響後來的 / the ε knob: a pack used earlier has no effect."""
    use_packs(tmp_path, monkeypatch)
    got = []
    for pack in ("public", "standin", "public", "standin"):
        activate(pack, persist=False)
        r = presets.e7_cryo_epsilon((4.0,), hom_shots=200, grover_shots=0)
        got.append(r.metrics["indistinguishability_M"][0])
    assert got[0] == got[2]
    assert got[1] == got[3]
    assert got[0] - got[1] > 0.05
