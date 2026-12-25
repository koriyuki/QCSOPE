"""AC-15.4：共用介面不得含光子專屬欄位的 lint 規則。

AC-15.4 lint rule: the shared interfaces carry no photonic-only fields.

檢查 §6.5 ``PhysicalComponent`` 與 §12.1 ``QuantumBackend``（含 ``BackendCapabilities``、``Job``）的
公開名稱：類別屬性、方法、參數與型別註記中的識別字。任何一個含光子專屬詞（fusion、dual_rail、
herald、photon、polarization、mzi、waveguide、snspd、fock 等）即失敗。
Checks the public names of the shared interfaces (class attributes, methods, parameters and the
identifiers in their annotations); any photonic-only term fails.

用法 / usage: ``python tools/lint_shared_interfaces.py``（失敗時結束碼 1 / exit code 1 on failure）。
"""

from __future__ import annotations

import ast
import io
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: (檔案, 類別) / (file, class) of the shared interfaces
SHARED: tuple[tuple[str, str], ...] = (
    ("qcsope/physics/base.py", "PhysicalComponent"),
    ("qcsope/backends/base.py", "QuantumBackend"),
    ("qcsope/backends/base.py", "BackendCapabilities"),
    ("qcsope/backends/base.py", "Job"),
)

#: 光子專屬詞（以 snake_case／CamelCase 的字詞邊界比對）/ photonic-only terms (word-boundary match)
PHOTONIC_TERMS: tuple[str, ...] = (
    "fusion",
    "fusions",
    "dual_rail",
    "rail",
    "rails",
    "herald",
    "heralded",
    "heralding",
    "photon",
    "photons",
    "photonic",
    "polarization",
    "polarisation",
    "mzi",
    "waveguide",
    "waveguides",
    "snspd",
    "spad",
    "fock",
    "interferometer",
    "beamsplitter",
    "beam_splitter",
    "mode_transfer",
)


def _words(name: str) -> list[str]:
    """識別字拆成小寫字詞 / split an identifier into lower-case words."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name)
    return [w for w in spaced.lower().split("_") if w]


def offending_terms(name: str) -> list[str]:
    """名稱中出現的光子專屬詞 / photonic terms appearing in a name."""
    words = _words(name)
    joined = "_".join(words)
    hits = []
    for term in PHOTONIC_TERMS:
        if "_" in term:
            if re.search(rf"(^|_){re.escape(term)}(_|$)", joined):
                hits.append(term)
        elif term in words:
            hits.append(term)
    return hits


def _annotation_names(node: ast.AST | None) -> Iterator[str]:
    if node is None:
        return
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            yield sub.id
        elif isinstance(sub, ast.Attribute):
            yield sub.attr
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            yield from re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sub.value)


def interface_names(cls: ast.ClassDef) -> Iterator[tuple[int, str, str]]:
    """類別的公開名稱 (行號, 種類, 名稱) / public names of a class (line, kind, name)."""
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            yield node.lineno, "attribute", node.target.id
            for n in _annotation_names(node.annotation):
                yield node.lineno, "annotation", n
        elif isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name):
                    yield node.lineno, "attribute", t.id
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name.startswith("_") and node.name != "__init__":
                continue
            yield node.lineno, "method", node.name
            args = node.args
            for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg):
                if a is None or a.arg in ("self", "cls"):
                    continue
                yield node.lineno, "parameter", a.arg
                for n in _annotation_names(a.annotation):
                    yield node.lineno, "annotation", n
            for n in _annotation_names(node.returns):
                yield node.lineno, "annotation", n


def check_source(source: str, class_name: str, filename: str = "<source>") -> list[str]:
    """檢查一段原始碼中的一個類別 / check one class of a source text."""
    tree = ast.parse(source, filename=filename)
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == class_name]
    if not classes:
        return [f"{filename}: class {class_name} not found / 找不到類別"]
    out = []
    for line, kind, name in interface_names(classes[0]):
        for term in offending_terms(name):
            out.append(f"{filename}:{line}: {class_name} {kind} '{name}' contains photonic term '{term}'")
    return out


def check(shared: Iterable[tuple[str, str]] = SHARED, root: Path = ROOT) -> list[str]:
    """檢查全部共用介面 / check every shared interface."""
    out: list[str] = []
    for rel, cls in shared:
        path = root / rel
        out.extend(check_source(path.read_text(encoding="utf-8"), cls, rel))
    return out


def main() -> int:
    # Windows 重導輸出用系統編碼：編不出的字元改為「?」/ redirected output on Windows uses the system encoding:
    # print "?" for characters it lacks
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    errors = check()
    for e in errors:
        print(e)
    if errors:
        print(f"AC-15.4: {len(errors)} photonic-only name(s) in shared interfaces / 共用介面含光子專屬名稱")
        return 1
    print("AC-15.4: shared interfaces are architecture-neutral / 共用介面與架構無關")
    return 0


if __name__ == "__main__":
    sys.exit(main())
