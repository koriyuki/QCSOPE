"""Touchstone（``.sNp``、``.ts``）S 參數檔的讀取與匯出，建立在 scikit-rf 上（spec §23.6 PR-7）。

Reading and writing Touchstone S-parameter files (``.sNp``, ``.ts``), built on scikit-rf (spec §23.6 PR-7).

讀檔由 :mod:`qcsope.hardware.s_parameters` 在載入裝置時呼叫；:func:`export_s_parameters` 把任何線性光學元件的模型寫成
檔案，可以交給其他軟體，也用來核對匯入器。scikit-rf 是選配套件（``pip install qcsope[photonics]``），只有讀寫檔案時
才匯入；run bundle 存有數值，不需要它。
:mod:`qcsope.hardware.s_parameters` calls the reader when a device is loaded; :func:`export_s_parameters` writes
the model of any linear-optical component to a file, for other tools and to check the importer. scikit-rf is
optional (``pip install qcsope[photonics]``) and imported only when a file is read or written; run bundles hold
the numbers and do not need it.

時間慣例 / time convention: QCSOPE 用 e^{−iωt}（傳播相位 +βL），網路分析儀與多數 Touchstone 檔用 e^{+jωt}（−βL），兩者
差一個複數共軛。沒有指定時，由檔案註解或群延遲的正負判斷：被動元件不會比光還早送出光，所以延遲必須為正。
QCSOPE uses e^{−iωt} (propagation phase +βL), network analysers and most Touchstone files e^{+jωt} (−βL); the two
differ by a complex conjugation. Unless it is given, the convention follows from a comment in the file or from the
sign of the group delay, which is positive for a passive part: light cannot leave before it has entered.
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import HardwareError, QHDLError
from qcsope.hardware.device import RealizedDevice
from qcsope.hardware.s_parameters import OpticalPorts, SParameterTable
from qcsope.physics.base import C_LIGHT, ModeTransfer
from qcsope.physics.em.s_parameters import interpolation_error
from qcsope.physics.environment import NOMINAL_ENVIRONMENT
from qcsope.physics.models import build_component, component_params, source_wavelength

__all__ = ["export_s_parameters", "read_touchstone"]

#: 匯出檔註解中的時間慣例 / the time convention in the comments of an exported file
_CONVENTION_COMMENT = "QCSOPE time convention: "
_ENGINEERING, _PHYSICS = "exp(+jwt)", "exp(-iwt)"
#: 整個頻帶的相位變化小於此值時，無法判斷時間慣例 / below this phase change over the band the sign is not decisive
_MIN_PHASE = 1e-2
#: 匯出時相鄰取樣的相位變化上限（rad）、內插誤差的目標、最少與最多的取樣數 / when exporting: the largest phase change
#: between samples (rad), the interpolation error aimed at, and the smallest and largest number of samples
_EXPORT_STEP, _EXPORT_ERROR, _EXPORT_POINTS = 0.5, 1e-6, (41, 20001)
#: scikit-rf 讀到損壞的檔案時可能拋出的例外 / what scikit-rf may raise on a damaged file
_PARSE_ERRORS = (
    ValueError,
    IndexError,
    KeyError,
    TypeError,
    AttributeError,
    NotImplementedError,
    ArithmeticError,
)


def _skrf() -> tuple[Any, Any]:
    """scikit-rf 的 (Touchstone, Network) 類別 / the classes (Touchstone, Network) of scikit-rf."""
    try:
        from skrf import Network
        from skrf.io.touchstone import Touchstone
    except ImportError as exc:
        raise HardwareError(
            "HW-E006",
            "讀寫 S 參數檔需要 scikit-rf",
            "reading and writing S-parameter files needs scikit-rf",
            'pip install "qcsope[photonics]"',
            'pip install "qcsope[photonics]"',
        ) from exc
    return Touchstone, Network


def _refuse(file: str, zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    return HardwareError("HW-E006", f"{file}：{zh}", f"{file}: {en}", hint_zh, hint_en)


# ---------------------------------------------------------------------------- import
def read_touchstone(
    path: Path, file: str, names: tuple[str, ...] | None, convention: str, ports: OpticalPorts
) -> SParameterTable:
    """讀取 Touchstone 檔 / read a Touchstone file.

    Args:
        path: 檔案路徑 / the path of the file.
        file: QHDL 中寫的檔名，用於訊息與結果 / the name written in the QHDL, for messages and the result.
        names: 每個檔案埠對應的元件埠（"" = 沒有使用）；None 時取自檔案 / the component port of every file port
            ("" = not used); None takes them from the file.
        convention: ``auto``、``exp(+jwt)`` 或 ``exp(-iwt)``。
        ports: 元件的光學埠 / the optical ports of the component.

    Raises:
        QHDLError: QHDL-E011，檔案無法讀取 / the file cannot be opened; QHDL-E006，數值不能使用 / unusable numbers.
        HardwareError: HW-E006，不是可用的 S 參數檔，或沒有安裝 scikit-rf / not a usable S-parameter file, or
            scikit-rf is missing.
    """
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise QHDLError(
            "QHDL-E011",
            f"無法讀取 S 參數檔：{exc}",
            f"cannot read the S-parameter file: {exc}",
            "路徑相對於寫下它的 QHDL 檔；確認檔名、資料夾與讀取權限",
            "the path is relative to the QHDL file that names it; check the name, the folder and the permission",
        ) from exc
    touchstone, _ = _skrf()
    try:
        data = touchstone(str(path))
        f = np.asarray(data.f, dtype=float)
        s = np.asarray(data.s, dtype=complex)
        kind = str(data.parameter).lower()
        labels = [str(p) for p in data.port_names or ()]
        comments = f"{data.comments or ''}\n{data.comments_after_option_line or ''}"
        leftover = data.noise is not None and len(data.noise) > 0
    except _PARSE_ERRORS as exc:
        raise _refuse(
            file,
            f"不是可讀的 Touchstone 檔（{exc}）",
            f"this is not a readable Touchstone file ({exc})",
            "副檔名要是 .s<埠數>p（例如 4 埠為 .s4p）或 .ts，頻率單位為 Hz、kHz、MHz 或 GHz",
            "the extension is .s<ports>p (.s4p for 4 ports, say) or .ts, and the frequency unit Hz, kHz, MHz or "
            "GHz",
        ) from exc
    if kind != "s":
        raise _refuse(
            file,
            f"內容是 {kind.upper()} 參數，不是 S 參數",
            f"it holds {kind.upper()}-parameters, not S-parameters",
            "匯出時選擇 S 參數（選項列為 # <單位> S …）",
            "choose S-parameters when exporting (option line # <unit> S …)",
        )
    if (
        leftover
    ):  # 2 埠檔的頻率下降時，其餘的列會被當成雜訊資料 / rows after a falling frequency count as noise
        raise _refuse(
            file,
            f"第 {len(f) + 1} 列起的頻率沒有遞增（Touchstone 把它們當成雜訊資料）",
            f"the frequencies stop ascending at row {len(f) + 1} (Touchstone then reads noise data)",
            "依頻率由低到高排序；以波長掃描的檔案常是反過來的",
            "sort by ascending frequency; files swept over wavelength are often reversed",
        )
    if re.search(r"group\s*_?delay\s*=\s*[^\s]", comments, re.IGNORECASE):
        raise _refuse(
            file,
            "註解另外給了群延遲，表示相位中不含傳播延遲",
            "a comment gives the group delay separately, so the phases lack the propagation delay",
            "匯出時把群延遲包含在相位中（例如使用頻率掃描而非單一頻率加群延遲）",
            "export with the group delay included in the phases (a frequency sweep instead of one frequency "
            "plus a delay)",
        )
    n = s.shape[1] if s.ndim == 3 else 0
    used = _port_names(file, n, names, labels, ports)
    convention = _time_convention(file, s, convention, comments)
    return SParameterTable.build(
        file,
        hashlib.sha256(content).hexdigest(),
        convention,
        used,
        f,
        np.conj(s) if convention == _ENGINEERING else s,
    )


def _port_names(
    file: str, n: int, names: tuple[str, ...] | None, labels: list[str], ports: OpticalPorts
) -> tuple[str, ...]:
    known = (*ports.inputs, *ports.outputs)
    if names is not None:
        if len(names) != n:
            raise _refuse(
                file,
                f"檔案有 {n} 個埠，ports 列了 {len(names)} 個",
                f"the file has {n} ports, but ports lists {len(names)}",
                "ports 依檔案的埠順序每埠一項；沒有使用的檔案埠寫 null",
                "give one entry per file port in the order of the file, null for one that is not used",
            )
        return names
    if labels and set(labels) == set(known) and len(labels) == n:
        return tuple(labels)
    if n == 2 and len(ports.inputs) == len(ports.outputs) == 1:
        return (ports.inputs[0], ports.outputs[0])
    seen = f"（檔案中的名稱：{', '.join(labels)}）" if labels else ""
    seen_en = f" (names in the file: {', '.join(labels)})" if labels else ""
    raise _refuse(
        file,
        f"不知道 {n} 個檔案埠各是哪個元件埠{seen}",
        f"it is not known which component port each of the {n} file ports is{seen_en}",
        f"在 s_parameters 加上 ports，依檔案的埠順序列出 {', '.join(known)}；沒有使用的檔案埠寫 null",
        f"add ports to s_parameters and list {', '.join(known)} in the port order of the file, with null for a "
        "file port that is not used",
    )


def _time_convention(file: str, s: NDArray[np.complex128], convention: str, comments: str) -> str:
    """檔案的時間慣例 / the time convention of the file."""
    if convention != "auto":
        return convention
    for name in (_ENGINEERING, _PHYSICS):
        if f"{_CONVENTION_COMMENT}{name}" in comments:
            return name
    if not np.any(s.imag):  # 全部為實數：兩種慣例相同 / all real: both conventions agree
        return _PHYSICS
    steps = np.angle(np.einsum("kij,kij->k", s[1:], np.conj(s[:-1])))
    total = math.fsum(steps)
    if abs(total) < _MIN_PHASE or not math.isfinite(total):
        raise _refuse(
            file,
            "無法由檔案判斷時間慣例：相位幾乎不隨頻率改變",
            "the time convention cannot be told from the file: the phases hardly change with frequency",
            "在 s_parameters 加上 time_convention：網路分析儀為 exp(+jwt)，Tidy3D 為 exp(-iwt)，其他軟體見它的說明",
            "add time_convention to s_parameters: exp(+jwt) for a network analyser, exp(-iwt) for Tidy3D; for other "
            "tools see their manual",
        )
    return _PHYSICS if total > 0.0 else _ENGINEERING


# ---------------------------------------------------------------------------- export
def export_s_parameters(
    rd: RealizedDevice,
    component_id: str,
    path: str | Path,
    *,
    wavelength_m: float | None = None,
    bandwidth_m: float = 10e-9,
    points: int | None = None,
) -> Path:
    """把一個線性光學元件目前的模型寫成 Touchstone 檔（293.15 K、e^{+jωt}、無反射、互易）/ write the present model of
    one linear-optical component as a Touchstone file (293.15 K, e^{+jωt}, reflection-free, reciprocal).

    檔案埠依序為元件的輸入與輸出，名稱寫在註解中，所以再匯入時不需要 ``ports``。
    The file ports are the inputs and then the outputs of the component; their names are in the comments, so no
    ``ports`` are needed to import the file again.

    Args:
        wavelength_m: 中心波長；None 為裝置光源的波長 / centre wavelength; None: that of the device's source.
        bandwidth_m: 掃描的全寬（波長）/ full width of the sweep (in wavelength).
        points: 取樣數；None 時自動加到足以內插。奇數時包含中心波長 / number of samples; None: as many as
            interpolation needs. An odd number includes the centre wavelength.

    Raises:
        HardwareError: HW-E006，元件不是線性光學元件、掃描範圍不合理，或沒有安裝 scikit-rf / not a linear-optical
            component, an unusable sweep, or scikit-rf is missing.
    """
    _, network_type = _skrf()
    target = Path(path)
    centre = source_wavelength(rd) if wavelength_m is None else float(wavelength_m)
    model, params = build_component(rd, component_id), component_params(rd, component_id)
    if not 0.0 < bandwidth_m < 2.0 * centre or (points is not None and points < 2):
        raise _refuse(
            target.name,
            f"掃描範圍不合理：中心 {centre:g} m、全寬 {bandwidth_m:g} m、{points} 點",
            f"this sweep cannot be used: centre {centre:g} m, full width {bandwidth_m:g} m, {points} points",
            "全寬要大於 0 並小於中心波長的兩倍，至少 2 點",
            "the width must be above 0 and below twice the centre wavelength, with at least 2 points",
        )

    def transfer(lam: float) -> ModeTransfer:
        act = model.derive_dynamics(params, NOMINAL_ENVIRONMENT, lam)
        if not isinstance(act, ModeTransfer):
            raise _refuse(
                target.name,
                f"'{component_id}'（{model.type_name}）不是線性光學元件",
                f"'{component_id}' ({model.type_name}) is not a linear-optical component",
                "只有把輸入模式線性轉換為輸出模式的元件有 S 矩陣",
                "only a component that maps input modes linearly to output modes has an S-matrix",
            )
        return act

    mid = transfer(centre)
    # 以中心頻率對稱，所以奇數個取樣包含中心波長 / symmetric about the centre frequency: an odd number of samples
    # includes the centre wavelength
    f0 = C_LIGHT / centre
    half = C_LIGHT / (centre - bandwidth_m / 2.0) - f0
    names, n_in = (*mid.modes_in, *mid.modes_out), len(mid.modes_in)
    n = len(names)

    def sweep(count: int) -> SParameterTable:
        f = f0 + half * np.linspace(-1.0, 1.0, count)
        s = np.zeros((count, n, n), dtype=complex)
        for k, freq in enumerate(f):
            s[k, n_in:, :n_in] = transfer(C_LIGHT / freq).matrix
            s[k, :n_in, n_in:] = s[k, n_in:, :n_in].T
        return SParameterTable.build(target.name, "", _ENGINEERING, names, f, s)

    if points is not None:
        table = sweep(points)
    else:
        delay = max((abs(t) for t in mid.group_delay_s), default=0.0)
        need = math.ceil(4.0 * math.pi * half * delay / _EXPORT_STEP) + 1
        table = sweep(max(_EXPORT_POINTS[0], need | 1))
        while (
            len(table.frequency_hz) < _EXPORT_POINTS[1]
            and interpolation_error(table, mid.modes_out, mid.modes_in) > _EXPORT_ERROR
        ):
            table = sweep(2 * len(table.frequency_hz) - 1)
    network = network_type(f=table.frequency_hz, f_unit="hz", s=np.conj(table.s), z0=50.0)
    network.port_names = list(names)
    network.comments = (
        f"{_CONVENTION_COMMENT}{_ENGINEERING}\n"
        f"{component_id} ({model.type_name}, {model.fidelity}) exported by QCSOPE; light leaves at the out ports"
    )
    text = network.write_touchstone(target.name, form="ri", return_string=True)
    out = target.with_suffix(f".s{n}p")
    out.write_text(text, encoding="ascii", newline="\n")
    return out
