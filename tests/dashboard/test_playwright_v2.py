"""儀表板 v2 的 Playwright 測試（AC-13.3～13.5）。

Playwright tests of dashboard v2 (AC-13.3 to AC-13.5): Device 3D, QEC, Experiments (ε and temperature
knobs trigger a recomputation), Calibration, Provenance (discarded information for T2/T3) and Twin;
the 3D frame time is measured headlessly (CI only checks that it runs without errors).
"""

from __future__ import annotations

import json
import math
import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")

READY = 60_000


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server(runs_v2: Path) -> Iterator[str]:
    import uvicorn

    from qcsope.dashboard import HOST, create_app

    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(runs_v2), host=HOST, port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    for _ in range(200):
        if srv.started:
            break
        time.sleep(0.05)
    assert srv.started
    yield f"http://{HOST}:{port}"
    srv.should_exit = True
    th.join(timeout=10)


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch(
                args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
            )
        except Exception as e:  # pragma: no cover - 依環境而定 / environment dependent
            pytest.skip(f"chromium 無法啟動 / cannot launch chromium: {e}")
        yield b
        b.close()


# 頁面的 Content-Security-Policy 不允許 eval，所以 wait_for_function 要給函式，不能給運算式 / the page's
# Content-Security-Policy forbids eval: pass functions to wait_for_function, not expressions
def _open(browser: Any, url: str, page_name: str) -> tuple[Any, list[str]]:
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_selector(f"body[data-ready='{page_name}']", timeout=READY)
    return page, errors


def _charts(page: Any, name: str) -> int:
    return int(page.locator(f"section[data-page='{name}'] .js-plotly-plot").count())


