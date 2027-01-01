"""S 參數檔：QHDL 欄位 ``s_parameters`` 的內容（spec §23.6 PR-7）。

S-parameter files: the content of the QHDL field ``s_parameters`` (spec §23.6 PR-7).

元件可以直接使用光學模擬軟體（Lumerical、Tidy3D、Femwell…）或網路分析儀匯出的 Touchstone 檔::

A component may use a Touchstone file exported by a photonic simulator (Lumerical, Tidy3D, Femwell, …) or by a
network analyser::

    design:
      s_parameters: {file: sparams/dc.s4p, ports: [in0, in1, out0, out1], time_convention: auto}

硬體層不認識檔案格式：整合層（``qcsope.integration.touchstone``）登錄讀取函式。載入裝置時
:func:`embed_s_parameters` 讀檔，並把數值寫進同一欄位的 ``data``，所以裝置的雜湊涵蓋檔案內容，而 run bundle、
續跑與子行程讀回的是當時的數值，不需要原檔。``data.read_as`` 是讀檔時的 ``[file, ports, time_convention]``；
這三項之後有任何改變（例如 override），就重新讀檔。
The hardware layer knows no file format: the integration layer (``qcsope.integration.touchstone``) registers the
reader. When a device is loaded, :func:`embed_s_parameters` reads the file and writes its numbers into ``data``
of the same field. So the device hash covers the content of the file, and run bundles, resumed runs and worker
processes read back the numbers of that time without the file. ``data.read_as`` holds the ``[file, ports,
time_convention]`` it was read with; the file is read again when one of them changes (by an override, say).

``data`` 的相位一律是 QCSOPE 的慣例 e^{−iωt}（傳播相位為 +βL）/ the phases in ``data`` always follow the
convention of QCSOPE, e^{−iωt} (propagation gives +βL).
"""

from __future__ import annotations

import base64
import binascii
import hashlib
from collections.abc import Callable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import QCSOPEError, QHDLError
from qcsope.hardware.diagnostics import DiagnosticList
from qcsope.hardware.registry.fields import PortSpec

if TYPE_CHECKING:
    from qcsope.hardware.model import ComponentDecl, TemplateDecl

__all__ = [
    "LOSS_SCALE",
    "PASSIVITY_TOLERANCE",
    "S_PARAMETERS",
    "S_PARAMETER_KEYS",
    "TIME_CONVENTIONS",
    "OpticalPorts",
    "SParameterReader",
    "SParameterTable",
    "bound_tables",
    "check_s_parameters",
    "embed_s_parameters",
    "max_singular_values",
    "move_s_parameter_files",
    "optical_ports",
    "register_s_parameter_reader",
    "replaced_by_file",
    "table_from_data",
]

#: 欄位名稱 / the name of the field
S_PARAMETERS = "s_parameters"
S_PARAMETER_KEYS = ("file", "ports", "time_convention", "data")
#: 檔案損耗（dB）的倍率欄位 / the field that scales the loss (in dB) of a file
LOSS_SCALE = "s_parameter_loss_scale"
#: 檔案的時間慣例；``auto`` 由檔案註解或群延遲的正負判斷 / the time convention of the file; ``auto`` decides by a
#: comment in the file or by the sign of the group delay
TIME_CONVENTIONS = ("auto", "exp(+jwt)", "exp(-iwt)")
#: 被動元件的最大奇異值不得超過 1 加上此值 / the largest singular value of a passive part is at most 1 plus this
PASSIVITY_TOLERANCE = 1e-6


