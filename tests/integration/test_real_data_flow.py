"""整條「換上真實資料」流程：同一個 QHDL 檔與同一組指令，只切換資料包（spec §12.6）。

The whole "swap in real data" flow: the same QHDL file and the same commands; only the data pack changes
(spec §12.6). 「真實」儀器是本機 TCP 埠上的協定模擬器，背後是 MockLab，由 ``acme-*`` 驅動；廠商與數值皆虛構。The "real"
instruments are protocol simulators on local TCP ports, wired to a MockLab and driven by ``acme-*``; vendor and
values are fictional.
"""

from __future__ import annotations

import csv
import json
import math
import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from instrument_helpers import install_acme
from pack_helpers import SNSPD_SPECS, part_doc, use_packs, write_pack

from qcsope.backends.drivers import SourceTuningDriver
from qcsope.backends.mocklab import MockLab
from qcsope.cli import main
from qcsope.errors import HardwareError
from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration.drivers import find_plugin, open_lab
from qcsope.integration.drivers.lab import wiring
from qcsope.integration.reference import ChipUnitary, ghz_statistics

CHIP = device_path("p1_single_qubit")


class _Instrument:
    """TCP 埠上的一台儀器，可重複連線 / an instrument on a TCP port that accepts repeated connections."""

    def __init__(self, simulator: Any) -> None:
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.address = f"tcp://127.0.0.1:{self.sock.getsockname()[1]}"
        self._sim = simulator
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                with conn, conn.makefile("rb") as lines:
                    for line in lines:
                        ans = self._sim.handle(line.rstrip(b"\r\n"))
                        if ans is not None:
                            conn.sendall(bytes(ans) + b"\n")
            except OSError:
                return


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """一個完整的「真實」資料包：零件、儀器、安全限制 / a complete 'real' pack: parts, instruments, limits."""
    use_packs(tmp_path, monkeypatch)
    install_acme(monkeypatch)
    device = load_device(CHIP)
    backing = MockLab(device, seed=11).drivers
    tuning = wiring(device)[SourceTuningDriver]
    servers, instruments = [], []
    with open_lab(device) as standin:
        for i in standin.instruments:
            sim = find_plugin(i.plugin).simulator(
                backing, {"channels": dict(i.channels), "tuning_channels": tuning}
            )
            servers.append(_Instrument(sim))
            driver = i.plugin.replace("mock-scpi", "acme")
            instruments.append(
                {"id": i.id, "driver": driver, "address": servers[-1].address, "channels": dict(i.channels)}
            )
    pack = write_pack(
        tmp_path,
        "my_lab",
        {"det": part_doc("snspd", "DET-1", SNSPD_SPECS)},
        entry={"bindings": {"type:snspd": {"part": "TestVendor:DET-1@A"}}},
        drivers="lab.yaml",
        safety="safety.yaml",
    )
    lab = {"lab_schema": "1.0", "devices": {device.id: {"instruments": instruments}}}
    (pack / "lab.yaml").write_text(yaml.safe_dump(lab), encoding="utf-8")
    limit = {"type:qd_single_photon_source.stark_voltage": {"min": -1, "max": 1, "unit": "V"}}
    (pack / "safety.yaml").write_text(
        yaml.safe_dump({"safety_schema": "1.0", "limits": limit}), encoding="utf-8"
    )
    yield pack
    for s in servers:
        s.sock.close()


