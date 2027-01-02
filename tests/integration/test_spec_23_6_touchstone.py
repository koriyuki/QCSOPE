"""spec §23.6 PR-7：Touchstone 檔的讀取與匯出 / reading and writing Touchstone files."""

from __future__ import annotations

import builtins
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml
from s_parameter_helpers import LAM, act, document, load, part, sweep, write_snp

from qcsope.errors import HardwareError, QCSOPEError
from qcsope.hardware.s_parameters import OpticalPorts
from qcsope.integration import export_s_parameters, read_touchstone
from qcsope.physics.base import C_LIGHT

pytest.importorskip("skrf", reason="需要 qcsope[photonics] / needs qcsope[photonics]")
FOUR = OpticalPorts(("in0", "in1"), ("out0", "out1"))
TWO = OpticalPorts(("in",), ("out",))
NAMES = ("in0", "in1", "out0", "out1")


def _delayed(n: int, points: int = 7, delay: float = 1e-13) -> tuple[np.ndarray, np.ndarray]:
    """沒有任何對稱的被動矩陣，延遲為正（e^{−iωt}）/ passive matrices without any symmetry and with a positive delay
    (e^{−iωt})."""
    rng = np.random.default_rng(n)
    a = rng.normal(size=(n, n)) + 1j * rng.normal(size=(n, n))
    f, s = sweep(a / np.linalg.norm(a, 2), points)
    return f, s * np.exp(2j * np.pi * (f - f[0]) * delay)[:, None, None]


def _read(
    path: Path, names: tuple[str, ...] | None = None, convention: str = "auto", ports: Any = FOUR
) -> Any:
    return read_touchstone(path, path.name, names, convention, ports)


def _refused(path: Path, text: str, names: tuple[str, ...] | None = NAMES, **kw: Any) -> QCSOPEError:
    with pytest.raises(HardwareError) as exc:
        _read(path, names, **kw)
    assert exc.value.code == "HW-E006"
    assert exc.value.message_en.startswith(path.name)
    assert text in exc.value.message_en
    assert exc.value.hint_zh
    assert exc.value.hint_en
    return exc.value


# ------------------------------------------------------------------------------ formats
@pytest.mark.parametrize("unit", ["HZ", "GHZ"])
@pytest.mark.parametrize("form", ["RI", "MA", "DB"])
@pytest.mark.parametrize("n", [2, 4, 6])
def test_spec_23_6_number_formats(n: int, form: str, unit: str, tmp_path: Path) -> None:
    """實虛部、振幅相角、dB 相角，以及 2 埠特有的欄序，都還原成同一組矩陣 / real-imaginary, magnitude-angle and
    dB-angle files, and the column order special to two ports, all give back the same matrices."""
    f, s = _delayed(n)
    path = write_snp(tmp_path / f"a.s{n}p", f, np.conj(s), unit=unit, form=form)
    names = tuple(f"p{k}" for k in range(n))
    table = _read(path, names)
    np.testing.assert_allclose(table.s, s, atol=1e-12)
    np.testing.assert_allclose(table.frequency_hz, f, rtol=1e-14)
    assert table.time_convention == "exp(+jwt)"
    assert table.ports == names
    assert len(table.sha256) == 64


def test_spec_23_6_touchstone_2_file(tmp_path: Path) -> None:
    """Touchstone 2.0（.ts）/ a Touchstone 2.0 file (.ts)."""
    f, s = _delayed(2, 3)
    rows = [
        f"{x!r} " + " ".join(f"{z.real!r} {z.imag!r}" for z in map(complex, np.conj(m).ravel()))
        for x, m in zip(map(float, f), s, strict=True)
    ]
    head = "[Version] 2.0\n# Hz S RI R 50\n[Number of Ports] 2\n[Two-Port Data Order] 12_21\n"
    body = "[Number of Frequencies] 3\n[Reference] 50 50\n[Network Data]\n" + "\n".join(rows) + "\n[End]\n"
    (tmp_path / "a.ts").write_text(head + body, encoding="ascii")
    np.testing.assert_allclose(_read(tmp_path / "a.ts", ("in", "out"), ports=TWO).s, s, atol=1e-14)


