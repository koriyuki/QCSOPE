"""R2-A-12：每個有代碼的錯誤與診斷都附中英修正建議（spec §19.1 要求 2）。

R2-A-12: every coded error and diagnostic carries a fix hint in both languages (spec §19.1, requirement 2).

靜態檢查：找出所有具 ``hint_zh``、``hint_en`` 參數的類別與函式（``QCSOPEError`` 及其子類別、``Diagnostic``、
``DiagnosticList.add``、各模組自己的輔助函式），每次呼叫都要給兩個非空的建議。輔助函式若不轉交建議，會在它自己的
呼叫處被抓到。
A static check: it finds every class and function with the parameters ``hint_zh`` and ``hint_en`` (``QCSOPEError``
and its subclasses, ``Diagnostic``, ``DiagnosticList.add``, the helpers of single modules); every call has to
give two hints that are not empty. A helper that does not pass hints on is caught at its own call.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HINTS = ("hint_zh", "hint_en")

#: 真的無法給建議的位置：``檔案::函式`` → 理由 / where a hint is truly impossible: ``file::function`` → reason
ALLOWED: dict[str, str] = {
    "qcsope/hardware/diagnostics.py::raise_if_errors": (
        "QHDLValidationError 只收診斷清單，訊息就是各診斷（各有自己的建議）/ it takes the list of diagnostics "
        "only; its message is made of them, and each carries its own hint"
    ),
}

#: 以純文字寫出的警告代碼；改用 ``coded_warning`` / a warning code written as plain text; use ``coded_warning``
_PLAIN_WARNING = re.compile(r"[A-Z]{2,6}-W\d{3}: ")


@dataclass(frozen=True)
class Builder:
    """產生錯誤或診斷的類別或函式的參數 / the parameters of a class or function that makes one."""

    params: tuple[str, ...]
    #: 有非空預設值的建議 / the hints with a default that is not empty
    defaults: frozenset[str] = frozenset()


@dataclass
class Module:
    """一個檔案的語法樹與它定義的名稱 / the syntax tree of a file and the names it defines."""

    tree: ast.Module
    #: 函式名稱 → 簽名；None = 沒有建議參數的同名函式 / function → signature; None = one without hints
    functions: dict[str, Builder | None] = field(default_factory=dict)
    #: 模組層級的 (中文, 英文) 常數 / module-level (zh, en) constants
    pairs: set[str] = field(default_factory=set)


def _text(node: ast.expr | None) -> bool:
    """這個建議不是空的（逐一檢查條件式的分支）/ the hint is not empty, in any branch of a conditional."""
    if node is None:
        return False
    if isinstance(node, ast.IfExp):
        return _text(node.body) and _text(node.orelse)
    if isinstance(node, ast.BoolOp):
        return _text(node.values[-1])
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(node.value.strip())
    return True


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> Builder | None:
    a = fn.args
    positional = [x.arg for x in (*a.posonlyargs, *a.args)]
    given = dict(zip(reversed(positional), reversed(a.defaults), strict=False))
    given |= {x.arg: d for x, d in zip(a.kwonlyargs, a.kw_defaults, strict=True) if d is not None}
    names = tuple(x for x in (*positional, *(k.arg for k in a.kwonlyargs)) if x not in ("self", "cls"))
    if not set(HINTS) <= set(names):
        return None
    return Builder(names, frozenset(h for h in HINTS if h in given and _text(given[h])))


def _class_signature(cls: ast.ClassDef) -> Builder | None:
    for m in cls.body:
        if isinstance(m, ast.FunctionDef) and m.name == "__init__":
            return _signature(m)
    fields = tuple(
        m.target.id for m in cls.body if isinstance(m, ast.AnnAssign) and isinstance(m.target, ast.Name)
    )
    return Builder(fields) if set(HINTS) <= set(fields) else None


class Project:
    """所有檔案的簽名與檢查 / the signatures of all files, and the check."""

    def __init__(self, sources: Mapping[str, str]) -> None:
        self.modules = {name: Module(ast.parse(text)) for name, text in sources.items()}
        self.classes: dict[str, Builder | None] = {}
        self.bases: dict[str, list[str]] = {}
        self.functions: dict[str, Builder] = {}
        self.methods: dict[str, Builder] = {}
        for mod in self.modules.values():
            self._collect(mod)

    def _collect(self, mod: Module) -> None:
        for stmt in mod.tree.body:
            if (
                isinstance(stmt, ast.Assign)
                and isinstance(stmt.value, ast.Tuple)
                and len(stmt.value.elts) == 2
                and all(_text(e) for e in stmt.value.elts)
            ):
                mod.pairs |= {t.id for t in stmt.targets if isinstance(t, ast.Name)}
        in_class: set[ast.AST] = set()
        for node in ast.walk(mod.tree):
            if isinstance(node, ast.ClassDef):
                in_class.update(node.body)
                self.bases[node.name] = [n for b in node.bases if (n := _name(b))]
                init = any(isinstance(m, ast.FunctionDef) and m.name == "__init__" for m in node.body)
                sig = _class_signature(node)
                if sig is not None or init:
                    self.classes[node.name] = sig
        for node in ast.walk(mod.tree):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name != "__init__":
                sig = _signature(node)
                if node in in_class:
                    if sig is not None:
                        self.methods[node.name] = sig
                else:
                    mod.functions.setdefault(node.name, sig)
                    if sig is not None and not node.name.startswith("_"):
                        self.functions[node.name] = sig

    def _class(self, name: str) -> Builder | None:
        if name in self.classes:
            return self.classes[name]
        for base in self.bases.get(name, ()):
            if (sig := self._class(base)) is not None:
                return sig
        return None

    def _is_error(self, name: str) -> bool:
        return name == "QCSOPEError" or any(self._is_error(b) for b in self.bases.get(name, ()))

    def builder(self, mod: Module, call: ast.Call) -> Builder | None:
        """這個呼叫產生錯誤或診斷時，被呼叫者的簽名 / the callee's signature if the call makes an error or
        diagnostic."""
        name = _name(call.func)
        if name is None:
            return None
        if isinstance(call.func, ast.Attribute) and name in self.methods:
            # set.add(x) 之類的同名方法只有一個引數 / methods of the same name, e.g. set.add(x), take one argument
            return self.methods[name] if len(call.args) + len(call.keywords) >= 3 else None
        if isinstance(call.func, ast.Name) and name in mod.functions:
            return mod.functions[name]
        if self._is_error(name) and self._class(name) is None:
            return Builder(())  # 自訂 __init__ 沒有建議 / an __init__ of its own without hints
        return self._class(name) or self.functions.get(name)

    def _starred(self, mod: Module, value: ast.expr) -> bool:
        """``*x`` 給的是一對建議：名稱含 hint，或是模組層級的 (中文, 英文) / ``*x`` is a pair of hints: a name
        with ``hint``, or a module-level (zh, en)."""
        if isinstance(value, ast.IfExp):
            return self._starred(mod, value.body) and self._starred(mod, value.orelse)
        if isinstance(value, ast.Call):
            return self._starred(mod, value.func)
        if isinstance(value, ast.Subscript):
            return self._starred(mod, value.value)
        if isinstance(value, ast.Tuple):
            return len(value.elts) == 2 and all(_text(e) for e in value.elts)
        name = _name(value)
        return name is not None and ("hint" in name.lower() or name in mod.pairs)

    def missing(self, mod: Module, call: ast.Call) -> list[str]:
        """這個呼叫沒有給的建議 / the hints this call does not give."""
        sig = self.builder(mod, call)
        if sig is None:
            return []
        if any(isinstance(a, ast.Starred) and self._starred(mod, a.value) for a in call.args):
            return []
        plain = [a for a in call.args if not isinstance(a, ast.Starred)]
        given = dict(zip(sig.params, plain, strict=False)) if len(plain) == len(call.args) else {}
        given |= {k.arg: k.value for k in call.keywords if k.arg}
        return [h for h in HINTS if not (_text(given[h]) if h in given else h in sig.defaults)]

    def problems(self) -> Iterator[tuple[str, str]]:
        """每個沒有建議的位置：(``檔案::函式``, 說明) / every place without a hint: (``file::function``, text)."""
        for name, mod in self.modules.items():
            for where, node in _walk(mod.tree):
                if isinstance(node, ast.Call) and (lacks := self.missing(mod, node)):
                    yield f"{name}::{where}", f"{name}:{node.lineno} {_name(node.func)}: {', '.join(lacks)}"
                elif (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and _PLAIN_WARNING.match(node.value)
                ):
                    yield f"{name}::{where}", f"{name}:{node.lineno} {node.value[:12]} → coded_warning()"


def _name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else None


def _walk(tree: ast.AST, where: str = "<module>") -> Iterator[tuple[str, ast.AST]]:
    """(所在函式, 節點)，不含 docstring / (enclosing function, node), without docstrings."""
    for child in ast.iter_child_nodes(tree):
        if isinstance(child, ast.Expr) and isinstance(child.value, ast.Constant):
            continue
        yield where, child
        inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else where
        yield from _walk(child, inner)


@cache
def _project() -> Project:
    files = [
        p
        for top in ("qcsope", "plugins", "tools")
        for p in sorted((ROOT / top).rglob("*.py"))
        if "tests" not in p.relative_to(ROOT).parts
    ]
    return Project({p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in files})


def test_r2_a_12_every_coded_error_and_diagnostic_has_a_hint() -> None:
    found = list(_project().problems())
    assert [text for where, text in found if where not in ALLOWED] == []
    # 不再需要的例外要刪掉 / an exception that is no longer needed must go
    assert set(ALLOWED) <= {where for where, _ in found}


def test_r2_a_12_the_check_sees_the_error_sites() -> None:
    """檢查真的認得各種寫法，不是因為什麼都沒找到才通過 / the check recognises every way of writing it and does not
    pass because it finds nothing."""
    pro = _project()
    calls = [
        (name, _name(n.func))
        for name, mod in pro.modules.items()
        for n in ast.walk(mod.tree)
        if isinstance(n, ast.Call) and pro.builder(mod, n) is not None
    ]
    assert len(calls) > 500
    kinds = {kind for _, kind in calls}
    assert {"CompileError", "CircuitError", "HardwareError", "Diagnostic", "QHDLUnitError"} <= kinds
    assert {"add", "err", "dataset_error", "coded_warning", "IdealLeakError"} <= kinds
    assert any(name.startswith("plugins/") for name, _ in calls)


_CLASSES = '''
class QCSOPEError(Exception):
    def __init__(self, code, message_zh, message_en, hint_zh="", hint_en=""): ...
class MyError(QCSOPEError):
    """no __init__"""
class ListError(QCSOPEError):
    def __init__(self, items): ...
class Diagnostic:
    code: str
    hint_zh: str = ""
    hint_en: str = ""
class DiagnosticList:
    def add(self, code, message_zh, message_en, location="", hint_zh="", hint_en=""): ...
'''


@pytest.mark.parametrize(
    ("code", "bad"),
    [
        ('raise MyError("A-E001", "中", "en", "改", "change")', False),
        ('raise MyError("A-E001", "中", "en", hint_zh="改", hint_en="change")', False),
        ('raise MyError("A-E001", "中", "en")', True),
        ('raise MyError("A-E001", "中", "en", "改")', True),
        ('raise MyError("A-E001", "中", "en", "", "")', True),
        ('raise MyError("A-E001", "中", "en", "改" if x else "", "change")', True),
        ("raise ListError([1])", True),
        ('Diagnostic("A-W001")', True),
        ('diags.add("A-E001", "中", "en", "here")', True),
        ('diags.add("A-E001", "中", "en", "here", "改", "change")', False),
        ("seen.add(3)", False),
        ('_HINT = ("改", "change")\nraise MyError("A-E001", "中", "en", *_HINT)', False),
        ('FIX = ("改", "change")\nraise MyError("A-E001", "中", "en", *FIX)', False),
        ('FIX = ("改", "")\nraise MyError("A-E001", "中", "en", *FIX)', True),
        ('def _f(zh, en):\n    return MyError("A-E001", zh, en)', True),
        ('def _f(zh, en, hint_zh="", hint_en=""):\n    return zh\n_f("中", "en")', True),
        ('def _f(zh, en, hint_zh="改", hint_en="change"):\n    return zh\n_f("中", "en")', False),
        ('out.append(f"AB-W001: 中 {x} / en")', True),
    ],
)
def test_r2_a_12_the_check_finds_a_missing_hint(code: str, bad: bool) -> None:
    pro = Project({"errors.py": _CLASSES, "site.py": code})
    assert bool([w for w, _ in pro.problems() if w.startswith("site.py")]) is bad