@dataclass(frozen=True, slots=True, eq=False)
class SParameterTable:
    """一個元件在一組頻率上的 S 矩陣，由 :meth:`build` 檢查並建立 / the S-matrix of one part at a set of frequencies,
    checked and created by :meth:`build`.

    Attributes:
        file: QHDL 中寫的檔名 / the file name as written in the QHDL.
        sha256: 檔案內容的 SHA-256 / SHA-256 of the file.
        time_convention: 檔案採用的時間慣例 / the time convention of the file.
        ports: 每個檔案埠對應的元件埠；"" 表示沒有使用，進入該埠的光算損耗 / the component port of every file
            port; "" marks one that is not used, and light that leaves through it counts as loss.
        frequency_hz: K 個遞增的頻率 / K ascending frequencies.
        s: complex128[K, N, N]，``s[k, i, j]`` 為由埠 j 到埠 i 的振幅，e^{−iωt} 慣例 / amplitude from port j to
            port i in the convention e^{−iωt}.
        digest: 埠與數值的 SHA-256；兩份內容相同的表視為相等 / SHA-256 of ports and numbers; tables with the same
            content compare equal.
    """

    file: str
    sha256: str
    time_convention: str
    ports: tuple[str, ...]
    frequency_hz: NDArray[np.float64]
    s: NDArray[np.complex128]
    digest: str

    @staticmethod
    def build(
        file: str,
        sha256: str,
        time_convention: str,
        ports: tuple[str, ...],
        frequency_hz: NDArray[np.float64],
        s: NDArray[np.complex128],
    ) -> SParameterTable:
        """檢查數值並建立唯讀的表 / check the numbers and create a read-only table.

        Raises:
            QHDLError: QHDL-E006，頻率或矩陣不能使用 / the frequencies or the matrices cannot be used.
        """
        f = np.array(frequency_hz, dtype=np.float64)
        m = np.array(s, dtype=np.complex128)
        problem = _table_problem(f, m, len(ports))
        if problem is not None:
            zh, en, hint_zh, hint_en = problem
            raise QHDLError("QHDL-E006", f"{file}：{zh}", f"{file}: {en}", hint_zh, hint_en)
        for array in (f, m):
            array.flags.writeable = False
        text = "\x1f".join(ports).encode("utf-8")
        raw = f.astype("<f8").tobytes() + m.astype("<c16").tobytes()
        digest = hashlib.sha256(text + b"\x1e" + raw).hexdigest()
        return SParameterTable(file, sha256, time_convention, ports, f, m, digest)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SParameterTable) and self.digest == other.digest

    def __hash__(self) -> int:
        return hash(self.digest)

    def data(self, read_as: list[Any]) -> dict[str, Any]:
        """QHDL 中 ``data`` 區塊的內容 / the content of the ``data`` block in the QHDL."""
        return {
            "read_as": read_as,
            "sha256": self.sha256,
            "time_convention": self.time_convention,
            "ports": list(self.ports),
            "frequency": _encode(self.frequency_hz, "<f8"),
            "s": _encode(self.s, "<c16"),
        }


def _table_problem(
    f: NDArray[np.float64], s: NDArray[np.complex128], n: int
) -> tuple[str, str, str, str] | None:
    """頻率與矩陣不能使用的原因 / why the frequencies and matrices cannot be used."""
    if f.ndim != 1 or s.shape != (len(f), n, n) or n == 0:
        return (
            f"形狀不符：{f.shape} 個頻率、矩陣 {s.shape}、{n} 個埠",
            f"the shapes do not fit: frequencies {f.shape}, matrices {s.shape}, {n} ports",
            "矩陣的形狀要是 [頻率數, 埠數, 埠數]",
            "the matrices need the shape [frequencies, ports, ports]",
        )
    if not (np.all(np.isfinite(f)) and np.all(np.isfinite(s))):
        return (
            "含有不是有限值的數字",
            "it holds numbers that are not finite",
            "移除含 nan 或 inf 的列，或重新匯出檔案",
            "remove the rows with nan or inf, or export the file again",
        )
    if len(f) < 2:
        return (
            f"只有 {len(f)} 個頻率，至少要 2 個",
            f"it has {len(f)} frequencies and needs at least 2",
            "匯出涵蓋光源頻寬的掃描；不知道色散時，可在頻帶兩端重複同一個矩陣",
            "export a sweep over the bandwidth of the source; without data on the dispersion, repeat the same "
            "matrix at both ends of the band",
        )
    if f[0] <= 0.0 or np.any(np.diff(f) <= 0.0):
        k = 0 if f[0] <= 0.0 else int(np.argmax(np.diff(f) <= 0.0)) + 1
        return (
            f"頻率必須為正並嚴格遞增；第 {k + 1} 個（{f[k]:.9g} Hz）不符",
            f"the frequencies must be positive and strictly ascending; number {k + 1} ({f[k]:.9g} Hz) is not",
            "依頻率由低到高排序並移除重複的列；以波長掃描的檔案常是反過來的",
            "sort by ascending frequency and remove repeated rows; files swept over wavelength are often "
            "reversed",
        )
    return None


def _encode(array: NDArray[Any], dtype: str) -> str:
    return base64.b64encode(array.astype(dtype).tobytes()).decode("ascii")


@lru_cache(maxsize=256)
def _decode(
    file: str, sha256: str, time_convention: str, ports: tuple[str, ...], frequency: str, s: str
) -> SParameterTable:
    f = np.frombuffer(base64.b64decode(frequency, validate=True), dtype="<f8")
    flat = np.frombuffer(base64.b64decode(s, validate=True), dtype="<c16")
    return SParameterTable.build(
        file, sha256, time_convention, ports, f, flat.reshape(len(f), len(ports), len(ports))
    )


