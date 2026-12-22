"""SPEC-ENV-012：分析報告在 B1 結果上帶「驗證平台，非目標架構」標籤（spec §5.3.1）。

SPEC-ENV-012: analysis reports on B1 results carry the validation-bench label (spec §5.3.1).
"""

from __future__ import annotations

import pytest
from cp3_helpers import cached_backend, h_circuit

from qcsope.analysis.noise_budget import noise_budget, probability_metric
from qcsope.results import B1_LABEL_EN, B1_LABEL_ZH

LABEL = f"{B1_LABEL_ZH} / {B1_LABEL_EN}"


def _budget(platform: str):  # type: ignore[no-untyped-def]
    return noise_budget(
        cached_backend(platform),
        h_circuit(),
        probability_metric(lambda p: p.get("0", 0.0)),
        shots=200,
        groups=["detector_efficiency"],
    )


@pytest.mark.platform_b1
def test_spec_env_012_noise_budget_on_b1_is_labelled() -> None:
    nb = _budget("b1")
    assert nb.platform_label == LABEL
    assert nb.to_json()["platform_label"] == LABEL
    assert nb.show().splitlines()[0] == f"⚠ {LABEL}"


@pytest.mark.platform_p1
def test_spec_env_012_noise_budget_on_p1_is_not_labelled() -> None:
    nb = _budget("p1")
    assert nb.platform_label is None
    assert not nb.show().startswith("⚠")


@pytest.mark.platform_b1
def test_spec_env_012_tomography_on_b1_is_labelled() -> None:
    """態/過程斷層掃描結果也帶 B1 標示；P1 上沒有 / tomography results carry the B1 label too."""
    from qcsope.analysis.tomography import process_tomography, state_tomography

    b1, p1 = cached_backend("b1"), cached_backend("p1")
    assert state_tomography(b1, h_circuit()).platform_label == LABEL
    assert process_tomography(b1, h_circuit()).platform_label == LABEL
    assert state_tomography(p1, h_circuit()).platform_label is None


def test_spec_env_012_every_tier_result_derives_the_label() -> None:
    """``Result.platform_label`` 在 manifest 沒寫時由 ``device_platform`` 推得（T1/T3 也一樣）。
    The label is derived from ``device_platform`` when the manifest lacks it (T1/T3 alike)."""
    import numpy as np

    from qcsope.results import DecodedShots, Result, platform_label_for

    assert platform_label_for("B1") == LABEL
    assert platform_label_for("P2") is None
    shots = DecodedShots(np.zeros(1, dtype=np.int8), np.zeros((1, 1), dtype=np.int8))
    assert Result(shots, {"device_platform": "B1"}).platform_label == LABEL
    assert Result(shots, {"device_platform": "P2"}).platform_label is None


def test_spec_env_012_t1_and_t3_manifests_carry_the_label_field() -> None:
    """T1 與 T3 的 manifest 都寫 ``platform_label``（非 B1 為 None）/ both manifests write the field."""
    import inspect

    from fbqc_helpers import bell, p2_backend

    from qcsope.backends import t3

    res = p2_backend("ideal", sampling="direct").run(bell(), 50, 3).result()
    assert res.manifest["tier"] == "T1"
    assert "platform_label" in res.manifest
    assert res.manifest["platform_label"] is None
    assert '"platform_label": platform_label_for(platform)' in inspect.getsource(t3)


@pytest.mark.platform_b1
def test_spec_env_012_device_page_shows_the_b1_banner() -> None:
    """儀表板裝置清單帶 B1 標示，裝置頁與實驗頁都顯示橫幅 / the device list carries the label and the
    device and experiments pages show the banner."""
    from pathlib import Path

    from qcsope.dashboard.devices import DeviceStore

    devs = DeviceStore(Path("devices/photonic"), presets=(None,)).list_devices()
    by_file = {d["file"]: d for d in devs}
    assert by_file["b1_polarization.qhdl.yaml"]["platform_label"] == LABEL
    assert by_file["p1_small.qhdl.yaml"]["platform_label"] is None
    web = Path("web")
    assert "platformBanner((DEVICES.get(hash) || {}).platform_label)" in (web / "pages2.js").read_text(
        "utf-8"
    )
    app = (web / "app.js").read_text("utf-8")
    assert "platformBanner(run ? (RUNS.get(run) || {}).platform_label : null)" in app
    assert "needsRun && run ?" not in app  # 實驗頁不再被排除 / the experiments page is no longer skipped
