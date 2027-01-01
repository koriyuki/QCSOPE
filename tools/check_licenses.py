"""相依套件授權檢查（spec §23.2）/ licence check of the dependencies (spec §23.2).

從 ``qcsope`` 的核心相依套件（以及 ``--extra`` 指定的 extras）出發，走訪**已安裝**的所有直接與傳遞相依套件，讀取
授權 metadata；出現 GPL、AGPL、LGPL 或非商用（CC BY-NC）授權，或讀不到授權時以狀態碼 1 結束。

Starts from the core dependencies of ``qcsope`` (plus the extras named with ``--extra``), walks every installed
direct and transitive dependency and reads its licence metadata; GPL, AGPL, LGPL or non-commercial (CC BY-NC)
licences, and packages without any licence metadata, end with status 1.

用法 Usage: python tools/check_licenses.py [--extra dashboard --extra dev]
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from email.message import Message
from importlib import metadata
from typing import cast

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

#: 不得進入核心或預設 extras 的授權 / licences that may not enter the core or the default extras
_FORBIDDEN = re.compile(
    r"\b[AL]?GPL|GNU (?:Affero |Lesser |Library )?General Public|\bCC[ -]BY-NC", re.IGNORECASE
)
#: metadata 沒有寫清楚、已對照原始碼授權檔確認的套件 / packages whose metadata says nothing, checked by hand
#: against the licence file of the source
REVIEWED: Mapping[str, str] = {}


@dataclass(frozen=True, slots=True)
class Finding:
    """一個套件的授權 / one package's licence."""

    name: str
    version: str
    licence: str
    ok: bool


def licence_of(meta: Message) -> str:
    """授權字串：SPDX ``License-Expression`` 優先，其次分類器，最後是 ``License`` 的第一個非空行。有些套件把
    整份授權全文（含隨附函式庫的說明）放進 ``License``，只看第一行才不會誤判。

    The licence: the SPDX ``License-Expression``, else the classifiers, else the first non-empty line of
    ``License``. Some packages put the whole licence text, with notes on bundled libraries, into ``License``;
    only its first line names the package's own licence."""
    spdx = meta.get("License-Expression")
    if spdx:
        return str(spdx)
    found = [
        str(c).split("::")[-1].strip()
        for c in (meta.get_all("Classifier") or [])
        if str(c).startswith("License ::") and str(c).strip() != "License :: OSI Approved"
    ]
    if found:
        return "; ".join(found)
    lines = [x.strip() for x in str(meta.get("License") or "").splitlines() if x.strip()]
    return lines[0] if lines else ""


def _alternatives(expression: str) -> list[str]:
    """``A OR B`` 可任選其一 / with ``A OR B`` either licence may be chosen."""
    return re.split(r"\s+OR\s+", expression)


def allowed(licence: str) -> bool:
    """有授權，且至少一個可選的授權不在禁止清單 / named, and at least one alternative is permitted."""
    return bool(licence) and any(not _FORBIDDEN.search(x) for x in _alternatives(licence))


def walk(root: str, extras: Iterable[str]) -> list[str]:
    """所有已安裝的相依套件（不含 ``root``）/ every installed dependency, without ``root``."""
    seen: set[tuple[str, str]] = set()
    names: dict[str, None] = {}
    todo = [(root, e) for e in ("", *extras)]
    while todo:
        name, extra = todo.pop()
        key = (canonicalize_name(name), extra)
        if key in seen:
            continue
        seen.add(key)
        try:
            requires = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            if extra or canonicalize_name(name) == canonicalize_name(root):
                raise
            print(f"? {name}: 未安裝，略過 / not installed, skipped")
            continue
        if canonicalize_name(name) != canonicalize_name(root):
            names[canonicalize_name(name)] = None
        for text in requires:
            req = Requirement(text)
            if req.marker is None or req.marker.evaluate({"extra": extra}):
                todo += [(req.name, e) for e in ("", *req.extras)]
    return sorted(names)


def check(root: str = "qcsope", extras: Iterable[str] = ()) -> list[Finding]:
    out = []
    for name in walk(root, extras):
        dist = metadata.distribution(name)
        lic = licence_of(cast(Message, dist.metadata)) or REVIEWED.get(name, "")
        out.append(Finding(name, dist.version, lic, allowed(lic)))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--extra", action="append", default=[], help="也檢查此 extra / also check this extra")
    a = ap.parse_args(argv)
    found = check(extras=a.extra)
    for f in found:
        print(f"{'✓' if f.ok else '✗'} {f.name} {f.version}: {f.licence[:100] or '(no licence metadata)'}")
    bad = [f.name for f in found if not f.ok]
    if bad:
        print(
            f"✗ 授權不允許或無法確認 / licence not allowed or unknown (spec §23.2): {', '.join(bad)}",
            file=sys.stderr,
        )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