# ------------------------------------------------------------------------------ time convention
def test_spec_23_6_time_convention(tmp_path: Path) -> None:
    """``auto`` 由註解或群延遲判斷，指定的慣例優先；判斷不了就要求指定 / ``auto`` goes by a comment or the group delay,
    a given convention wins, and it has to be given when the file does not tell."""
    f, s = _delayed(4)
    for data, found in ((s, "exp(-iwt)"), (np.conj(s), "exp(+jwt)")):
        path = write_snp(tmp_path / "a.s4p", f, data)
        table = _read(path, NAMES)
        assert table.time_convention == found
        np.testing.assert_allclose(table.s, s, atol=1e-14)
        for given in ("exp(-iwt)", "exp(+jwt)"):
            forced = _read(path, NAMES, given)
            assert forced.time_convention == given
            np.testing.assert_allclose(forced.s, data if given == "exp(-iwt)" else np.conj(data), atol=1e-14)
    constant = np.repeat(s[:1], len(f), axis=0)
    path = write_snp(tmp_path / "b.s4p", f, constant)
    assert "exp(+jwt) for a network analyser" in _refused(path, "phases hardly change").hint_en
    path = write_snp(tmp_path / "c.s4p", f, constant, head="QCSOPE time convention: exp(-iwt)")
    np.testing.assert_allclose(_read(path, NAMES).s, constant, atol=1e-14)
    path = write_snp(tmp_path / "d.s4p", f, np.abs(constant) / 4.0)  # 實數：兩種慣例相同 / real: both agree
    np.testing.assert_allclose(_read(path, NAMES).s, np.abs(constant) / 4.0, atol=1e-14)


# ------------------------------------------------------------------------------ ports
def test_spec_23_6_port_names(tmp_path: Path) -> None:
    """沒有 ``ports`` 時：檔案中的名稱，或兩埠檔的 [輸入, 輸出]；否則要求指定 / without ``ports``: the names in the file,
    or [input, output] for a two-port file; otherwise they have to be given."""
    f, s = _delayed(4)
    plain = write_snp(tmp_path / "a.s4p", f, s)
    exc = _refused(plain, "which component port each of the 4 file ports", None)
    assert "in0, in1, out0, out1" in exc.hint_en
    named = "\n".join(f"Port[{k + 1}] = {p}" for k, p in enumerate(("out1", "in0", "out0", "in1")))
    assert _read(write_snp(tmp_path / "b.s4p", f, s, head=named)).ports == ("out1", "in0", "out0", "in1")
    other = "\n".join(f"Port[{k + 1}] = {p}" for k, p in enumerate(("west", "east", "north", "south")))
    path = write_snp(tmp_path / "c.s4p", f, s, head=other)
    assert "names in the file: west, east, north, south" in _refused(path, "", None).message_en
    f2, s2 = _delayed(2)
    assert _read(write_snp(tmp_path / "d.s2p", f2, s2), ports=TWO).ports == ("in", "out")
    _refused(plain, "the file has 4 ports, but ports lists 3", NAMES[:3])


# ------------------------------------------------------------------------------ files that cannot be used
def test_spec_23_6_other_quantities_are_refused(tmp_path: Path) -> None:
    f, s = _delayed(2, 3)
    for kind in ("Y", "Z"):
        text = write_snp(tmp_path / "a.s2p", f, s).read_text(encoding="ascii").replace(" S RI", f" {kind} RI")
        (tmp_path / "b.s2p").write_text(text, encoding="ascii")
        _refused(tmp_path / "b.s2p", f"{kind}-parameters, not S-parameters", ("in", "out"))


