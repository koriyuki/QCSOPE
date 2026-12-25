"""校正結果集合與 calibration overlay（spec §6.3、§12.5）/ calibration sets and overlays.

``CalibrationSet.to_overlay(model)`` 產生 calibration overlay（每個值都有 uncertainty、calibrated_at、
routine，spec §6.3 規則 3）；``to_yaml`` 寫成 ``*.cal.yaml``，可加入 QHDL 的 ``overlays`` 清單。
``CalibrationSet.to_overlay(model)`` produces a calibration overlay (each value with uncertainty,
calibrated_at and routine, spec §6.3 rule 3); ``to_yaml`` writes a ``*.cal.yaml`` usable in a QHDL
``overlays`` list.
"""

from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

import yaml

from qcsope.backends.drivers import DriverSet, add_warnings, restored_on_failure
from qcsope.calibration.fitting import FitError
from qcsope.calibration.routines import ROUTINES, Parameter, RoutineResult
from qcsope.calibration.session import LabSession
from qcsope.hardware import RealizedDevice
from qcsope.hardware.overlays import Overlay
from qcsope.hardware.thermal import CrosstalkLink

__all__ = ["DEFAULT_ORDER", "CalibrationSet", "overlay_from_entries", "routine_names", "run_calibration"]

DEFAULT_ORDER = (
    "mzi_fringe",
    "thermal_crosstalk",
    "eo_vpi",
    "source_tuning",
    "hom_dip",
    "waveplate_offset",
    "detector_efficiency",
)


def _stamp(model: RealizedDevice) -> str:
    when = model.device.reference_time or _dt.datetime.now(_dt.UTC)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _raw_entries(
    entries: Mapping[str, Parameter], routine_of: Mapping[str, str], stamp: str
) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for path, p in sorted(entries.items()):
        e: dict[str, Any] = {"value": float(p.value), "uncertainty": float(p.sigma)}
        if p.unit:
            e["unit"] = p.unit
        e["calibrated_at"] = stamp
        e["routine"] = routine_of.get(path, "calibration")
        raw[path] = e
    return raw


def overlay_from_entries(
    model: RealizedDevice,
    entries: Mapping[str, Parameter],
    thermal: Sequence[CrosstalkLink],
    routine: str | Mapping[str, str],
    source: str = "<calibration>",
) -> Overlay:
    """由參數建立 calibration overlay / build a calibration overlay from parameters."""
    routine_of = routine if isinstance(routine, Mapping) else dict.fromkeys(entries, routine)
    extra = {"thermal": {"crosstalk": [ln.to_json() for ln in thermal]}} if thermal else {}
    return Overlay(
        layer="calibration",
        entries=_raw_entries(entries, routine_of, _stamp(model)),
        design_hash=model.device.design_hash(),
        applies_to_instance=None,
        source=source,
        extra=extra,
    )


