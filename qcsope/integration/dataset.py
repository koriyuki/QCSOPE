"""量測資料集（spec §12.6.5）：校正掃描、暗計數與元件量測，存成一個資料夾。

Measurement datasets (spec §12.6.5): calibration scans, dark counts and component metrology in one folder.

格式 / format::

    manifest.json
      {"dataset_schema": "1.0", "source": "hardware", "device_id": "my_chip", "instance_id": "chip_0042",
       "preset": "literature_2026", "recorded_at": "2027-03-01T09:00:00Z",
       "scans": [{"file": "scans/001.csv", "routine": "mzi_fringe", "target": "mzi_a", "sources": ["qd_a"],
                  "detectors": ["det_a0", "det_a1"], "window_s": 2e-9}],
       "darks": [{"routine": "detector_efficiency", "target": "det_t,det_r,det_h", "duration_s": 10,
                  "counts": {"det_t": 1210}}],
       "metrology": "metrology.csv"}

    scans/001.csv            每列一個取樣點 / one row per point
      shots,mzi_a.internal_phase.power,n:00,n:10,n:01,n:11
      20000,0.001,5120,9311,5480,89

``n:<位元>`` 是點擊樣式的 shot 數，位元依 ``detectors`` 的順序；控制量是 SI 值。省略 ``n:00…0`` 時由 shots
減去其他樣式得到。``n:<bits>`` counts the shots with that click pattern, bits in ``detectors`` order; controls
are SI values. Without ``n:00…0`` it is the remainder of ``shots``.

    metrology.csv            元件量測（寫入 instance 層）/ component measurements (go to the instance layer)
      parameter,value,uncertainty,unit,method
      dc_a.measured_gap,302.1,0.8,nm,SEM

``preset`` 可省略；``"none"`` 表示沒有套用 / ``preset`` is optional; ``"none"`` means that none was applied.

格式錯誤、計數不一致或裝置不符都是 HW-E008 / malformed files, inconsistent counts or a wrong device are HW-E008.
"""

from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import io
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from qcsope.backends.drivers import DriverSet
from qcsope.calibration.session import Counts, LabSession
from qcsope.errors import HardwareError, choices
from qcsope.hardware import Device, RealizedDevice

__all__ = ["DATASET_SCHEMA", "DarkCounts", "MeasurementDataset", "Metrology", "Recorder", "Scan"]

DATASET_SCHEMA = "1.0"
_SOURCES = ("hardware", "mocklab", "simulation")


def dataset_error(where: str, zh: str, en: str, hint_zh: str, hint_en: str) -> HardwareError:
    """HW-E008。"""
    return HardwareError("HW-E008", f"{where}：{zh}", f"{where}: {en}", hint_zh, hint_en)


@dataclass(frozen=True, slots=True)
class Scan:
    """一次掃描 / one scan.

    Attributes:
        routine, target: 校正流程與對象 / the calibration routine and its target.
        sources, detectors: 觸發的光源與探測器 / triggered sources and detectors.
        window_s: 偵測視窗的最小寬度 / minimum detection-window width.
        points: 每個取樣點的控制量與點擊統計 / controls and click statistics per point.
    """

    routine: str
    target: str
    sources: tuple[str, ...]
    detectors: tuple[str, ...]
    window_s: float
    points: tuple[Counts, ...]

    @property
    def key(self) -> str:
        return f"{self.routine}:{self.target}"


@dataclass(frozen=True, slots=True)
class DarkCounts:
    """光源關閉時的計數 / counts with the sources off."""

    routine: str
    target: str
    duration_s: float
    counts: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class Metrology:
    """一個元件量測值 / one component measurement."""

    parameter: str
    value: float
    uncertainty: float
    unit: str | None
    method: str