@pytest.mark.parametrize("n", [2, 4])
def test_spec_23_6_falling_or_repeated_frequencies(n: int, tmp_path: Path) -> None:
    """以波長掃描而頻率由高到低的檔案：拒絕並說明要排序，不會只讀一部分 / a file swept over wavelength, whose
    frequencies fall: refused with the advice to sort it, never read in part."""
    f, s = _delayed(n)
    names = tuple(f"p{k}" for k in range(n))
    for order in (slice(None, None, -1), [0, 1, 1, 2, 3], [0, 1, 2, 1, 3]):
        path = write_snp(tmp_path / f"a.s{n}p", f[order], s[order])
        with pytest.raises(QCSOPEError) as exc:
            _read(path, names, "exp(-iwt)")
        assert exc.value.code in ("HW-E006", "QHDL-E006")
        assert "ascending" in exc.value.message_en
        assert "sort" in exc.value.hint_en


def test_spec_23_6_separate_group_delay_is_refused(tmp_path: Path) -> None:
    f, s = _delayed(4)
    path = write_snp(tmp_path / "a.s4p", f, s, head="S-matrix\ngroup_delay = 1.3e-12 s")
    _refused(path, "the phases lack the propagation delay")


def test_spec_23_6_unusable_files(tmp_path: Path) -> None:
    """一個頻率、被截斷、不是文字、副檔名不對、不存在的檔案 / one frequency, a truncated file, no text at all, a wrong
    extension and a missing file."""
    f, s = _delayed(4)
    path = write_snp(tmp_path / "one.s4p", f[:1], s[:1])
    with pytest.raises(QCSOPEError, match="needs at least 2") as exc:
        _read(path, NAMES, "exp(-iwt)")
    assert exc.value.code == "QHDL-E006"
    good = write_snp(tmp_path / "a.s4p", f, s).read_text(encoding="ascii")
    bad = {
        "cut.s4p": good[: len(good) * 2 // 3].encode(),
        "noise.s4p": bytes(range(256)) * 8,
        "empty.s4p": b"",
        "words.s4p": good.replace("\n", " hello\n").encode(),
        "a.txt": good.encode(),
        "wrong.s3p": good.encode(),
        "nan.s4p": good.replace(" 0.", " nan ", 1).encode(),
    }
    for name, content in bad.items():
        (tmp_path / name).write_bytes(content)
        with pytest.raises(QCSOPEError) as exc:
            _read(tmp_path / name, NAMES[:3] if name.endswith("3p") else NAMES, "exp(-iwt)")
        assert exc.value.code in ("HW-E006", "QHDL-E006"), name
        assert exc.value.message_en.startswith(name)
        assert exc.value.hint_en
    with pytest.raises(QCSOPEError, match="cannot read the S-parameter file") as exc:
        _read(tmp_path / "missing.s4p", NAMES)
    assert exc.value.code == "QHDL-E011"


def test_spec_23_6_without_scikit_rf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """沒有安裝 scikit-rf：讀檔與匯出說明怎麼安裝；已有數值的文件照常載入 / without scikit-rf: reading and writing say
    how to install it, and a document that holds the numbers loads as usual."""
    f, s = _delayed(4)
    write_snp(tmp_path / "a.s4p", f, s)
    doc = document(part("directional_coupler", s_parameters={"file": "a.s4p", "ports": list(NAMES)}))
    raw = dict(load(doc, tmp_path).raw)
    real = builtins.__import__

    def missing(name: str, *args: Any, **kw: Any) -> Any:
        if name.partition(".")[0] == "skrf":
            raise ImportError("No module named 'skrf'")
        return real(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", missing)
    rd = load(raw, tmp_path).realize(seed=0)
    act(rd)
    for call in (lambda: load(doc, tmp_path), lambda: export_s_parameters(rd, "x", tmp_path / "b")):
        with pytest.raises(QCSOPEError, match="scikit-rf") as exc:
            call()
        assert "qcsope[photonics]" in str(exc.value)


# ------------------------------------------------------------------------------ export
def test_spec_23_6_exported_file(tmp_path: Path) -> None:
    """匯出檔以不經 scikit-rf 的方式核對：e^{+jωt}、2 埠的欄序、互易、無反射、註解，而且包含工作波長 / an exported file
    checked without scikit-rf: e^{+jωt}, the column order of two ports, reciprocity, no reflections, the comments,
    and a sample at the working wavelength."""
    rd = load(document(part("waveguide"), part("directional_coupler", cid="y")), tmp_path).realize(seed=0)
    path = export_s_parameters(rd, "x", tmp_path / "wg.any", wavelength_m=LAM)
    assert path == tmp_path / "wg.s2p"
    lines = path.read_text(encoding="ascii").splitlines()
    assert any("QCSOPE time convention: exp(+jwt)" in x for x in lines)
    rows = np.array([[float(v) for v in x.split()] for x in lines if x and x[0] not in "!#"])
    assert len(rows) % 2 == 1
    middle = rows[len(rows) // 2]
    assert C_LIGHT / middle[0] == pytest.approx(LAM, rel=1e-12)
    s21 = complex(middle[3], middle[4])
    assert s21 == pytest.approx(complex(np.conj(act(rd).matrix[0, 0])), abs=1e-10)
    assert s21 == complex(middle[5], middle[6])
    assert np.all(rows[:, [1, 2, 7, 8]] == 0.0)
    width = C_LIGHT / rows[0, 0] - C_LIGHT / rows[-1, 0]
    assert width == pytest.approx(10e-9, rel=0.02)
    four = export_s_parameters(rd, "y", tmp_path / "dc", wavelength_m=LAM, points=3, bandwidth_m=1e-9)
    assert four.name == "dc.s4p"
    assert _read(four).ports == NAMES


def test_spec_23_6_export_refuses_what_has_no_matrix(tmp_path: Path) -> None:
    from qcsope.hardware import load_device

    device = Path(__file__).resolve().parents[2] / "devices" / "photonic" / "p1_single_qubit.qhdl.yaml"
    p1 = load_device(device).realize(seed=0)
    for cid in ("qd0", "det_r0"):
        with pytest.raises(HardwareError, match="not a linear-optical component"):
            export_s_parameters(p1, cid, tmp_path / "a")
    assert (
        export_s_parameters(p1, "mzi_q0", tmp_path / "a", points=3).name == "a.s4p"
    )  # 光源的波長 / the source's
    rd = load(document(part("directional_coupler")), tmp_path).realize(seed=0)
    for bad in ({"bandwidth_m": 0.0}, {"bandwidth_m": 2 * LAM}, {"points": 1}, {"bandwidth_m": float("nan")}):
        with pytest.raises(HardwareError, match="this sweep cannot be used"):
            export_s_parameters(rd, "x", tmp_path / "a", wavelength_m=LAM, **bad)


# ------------------------------------------------------------------------------ the examples of docs/s-parameters.md
def test_spec_23_6_documented_examples(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """docs/s-parameters.md 的 QHDL 與 Python 範例照寫就能用 / the QHDL and Python examples of docs/s-parameters.md
    work as written."""
    root = Path(__file__).resolve().parents[2]
    text = (root / "docs/s-parameters.md").read_text(encoding="utf-8")
    parts = [c for block in re.findall(r"```yaml\n(.*?)```", text, re.DOTALL) for c in yaml.safe_load(block)]
    assert [c["type"] for c in parts] == ["directional_coupler", "photonic_subcircuit"]
    (tmp_path / "sparams").mkdir()
    f, s = _delayed(4)
    write_snp(tmp_path / "sparams" / "dc_a.s4p", f, s)
    f, s = _delayed(6)
    write_snp(tmp_path / "sparams" / "tree.s6p", f, s)
    rd = load(document(*parts), tmp_path).realize(seed=0)
    assert act(rd, "dc_a").modes_out == ("out0", "out1")
    assert act(rd, "splitter_tree").matrix.shape == (4, 1)
    (code,) = re.findall(r"```python\n(.*?)```", text, re.DOTALL)
    monkeypatch.chdir(tmp_path)
    shutil.copytree(root / "devices" / "photonic", tmp_path / "devices" / "photonic")
    exec(compile(code, "docs/s-parameters.md", "exec"), {})
    assert _read(tmp_path / "mzi_q0.s4p").ports == NAMES