def test_one_switch_takes_everything_from_stand_in_to_real(
    bench: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dev = ["--device", str(CHIP)]
    monkeypatch.delenv("QCSOPE_DATAPACK")

    def out(*args: str) -> str:
        assert main(list(args)) == 0, capsys.readouterr()
        return capsys.readouterr().out

    def calibrate(tag: str) -> str:
        return out(
            "calibrate", *dev, "--routines", "mzi_fringe", "--shots", "4000", "--save-data",
            str(tmp_path / f"data_{tag}"), "--out", str(tmp_path / "runs" / tag),
        )  # fmt: skip

    # 切換前：全部是替代資料，標示清楚 / before the switch everything is stand-in and says so
    assert "mocklab, V3-mock" in calibrate("standin")
    before = load_device(CHIP)
    assert before.data_pack() is None  # 沒有任何外部資料作用在裝置上 / no outside data acts on the device
    assert before.realize(0).twin_level == "V1"

    out("data", "use", "my_lab")
    assert "(hardware)" in out("lab", "check", *dev)
    monkeypatch.setattr("builtins.input", lambda _prompt: "no")
    assert main(["calibrate", *dev, "--routines", "mzi_fringe", "--out", str(tmp_path / "runs/no")]) == 1
    assert "HW-E009" in capsys.readouterr().err
    monkeypatch.setattr("builtins.input", lambda _prompt: "yes")
    asked = calibrate("real")
    assert (
        "mzi_q0.internal_phase.power" in asked.split("✓")[0]
    )  # 先列出控制量 / the controls are listed first
    assert "hardware, V3" in asked

    # 數位分身填回資料包後，所有模擬都用量測值 / with the twin in the pack, every simulation uses the measurements
    out("twin", "fit", *dev, "--data", str(tmp_path / "data_real"), "--routines", "mzi_fringe",
        "--out", str(bench / "twins/chip_1"))  # fmt: skip
    doc = yaml.safe_load((bench / "datapack.yaml").read_text(encoding="utf-8"))
    doc["devices"]["*"]["twin"] = "twins/chip_1"
    (bench / "datapack.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    after = load_device(CHIP).realize(0)
    assert after.twin_level == "V3"
    assert after.resolve("mzi_q0.internal_phase.offset").source_layer == "calibration"
    assert after.device.data_pack()["name"] == "my_lab"
    report = json.loads((bench / "twins/chip_1/report.json").read_text(encoding="utf-8"))
    assert report["source"] == "hardware"

    real = {ln.split()[3] for ln in out("data", "check", "my_lab").splitlines() if "✓ 真實" in ln}
    assert real == {"part:snspd", "twin", "safety", "drivers"}

    out("data", "use", "standin")  # 切回來，回到原本的結果 / and back, to exactly the same device
    assert load_device(CHIP).hash() == before.hash()


def test_the_real_loop_asks_before_every_write(
    bench: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bench.is_dir()
    monkeypatch.setenv("QCSOPE_DATAPACK", "my_lab")
    asked = []

    def answer(_prompt: str) -> str:
        asked.append(1)
        return "yes"

    monkeypatch.setattr("builtins.input", answer)
    args = ["--device", str(CHIP), "--history", str(tmp_path / "h"), "--routines", "mzi_fringe"]
    assert main(["loop", "run", *args, "--shots", "50000"]) == 0
    text = capsys.readouterr().out
    assert len(asked) == 2 * text.count(
        "calibration 1 ("
    )  # 掃描前與寫入前各一次 / before scans, before writes
    assert "(hardware)" in text


# ---------------------------------------------------------------------------------- reference data
def _coupler(m: int, a: int, b: int) -> np.ndarray:
    u = np.eye(m, dtype=complex)
    r = 1.0 / math.sqrt(2.0)
    u[a, a] = u[b, b] = r
    u[a, b] = u[b, a] = 1j * r
    return u


def _generator() -> np.ndarray:
    """理想的 6 光子 GHZ-3 產生器（12 模式）/ the ideal six-photon GHZ-3 generator (12 modes)."""
    u = np.eye(12, dtype=complex)
    for k in range(3):
        u = _coupler(12, 2 * k, 2 * k + 1) @ u
    for m in range(6):
        u = _coupler(12, m, 6 + m) @ u
    for k in range(3):
        u = _coupler(12, 6 + 2 * k, 7 + 2 * k) @ u
    return u


def _unitary_file(folder: Path, u: np.ndarray, **change: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "u.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["row", "col", "re", "im"])
        w.writerows([i, j, u[i, j].real, u[i, j].imag] for i in range(12) for j in range(6))
    doc = {
        "unitary_schema": "1.0", "matrix": "u.csv", "inputs": list(range(6)), "qubits": [[1, 2], [3, 4], [5, 0]],
        "herald": {6: 1, 8: 1, 10: 1}, **change,
    }  # fmt: skip
    (folder / "chip.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return folder / "chip.yaml"


def test_c12_statistics_match_theory_and_the_physics_engine(tmp_path: Path) -> None:
    chip = ChipUnitary.load(_unitary_file(tmp_path / "ref", _generator()))
    p, f = ghz_statistics(chip, 1.0)
    assert p == pytest.approx(1 / 256, abs=1e-12)  # 1/32 分在 8 個預告樣式 / 1/32 over 8 herald patterns
    assert f == pytest.approx(1.0, abs=1e-12)
    # 與 §22 的物理引擎值（截斷小權重分支）一致 / agrees with the physics engine's value of §22, which drops
    # low-weight branches
    assert ghz_statistics(chip, 0.87)[1] == pytest.approx(0.9022, abs=0.005)
    # 完全可區分：每對光子一個被預告、一個留在自己的兩個模式，只剩 |000⟩ 與 |111⟩ 的混合 / fully distinguishable:
    # each pair keeps one photon in its own two modes, which leaves a mixture of |000⟩ and |111⟩
    assert ghz_statistics(chip, 0.0)[1] == pytest.approx(0.5, abs=1e-12)


def test_data_verify_runs_the_pending_checks_once_data_exist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_packs(tmp_path, monkeypatch)
    assert main(["data", "verify"]) == 0
    assert capsys.readouterr().out.count("– 尚未驗證") == 2
    pack = write_pack(tmp_path, "lab", reference={"chen2024_chip_unitary": "ref/chip.yaml"})
    _unitary_file(pack / "ref", _generator())
    assert main(["data", "verify", "lab"]) == 1  # 理想晶片不會重現 0.573 / an ideal chip does not give 0.573
    assert "failed" in capsys.readouterr().out
    _unitary_file(pack / "ref", _generator(), hom_visibility=0.25)
    assert main(["data", "verify", "lab"]) == 0
    assert "passed" in capsys.readouterr().out
    with pytest.raises(HardwareError, match="HW-E008"):
        ChipUnitary.load(_unitary_file(tmp_path / "bad", 1.2 * _generator()))
    with pytest.raises(HardwareError, match="HW-E008"):
        ChipUnitary.load(_unitary_file(tmp_path / "bad", _generator(), herald={6: 1}))


def test_cz_dataset_needs_all_seven_routines_from_hardware(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_packs(tmp_path, monkeypatch)
    pack = write_pack(tmp_path, "lab", reference={"cz_chip_dataset": "cz"})
    data = str(pack / "cz")
    assert main(["calibrate", "--device", str(CHIP), "--routines", "mzi_fringe", "--shots", "2000",
                 "--save-data", data, "--out", str(tmp_path / "r")]) == 0  # fmt: skip
    (pack / "cz" / "device.qhdl.yaml").write_bytes(CHIP.read_bytes())
    capsys.readouterr()
    assert main(["data", "verify", "lab"]) == 1
    text = capsys.readouterr().out
    assert "1/7" in text
    assert "mocklab" in text
