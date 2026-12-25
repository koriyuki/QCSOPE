"""bug-2.md H-03、04、05、09、10、11、12、16：換 run、換裝置後的畫面，在瀏覽器中檢查。

bug-2.md H-03, 04, 05, 09, 10, 11, 12, 16: what the pages show after another run or device is chosen, checked in a
browser.
"""

from __future__ import annotations

import datetime as dt
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
pytest.importorskip("playwright.sync_api")

from dashboard_helpers import READY, chromium, open_page, serving, show_page

from qcsope.cli import main
from qcsope.dashboard.api import RunStore
from qcsope.dashboard.devices import device_twin
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device

DAMAGED = {"results": "results.json", "noise": "noise_budget.json", "qec": "qec.json"}


@pytest.fixture(scope="module")
def runs(runs_v2: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("runs_r2_h")
    for name in ("h-p1", "bell-full", "device-p2", "qec-p2", "cal-b1", "experiments-fast"):
        shutil.copytree(runs_v2 / name, root / name)
    shutil.copytree(root / "qec-p2", root / "qec-other")
    bad = shutil.copytree(root / "h-p1", root / "damaged")
    for f in DAMAGED.values():
        (bad / f).write_text("[]", encoding="utf-8")
    # T0 的 noise budget 沒有各情境的接受率 / a T0 noise budget has no accepted fraction per scenario
    nb = json.loads((root / "bell-full/noise_budget.json").read_text(encoding="utf-8"))
    (root / "h-p1/noise_budget.json").write_text(json.dumps({**nb, "accepted": {}}), encoding="utf-8")
    cal = shutil.copytree(root / "cal-b1", root / "cal-nothing") / "calibration.json"
    doc = json.loads(cal.read_text(encoding="utf-8"))
    cal.write_text(json.dumps({**doc, "entries": [], "routines": []}), encoding="utf-8")
    args = ["--device", str(device_path("p1_single_qubit")), "--routines", "mzi_fringe"]
    assert main(["calibrate", "--mocklab", *args, "--out", str(root / "cal-p1")]) == 0
    return root


@pytest.fixture(scope="module")
def server(runs: Path) -> Iterator[str]:
    with serving(runs) as url:
        yield url


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with chromium() as b:
        yield b


def _choose(page: Any, run: str, page_name: str) -> None:
    page.evaluate("() => { delete document.body.dataset.ready; }")
    page.select_option("#run-select", run)
    page.wait_for_selector(f"body[data-ready='{page_name}']", timeout=READY)


@pytest.mark.parametrize(
    ("page_name", "good", "shown"),
    [
        ("results", "h-p1", "#chart-counts"),
        ("noise", "h-p1", "#chart-waterfall"),
        ("qec", "qec-p2", "#qec-summary"),
    ],
)
def test_r2_h_03_a_damaged_run_shows_the_reason_instead_of_the_previous_run(
    server: str, browser: Any, page_name: str, good: str, shown: str
) -> None:
    page, _ = open_page(browser, f"{server}/?run={good}#{page_name}", page_name)
    assert page.locator(shown).is_visible()
    page.select_option("#run-select", "damaged")
    page.wait_for_selector(".page-error", timeout=READY)
    section = page.locator(f"section[data-page='{page_name}']")
    # 只剩標題與原因 / only the heading and the reason are left
    assert section.locator(":scope > :visible").count() == 2
    assert DAMAGED[page_name] in section.locator(".page-error").inner_text()
    assert page.locator(".page-error").bounding_box()["y"] < 900  # 不必捲動 / no scrolling needed
    _choose(page, good, page_name)
    assert page.locator(".page-error").count() == 0
    assert page.locator(shown).is_visible()
    page.close()


def _stage(page: Any) -> str | None:
    return page.evaluate("() => document.querySelector('#qec-3d').dataset.stage ?? null")  # type: ignore[no-any-return]


def test_r2_h_04_the_animation_stops_with_its_scene(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=qec-p2#qec", "qec")
    if page.evaluate("() => window.qcsope.qecScene === null"):
        pytest.skip("沒有 WebGL / no WebGL")
    more = 1500  # 動畫每 0.6 s 一步 / one step of the animation takes 0.6 s
    # 按下另一個步驟 / another step is chosen
    page.click("#qec-play")
    page.wait_for_selector("#qec-3d[data-stage='1']", timeout=READY)
    page.click("#qec-stages button[data-stage='0']")
    page.wait_for_timeout(more)
    assert _stage(page) == "0"
    # 換成另一個 QEC run / another QEC run
    page.click("#qec-play")
    _choose(page, "qec-other", "qec")
    page.wait_for_timeout(more)
    assert _stage(page) == "0"
    # 換成沒有 QEC 資料的 run / a run without QEC data
    page.click("#qec-play")
    _choose(page, "h-p1", "qec")
    page.wait_for_timeout(more)
    assert errors == []
    # 沒有打斷時演到最後 / undisturbed it runs to the end
    _choose(page, "qec-p2", "qec")
    page.click("#qec-play")
    page.wait_for_selector("#qec-3d[data-stage='3']", timeout=READY)
    assert errors == []
    page.close()


def _labelled(page: Any, select: str, start: str) -> str:
    return page.eval_on_selector_all(  # type: ignore[no-any-return]
        f"{select} option", f"els => els.find(e => e.textContent.startsWith('{start}')).value"
    )


def test_r2_h_05_the_parameter_panel_belongs_to_the_chosen_device(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=h-p1#device", "device")
    page.click("#device-components button[data-cid='mzi_q0']")
    page.wait_for_selector("#device-params[data-selected='mzi_q0']", timeout=READY)
    page.select_option("#device-select", _labelled(page, "#device-select", "p2_fbqc_small"))
    page.wait_for_selector("#device-components button[data-cid='sw_proto']", timeout=READY)
    assert "mzi_q0" not in page.locator("#device-params").inner_text()
    assert page.locator("#device-params[data-selected]").count() == 0
    assert errors == []
    page.close()


def test_r2_h_16_the_machine_page_follows_the_run(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=h-p1#machine", "machine")

    def device() -> str:
        return page.locator("#machine-select option:checked").inner_text()  # type: ignore[no-any-return]

    assert device().startswith("p1_single_qubit")
    _choose(page, "bell-full", "machine")
    assert device().startswith("p2_fbqc_small")
    # 自己選的裝置在換頁後保留 / a device chosen by hand stays when the page is left and opened again
    page.select_option("#machine-select", _labelled(page, "#machine-select", "p1_lab_bench"))
    show_page(page, "results")
    show_page(page, "machine")
    assert device().startswith("p1_lab_bench")
    assert errors == []
    page.close()


@pytest.mark.parametrize(
    ("run", "said"),
    [
        ("qec-p2", "a QEC simulation"),
        ("cal-b1", "a calibration"),
        ("experiments-fast", "a set of preset experiments"),
        ("device-p2", "a device record"),
    ],
)
def test_r2_h_09_the_run_page_says_what_a_run_without_circuit_is(
    server: str, browser: Any, run: str, said: str
) -> None:
    page, errors = open_page(browser, f"{server}/?run={run}#run", "run")
    for box in ("#run-circuit", "#run-pattern", "#chart-pir", "#chart-events"):
        assert said in page.locator(box).inner_text(), box
    text = page.locator("#page-run").inner_text()
    assert "T3" not in text
    assert "route" not in text
    assert errors == []
    page.close()


def test_r2_h_10_charts_without_data_say_so(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=h-p1#noise", "noise")
    assert "no what-if results" in page.locator("#chart-accepted .empty").inner_text()
    assert page.locator("#chart-waterfall .barlayer .point").count() > 0
    show_page(page, "experiments")
    # 旋鈕圖一開始沒有點，座標軸是旋鈕的範圍 / the knob chart starts without points; its axes span the knobs' ranges
    axes = page.evaluate(
        "() => { const l = document.querySelector('#chart-knob').layout; return [l.xaxis.range, l.xaxis2.range]; }"
    )
    assert axes == [[0.01, 20], [-2, 2]]
    show_page(page, "calibration")
    _choose(page, "cal-nothing", "calibration")
    for chart in ("#chart-cal-error", "#chart-cal-z"):
        assert "fitted no parameter" in page.locator(f"{chart} .empty").inner_text()
    _choose(page, "cal-b1", "calibration")
    assert page.locator("#chart-cal-z .barlayer .point").count() > 0
    assert page.locator("#chart-cal-z .empty").count() == 0
    assert errors == []
    page.close()


def test_r2_h_11_the_twin_page_lists_the_calibration_of_the_run(
    server: str, browser: Any, runs: Path
) -> None:
    page, errors = open_page(browser, f"{server}/?run=cal-p1#twin", "twin")
    rows = page.locator("#twin-history tbody tr")
    mine = [r for r in rows.all_inner_texts() if "calibration.qhdl-cal.yaml" in r]
    assert len(mine) == 1
    assert "✓" in mine[0]
    _choose(page, "h-p1", "twin")
    assert "calibration.qhdl-cal.yaml" not in page.locator("#twin-history").inner_text()
    assert errors == []
    page.close()

    # 過期也會說明 / and it is reported once it is stale
    rd = load_device(device_path("p1_single_qubit"), preset="literature_2026").realize(0)
    cal = RunStore(runs).calibration("cal-p1")
    assert cal is not None
    made = dt.datetime.fromisoformat(next(iter(cal.entries.values()))["calibrated_at"].replace("Z", "+00:00"))
    later = made + dt.timedelta(seconds=rd.device.calibration_validity_s + 60)

    def stale(now: dt.datetime) -> list[str]:
        found = device_twin(rd, now, cal)["staleness_warnings"]
        return [w["location"] for w in found if "calibration.qhdl-cal.yaml" in w["location"]]

    assert stale(made) == []
    assert len(stale(later)) == 1
    assert RunStore(runs).calibration("h-p1") is None


def test_r2_h_12_causes_are_named(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=h-p1#provenance", "provenance")
    causes = page.locator("#prov-shot-detail table").first.locator("tbody td:nth-child(3)")
    for k in range(600):
        page.fill("#prov-shot", str(k))
        page.dispatch_event("#prov-shot", "change")
        page.wait_for_selector(f"#prov-shot-detail[data-shot='{k}']", timeout=READY)
        if causes.count():
            break
    names = {"光子 photon", "暗計數 dark", "afterpulse", "多光子 multi"}
    assert causes.count()
    assert set(causes.all_inner_texts()) <= names
    assert errors == []
    page.close()
