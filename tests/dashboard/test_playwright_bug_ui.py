"""bug.md UI-03、05、07–13、15、22 的前端部分，在瀏覽器中檢查。

The front-end part of bug.md UI-03, 05, 07–13, 15 and 22, checked in a browser.
"""

from __future__ import annotations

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
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope.errors import CRITICAL

EVIL = "<img src=x onerror=\"window.__ran='yes'\">"
PAGES = ("run", "results", "noise", "failures", "qec", "experiments", "calibration", "provenance", "twin")
#: 頁面用來決定怎麼畫、而不是顯示的欄位 / fields that decide how to draw and are not shown
STRUCTURE = {"schema", "id", "run_id", "kind", "device_hash", "created", "bits", "source_layer", "target"}


def _poison(x: Any, key: str = "") -> Any:
    """每個會顯示的文字都接上腳本 / append a script to every text that is shown."""
    if isinstance(x, dict):
        return {k: _poison(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [_poison(v, key) for v in x]
    return x + EVIL if isinstance(x, str) and key not in STRUCTURE else x


@pytest.fixture(scope="module")
def runs(runs_v2: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    from fbqc_helpers import bell, p2_backend

    from qcsope.backends import VirtualBackend
    from qcsope.compiler import QECOptions

    root = tmp_path_factory.mktemp("runs_ui")
    for name in ("h-p1", "h-saved", "bell-bare", "device-p2", "qec-p2", "cal-b1", "experiments-fast"):
        shutil.copytree(runs_v2 / name, root / name)
    for name in ("h-p1", "bell-full", "qec-p2", "cal-b1", "experiments-fast"):
        evil = shutil.copytree(runs_v2 / name, root / f"evil-{name}")
        for f in evil.glob("*.json"):
            doc = json.loads(f.read_text(encoding="utf-8"))
            if f.name in ("circuit.json", "program.pir.json", "realized_device.json", "progress.json"):
                continue
            f.write_text(json.dumps(_poison(doc)), encoding="utf-8")
    # 儀器沒有照要求設定的 run / a run whose instrument did not do as told
    man = shutil.copytree(runs_v2 / "h-p1", root / "critical") / "manifest.json"
    doc = json.loads(man.read_text(encoding="utf-8"))
    doc["warnings"] = [*doc["warnings"], f"{CRITICAL} mzi_q0.internal_phase.power {EVIL}"]
    man.write_text(json.dumps(doc), encoding="utf-8")
    # 零失敗的點、p = 0 的點，與沒有曲線的 run / points without failures, at p = 0, and a run without a curve
    qec = json.loads((root / "qec-p2/qec.json").read_text(encoding="utf-8"))
    zero = {"value": 0.0, "low": 0.0, "high": 0.02, "std_error": 0.0, "n": 150, "method": "wilson"}
    some = {"value": 0.1, "low": 0.06, "high": 0.15, "std_error": 0.02, "n": 150, "method": "wilson"}
    curves: dict[str, list[dict[str, Any]]] = {
        "zero": [
            {"label": "a", "d": 3, "p": 0.02, "p_logical": some},
            {"label": "b", "d": 5, "p": 0.02, "p_logical": zero},
            {"label": "c", "d": 5, "p": 0.0, "p_logical": zero},
        ],
        "none": [],
    }
    for name, curve in curves.items():
        d = shutil.copytree(root / "qec-p2", root / f"qec-{name}")
        old = {**qec, "curve": curve, **({"latency_s": [1e-8, 2e-8]} if name == "none" else {})}
        (d / "qec.json").write_text(json.dumps(old), encoding="utf-8")
    # 程式庫自己寫出的 T2 bundle / T2 bundles written by the library
    opts = QECOptions(d=3, shots=60, run_dir=str(root))
    VirtualBackend(p2_backend("ideal").device, tier="T3", seed=1, qec=opts).run(bell(), 20).result()
    return root


@pytest.fixture(scope="module")
def server(runs: Path) -> Iterator[str]:
    with serving(runs) as url:
        yield url


@pytest.fixture(scope="module")
def browser() -> Iterator[Any]:
    with chromium() as b:
        yield b


def _cards(page: Any, selector: str) -> dict[str, str]:
    return dict(
        page.eval_on_selector_all(
            f"{selector} .card",
            "els => els.map(e => [e.querySelector('.label').textContent, e.querySelector('.value').textContent])",
        )
    )


def test_bug_ui_07_text_of_a_bundle_never_becomes_html(server: str, browser: Any, runs: Path) -> None:
    evil = sorted(d.name for d in runs.glob("evil-*"))
    assert len(evil) == 5
    for run in evil:
        page, errors = open_page(browser, f"{server}/?run={run}#results", "results")
        for name in PAGES:
            show_page(page, name)
            found = page.evaluate("() => [document.querySelectorAll(\"img[src='x']\").length, window.__ran]")
            assert found == [0, None], f"{run} #{name}"
        assert errors == [], run  # 包括 CSP 擋下的東西 / anything the CSP blocked would show up here
        page.close()


def test_bug_int_39_critical_warnings_are_on_every_page_of_the_run(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=critical#results", "results")
    banner = page.locator("#critical-warnings")
    for name in PAGES:
        show_page(page, name)
        assert banner.is_visible(), name
        assert banner.locator("p").all_inner_texts() == [
            f"⚠ {CRITICAL} mzi_q0.internal_phase.power {EVIL}"
        ]  # 一般警告不在這裡 / ordinary warnings are not listed here
    page.select_option("#run-select", "h-p1")
    page.wait_for_function("() => document.querySelector('#critical-warnings').hidden", timeout=READY)
    assert page.evaluate("() => window.__ran") is None
    assert errors == []
    page.close()


def test_bug_ui_07_pattern_is_an_image(server: str, browser: Any, runs_v2: Path) -> None:
    with serving(runs_v2) as url:
        page, errors = open_page(browser, f"{url}/?run=bell-full#run", "run")
        page.wait_for_function(
            "() => { const i = document.querySelector('#run-pattern img'); return i && i.naturalWidth > 0; }",
            timeout=READY,
        )
        assert page.locator("#run-pattern svg").count() == 0
        assert errors == []
        page.close()


def test_bug_ui_07_page_policy_blocks_inline_scripts(server: str, browser: Any) -> None:
    page, _ = open_page(browser, f"{server}/?run=h-p1#results", "results")
    page.evaluate(
        "() => { const d = document.createElement('div'); d.innerHTML = '<img src=\"data:,\" onerror=\"window.__ran=1\">';"
        " document.body.append(d); }"
    )
    page.wait_for_timeout(300)
    assert page.evaluate("() => window.__ran") is None
    page.close()


def test_bug_ui_05_qec_page_shows_the_latency_of_the_simulation(
    server: str, browser: Any, runs: Path
) -> None:
    doc = json.loads((runs / "qec-p2/qec.json").read_text(encoding="utf-8"))
    page, errors = open_page(browser, f"{server}/?run=qec-p2#qec", "qec")
    cards = _cards(page, "#qec-summary")
    shown = next(v for k, v in cards.items() if "mean decode latency" in k)
    value, unit = shown.split()
    seconds = float(value) * {"ns": 1e-9, "µs": 1e-6, "ms": 1e-3, "s": 1.0}[unit]
    assert seconds == pytest.approx(doc["result"]["decoder_latency"]["t_decode_mean_s"], rel=0.01, abs=1e-11)
    # 直方圖的總數 = shots × 層數 / the histogram counts every layer of every shot
    total = page.evaluate(
        "() => document.querySelector('#chart-latency').data[0].y.reduce((a, b) => a + b, 0)"
    )
    assert total == sum(len(x) for x in doc["latency_s"])
    assert errors == []
    page.close()


def test_bug_ui_22_points_without_failures_are_drawn(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=qec-zero#qec", "qec")
    assert page.locator("#chart-pl .scatterlayer .trace").count() == 2
    assert page.locator("#chart-pl .scatterlayer .point").count() == 2
    note = page.locator("#qec-note").inner_text()
    assert "upper limit" in note
    assert "d = 5 (c)" in note  # p = 0 的點以文字說明 / the point at p = 0 is given in words
    page.select_option("#run-select", "qec-none")
    page.wait_for_function("() => document.querySelector('#chart-pl .empty')", timeout=READY)
    page.wait_for_selector("body[data-ready='qec']", timeout=READY)
    # 舊版寫出的逐層延遲是錯的，不畫 / per-layer latencies of earlier versions are wrong and not drawn
    assert "qcsope qec" in page.locator("#chart-latency").inner_text()
    assert errors == []
    page.close()


def test_bug_ui_13_library_t2_bundles_show_their_results(server: str, browser: Any, runs: Path) -> None:
    names = {d.name: json.loads((d / "manifest.json").read_text("utf-8")) for d in runs.glob("qec-*")}
    library = {k: m["experiment"].split(":")[0] for k, m in names.items() if "experiment" in m}
    assert set(library.values()) == {"fbqc_memory", "fbqc_logical_block"}
    for kind in ("fbqc_memory", "fbqc_logical_block"):
        run = next(k for k, v in library.items() if v == kind)
        page, errors = open_page(browser, f"{server}/?run={run}#results", "results")
        cards = _cards(page, "#results-summary")
        assert cards["shots"] == "60"
        assert "p_L" in " ".join(cards)
        assert "undefined" not in page.locator("#page-results").inner_text()
        show_page(page, "qec")
        assert "p_L" in _cards(page, "#qec-summary")
        text = page.locator("#page-qec").inner_text()
        assert "undefined" not in text
        assert "NaN" not in text
        assert page.locator("#qec-stages button").first.is_disabled()
        assert errors == []
        page.close()


def test_bug_ui_08_run_page_says_when_the_pattern_was_not_stored(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=bell-bare#run", "run")
    assert "not stored in this bundle" in page.locator("#run-pattern").inner_text()
    show_page(page, "results")
    assert "vs ideal" not in page.locator("#chart-counts").inner_text()
    assert errors == []
    page.close()


def test_bug_ui_09_effective_parameters_have_no_truth(server: str, browser: Any, runs: Path) -> None:
    doc = json.loads((runs / "cal-b1/calibration.json").read_text(encoding="utf-8"))
    row = doc["entries"][0]
    assert row["effective"] is False
    row.update(effective=True, truth=None, z_after=None)
    page = browser.new_page()
    page.route("**/api/runs/cal-b1/calibration", lambda r: r.fulfill(json=doc))
    page.goto(f"{server}/?run=cal-b1#calibration")
    page.wait_for_selector("body[data-ready='calibration']", timeout=READY)
    cells = page.locator("#cal-table tbody tr").nth(0).locator("td").all_inner_texts()
    assert cells[0] == row["path"]
    assert cells[6:] == ["有效參數 effective", "—"]
    assert "not compared with a single hidden value" in page.locator("#cal-note").inner_text()
    page.close()


def test_bug_ui_12_ideal_runs_say_why_there_are_no_sliders(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=bell-bare#noise", "noise")
    assert page.locator("#whatif input").count() == 0
    assert "they are ideal (L0)" in page.locator("#whatif").inner_text()
    assert errors == []
    page.close()


def test_bug_ui_11_a_late_what_if_result_is_not_shown_under_another_run(server: str, browser: Any) -> None:
    page, errors = open_page(browser, f"{server}/?run=h-p1#noise", "noise")
    held: list[Any] = []
    hold = [True]
    page.route("**/api/jobs/*", lambda r: held.append(r) if hold[0] else r.continue_())
    page.fill("#whatif input[data-knob='detector_efficiency']", "0.6")
    page.dispatch_event("#whatif input[data-knob='detector_efficiency']", "change")
    for _ in range(200):
        if held:
            break
        page.wait_for_timeout(50)
    assert held
    page.evaluate("() => { delete document.body.dataset.ready; }")
    page.select_option("#run-select", "h-saved")
    page.wait_for_selector("body[data-ready='noise']", timeout=READY)
    hold[0] = False
    done = {"status": "done", "result": None}
    for _ in range(600):  # 等工作在伺服器上完成 / until the job is done on the server
        done = page.request.get(held[0].request.url).json()
        if done["status"] == "done":
            break
        page.wait_for_timeout(100)
    assert done["status"] == "done"
    with page.expect_response("**/api/jobs/*"):
        held[0].continue_()
    page.wait_for_timeout(300)
    assert page.locator("#whatif-result .card").count() == 0
    assert page.locator("#status").inner_text() == ""
    assert errors == []
    page.close()


def _packs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": "TestVendor:DET-1@A"}}},
    )
    use_packs(tmp_path, monkeypatch)


def test_bug_ui_10_device_page_follows_the_data_pack(
    server: str, browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _packs(tmp_path, monkeypatch)
    page, errors = open_page(browser, f"{server}/?run=device-p2#device", "device")
    picked = "p1_single_qubit.qhdl.yaml · literature_2026"
    page.select_option("#device-select", label=picked)
    page.wait_for_selector("#device-components button[data-cid='mzi_q0']", timeout=READY)
    before = page.input_value("#device-select")
    with page.expect_response("**/api/devices"):
        page.select_option("#pack-select", "my_lab")
    page.wait_for_function(
        f"() => document.body.dataset.ready === 'device' && document.querySelector('#device-select').value !== '{before}'",
        timeout=READY,
    )
    assert page.locator("#device-select option:checked").inner_text() == picked
    options = page.eval_on_selector_all("#device-select option", "els => els.map(e => e.value)")
    known = {d["hash"] for d in page.request.get(f"{server}/api/devices").json()}
    assert set(options) == known
    assert page.locator("#status").inner_text() == ""
    assert errors == []
    page.close()


def test_bug_ui_03_knob_results_go_with_their_data_pack(
    server: str, browser: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _packs(tmp_path, monkeypatch)
    page, errors = open_page(browser, f"{server}/#experiments", "experiments")
    page.fill("#knob-eps", "15")
    page.dispatch_event("#knob-eps", "change")
    page.wait_for_selector("#knob-results[data-done='cryo_epsilon:15'] .card", timeout=120_000)
    with page.expect_response("**/api/devices"):
        page.select_option("#pack-select", "my_lab")
    page.wait_for_function("() => !document.querySelector('#knob-results .card')", timeout=READY)
    points = "() => document.querySelector('#chart-knob').data.reduce((n, t) => n + t.x.length, 0) === 0"
    page.wait_for_function(points, timeout=READY)
    assert errors == []
    page.close()


def test_bug_ui_15_machine_page_says_why_a_device_has_no_view(server: str, browser: Any) -> None:
    pytest.importorskip("qcsope_trapped_ion")  # 離子阱的裝置沒有外形 / the trapped-ion device has no shape
    page, errors = open_page(browser, f"{server}/#machine", "machine")
    assert page.locator("#machine-log li").count() > 0
    page.select_option("#machine-select", label="ion_minimal.qhdl.yaml · ideal")
    page.wait_for_function(
        "() => document.querySelector('#machine-3d .empty')?.textContent.includes('HW-E007')", timeout=READY
    )
    assert page.locator("#machine-log li").count() == 0
    assert page.locator("#machine-views button").first.is_disabled()
    assert page.locator("#machine-covers").is_disabled()
    page.select_option("#machine-select", label="p1_lab_bench.qhdl.yaml · literature_2026")
    page.wait_for_function("() => window.qcsopeMachine.view !== null", timeout=READY)
    assert page.locator("#machine-covers").is_enabled()
    assert [
        e for e in errors if "422" not in e
    ] == []  # 瀏覽器自己記錄的 HTTP 422 / logged by the browser itself
    page.close()
