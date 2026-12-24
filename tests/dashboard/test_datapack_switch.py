"""儀表板的資料包切換（CP17：一鍵切換替代與真實資料）/ the dashboard's data-pack switch."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope.dashboard import create_app
from qcsope.experiment.presets import device_path

pytest.importorskip("fastapi")
pytest.importorskip("httpx")


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from fastapi.testclient import TestClient

    packs = tmp_path / "packs"
    write_pack(
        packs,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": "TestVendor:DET-1@A"}}},
    )
    (packs / "broken").mkdir()
    (packs / "broken/datapack.yaml").write_text("name: other\n", encoding="utf-8")
    use_packs(packs, monkeypatch)
    devices = tmp_path / "devices"
    devices.mkdir()
    for f in device_path("p1_lab_bench").parent.glob("p1_*bench.qhdl.yaml"):
        (devices / f.name).write_bytes(f.read_bytes())
    return TestClient(create_app(tmp_path / "runs", devices), base_url="http://127.0.0.1:8765")


def _bench(client: Any) -> dict[str, Any]:
    d = next(
        x for x in client.get("/api/devices").json() if x["id"] == "qcsope_p1_lab_bench" and not x["preset"]
    )
    return dict(client.get(f"/api/devices/{d['hash']}/twin").json())


def test_dashboard_switches_every_device_to_the_real_pack_and_back(client: Any) -> None:
    doc = client.get("/api/datapacks").json()
    assert doc["active"] == "standin"
    packs = {p["name"]: p for p in doc["packs"]}
    assert packs["standin"]["origin"] == "stand_in"
    assert packs["my_lab"]["origin"] == "real"
    assert packs["broken"]["error"]
    assert all(r["status"] != "real" for r in doc["readiness"])
    before = _bench(client)
    assert before["twin_level"] == "V1"
    assert {b["origin"] for b in before["bindings"]} == {"stand_in"}

    doc = client.post("/api/datapacks", json={"use": "my_lab"}).json()
    assert doc["active"] == "my_lab"
    assert [r["key"] for r in doc["readiness"] if r["status"] == "real"] == ["part:snspd"]
    after = _bench(client)
    assert after["twin_level"] == "V2"
    assert after["device_hash"] != before["device_hash"]
    det = [b for b in after["bindings"] if b["type"] == "snspd"]
    assert {b["part"] for b in det} == {"TestVendor:DET-1@A"}
    assert {b["origin"] for b in after["bindings"] if b["type"] != "snspd"} == {"stand_in"}
    line = next(ln for ln in after["bom"] if ln["component_type"] == "snspd")
    assert (line["part_number"], line["quantity"], line["origin"]) == ("DET-1", len(det), "real")

    client.post("/api/datapacks", json={"use": "standin"})
    assert _bench(client)["device_hash"] == before["device_hash"]


def test_dashboard_refuses_bad_packs_and_keeps_the_choice(client: Any) -> None:
    assert client.post("/api/datapacks", json={"use": "broken"}).status_code == 422
    assert client.post("/api/datapacks", json={"use": "../etc"}).status_code == 404
    assert client.post("/api/datapacks", json={}).status_code == 400
    assert client.get("/api/datapacks").json()["active"] == "standin"


def test_machine_page_document_follows_the_data_pack(client: Any) -> None:
    def machine() -> dict[str, Any]:
        dev = next(x for x in client.get("/api/devices").json() if x["id"] == "qcsope_p1_lab_bench")
        return dict(client.get(f"/api/devices/{dev['hash']}/assembly").json())

    before = machine()
    assert (before["data_pack"], before["valid"], before["stand_in"]) == ("standin", True, True)
    client.post("/api/datapacks", json={"use": "my_lab"})
    after = machine()
    assert after["data_pack"] == "my_lab"
    det = [b for b in after["bodies"] if b["part"] == "TestVendor:DET-1@A"]
    # 規格是真實的，但資料包沒給外型，所以外型仍標為替代 / real specs, but no shape given: still stand-in
    assert len(det) == 8
    assert {(b["data_origin"], b["shape_origin"]) for b in det} == {("real", "stand_in")}
    assert client.get("/api/devices/0000/assembly").status_code == 404
