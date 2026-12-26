"""內建的零件匯入器（entry point ``qcsope.part_importers``，spec §12.6.2 規則 3）：CSV 與 JSON。

Built-in part importers (entry point ``qcsope.part_importers``, spec §12.6.2 rule 3): CSV and JSON.

CSV 每列一個規格；空白列略過，同一零件的同一規格不可出現兩次 / one spec per CSV row; empty rows are skipped
and a spec may appear only once per part::

    manufacturer,part_number,revision,date,profile,lifecycle,spec,min,typ,max,unit
    Acme,X-1,C,2027-01-15,snspd/1.0,active,system_efficiency,0.88,0.92,,
    Acme,X-1,C,2027-01-15,snspd/1.0,active,dark_count_rate,,10,100,Hz
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from qcsope.errors import HardwareError

__all__ = ["import_csv", "import_json"]

_COLUMNS = ("manufacturer", "part_number", "revision", "profile", "spec")


def import_csv(path: Path) -> Iterable[Mapping[str, Any]]:
    """Raises: HardwareError (HW-E006) 缺少欄位或數字無法解析 / missing columns or bad numbers."""
    parts: dict[tuple[str, str, str], dict[str, Any]] = {}
    about: dict[tuple[str, str, str], dict[str, str]] = {}  # 整個零件的欄位 / columns about the whole part
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = csv.DictReader(fh)
        missing = [c for c in _COLUMNS if c not in (rows.fieldnames or ())]
        if missing:
            raise HardwareError(
                "HW-E006",
                f"{path} 缺少欄位 {missing}",
                f"{path} lacks columns {missing}",
                f"標題列需要：{', '.join(_COLUMNS)}（大小寫與底線相同）",
                f"the header row needs {', '.join(_COLUMNS)}, spelled exactly like this",
            )
        for row in rows:
            n = rows.line_num
            if not any((v or "").strip() for v in row.values() if not isinstance(v, list)):
                continue  # Excel 常留下空白列 / Excel often leaves empty rows behind
            blank = [c for c in _COLUMNS if not (row[c] or "").strip()]
            if blank:
                raise HardwareError(
                    "HW-E006",
                    f"{path} 第 {n} 列缺少 {blank}",
                    f"{path} row {n} lacks {blank}",
                    f"每一列都要填 {', '.join(_COLUMNS)}，即使與上一列相同",
                    f"fill in {', '.join(_COLUMNS)} on every row, even where they repeat the row above",
                )
            key = (row["manufacturer"], row["part_number"], row["revision"])
            said = about.setdefault(key, {})
            for col in ("profile", "date", "lifecycle"):  # 空白表示沒有重寫一次 / blank: not repeated here
                text = (row.get(col) or "").strip()
                if text and said.setdefault(col, text) != text:
                    raise HardwareError(
                        "HW-E006",
                        f"{path} 第 {n} 列：{key[0]}:{key[1]}@{key[2]} 的 {col} 是 {text!r}，前面的列是 {said[col]!r}",
                        f"{path} row {n}: {col} of {key[0]}:{key[1]}@{key[2]} is {text!r}, but {said[col]!r} in "
                        "an earlier row",
                        "同一零件的每一列須相同，或只寫一次、其餘留空",
                        "it has to be the same in every row of a part, or given once and left blank elsewhere",
                    )
            doc = parts.setdefault(
                key,
                {
                    "part_schema": "1.0",
                    "manufacturer": key[0],
                    "part_number": key[1],
                    "specs": {},
                },
            )
            doc["datasheet"] = {"revision": key[2], "date": said.get("date", "")}
            doc["lifecycle"] = said.get("lifecycle", "active")
            doc["profile"] = said["profile"]
            spec: dict[str, Any] = {}
            for col in ("min", "typ", "max"):
                text = (row.get(col) or "").strip()
                if not text:
                    continue
                try:
                    spec[col] = float(text)
                except ValueError:
                    if col != "typ":
                        raise HardwareError(
                            "HW-E006",
                            f"{path} 第 {n} 列的 {col} 不是數字：{text!r}",
                            f"{path} row {n}: {col} is not a number: {text!r}",
                            "只寫數字，小數點用 '.'；資料表寫「< 100」時把 100 填在 max 欄",
                            "write a bare number with '.' as the decimal point; for a datasheet's '< 100' "
                            "put 100 into the max column",
                        ) from None
                    spec[col] = {"true": True, "false": False}.get(text.lower(), text)
            if (row.get("unit") or "").strip():
                spec["unit"] = row["unit"].strip()
            if row["spec"] in doc["specs"]:
                raise HardwareError(
                    "HW-E006",
                    f"{path} 第 {n} 列：{key[0]}:{key[1]}@{key[2]} 的 {row['spec']} 重複",
                    f"{path} row {n}: {row['spec']} of {key[0]}:{key[1]}@{key[2]} is given twice",
                    "每個規格只留一列，min、typ、max 寫在同一列",
                    "keep one row per spec, with min, typ and max in the same row",
                )
            doc["specs"][row["spec"]] = spec
    return list(parts.values())


def import_json(path: Path) -> Iterable[Mapping[str, Any]]:
    """與 ``.part.yaml`` 相同結構的 JSON：一個物件或物件清單 / JSON with the ``.part.yaml`` structure:
    one object or a list.

    Raises:
        HardwareError: HW-E006，不是 JSON / not JSON.
    """
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise HardwareError(
            "HW-E006",
            f"{path} 不是 JSON：{exc}",
            f"{path} is not JSON: {exc}",
            "修正訊息所指的行與欄；JSON 的文字用雙引號，最後一項之後沒有逗號",
            "fix the line and column named in the message; JSON text needs double quotes, and no comma "
            "follows the last item",
        ) from exc
    return doc if isinstance(doc, list) else [doc]