# ---------------------------------------------------------------------------------------- AC-13.3
def test_ac_13_3_device_3d_and_component_params(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=device-p2#device", "device")
    assert page.locator("#device-3d canvas").count() == 1
    assert page.locator("#device-select").input_value().startswith("sha256:")
    # 清單點選 / pick from the list
    page.click("#device-components button[data-cid='qd_gen']")
    page.wait_for_selector("#device-params[data-selected='qd_gen']", timeout=READY)
    text = page.locator("#device-params").inner_text()
    assert "radiative_lifetime" in text
    assert "fidelity" in text
    # 3D 射線點選 / ray picking in 3D
    target = page.locator("#device-components button[data-cid]").nth(3).get_attribute("data-cid")
    xy = page.evaluate(f"window.qcsope.deviceScene.project({json.dumps(target)})")
    hit = page.evaluate(f"window.qcsope.deviceScene.pick({xy['x']}, {xy['y']})")
    assert hit is not None
    page.mouse.click(xy["x"], xy["y"])
    page.wait_for_selector(f"#device-params[data-selected='{hit}']", timeout=READY)
    assert errors == []
    page.close()


def test_ac_13_3_qec_page(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=qec-p2#qec", "qec")
    assert _charts(page, "qec") == 2
    assert page.locator("#qec-3d canvas").count() == 1
    assert "p_L" in page.locator("#qec-summary").inner_text()
    for k in ("1", "2", "3"):
        page.click(f"#qec-stages button[data-stage='{k}']")
        assert page.locator("#qec-3d").get_attribute("data-stage") == k
    # union-find 叢集成長動畫跑到最後一幀（SPEC-API-003）/ the cluster-growth animation reaches its last frame
    page.click("#qec-grow")
    page.wait_for_function(
        "() => { const f = document.querySelector('#qec-3d').dataset.growthFrame;"
        " return f && f.split('/')[0] === f.split('/')[1]; }",
        timeout=READY,
    )
    assert page.locator("#qec-3d").get_attribute("data-stage") == "growth"
    assert page.locator("#chart-pl .scatterlayer .trace").count() == 2  # d = 3 與 5 / d = 3 and 5
    assert errors == []
    page.close()


def test_ac_13_3_experiments_knobs_trigger_recompute(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=experiments-fast#experiments", "experiments")
    assert _charts(page, "experiments") == 2
    assert page.locator("#preset-select option").count() == 3
    assert "✓" in page.locator("#preset-trend").inner_text()
    requests: list[str] = []
    page.on("request", lambda r: requests.append(r.url) if r.method == "POST" else None)
    results: dict[str, float] = {}
    for knob, sel, value in (("cryo_epsilon", "#knob-eps", "15"), ("chip_temperature", "#knob-temp", "1.5")):
        page.fill(sel, value)  # range input：設定值並觸發 change / sets the value and fires change
        page.dispatch_event(sel, "change")
        page.wait_for_selector(f"#knob-results[data-done='{knob}:{float(value):g}']", timeout=120_000)
        card = page.locator(f"#knob-results .card[data-knob='{knob}'] .value").first.inner_text()
        results[knob] = float(card)
    assert any(u.endswith("/api/experiments") for u in requests)
    # ε = 15 K 的 M 低於 ε = 1.5 K（E7 方向）；ΔT = 1.5 K 的保真度 < 1 / trends
    assert results["cryo_epsilon"] < 0.8
    assert 0.9 < results["chip_temperature"] < 0.9999
    assert page.locator("#chart-knob .scatterlayer .trace .point").count() >= 2
    assert errors == []
    page.close()


def test_ac_13_3_calibration_page(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=cal-b1#calibration", "calibration")
    assert _charts(page, "calibration") == 2
    assert "V3-mock" in page.locator("#cal-note").inner_text()
    assert page.locator("#cal-table tbody tr").count() >= 4
    assert errors == []
    page.close()


# ---------------------------------------------------------------------------------------- AC-13.4
def test_ac_13_4_3d_frame_time(server: str, browser: Any) -> None:
    """headless 量測 frame time（§20.1：≤ 2000 元件、≤ 50000 事件）；CI 只檢查不報錯，數值記錄於 bench。
    Headless frame timing; CI only checks there is no error, the number is recorded for the bench."""
    page, errors = _open(browser, f"{server}/?run=qec-p2#device", "device")
    stats = page.evaluate("window.qcsope.bench({nComponents: 2000, nEvents: 50000, frames: 30})")
    assert stats["frames"] == 30
    assert math.isfinite(stats["median_ms"])
    assert stats["median_ms"] > 0
    out = os.environ.get("QCSOPE_BENCH_OUT")
    if out:
        Path(out).write_text(json.dumps({"dashboard_3d": stats}, indent=1), "utf-8")
    print(f"\n[bench] dashboard 3D: {stats}")
    assert errors == []
    page.close()


# ---------------------------------------------------------------------------------------- AC-13.5
@pytest.mark.parametrize(
    ("run", "step", "item"),
    [("t3-grover2", "T2→T3", "syndrome_history"), ("qec-p2", "T1→T2", "coherent_error_components")],
)
def test_ac_13_5_provenance_lists_discarded_information(
    server: str, browser: Any, run: str, step: str, item: str
) -> None:
    page, errors = _open(browser, f"{server}/?run={run}#provenance", "provenance")
    li = page.locator(f"#prov-discarded li[data-step='{step}']")
    assert li.count() == 1
    assert item in li.inner_text()
    detail = page.locator("#prov-detail").inner_text()
    assert "approximation chain" in detail
    if run == "t3-grover2":
        assert page.locator("#prov-op option").count() > 3
        page.select_option("#prov-op", index=2)
        assert "components" in page.locator("#prov-detail").inner_text()
        assert _charts(page, "provenance") == 1
    assert errors == []
    page.close()


def test_spec_api_003_provenance_shot_selector(server: str, browser: Any) -> None:
    """Provenance 頁可選一個 shot：分類、位元、事件與其背後的操作（spec §20.2）/ the Provenance page
    expands a chosen shot."""
    page, errors = _open(browser, f"{server}/?run=h-p1#provenance", "provenance")
    page.wait_for_selector("#prov-shot-detail[data-shot='0']", timeout=READY)
    page.fill("#prov-shot", "3")
    page.dispatch_event("#prov-shot", "change")
    page.wait_for_selector("#prov-shot-detail[data-shot='3']", timeout=READY)
    text = page.locator("#prov-shot-detail").inner_text()
    assert "Shot 3" in text
    assert "true_cause" in text
    assert errors == []
    page.close()


def test_ac_13_5_twin_page(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=cal-b1#twin", "twin")
    assert "V3-mock" in page.locator("#twin-summary").inner_text()
    assert "pretend V3" in page.locator("#twin-warnings").inner_text()
    page.goto(f"{server}/?run=device-p2#twin")
    page.wait_for_selector("body[data-ready='twin']", timeout=READY)
    assert page.locator("#twin-bom tbody tr").count() > 3
    assert page.locator("#twin-bindings tbody tr").count() > 10
    assert errors == []
    page.close()


def test_v2_pages_without_documents(server: str, browser: Any) -> None:
    """沒有對應文件的 run 顯示說明而不報錯 / runs without the documents show a note, no errors."""
    page, errors = _open(browser, f"{server}/?run=bell-bare#qec", "qec")
    for name in ("calibration", "provenance", "twin", "experiments"):
        page.click(f"nav a[data-page='{name}']")
        page.wait_for_selector(f"body[data-ready='{name}']", timeout=READY)
    assert errors == []
    page.close()


# ------------------------------------------------------------------------------- SPEC-API-003
def test_spec_api_003_run_page(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=h-p1#run", "run")
    assert page.locator("#run-circuit tbody tr").count() == 2  # h、measure
    assert _charts(page, "run") == 3  # PIR、事件時間軸、點擊 / PIR, event timeline, clicks
    assert "events" in page.locator("#run-events-note").inner_text()
    assert errors == []
    page.close()


def test_spec_api_003_noise_what_if_slider(server: str, browser: Any) -> None:
    page, errors = _open(browser, f"{server}/?run=h-p1#noise", "noise")
    sel = "#whatif input[data-knob='detector_efficiency']"
    assert page.locator(sel).count() == 1
    page.fill(sel, "0.99")
    page.dispatch_event(sel, "change")
    page.wait_for_selector("#whatif-result[data-done='detector_efficiency:0.99']", timeout=120_000)
    values = page.locator("#whatif-result .card .value").all_inner_texts()
    base, what = float(values[0]), float(values[1])
    assert what > base
    assert errors == []
    page.close()


# ------------------------------------------------------------------------------- SPEC-API-008
@pytest.mark.parametrize("run", ["h-saved", "h-legacy"])
def test_spec_api_008_results_page_opens_saved_bundles(server: str, browser: Any, run: str) -> None:
    """``Result.save()`` 的 bundle（與沒有 estimates 的舊 bundle）在 Results 頁正常顯示 / bundles
    written by ``Result.save()`` (and legacy ones without estimates) render on the Results page."""
    page, errors = _open(browser, f"{server}/?run={run}#results", "results")
    assert _charts(page, "results") >= 1
    assert errors == []
    page.close()


# ------------------------------------------------------------------------------- SPEC-ENV-012
@pytest.mark.platform_b1  # 用到 B1 run / uses the B1 run
@pytest.mark.parametrize("page_name", ["results", "run", "noise"])
def test_spec_env_012_b1_runs_carry_the_label(server: str, browser: Any, page_name: str) -> None:
    from qcsope.results import B1_LABEL_EN

    page, errors = _open(browser, f"{server}/?run=h-b1#{page_name}", page_name)
    banner = page.locator("#platform-label")
    assert banner.is_visible()
    assert B1_LABEL_EN in banner.inner_text()
    assert errors == []
    page.close()
    page, errors = _open(browser, f"{server}/?run=h-p1#{page_name}", page_name)
    assert not page.locator("#platform-label").is_visible()
    assert errors == []
    page.close()


# ----------------------------------------------------------------------------------- data packs (CP17)
def test_ac_17_header_switches_the_data_pack(
    browser: Any, server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """標題列的選單一次切換資料包；徽章說明是替代或真實資料 / the header menu switches the data pack and the
    badge says whether the data is stand-in or real."""
    from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

    write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": "TestVendor:DET-1@A"}}},
    )
    use_packs(tmp_path, monkeypatch)
    page, errors = _open(browser, f"{server}/?run=device-p2#twin", "twin")
    assert "stand-in" in page.locator("#pack-badge").inner_text()
    page.select_option("#pack-select", "my_lab")
    page.wait_for_function(
        "() => document.querySelector('#pack-badge').textContent.includes('真實')"
        " && document.body.dataset.ready === 'twin'",
        timeout=READY,
    )
    page.wait_for_function(
        "() => document.querySelector('#twin-bindings').textContent.includes('DET-1')", timeout=READY
    )
    assert "目前資料包" in page.locator("#twin-warnings").inner_text()
    page.select_option("#pack-select", "standin")
    page.wait_for_function("() => document.querySelector('#pack-badge').textContent.includes('stand-in')")
    assert errors == []
    page.close()


def test_ac_17_machine_page_shows_the_whole_machine(browser: Any, server: str) -> None:
    """整機頁：3D 畫面畫得出來、點選設備看得到元件參數、可看冷凍機內部與晶片 / the Machine page renders, a
    click selects a unit and shows its parameters, and the cryostat and chip views work."""
    page, errors = _open(browser, f"{server}/#machine", "machine")
    value = page.eval_on_selector_all(
        "#machine-select option", "e => e.find(x => x.textContent.startsWith('p1_lab_bench')).value"
    )
    page.select_option("#machine-select", value)
    page.wait_for_function(
        "() => window.qcsopeMachine.view?.doc.device === 'qcsope_p1_lab_bench'", timeout=READY
    )
    assert page.locator("#machine-standin").is_visible()
    assert page.locator("#machine-conflicts").is_hidden()
    calls = page.evaluate("window.qcsopeMachine.view.renderer.info.render.triangles")
    assert calls > 10_000
    page.click("#machine-views button[data-view=cryo]")
    assert not page.is_checked("#machine-covers")
    page.evaluate("window.qcsopeMachine.view.onpick('chip')")
    assert "photonic chip" in page.locator("#machine-info").inner_text()
    page.click("#machine-info button[data-cid]")
    page.wait_for_selector("#machine-params table", timeout=READY)
    page.click("#machine-views button[data-view=chip]")
    assert page.evaluate("window.qcsopeMachine.view.isolated")
    assert errors == []
    page.close()
