"""從 docstring 產生雙語 API 參考 ``docs/api.md``（AC-16.4）。

Generate the bilingual API reference ``docs/api.md`` from the (bilingual) docstrings (AC-16.4).

用法 / usage: ``python tools/gen_api_docs.py [--check]``；``--check`` 在檔案過期時回傳 1 / exits 1 when
the committed file is stale.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import pkgutil
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "api.md"

PACKAGES = (
    "qcsope.frontend",
    "qcsope.algorithms",
    "qcsope.backends",
    "qcsope.compiler",
    "qcsope.hardware",
    "qcsope.integration",
    "qcsope.integration.closed_loop",
    "qcsope.integration.dataset",
    "qcsope.integration.drift",
    "qcsope.integration.drivers",
    "qcsope.integration.history",
    "qcsope.integration.twin",
    "qcsope.physics",
    "qcsope.engines",
    "qcsope.channels",
    "qcsope.kernels",
    "qcsope.calibration",
    "qcsope.experiment",
    "qcsope.analysis",
    "qcsope.qec",
    "qcsope.logical",
    "qcsope.results",
    "qcsope.validation",
    "qcsope.provenance",
    "qcsope.testing",
    "qcsope.bench",
    "qcsope.errors",
    "qcsope.units",
    "qcsope.rng",
)

HEADER = """# QCSOPE API 參考 / API reference

> 本檔由 `python tools/gen_api_docs.py` 從原始碼的雙語 docstring 產生，請勿手動編輯。
> Generated from the bilingual docstrings by `python tools/gen_api_docs.py`; do not edit by hand.

**[中]** 每個公開套件列出其模組說明與 `__all__` 中的名稱（種類、簽名與 docstring 摘要）。完整說明請見
各物件的 docstring（`help(obj)`）與 `spec.md` 對應章節。

**[EN]** Each public package lists its module description and the names in its `__all__` (kind, signature
and docstring summary). See each object's docstring (`help(obj)`) and the matching `spec.md` section for
the full contract.

## 目錄 / Contents

"""


def _summary(obj: object) -> str:
    doc = inspect.getdoc(obj) or ""
    first = doc.strip().split("\n\n")[0].replace("\n", " ").strip()
    return first.replace("|", "\\|")


def _constant(obj: object) -> str:
    t = type(obj)
    if t.__module__.startswith("qcsope"):
        return f"`{t.__name__}` 實例 / instance — {_summary(t)}"
    if t.__module__ == "typing" or t.__name__ == "UnionType" or "typing" in repr(obj):
        return "型別別名 / type alias"
    return f"`{t.__name__}`"


def _intro(mod: ModuleType) -> str:
    doc = inspect.getdoc(mod) or ""
    paras = [p.replace("\n", " ").strip() for p in doc.strip().split("\n\n") if p.strip()]
    return "\n\n".join(paras[:2])


def _kind(obj: object) -> str:
    if inspect.isclass(obj):
        return "exception" if issubclass(obj, BaseException) else "class"
    if inspect.isfunction(obj) or inspect.isbuiltin(obj):
        return "function"
    if isinstance(obj, ModuleType):
        return "module"
    return "constant"


def _signature(name: str, obj: object) -> str:
    if not (inspect.isfunction(obj) or inspect.isclass(obj)):
        return f"`{name}`"
    try:
        sig = str(inspect.signature(obj))
    except (TypeError, ValueError):
        return f"`{name}`"
    if len(sig) > 90:
        sig = "(…)"
    return f"`{name}{sig}`".replace("|", "\\|")


def _names(mod: ModuleType) -> list[str]:
    names = getattr(mod, "__all__", None)
    if names is not None:
        return list(names)
    return sorted(
        n
        for n, v in vars(mod).items()
        if not n.startswith("_") and getattr(v, "__module__", "") == mod.__name__
    )


def render() -> str:
    parts = [HEADER]
    parts += [f"- [`{p}`](#{p.replace('.', '')})\n" for p in PACKAGES]
    for pkg in PACKAGES:
        mod = importlib.import_module(pkg)
        parts.append(f"\n## `{pkg}`\n\n{_intro(mod)}\n\n")
        names = _names(mod)
        if names:
            parts.append("| 名稱 / name | 種類 / kind | 摘要 / summary |\n|---|---|---|\n")
            for n in names:
                obj = getattr(mod, n)
                kind = _kind(obj)
                summ = _summary(obj) if kind != "constant" else _constant(obj)
                parts.append(f"| {_signature(n, obj)} | {kind} | {summ} |\n")
        if hasattr(mod, "__path__"):
            subs = sorted(m.name for m in pkgutil.iter_modules(mod.__path__) if not m.name.startswith("_"))
            if subs:
                parts.append("\n子模組 / submodules:\n\n")
                for s in subs:
                    sub = importlib.import_module(f"{pkg}.{s}")
                    parts.append(f"- `{pkg}.{s}` — {_summary(sub)}\n")
    return "".join(parts)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    text = render()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if current != text:
            print("docs/api.md is stale; run python tools/gen_api_docs.py / 請重新產生", file=sys.stderr)
            return 1
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