@dataclass(frozen=True, slots=True)
class CalibrationSet:
    """一組校正結果 / a set of calibration results.

    Attributes:
        results: 各流程結果（依執行順序）/ results in execution order.
        skipped: 沒有適用對象的流程 / routines with no applicable target.
        instruments: 量測期間讀回值與要求值不符的控制量，每個一則 / the controls whose read-back differed from
            the request during the measurements, one line each.
    """

    results: tuple[RoutineResult, ...] = ()
    skipped: tuple[str, ...] = ()
    instruments: tuple[str, ...] = ()

    def entries(self) -> dict[str, Parameter]:
        """合併後的 overlay 項目（後執行者覆蓋）/ merged overlay entries (later wins)."""
        out: dict[str, Parameter] = {}
        for r in self.results:
            out.update(r.entries)
        return out

    def undetermined(self) -> dict[str, Parameter]:
        """資料決定不了、所以沒有寫入的項目 / entries the data did not determine, so they are not written."""
        done = self.entries()
        return {k: p for r in self.results for k, p in r.undetermined.items() if k not in done}

    def warnings(self) -> tuple[str, ...]:
        """使用結果前要知道的事 / what to know before using the results."""
        open_ = [undetermined_text(k, p) for k, p in self.undetermined().items()]
        if not open_:
            return self.instruments
        text = f"資料無法決定，沒有寫入 / not determined by the data, not written: {', '.join(open_)}"
        return (*self.instruments, text)

    def thermal(self) -> tuple[CrosstalkLink, ...]:
        merged = {(ln.heater, ln.target): ln for r in self.results for ln in r.thermal}
        return tuple(merged[k] for k in sorted(merged))

    def result(self, routine: str, target: str | None = None) -> RoutineResult:
        """取得某流程（與對象）的結果 / the result of a routine (and target)."""
        for r in self.results:
            if r.routine == routine and (target is None or r.target == target):
                return r
        raise KeyError(f"{routine}:{target}")

    @property
    def shots(self) -> int:
        return sum(r.shots for r in self.results)

    def to_overlay(self, model: RealizedDevice, source: str = "<calibration>") -> Overlay:
        """calibration overlay / the calibration overlay."""
        routine_of = {path: r.routine for r in self.results for path in r.entries}
        return overlay_from_entries(model, self.entries(), self.thermal(), routine_of, source)

    def to_yaml(self, model: RealizedDevice, path: str | Path, instance_id: str | None = None) -> Path:
        """寫成 ``*.cal.yaml`` / write a ``*.cal.yaml`` file."""
        ov = self.to_overlay(model, str(path))
        applies: dict[str, str] = {"design_hash": model.device.design_hash()}
        if instance_id is not None:
            applies["instance_id"] = instance_id
        doc: dict[str, Any] = {"layer": "calibration", "applies_to": applies, "entries": dict(ov.entries)}
        if ov.extra.get("thermal"):
            doc["thermal"] = ov.extra["thermal"]
        p = Path(path)
        p.write_text(
            "# 由 qcsope.calibration 產生 / generated by qcsope.calibration\n"
            + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return p


#: 角度欄位 → 均勻分布在整個範圍時的標準差（範圍 / √12）；σ 達到它時，資料對這個角度一無所知
#: angle fields → the standard deviation of an angle spread evenly over its whole range (range / √12); once σ
#: reaches it, the data say nothing about the angle
_FLAT_RAD = {
    "offset": 2.0 * math.pi / math.sqrt(12.0),
    "retardance": 2.0 * math.pi / math.sqrt(12.0),
    "coupling_angle": 0.5 * math.pi / math.sqrt(12.0),
}
#: 必為正的欄位；σ 不小於值本身時，連大小的量級都沒有量到 / positive fields: with σ no smaller than the value,
#: not even its magnitude has been measured
_POSITIVE = frozenset({"power_per_pi", "v_pi", "system_efficiency"})
#: 決定控制量的欄位；決定不了時整個流程不能用 / the fields that set the controls: without them the routine failed
_ESSENTIAL = frozenset({"offset", "power_per_pi", "v_pi"})


def _is_determined(path: str, p: Parameter) -> bool:
    leaf = path.rsplit(".", 1)[-1]
    limit = abs(p.value) if leaf in _POSITIVE else math.inf
    if p.unit == "rad":
        limit = _FLAT_RAD.get(leaf, math.inf)
    return math.isfinite(p.value) and p.sigma < limit


def _determined(result: RoutineResult) -> RoutineResult:
    """擬合收斂不代表資料決定了參數（例如沒有任何點擊，或模型不知道有多少光到達元件）。決定不了的項目移到
    ``undetermined``，不寫入校正。
    A fit that converged has not always determined its parameters (no clicks at all, or a model that does not
    know how much light reaches the component). Entries the data leave open move to ``undetermined`` and never
    enter a calibration.

    Raises:
        FitError: CAL-E001，決定不了的是控制量所需的參數，或沒有任何參數可用 / the open parameter is one the
            controls depend on, or nothing is left.
    """
    weak = {path: p for path, p in result.entries.items() if not _is_determined(path, p)}
    if not weak:
        return result
    kept = {path: p for path, p in result.entries.items() if path not in weak}
    if not kept or any(path.rsplit(".", 1)[-1] in _ESSENTIAL for path in weak):
        names = [undetermined_text(path, p) for path, p in weak.items()]
        raise FitError(
            "CAL-E001",
            f"{result.routine} {result.target}：資料無法決定 {'、'.join(names)}",
            f"{result.routine} {result.target}: the data do not determine {', '.join(names)}",
            hint_zh="確認光有到達探測器，再增加 shots 或掃描點",
            hint_en="check that light reaches the detectors, then use more shots or scan points",
        )
    return replace(result, entries=kept, undetermined=weak)


def undetermined_text(path: str, p: Parameter) -> str:
    """例如 / for example ``det_a0.system_efficiency = 1 ± 94``。"""
    return f"{path} = {p.value:.3g} ± {p.sigma:.2g} {p.unit or ''}".rstrip()


def routine_names(routines: Sequence[str] | Literal["all"]) -> tuple[str, ...]:
    """要執行的流程，``"all"`` 展開為 :data:`DEFAULT_ORDER` / the routines to run, ``"all"`` expanded.

    Raises:
        CalibrationError: CAL-E002，沒有任何流程或有未知的流程 / no routine at all, or an unknown one.
    """
    from qcsope.calibration.routines import CalibrationError

    names = DEFAULT_ORDER if routines == "all" else tuple(routines)
    unknown = [n for n in names if n not in ROUTINES]
    if unknown or not names:
        raise CalibrationError(
            "CAL-E002",
            f"未知的校正流程 {unknown}" if names else "沒有指定任何校正流程",
            f"unknown calibration routines {unknown}" if names else "no calibration routine was given",
            f"可用：{', '.join(ROUTINES)}；或以 routines='all' 執行預設的順序",
            f"available: {', '.join(ROUTINES)}; or run the default order with routines='all'",
        )
    return names


def run_calibration(
    drivers: DriverSet,
    model: RealizedDevice,
    routines: Sequence[str] | Literal["all"] = "all",
    *,
    seed: int = 0,
    options: Mapping[str, Mapping[str, Any]] | None = None,
    session_factory: Callable[[str, RealizedDevice], LabSession] | None = None,
    **common: Any,
) -> CalibrationSet:
    """依序執行校正流程；每個流程的結果立即進入模型，供後續流程使用。
    Run routines in order; each routine's results enter the model at once for the following ones.

    Args:
        drivers: 實驗室驅動 / lab drivers.
        model: 控制系統的模型 / the control system's model.
        routines: 流程名稱或 ``"all"`` / routine names or ``"all"``.
        options: 流程名稱 → 該流程的關鍵字參數 / per-routine keyword arguments.
        session_factory: (流程, 模型) → 工作階段；預設為 ``drivers`` 上的 :class:`LabSession`。錄製與離線
            資料由此接入 / (routine, model) → session; by default a :class:`LabSession` on ``drivers``.
            Recording and recorded data plug in here.
        common: 傳給每個流程的關鍵字參數（例如 ``shots``）/ keyword arguments for every routine.
    Raises:
        FitError: CAL-E001，擬合失敗，或資料決定不了控制量所需的參數 / a fit failed, or the data do not
            determine a parameter the controls depend on.
        CalibrationError: CAL-E002，沒有任何流程或有未知的流程 / no routine at all, or an unknown one.
    """
    from qcsope.calibration.routines import CalibrationError

    names = list(DEFAULT_ORDER) if routines == "all" else list(routines)
    unknown = [n for n in names if n not in ROUTINES]
    if unknown:
        raise CalibrationError(
            "CAL-E002",
            f"未知的校正流程 {unknown}",
            f"unknown calibration routines {unknown}",
            f"可用：{', '.join(ROUTINES)}；或以 routines='all' 執行預設的順序",
            f"available: {', '.join(ROUTINES)}; or run the default order with routines='all'",
        )
    results: list[RoutineResult] = []
    skipped: list[str] = []
    current = model
    start = drivers.mark()
    for name in names:
        session = LabSession(drivers, current) if session_factory is None else session_factory(name, current)
        kw = {**common, **dict((options or {}).get(name, {}))}
        try:
            with restored_on_failure(session):
                res = [_determined(r) for r in ROUTINES[name](session, seed=seed, **kw)]
        except BaseException as exc:
            # 儀器沒有照要求設定，可能就是失敗的原因 / an instrument that did not do as told may be the cause
            add_warnings(exc, drivers.warnings(start))
            raise
        session.restore()
        if not res:
            skipped.append(name)
            continue
        results.extend(res)
        ov = overlay_from_entries(
            current,
            {k: v for r in res for k, v in r.entries.items()},
            tuple(ln for r in res for ln in r.thermal),
            name,
        )
        current = current.with_calibration(ov, current.device.reference_time)
    return CalibrationSet(tuple(results), tuple(skipped), drivers.warnings(start))