def table_from_data(file: str, data: Any) -> SParameterTable:
    """由 ``data`` 區塊還原 / restore the table of a ``data`` block.

    Raises:
        QHDLError: QHDL-E011，區塊不完整或已損壞 / the block is incomplete or damaged; QHDL-E006，數值不能使用 /
            its numbers cannot be used.
    """
    try:
        ports = data["ports"]
        if not isinstance(ports, list) or not all(isinstance(p, str) for p in ports):
            raise TypeError("ports")
        return _decode(
            file,
            str(data["sha256"]),
            str(data["time_convention"]),
            tuple(ports),
            str(data["frequency"]),
            str(data["s"]),
        )
    except (KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise QHDLError(
            "QHDL-E011",
            f"{S_PARAMETERS}.data 不完整或已損壞（{type(exc).__name__}: {exc}）",
            f"{S_PARAMETERS}.data is incomplete or damaged ({type(exc).__name__}: {exc})",
            "移除 data 區塊，載入時會重新讀取 file 指定的檔案",
            "remove the data block; loading then reads the file named by file again",
        ) from exc


@lru_cache(maxsize=256)
def max_singular_values(table: SParameterTable) -> NDArray[np.float64]:
    """每個頻率的最大奇異值（整個矩陣，含沒有使用的埠）/ the largest singular value at every frequency (of the
    whole matrix, unused ports included)."""
    out: NDArray[np.float64] = np.linalg.svd(table.s, compute_uv=False)[:, 0]
    out.flags.writeable = False
    return out


# ---------------------------------------------------------------------------- ports of a component
@dataclass(frozen=True, slots=True)
class OpticalPorts:
    """元件的光學埠，依宣告順序 / the optical ports of a component in the order of declaration."""

    inputs: tuple[str, ...]
    outputs: tuple[str, ...]


def optical_ports(ports: tuple[PortSpec, ...]) -> OpticalPorts:
    """埠表中的光學埠 / the optical ports in a port table."""
    return OpticalPorts(
        tuple(p.name for p in ports if p.kind == "optical_in"),
        tuple(p.name for p in ports if p.kind == "optical_out"),
    )


#: MZI 的檔案是加熱器關閉時的矩陣，所以加熱器與溫度仍然作用 / the file of an MZI is its matrix with the heaters off,
#: so heaters and temperature still act
_HEATER_PARAMS = ("internal_phase.", "external_phase.", "control.", "temperature")
#: 校正、注入或覆寫時優先於檔案的參數 / parameters that win over the file when calibrated, injected or overridden
_MEASURED_PARAMS: Mapping[str, tuple[str, ...]] = {
    "waveguide": ("loss",),
    "directional_coupler": ("coupling_angle",),
    "mzi": ("coupler_a.coupling_angle", "coupler_b.coupling_angle"),
}


def bound_tables(comp: ComponentDecl, templates: Mapping[str, TemplateDecl]) -> dict[str, SParameterTable]:
    """元件使用的檔案：參數前綴 → 表（"" 是元件自己的檔案，``coupler_a.`` 是 MZI 耦合器 template 的）/ the files a
    component uses: parameter prefix → table ("" is its own file, ``coupler_a.`` that of an MZI's coupler
    template)."""
    out: dict[str, SParameterTable] = {}
    design = comp.layer("design")
    own = design.get(S_PARAMETERS)
    if own is not None and own.table is not None:
        out[""] = own.table
    for name in ("coupler_a", "coupler_b") if comp.type == "mzi" else ():
        ref = design.get(name)
        template = templates.get(ref.text or "") if ref is not None else None
        fv = template.values.get(S_PARAMETERS) if template is not None else None
        if fv is not None and fv.table is not None:
            out[f"{name}."] = fv.table
    return out


def replaced_by_file(
    comp: ComponentDecl, templates: Mapping[str, TemplateDecl], param: str, *, measured: bool = True
) -> bool:
    """檔案是否取代 ``param``，也就是模型不讀它的值 / whether a file replaces ``param``, so that the model does not
    read its value.

    Args:
        measured: 這個值來自校正、實驗注入或單次執行的覆寫；False 為文件中的設計、製程與實體值，它們都不優先於檔案 /
            the value comes from a calibration, an injection or a per-run override; False for the design,
            fabrication and instance values of the document, none of which wins over the file.
    """
    files = bound_tables(comp, templates)
    head, _, name = param.rpartition(".")
    if not files or name == LOSS_SCALE:
        return False
    if param in _MEASURED_PARAMS.get(comp.type, ()):
        return not measured and ("" in files or f"{head}." in files)
    if "" in files:
        return not (comp.type == "mzi" and param.startswith(_HEATER_PARAMS))
    if param == "coupler_gap_deviation":
        return len(files) == 2
    return param.startswith(tuple(files))


def check_s_parameters(
    table: SParameterTable, ports: OpticalPorts, location: str, diags: DiagnosticList
) -> None:
    """檢查一個元件的表：每個光學埠剛好對應一個檔案埠，而且矩陣是被動的 / check the table of one component: every
    optical port has exactly one file port, and the matrices are passive.

    工作波長的被動性與頻帶在求值時檢查（不符就拒絕）；這裡只在整份檔案都不被動時拒絕，部分不被動時警告 / the
    passivity and the band at the working wavelength are checked when the model is evaluated (and refused);
    here a file without any passive matrix is refused and one with some gets a warning.
    """
    known = (*ports.inputs, *ports.outputs)
    used = [p for p in table.ports if p]
    wrong = sorted(
        {p for p in used if p not in known or used.count(p) > 1} | {p for p in known if p not in used}
    )
    if wrong:
        diags.add(
            "QHDL-E004",
            f"{table.file} 的埠 {list(table.ports)} 與元件的光學埠 {list(known)} 不符（{', '.join(wrong)}）",
            f"the ports {list(table.ports)} of {table.file} do not fit the optical ports {list(known)} of the "
            f"component ({', '.join(wrong)})",
            f"{location}.ports",
            "ports 依檔案的埠順序各寫一個元件埠，每個元件埠剛好出現一次；沒有使用的檔案埠寫 null",
            "ports lists one component port per file port, in the order of the file; every component port "
            "appears exactly once, and a file port that is not used is null",
        )
    top = max_singular_values(table)
    bad = top > 1.0 + PASSIVITY_TOLERANCE
    if not bad.any():
        return
    f = table.frequency_hz[bad]
    span = f"{f[0] / 1e12:.6g}–{f[-1] / 1e12:.6g} THz"
    k = int(np.argmax(top))
    worst = f"{top[k]:.9g}"
    if bad.all():
        diags.add(
            "QHDL-E006",
            f"{table.file} 不是被動元件：每個頻率的最大奇異值都超過 1（最大 {worst}）",
            f"{table.file} is not passive: the largest singular value exceeds 1 at every frequency (up to {worst})",
            f"{location}.file",
            "被動元件不能放大光；檢查匯出設定（振幅而非功率、dB 或線性、埠的正規化）",
            "a passive part cannot amplify light; look at the export settings (amplitude rather than power, dB "
            "or linear, normalization of the ports)",
        )
    else:
        diags.add(
            "QHDL-W004",
            f"{table.file} 有 {int(bad.sum())} 個頻率不是被動的（{span}，最大奇異值 {worst}）；在這些頻率旁求值會被拒絕",
            f"{table.file} is not passive at {int(bad.sum())} frequencies ({span}, largest singular value "
            f"{worst}); evaluation next to them is refused",
            f"{location}.file",
            "重新匯出這一段（常見原因是模擬未收斂或量測校正的誤差）",
            "export that part again (usual causes: an unconverged simulation or calibration errors of the "
            "measurement)",
        )


# ---------------------------------------------------------------------------- reading the files
#: (路徑, QHDL 中的檔名, 埠, 時間慣例, 元件的光學埠) → 表 / (path, file name in the QHDL, ports, time convention,
#: optical ports of the component) → table. 埠為 None 時由檔案判斷 / ports None: taken from the file
SParameterReader = Callable[
    [Path, str, "tuple[str, ...] | None", str, OpticalPorts],
    SParameterTable,
]

_READER: dict[str, SParameterReader] = {}


def register_s_parameter_reader(fn: SParameterReader) -> None:
    """登錄讀檔函式（``qcsope.integration`` 匯入時呼叫）/ register the function that reads the files (called
    when ``qcsope.integration`` is imported)."""
    _READER["reader"] = fn


def _request(block: Mapping[str, Any]) -> tuple[str, tuple[str, ...] | None, str] | None:
    """(file, ports, time_convention)；格式錯誤為 None，由欄位解析回報 / None when malformed, which the field
    parser reports."""
    file, ports, convention = block.get("file"), block.get("ports"), block.get("time_convention", "auto")
    if not isinstance(file, str) or not file or convention not in TIME_CONVENTIONS:
        return None
    if ports is None:
        return file, None, convention
    if not isinstance(ports, list) or not all(p is None or isinstance(p, str) for p in ports):
        return None
    return file, tuple(p or "" for p in ports), convention


def _blocks(doc: Mapping[str, Any]) -> Iterator[tuple[str, MutableMapping[str, Any], OpticalPorts]]:
    """文件中每個 ``s_parameters`` 區塊：（位置, 區塊, 元件的光學埠）/ every ``s_parameters`` block of a document:
    (location, block, optical ports of the component)."""
    from qcsope.hardware.registry import get_spec

    def found(
        owner: Any, holder: Any, loc: str
    ) -> Iterator[tuple[str, MutableMapping[str, Any], OpticalPorts]]:
        block = holder.get(S_PARAMETERS) if isinstance(holder, Mapping) else None
        spec = get_spec(str(owner.get("type"))) if isinstance(block, MutableMapping) else None
        if block is None or spec is None:
            return
        declared = (
            owner.get("ports") if holder is not owner else None
        )  # template 沒有 ports / none in a template
        extra = tuple(
            PortSpec(str(name), p["kind"])
            for name, p in (declared.items() if isinstance(declared, Mapping) else ())
            if isinstance(p, Mapping) and p.get("kind") in spec.extra_port_kinds
        )
        yield f"{loc}.{S_PARAMETERS}", block, optical_ports((*spec.ports, *extra))

    components = doc.get("components")
    for c in components if isinstance(components, list) else ():
        if isinstance(c, Mapping):
            yield from found(c, c.get("design"), f"components[{c.get('id')}].design")
    templates = doc.get("templates")
    for tid, t in templates.items() if isinstance(templates, Mapping) else ():
        if isinstance(t, Mapping):
            yield from found(t, t, f"templates[{tid}]")


def embed_s_parameters(doc: Mapping[str, Any], base_dir: Path, source: str, diags: DiagnosticList) -> None:
    """讀取文件引用的 S 參數檔，並把數值寫進各區塊的 ``data``（就地修改）。已經有相同設定的 ``data`` 時不讀檔。
    Read the S-parameter files a document refers to and write their numbers into the ``data`` of each block (in
    place). A block whose ``data`` was read with the same settings is left as it is.

    Args:
        base_dir: 相對路徑以此為準 / the folder that relative paths start from.
    """
    done: dict[tuple[Any, ...], dict[str, Any]] = {}
    for loc, block, ports in _blocks(doc):
        request = _request(block)
        if request is None:
            continue
        file, names, convention = request
        read_as = [file, None if names is None else list(names), convention]
        data = block.get("data")
        if isinstance(data, Mapping) and data.get("read_as") == read_as:
            continue
        key = (*request, ports)
        if key not in done:
            try:
                reader = _READER.get("reader")
                if reader is None:
                    raise QHDLError(
                        "QHDL-E011",
                        "沒有登錄讀取 S 參數檔的函式",
                        "no reader of S-parameter files is registered",
                        "先 import qcsope.integration",
                        "import qcsope.integration first",
                    )
                done[key] = reader(base_dir / file, file, names, convention, ports).data(read_as)
            except QCSOPEError as exc:
                diags.add(
                    exc.code, exc.message_zh, exc.message_en, f"{source}:{loc}", exc.hint_zh, exc.hint_en
                )
                continue
        block["data"] = done[key]


def move_s_parameter_files(doc: Mapping[str, Any], moved: Callable[[str], str]) -> None:
    """改寫被 include 的文件中的檔案路徑（元件、template 與 preset 的值），讓它們以主檔的資料夾為準 / rewrite the
    file paths of an included document (components, templates and preset values) relative to the main file."""

    def move(block: Any) -> None:
        if not isinstance(block, MutableMapping) or not isinstance(block.get("file"), str):
            return
        data = block.get("data")
        request = _request(block)
        block["file"] = moved(block["file"])
        if request is None or not isinstance(data, Mapping):
            return
        file, names, convention = request
        rest = [None if names is None else list(names), convention]
        if data.get("read_as") == [file, *rest]:  # 數值仍屬於這個檔案 / the numbers still belong to this file
            block["data"] = {**data, "read_as": [block["file"], *rest]}

    for _, block, _ports in _blocks(doc):
        move(block)
    presets = doc.get("presets")
    for values in presets.values() if isinstance(presets, Mapping) else ():
        for path, value in list(values.items()) if isinstance(values, MutableMapping) else ():
            if str(path).endswith(f".{S_PARAMETERS}"):
                move(value)
            elif str(path).endswith(f".{S_PARAMETERS}.file") and isinstance(value, str):
                values[path] = moved(value)
