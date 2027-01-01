"""spec §23.6 PR-7：儀表板的元件面板說明模型取自哪個 S 參數檔 / the component panel names the S-parameter file behind a
model."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("playwright.sync_api")
pytest.importorskip("skrf", reason="需要 qcsope[photonics] / needs qcsope[photonics]")

from dashboard_helpers import READY, chromium, open_page, serving
from s_parameter_helpers import p1_from_files

from qcsope.dashboard.devices import component_info


def test_spec_23_6_component_panel_names_the_file(tmp_path: Path) -> None:
    analytic, filed = p1_from_files(tmp_path)
    (info,) = component_info(filed.realize(0), "mzi_q0")["s_parameter_files"]
    assert (info["part"], info["file"]) == ("", "mzi_q0.s4p")
    lo, hi = (x * 1e9 for x in info["band_m"])
    assert (lo, hi) == pytest.approx((923.11, 927.12), abs=0.01)
    assert component_info(analytic.realize(0), "mzi_q0")["s_parameter_files"] == []
    assert component_info(filed.realize(0), "qd0")["s_parameter_files"] == []
    ideal = filed.realize(0).with_run_overrides(None, {"mzi_q0": "L0"})
    assert (
        component_info(ideal, "mzi_q0")["s_parameter_files"] == []
    )  # L0 不讀檔案 / L0 does not use the file
    shown = tmp_path / "devices"
    shown.mkdir()
    raw = yaml.safe_dump(dict(filed.raw), allow_unicode=True)
    (shown / "measured.qhdl.yaml").write_text(raw, encoding="utf-8")
    runs = tmp_path / "runs"
    runs.mkdir()
    with serving(runs, shown) as url, chromium() as browser:
        page, errors = open_page(browser, f"{url}/#device", "device")
        for cid in ("mzi_q0", "rail1"):
            page.click(f"#device-components button[data-cid='{cid}']")
            page.wait_for_selector(f"#device-params[data-selected='{cid}']", timeout=READY)
            text = page.locator("#device-params").inner_text()
            assert f"{cid}.s{4 if cid == 'mzi_q0' else 2}p" in text
            assert f"{lo:.2f}–{hi:.2f} nm" in text
        page.click("#device-components button[data-cid='qd0']")
        page.wait_for_selector("#device-params[data-selected='qd0']", timeout=READY)
        assert "S-parameter" not in page.locator("#device-params").inner_text()
        assert errors == []
        page.close()