@dataclass(frozen=True)
class MeasurementDataset:
    """一份量測資料 / one measurement dataset.

    Attributes:
        source: ``"hardware"``、``"mocklab"`` 或 ``"simulation"`` / where the data were taken.
        device_id, design_hash: 量測的裝置；``design_hash`` 可為 None / the measured device.
        instance_id: 實體編號 / the instance (chip) id.
        recorded_at: ISO 8601 時間 / recording time.
        sha256: 所有檔案內容的雜湊 / hash of every file's content.
        preset: 量測時裝置模型的 preset；``"none"`` = 沒有套用，None = 沒有記錄 / the preset of the device model
            that controlled the measurement; ``"none"``: no preset, None: not recorded.
    """

    source: str
    device_id: str
    instance_id: str
    recorded_at: str
    scans: tuple[Scan, ...]
    darks: tuple[DarkCounts, ...] = ()
    metrology: tuple[Metrology, ...] = ()
    design_hash: str | None = None
    lab: Mapping[str, str] = field(default_factory=dict)
    sha256: str = ""
    preset: str | None = None

    def find(self, routine: str, target: str) -> Scan | None:
        """某流程與對象的掃描 / the scan of a routine and target."""
        return next((s for s in self.scans if s.routine == routine and s.target == target), None)

    def check_device(self, device: Device) -> None:
        """確認資料屬於這個裝置，且用到的元件都存在 / check that the data belong to this device.

        Raises:
            HardwareError: HW-E008。
        """
        if self.device_id != device.id:
            raise dataset_error(
                "manifest.json",
                f"資料屬於裝置 '{self.device_id}'，不是 '{device.id}'",
                f"the data belong to device '{self.device_id}', not '{device.id}'",
                f"以量測時的裝置檔載入，或以 {device.id} 重新量測",
                f"load the device file the data were taken with, or measure again on {device.id}",
            )
        for s in self.scans:
            used = {*s.sources, *s.detectors, *(c.split(".", 1)[0] for p in s.points for c in p.controls)}
            unknown = sorted(used - set(device.components))
            if unknown:
                raise dataset_error(
                    s.key,
                    f"裝置沒有元件 {unknown}",
                    f"the device has no components {unknown}",
                    f"裝置中最接近的 id：{choices(device.components, unknown[0], 4)}；元件改名後要同步更新資"
                    "料集",
                    f"closest ids of the device: {choices(device.components, unknown[0], 4)}; rename them "
                    "in the dataset too if the device has changed",
                )

    # -- files -------------------------------------------------------------------------------------
    def files(self) -> dict[str, bytes]:
        """要寫出的檔案（相對路徑 → 內容）/ the files to write (relative path → content)."""
        manifest: dict[str, Any] = {
            "dataset_schema": DATASET_SCHEMA,
            "source": self.source,
            "device_id": self.device_id,
            "design_hash": self.design_hash,
            "instance_id": self.instance_id,
            **({} if self.preset is None else {"preset": self.preset}),
            "recorded_at": self.recorded_at,
            "lab": dict(self.lab),
            "scans": [],
            "darks": [
                {
                    "routine": d.routine,
                    "target": d.target,
                    "duration_s": d.duration_s,
                    "counts": dict(d.counts),
                }
                for d in self.darks
            ],
        }
        out: dict[str, bytes] = {}
        for i, s in enumerate(self.scans, 1):
            name = f"scans/{i:03d}.csv"
            out[name] = _scan_csv(s)
            manifest["scans"].append(
                {
                    "file": name,
                    "routine": s.routine,
                    "target": s.target,
                    "sources": list(s.sources),
                    "detectors": list(s.detectors),
                    "window_s": s.window_s,
                }
            )
        if self.metrology:
            manifest["metrology"] = "metrology.csv"
            rows = [[m.parameter, repr(m.value), repr(m.uncertainty), m.unit or "", m.method]
                    for m in self.metrology]  # fmt: skip
            out["metrology.csv"] = _csv([["parameter", "value", "uncertainty", "unit", "method"], *rows])
        out["manifest.json"] = (json.dumps(manifest, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
        return out

    def digest(self) -> str:
        """目前內容的雜湊，與存檔後的 ``sha256`` 相同 / hash of the content, equal to ``sha256`` once saved."""
        return _digest(self.files())

    @staticmethod
    def check_target(folder: str | Path) -> None:
        """在量測之前確認資料集可以存到 ``folder`` / check before measuring that a dataset can go to ``folder``.

        Raises:
            HardwareError: HW-E008，已有資料集，或路徑不是資料夾 / it holds a dataset, or is not a folder.
        """
        root = Path(folder)
        if (root / "manifest.json").exists():
            raise dataset_error(
                str(root),
                "已有資料集，不覆寫",
                "already holds a dataset; not overwritten",
                "選一個新的資料夾；要重做時先把舊的移走",
                "choose a new folder, or move the old dataset away first",
            )
        taken = next((p for p in (root, *root.parents) if p.exists()), None)
        if taken is not None and not taken.is_dir():
            raise dataset_error(
                str(root),
                f"{taken} 不是資料夾",
                f"{taken} is not a folder",
                f"改用不經過 {taken.name} 這個檔案的路徑",
                f"use a path that does not run through the file {taken.name}",
            )

    def save(self, folder: str | Path) -> MeasurementDataset:
        """寫入資料夾；已有資料集時拒絕覆寫（量測資料無法重來）/ write to a folder; an existing dataset is
        never overwritten, since measurements cannot be repeated.

        Raises:
            HardwareError: HW-E008。
        """
        root = Path(folder)
        self.check_target(root)
        files = self.files()
        for name, body in files.items():
            p = root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)
        return replace(self, sha256=_digest(files))

    @staticmethod
    def load(path: str | Path) -> MeasurementDataset:
        """讀取並檢查資料集 / read and check a dataset.

        Raises:
            HardwareError: HW-E008。
        """
        root = Path(path)
        files: dict[str, bytes] = {}

        def read(rel: str) -> bytes:
            p = (root / rel).resolve()
            if not p.is_relative_to(root.resolve()) or not p.is_file():
                raise dataset_error(
                    str(root),
                    f"找不到 '{rel}'（須在資料夾內）",
                    f"'{rel}' not found (must be inside the folder)",
                    f"把檔案放進 {root}，並在 manifest.json 以相對路徑引用",
                    f"put the file into {root} and refer to it by a relative path in manifest.json",
                )
            files[Path(rel).as_posix()] = p.read_bytes()
            return files[Path(rel).as_posix()]

        try:
            doc = json.loads(read("manifest.json").decode("utf-8-sig"))
        except ValueError as exc:
            raise dataset_error(
                "manifest.json",
                f"不是 JSON（{exc}）",
                f"is not JSON ({exc})",
                "修正訊息所指的行；資料集由 qcsope calibrate --save-data 寫出時不需手改",
                "fix the line named in the message; a dataset written by qcsope calibrate --save-data "
                "needs no hand edits",
            ) from exc
        if not isinstance(doc, Mapping) or str(doc.get("dataset_schema")) != DATASET_SCHEMA:
            raise dataset_error(
                "manifest.json",
                f'需要 dataset_schema "{DATASET_SCHEMA}"',
                f'needs dataset_schema "{DATASET_SCHEMA}"',
                f"目前為 {(doc if isinstance(doc, Mapping) else {}).get('dataset_schema')!r}；在最外層的 "
                f"{{…}} 加上 dataset_schema",
                f"got {(doc if isinstance(doc, Mapping) else {}).get('dataset_schema')!r}; put "
                "dataset_schema at the top level of the JSON object",
            )
        if doc.get("source") not in _SOURCES:
            raise dataset_error(
                "manifest.json",
                f"source 必須是 {_SOURCES} 之一",
                f"source must be one of {_SOURCES}",
                f"目前為 {doc.get('source')!r}；真實儀器的資料寫 hardware，模擬器的寫 simulation 或 mocklab",
                f"got {doc.get('source')!r}; data of real instruments are hardware, those of a simulator "
                "simulation or mocklab",
            )
        try:
            when = str(doc["recorded_at"])
            if _dt.datetime.fromisoformat(when.replace("Z", "+00:00")).tzinfo is None:
                raise ValueError("recorded_at needs a time zone")
            scans = tuple(_scan(e, read(str(e["file"]))) for e in doc.get("scans") or [])
            darks = tuple(
                DarkCounts(
                    str(d["routine"]),
                    str(d["target"]),
                    _positive(d["duration_s"], "duration_s"),
                    {str(k): _count(v) for k, v in d["counts"].items()},
                )
                for d in doc.get("darks") or []
            )
            metrology = _metrology(read(str(doc["metrology"]))) if doc.get("metrology") else ()
            out = MeasurementDataset(
                source=str(doc["source"]),
                device_id=str(doc["device_id"]),
                instance_id=str(doc["instance_id"]),
                recorded_at=when,
                scans=scans,
                darks=darks,
                metrology=metrology,
                design_hash=None if doc.get("design_hash") is None else str(doc["design_hash"]),
                lab={str(k): str(v) for k, v in (doc.get("lab") or {}).items()},
                sha256=_digest(files),
                preset=None if doc.get("preset") is None else str(doc["preset"]),
            )
        except HardwareError:
            raise
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise dataset_error(
                "manifest.json",
                f"欄位缺少或格式錯誤（{type(exc).__name__}: {exc}）",
                f"missing or malformed field ({type(exc).__name__}: {exc})",
                "訊息中的名稱是缺少或型別錯誤的鍵；對照 qcsope calibrate --save-data 寫出的 manifest.json",
                "the message names the missing or malformed key; compare with a manifest.json written by "
                "qcsope calibrate --save-data",
            ) from exc
        if not out.scans and not out.metrology:
            raise dataset_error(
                str(root),
                "沒有任何掃描或元件量測",
                "holds no scan and no metrology",
                "在 scans 或 metrology 至少列出一個檔案",
                "list at least one file under scans or metrology",
            )
        keys = [s.key for s in out.scans]
        twice = sorted({k for k in keys if keys.count(k) > 1})
        if twice:
            raise dataset_error(
                "manifest.json",
                f"重複的掃描 {twice}",
                f"duplicate scans {twice}",
                "每個流程與目標只留一個掃描；把重複量測的點合併到同一個檔案",
                "keep one scan per routine and target; merge repeated points into one file",
            )
        return out


def _digest(files: Mapping[str, bytes]) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        # 換行字元不影響內容，與資料包的雜湊一致 / line endings do not matter, as for the data packs
        body = files[name].replace(b"\r\n", b"\n")
        h.update(f"{name}\0{len(body)}\0".encode())
        h.update(body)
    return h.hexdigest()


def _csv(rows: Sequence[Sequence[str]]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    return buf.getvalue().encode("utf-8")


def _bits(n: int) -> list[tuple[bool, ...]]:
    return [tuple(bool((c >> j) & 1) for j in range(n)) for c in range(1 << n)]


def _scan_csv(s: Scan) -> bytes:
    controls = sorted({k for p in s.points for k in p.controls})
    patterns = _bits(len(s.detectors))
    head = ["shots", *controls, *("n:" + "".join(str(int(b)) for b in p) for p in patterns)]
    rows = [
        [str(p.shots), *(repr(float(p.controls[k])) for k in controls), *(str(p.cell(b)) for b in patterns)]
        for p in s.points
    ]
    return _csv([head, *rows])


def _count(v: Any) -> int:
    n = int(v)
    if n < 0 or n != float(v):
        raise ValueError(f"count {v!r} is not a non-negative integer")
    return n


def _positive(v: Any, what: str) -> float:
    x = float(v)
    if not math.isfinite(x) or x <= 0:
        raise ValueError(f"{what} must be positive")
    return x


def _table(body: bytes, name: str) -> list[tuple[int, dict[str, str]]]:
    """(行號, 資料列)；Excel 留下的空白列略過 / (line number, row); empty rows left by Excel are skipped."""
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    rows = [(reader.line_num, r) for r in reader if None in r or any((v or "").strip() for v in r.values())]
    if not rows or any(None in r or None in r.values() for _, r in rows):
        raise dataset_error(
            name,
            "沒有資料列，或欄位數不一致",
            "has no rows, or rows of unequal length",
            "每列的欄位數要與標題列相同；檢查多餘的逗號或漏掉的值",
            "give every row as many columns as the header; look for extra commas or missing values",
        )
    return rows


def _scan(entry: Mapping[str, Any], body: bytes) -> Scan:
    name = str(entry["file"])
    detectors = tuple(str(d) for d in entry["detectors"])
    points = []
    for i, row in _table(body, name):
        try:
            shots = _count(row["shots"])
            pats: dict[tuple[bool, ...], int] = {}
            controls: dict[str, float] = {}
            for col, raw in row.items():
                if col.startswith("n:"):
                    bits = col[2:]
                    if len(bits) != len(detectors) or set(bits) - {"0", "1"}:
                        raise ValueError(f"column '{col}' does not fit {len(detectors)} detectors")
                    pats[tuple(b == "1" for b in bits)] = _count(raw)
                elif col != "shots":
                    controls[col] = float(raw)
                    if not math.isfinite(controls[col]) or "." not in col:
                        raise ValueError(f"control '{col}' = {raw}")
            none = (False,) * len(detectors)
            rest = shots - sum(pats.values())
            pats.setdefault(none, rest)
            if shots <= 0 or rest < 0 or sum(pats.values()) != shots:
                raise ValueError("the pattern counts do not add up to shots")
        except (KeyError, ValueError) as exc:
            raise dataset_error(
                f"{name}:{i}",
                str(exc),
                str(exc),
                "需要整數的 shots、n:<位元> 欄（每個探測器一位，總和 ≤ shots）與 <元件>.<欄位> 控制量",
                "it needs integer shots, n:<bits> columns (one bit per detector, adding up to at most "
                "shots) and <component>.<field> controls",
            ) from exc
        points.append(Counts(detectors, shots, {k: v for k, v in pats.items() if v}, controls))
    window = _positive(entry.get("window_s", 2e-9), "window_s")
    sources = tuple(str(s) for s in entry["sources"])
    return Scan(str(entry["routine"]), str(entry["target"]), sources, detectors, window, tuple(points))


def _metrology(body: bytes) -> tuple[Metrology, ...]:
    out: list[Metrology] = []
    for i, row in _table(body, "metrology.csv"):
        try:
            if any(m.parameter == row["parameter"] for m in out):
                raise ValueError(f"{row['parameter']} 重複 / is given twice")
            value, sigma = float(row["value"]), float(row["uncertainty"])
            if not math.isfinite(value) or not math.isfinite(sigma) or sigma < 0:
                raise ValueError("value and uncertainty must be finite")
            out.append(
                Metrology(row["parameter"], value, sigma, row.get("unit") or None, row.get("method") or "")
            )
        except (KeyError, ValueError) as exc:
            raise dataset_error(
                f"metrology.csv:{i}",
                str(exc),
                str(exc),
                "每列一個不同的 parameter，value 與 uncertainty 為有限數字、uncertainty ≥ 0",
                "give each row another parameter, with finite numbers for value and an uncertainty ≥ 0",
            ) from exc
    return tuple(out)


# ---------------------------------------------------------------------------- recording and replay
class Recorder:
    """把校正流程量到的每一點錄成資料集 / records every point the calibration routines measure.

    用法 / usage::

        rec = Recorder(drivers)
        run_calibration(drivers, model, routines, session_factory=rec.session)
        rec.dataset(device, source="hardware", instance_id="chip_0042").save("data/run1")
    """

    def __init__(self, drivers: DriverSet) -> None:
        self.drivers = drivers
        self.scans: list[Scan] = []
        self.darks: list[DarkCounts] = []

    def session(self, routine: str, model: RealizedDevice) -> LabSession:
        """``run_calibration`` 的 ``session_factory`` / the ``session_factory`` of ``run_calibration``."""
        return _RecordingSession(self, routine, model, 2e-9)

    def dataset(self, device: Device, source: str, instance_id: str) -> MeasurementDataset:
        """目前錄到的資料 / the data recorded so far."""
        when = device.reference_time or _dt.datetime.now(_dt.UTC)
        ident = {str(k): str(v) for k, v in self.drivers.timing.identify().items()}
        return MeasurementDataset(
            source=source,
            device_id=device.id,
            instance_id=instance_id,
            recorded_at=when.astimezone(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            scans=tuple(self.scans),
            darks=tuple(self.darks),
            design_hash=device.design_hash(),
            lab=ident,
            preset=device.preset or "none",
        )


class _RecordingSession(LabSession):
    def __init__(self, rec: Recorder, routine: str, model: RealizedDevice, window_s: float) -> None:
        super().__init__(rec.drivers, model, window_s)
        self._rec = rec
        self._routine = routine

    def scan(
        self,
        target: str,
        sources: Sequence[str],
        detectors: Sequence[str],
        points: Sequence[Mapping[str, float]],
        shots: int,
    ) -> list[Counts]:
        out = super().scan(target, sources, detectors, points, shots)
        self._rec.scans.append(
            Scan(self._routine, target, tuple(sources), tuple(detectors), self.window_s, tuple(out))
        )
        return out

    def dark_scan(self, detectors: Sequence[str], duration_s: float) -> tuple[dict[str, int], float]:
        counts, seconds = super().dark_scan(detectors, duration_s)
        self._rec.darks.append(DarkCounts(self._routine, ",".join(detectors), seconds, counts))
        return counts, seconds

    def derive(self, model: RealizedDevice | None = None, window_s: float | None = None) -> LabSession:
        return self._share(
            _RecordingSession(self._rec, self._routine, model or self.model, window_s or self.window_s)
        )


class ReplaySession(LabSession):
    """以資料集回答量測請求；沒有儀器 / answers measurement requests from a dataset; no instruments.

    Args:
        data: 資料集 / the dataset.
        routine: 執行中的流程 / the running routine.
        used: 記下用過的掃描 / collects the scans that were used.
    """

    def __init__(
        self,
        data: MeasurementDataset,
        drivers: DriverSet,
        routine: str,
        model: RealizedDevice,
        used: set[str],
        window_s: float = 2e-9,
    ) -> None:
        super().__init__(drivers, model, window_s)
        self._data = data
        self._routine = routine
        self._used = used

    def available(self, target: str) -> bool:
        found = self._data.find(self._routine, target)
        if found is not None:
            self.window_s = found.window_s
        return found is not None

    def scan(
        self,
        target: str,
        sources: Sequence[str],
        detectors: Sequence[str],
        points: Sequence[Mapping[str, float]],
        shots: int,
    ) -> list[Counts]:
        found = self._data.find(self._routine, target)
        key = f"{self._routine}:{target}"
        if found is None:
            raise dataset_error(
                key,
                "資料集沒有這個掃描",
                "the dataset has no such scan",
                f"以 qcsope calibrate --save-data 量測 {self._routine}，或在 --routines 中去掉它",
                f"measure {self._routine} with qcsope calibrate --save-data, or leave it out of --routines",
            )
        if set(found.sources) != set(sources) or found.detectors != tuple(detectors):
            raise dataset_error(
                key,
                f"需要光源 {list(sources)} 與探測器 {list(detectors)}（依此順序）",
                f"needs sources {list(sources)} and detectors {list(detectors)} (in this order)",
                f"資料集為 {list(found.sources)} 與 {list(found.detectors)}；以目前的裝置重新量測，或改正 "
                "manifest.json 的順序",
                f"the dataset has {list(found.sources)} and {list(found.detectors)}; measure again with "
                "this device, or correct the order in manifest.json",
            )
        need = {k for p in points for k in p}
        lacking = sorted(need - set.intersection(*(set(p.controls) for p in found.points)))
        if lacking:
            raise dataset_error(
                key,
                f"缺少控制量欄位 {lacking}",
                f"lacks the control columns {lacking}",
                "在掃描的 CSV 為每個控制量加一欄，單位為 SI",
                "add one column per control to the CSV of the scan, in SI units",
            )
        self._used.add(key)
        return list(found.points)

    def dark_scan(self, detectors: Sequence[str], duration_s: float) -> tuple[dict[str, int], float]:
        for d in self._data.darks:
            if d.routine == self._routine and set(detectors) <= set(d.counts):
                return {k: d.counts[k] for k in detectors}, d.duration_s
        raise dataset_error(
            f"{self._routine}:{','.join(detectors)}",
            "缺少暗計數（darks）",
            "lacks dark counts (darks)",
            "關閉光源量測一次，在 manifest.json 的 darks 記錄計數與 duration_s",
            "measure once with the sources off and record the counts and duration_s under darks in "
            "manifest.json",
        )

    def restore(self) -> None:
        self._touched.clear()

    def derive(self, model: RealizedDevice | None = None, window_s: float | None = None) -> LabSession:
        # 視窗由資料決定，不由流程的預設值決定 / the window comes from the data, not from a routine default
        del window_s
        return ReplaySession(
            self._data, self.drivers, self._routine, model or self.model, self._used, self.window_s
        )


SessionFactory = Callable[[str, RealizedDevice], LabSession]
