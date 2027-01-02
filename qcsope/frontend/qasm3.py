"""OpenQASM 3 子集讀取器 ``from_qasm3``（spec §19.2，選配）。

OpenQASM 3 subset reader ``from_qasm3`` (spec §19.2, optional).

**[中]** 語法由官方 ``openqasm3`` 套件解析，本模組只走訪它的 AST 並展開成
:class:`~qcsope.frontend.QuantumCircuit`。支援：``include "stdgates.inc";``、``qubit``／``bit`` 宣告（單一或陣列，
含 OpenQASM 2 的 ``qreg``／``creg``）、stdgates.inc 的全部閘（``QuantumCircuit`` 沒有的分解成它有的閘，
只差全域相位）、自訂 ``gate``、``const`` 的 ``int``／``uint``／``float``、整數範圍或集合的 ``for``、``measure``
（``c = measure q;``、``measure q -> c;``、``bit c = measure q;``，可整個暫存器廣播）、``reset``、``barrier``，
以及單一位元的條件 ``if (c[k])``、``if (!c[k])``、``if (c[k] == 0 或 1)`` 與 ``else``。雙 qubit 閘、``measure`` 與
``reset`` 沒有條件化的物理實作，不能放在 ``if`` 裡。其餘語法一律拋出 :class:`QASMUnsupported`，不猜測、
不略過。展開步數與巢狀深度有上限（:data:`MAX_STEPS`、:data:`MAX_DEPTH`）。

**[EN]** The official ``openqasm3`` package does the parsing; this module only walks its AST and expands it
into a :class:`~qcsope.frontend.QuantumCircuit`. Supported: ``include "stdgates.inc";``, ``qubit`` / ``bit``
declarations (scalar or array, plus OpenQASM 2 ``qreg`` / ``creg``), every stdgates.inc gate (those that
``QuantumCircuit`` lacks are decomposed into those it has, up to a global phase), user-defined ``gate``,
``const`` of type ``int`` / ``uint`` / ``float``, ``for`` over integer ranges or sets, ``measure``
(``c = measure q;``, ``measure q -> c;``, ``bit c = measure q;``, broadcast over whole registers), ``reset``,
``barrier``, and conditions on one bit: ``if (c[k])``, ``if (!c[k])`` or ``if (c[k] == 0 or 1)``, with ``else``.
Two-qubit gates, ``measure`` and ``reset`` have no conditioned physical implementation and are refused under
``if``. Anything else raises :class:`QASMUnsupported`; nothing is guessed or skipped. Expansion steps and
nesting depth are limited (:data:`MAX_STEPS`, :data:`MAX_DEPTH`).
"""

from __future__ import annotations

import contextlib
import io
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from qcsope.errors import CircuitError, QASMUnsupported
from qcsope.frontend.circuit import QuantumCircuit
from qcsope.frontend.ir import GATE_ARITY, ClassicalCondition

if TYPE_CHECKING:
    from openqasm3 import ast as q3

__all__ = ["MAX_DEPTH", "MAX_STEPS", "QASMUnsupported", "from_qasm3"]

#: 展開時最多執行的敘述與操作數（迴圈、閘定義與廣播都計入）/ most statements and operations executed during
#: expansion (loops, gate bodies and broadcasts all count)
MAX_STEPS = 1_000_000
#: 迴圈、條件與閘呼叫的最大巢狀深度 / deepest nesting of loops, conditions and gate calls
MAX_DEPTH = 64

# stdgates.inc 名稱 → QuantumCircuit 操作 / stdgates.inc name → QuantumCircuit op
_GATES: dict[str, str] = {
    "h": "h", "x": "x", "y": "y", "z": "z", "s": "s", "sdg": "sdg", "t": "t", "tdg": "tdg",
    "rx": "rx", "ry": "ry", "rz": "rz", "p": "rz", "phase": "rz", "u1": "rz", "U": "u", "u": "u",
    "u3": "u", "cx": "cx", "CX": "cx", "cnot": "cx", "cz": "cz", "swap": "swap", "ccx": "ccx",
    "cswap": "cswap",
}  # fmt: skip
# stdgates.inc 的其他閘：(qubit 數, 參數數, 參數 → [(操作, 第幾個 qubit, 參數)])，只差全域相位 / the other
# stdgates.inc gates: (qubits, parameters, parameters → [(op, positions, parameters)]), up to a global phase
_Step = tuple[str, tuple[int, ...], tuple[float, ...]]


def _controlled(theta: float, gate: str) -> list[_Step]:
    """受控 Rz(θ)／Ry(θ)：X 使旋轉反向 / controlled Rz(θ) or Ry(θ): X reverses the rotation."""
    half = theta / 2
    return [(gate, (1,), (half,)), ("cx", (0, 1), ()), (gate, (1,), (-half,)), ("cx", (0, 1), ())]


_DECOMPOSED: dict[str, tuple[int, int, Callable[..., list[_Step]]]] = {
    "id": (1, 0, lambda: []),
    "sx": (1, 0, lambda: [("rx", (0,), (math.pi / 2,))]),
    "u2": (1, 2, lambda phi, lam: [("u", (0,), (math.pi / 2, phi, lam))]),
    "cy": (2, 0, lambda: [("sdg", (1,), ()), ("cx", (0, 1), ()), ("s", (1,), ())]),
    # H = Ry(π/4) Z Ry(−π/4)
    "ch": (2, 0, lambda: [("ry", (1,), (-math.pi / 4,)), ("cz", (0, 1), ()), ("ry", (1,), (math.pi / 4,))]),
    "cp": (2, 1, lambda lam: [("rz", (0,), (lam / 2,)), *_controlled(lam, "rz")]),
    "crx": (2, 1, lambda theta: [("h", (1,), ()), *_controlled(theta, "rz"), ("h", (1,), ())]),
    "cry": (2, 1, lambda theta: _controlled(theta, "ry")),
    "crz": (2, 1, lambda theta: _controlled(theta, "rz")),
    # 受控 e^{iγ} U(θ, φ, λ)，U = Rz(φ) Ry(θ) Rz(λ) e^{i(φ+λ)/2} / controlled e^{iγ} U(θ, φ, λ)
    "cu": (2, 4, lambda theta, phi, lam, gamma: [
        ("rz", (0,), (gamma + (phi + lam) / 2,)), ("rz", (1,), ((lam - phi) / 2,)), ("cx", (0, 1), ()),
        ("u", (1,), (-theta / 2, 0.0, -(phi + lam) / 2)), ("cx", (0, 1), ()),
        ("u", (1,), (theta / 2, phi, 0.0)),
    ]),
}  # fmt: skip
_DECOMPOSED["cphase"] = _DECOMPOSED["cp"]
# 條件為 1 時直接對應 ``rz_if`` 的 z 軸旋轉角 / z-axis rotations that map to ``rz_if`` when the condition is 1
_Z_ANGLE: dict[str, float | None] = {
    "z": math.pi, "s": math.pi / 2, "sdg": -math.pi / 2, "t": math.pi / 4, "tdg": -math.pi / 4,
    "rz": None, "p": None, "phase": None, "u1": None,
}  # fmt: skip
_CONST = {"pi": math.pi, "π": math.pi, "tau": math.tau, "τ": math.tau, "euler": math.e, "ℇ": math.e}
_INT64 = 2**63
_INCLUDES = ("stdgates.inc", "qelib1.inc")
# 官方解析器只收 3.x 的版本宣告；qelib1 風格的 2.0 檔案先把宣告換成等長空白 / the official parser takes 3.x
# declarations only; the one of a 2.0 file is replaced by blanks of the same length
_VERSION2 = re.compile(r"\A((?:\s|//[^\n]*\n|/\*.*?\*/)*)(OPENQASM\s+2(?:\.\d+)?\s*;)", re.S)

_Number = int | float

#: 沒有更明確的建議時 / the hints when there is nothing more specific to say
_SUBSET_ZH = "只支援 qubit、bit、stdgates.inc、gate、const、for、measure、reset、if／else（spec §19.2）"
_SUBSET_EN = (
    "only qubit, bit, stdgates.inc, gate, const, for, measure, reset and if / else are supported (spec §19.2)"
)
_FLATTEN = ("把巢狀的區塊或括號拆開", "split the nested blocks or brackets")


def _unsupported(
    what: str, line: int, hint_zh: str = _SUBSET_ZH, hint_en: str = _SUBSET_EN
) -> QASMUnsupported:
    return QASMUnsupported(
        "CIRC-E002",
        f"第 {line} 行：不支援的 OpenQASM 3 語法 {what!r}",
        f"line {line}: unsupported OpenQASM 3 syntax {what!r}",
        hint_zh,
        hint_en,
    )


def _line(node: q3.QASMNode) -> int:
    return node.span.start_line if node.span is not None else 1


def _kind(node: object) -> str:
    """AST 節點的類別名稱；比對名稱就不必在匯入本模組時載入解析器 / the node's class name; comparing names
    keeps the parser from being loaded when this module is imported."""
    return type(node).__name__


def _size(kind: q3.ClassicalType) -> q3.Expression | None:
    """``int[8]`` 的 8 / the 8 of ``int[8]``."""
    sized: Any = kind
    return sized.size  # type: ignore[no-any-return]


def _source(node: q3.QASMNode) -> str:
    """錯誤訊息用的原始碼 / the source of a node, for error messages."""
    import openqasm3

    try:
        text = " ".join(openqasm3.dumps(node).split())
    except (RecursionError, NotImplementedError):
        return _kind(node)
    return text if len(text) <= 80 else text[:77] + "..."


def _refuse(node: q3.QASMNode, hint_zh: str = _SUBSET_ZH, hint_en: str = _SUBSET_EN) -> QASMUnsupported:
    return _unsupported(_source(node), _line(node), hint_zh, hint_en)


def _parse(text: str) -> tuple[q3.Program, bool]:
    """以官方解析器取得 AST，並傳回是否為 OpenQASM 2 / the official parser's AST, and whether it is OpenQASM 2."""
    import openqasm3
    from openqasm3.parser import QASM3ParsingError

    version2 = _VERSION2.match(text)
    if version2:
        blank = re.sub(r"[^\n]", " ", version2.group(2))
        text = version2.group(1) + blank + text[version2.end() :]
    log = io.StringIO()  # ANTLR 把語法錯誤印到 stderr / ANTLR prints syntax errors to stderr
    try:
        with contextlib.redirect_stderr(log):
            return openqasm3.parse(text), version2 is not None
    except QASM3ParsingError as exc:
        # 位置可能在例外、它的起因或 ANTLR 的輸出裡 / the position is in the exception, its cause or ANTLR's log
        logged = re.search(r"line (\d+):", log.getvalue())
        line = exc.line or (int(logged.group(1)) if logged else 1)
        if exc.line is None and exc.__cause__ is not None:
            with contextlib.suppress(
                AttributeError, IndexError
            ):  # 起因不一定帶著記號 / not every cause has a token
                line = exc.__cause__.args[0].offendingToken.line
        lines = text.splitlines()
        what = lines[line - 1].strip()[:80] if line <= len(lines) else str(exc)
        raise _unsupported(what, line, "解析器無法讀取這一行", "the parser cannot read this line") from exc
    except (RecursionError, AttributeError) as exc:  # 巢狀過深、空檔案 / nested too deeply, empty file
        if text.strip():
            raise _unsupported("nested too deeply", 1, *_FLATTEN) from exc
        raise _unsupported("empty program", 1, "至少宣告一個 qubit", "declare at least one qubit") from exc


@dataclass(frozen=True, slots=True)
class _Gate:
    """自訂閘 / a user-defined gate."""

    params: tuple[str, ...]
    qubits: tuple[str, ...]
    body: Sequence[q3.Statement]


@dataclass(frozen=True, slots=True)
class _Op:
    """展開後的一個操作 / one expanded operation."""

    name: str
    qubits: tuple[int, ...]
    params: tuple[float, ...]
    clbits: tuple[int, ...]
    condition: ClassicalCondition | None
    line: int


@dataclass(frozen=True, slots=True)
class _Context:
    """一段程式的可見名稱與條件 / the names visible to a block, and its condition."""

    values: Mapping[str, _Number]
    #: 閘本體的 qubit 名稱 → 編號；在閘本體之外為 None / the gate body's qubits; None outside gate bodies
    qubits: Mapping[str, int] | None = None
    condition: ClassicalCondition | None = None
    #: 最外層閘呼叫的行號 / line of the outermost gate call
    line: int | None = None
    depth: int = 0


class _Expander:
    """走訪 AST，把敘述展開成操作 / walks the AST and expands the statements into operations."""

    def __init__(self, version2: bool) -> None:
        self.version2 = version2
        self.ops: list[_Op] = []
        # 名稱 → (起始編號, 長度；單一位元為 None) / name → (offset, size; None for a scalar)
        self.qubits: dict[str, tuple[int, int | None]] = {}
        self.bits: dict[str, tuple[int, int | None]] = {}
        self.gates: dict[str, _Gate] = {}
        self.constants: dict[str, _Number] = {}
        self.included = False
        self.n_q = self.n_c = self.steps = 0
        #: AST 類別名稱 → 處理函式；其他敘述都不支援 / AST class name → handler; no other statement is supported
        self.handlers: dict[str, Callable[[Any, _Context], None]] = {
            "Include": self.include,
            "QubitDeclaration": self.declare_qubits,
            "ClassicalDeclaration": self.declare_bits,
            "ConstantDeclaration": self.declare_constant,
            "QuantumGateDefinition": self.define_gate,
            "ForInLoop": self.loop,
            "BranchingStatement": self.branch,
            "QuantumMeasurementStatement": self.measurement,
            "QuantumReset": self.reset,
            "QuantumBarrier": self.barrier,
            "QuantumGate": self.gate,
        }

    # -- 敘述 / statements ---------------------------------------------------------------------------
    def block(self, body: Iterable[q3.Statement | q3.Pragma], ctx: _Context) -> None:
        for st in body:
            self.spend(1, st)
            handler = self.handlers.get(_kind(st))
            if handler is None or st.annotations:  # type: ignore[union-attr]
                raise _refuse(st)
            handler(st, ctx)

    def spend(self, n: int, node: q3.QASMNode) -> None:
        self.steps += n
        if self.steps > MAX_STEPS:
            raise _unsupported(
                f"more than {MAX_STEPS} expansion steps",
                _line(node),
                f"展開超過 {MAX_STEPS} 步；縮小迴圈範圍或暫存器",
                f"the program expands to more than {MAX_STEPS} steps; use smaller loops or registers",
            )

    def nested(self, ctx: _Context, node: q3.QASMNode, **changes: Any) -> _Context:
        if ctx.depth >= MAX_DEPTH:
            raise _unsupported(
                f"nested deeper than {MAX_DEPTH}",
                _line(node),
                f"迴圈、條件與閘呼叫最多巢狀 {MAX_DEPTH} 層",
                f"loops, conditions and gate calls may be nested at most {MAX_DEPTH} deep",
            )
        now = {"values": ctx.values, "qubits": ctx.qubits, "condition": ctx.condition, "line": ctx.line}
        return _Context(**{**now, **changes}, depth=ctx.depth + 1)

    def top_level(self, st: q3.Statement, ctx: _Context) -> None:
        if ctx.depth:
            raise _refuse(st, "只能寫在最外層", "allowed at the top level only")

    def include(self, st: q3.Include, ctx: _Context) -> None:
        self.top_level(st, ctx)
        if st.filename not in _INCLUDES:
            raise _refuse(st)
        for name in self.gates:
            if _known(name):
                raise _refuse(st, f"閘 {name} 已經定義過", f"gate {name} is already defined")
        self.included = True

    def declare_qubits(self, st: q3.QubitDeclaration, ctx: _Context) -> None:
        self.top_level(st, ctx)
        self.n_q += self.declare(self.qubits, self.n_q, st.qubit.name, st.size, st, ctx)

    def declare_bits(self, st: q3.ClassicalDeclaration, ctx: _Context) -> None:
        self.top_level(st, ctx)
        if _kind(st.type) != "BitType":
            raise _refuse(st, "變數只支援 bit；數值請用 const", "only bit variables are supported; use const")
        self.n_c += self.declare(self.bits, self.n_c, st.identifier.name, _size(st.type), st, ctx)
        init = st.init_expression
        if init is None:
            return
        if _kind(init) != "QuantumMeasurement":
            raise _refuse(st)
        self.measure(init.qubit, st.identifier, st, ctx)  # type: ignore[union-attr]

    def declare(
        self,
        table: dict[str, tuple[int, int | None]],
        offset: int,
        name: str,
        size: q3.Expression | None,
        st: q3.Statement,
        ctx: _Context,
    ) -> int:
        self.new_name(name, st, ctx)
        n = None if size is None else self.integer(size, ctx)
        if n is not None and n < 1:
            raise _refuse(st)
        self.spend(n or 1, st)
        table[name] = (offset, n)
        return n or 1

    def new_name(self, name: str, st: q3.Statement, ctx: _Context) -> None:
        if name in self.qubits or name in self.bits or name in ctx.values or name in _CONST:
            raise _unsupported(f"redeclared {name}", _line(st), "名稱重複宣告", "the name is declared twice")

    def declare_constant(self, st: q3.ConstantDeclaration, ctx: _Context) -> None:
        self.top_level(st, ctx)
        self.new_name(st.identifier.name, st, ctx)
        kind = _kind(st.type)
        size = _size(st.type) if kind in ("IntType", "UintType", "FloatType") else None
        bits = 64 if size is None else self.integer(size, ctx)
        value: _Number
        if kind == "FloatType" and bits == 64:
            value = float(self.number(st.init_expression, ctx))
        elif kind in ("IntType", "UintType") and 1 <= bits <= 64:
            value = self.integer(st.init_expression, ctx)
            low, high = (0, 2**bits) if kind == "UintType" else (-(2 ** (bits - 1)), 2 ** (bits - 1))
            if not low <= value < high:
                raise _refuse(st, "數值超出型別範圍", "the value does not fit the type")
        else:
            raise _refuse(
                st,
                "const 只支援 int、uint 與 64 位元的 float",
                "const supports int, uint and 64-bit float only",
            )
        self.constants[st.identifier.name] = value

    def define_gate(self, st: q3.QuantumGateDefinition, ctx: _Context) -> None:
        self.top_level(st, ctx)
        name = st.name.name
        params, qubits = tuple(a.name for a in st.arguments), tuple(q.name for q in st.qubits)
        taken = name in self.gates or name == "U" or (self.included and _known(name))
        if taken or len({*params, *qubits}) != len(params) + len(qubits):
            raise _unsupported(
                f"redeclared gate {name}", _line(st), "閘、參數或 qubit 名稱重複", "a name is declared twice"
            )
        # 本體只能呼叫已定義的閘，所以沒有遞迴 / a body may call earlier gates only, so there is no recursion
        self.check_body(st.body, name)
        self.gates[name] = _Gate(params, qubits, st.body)

    def check_body(self, body: Iterable[q3.Statement], name: str) -> None:
        for st in body:
            kind = _kind(st)
            if kind == "ForInLoop":
                self.check_body(st.block, name)  # type: ignore[attr-defined]
            elif kind == "QuantumGate":
                called = st.name.name  # type: ignore[attr-defined]
                if called == name or not (called in self.gates or _known(called)):
                    raise _refuse(st, "閘必須先定義再使用", "a gate must be defined before it is used")
            elif kind != "QuantumBarrier":
                raise _refuse(
                    st, "閘的本體只能有閘、for 與 barrier", "gate bodies hold gates, for and barrier"
                )

    def loop(self, st: q3.ForInLoop, ctx: _Context) -> None:
        if _kind(st.type) not in ("IntType", "UintType") or _size(st.type) is not None:
            raise _refuse(st, "迴圈變數只支援 int 與 uint", "loop variables must be int or uint")
        name = st.identifier.name
        for value in self.loop_values(st, ctx):
            self.spend(1, st)
            if value < 0 and _kind(st.type) == "UintType":
                raise _refuse(st, "uint 不可為負", "a uint cannot be negative")
            self.block(st.block, self.nested(ctx, st, values={**ctx.values, name: value}))

    def loop_values(self, st: q3.ForInLoop, ctx: _Context) -> Iterator[int]:
        over: Any = st.set_declaration
        if _kind(over) == "DiscreteSet":
            yield from [self.integer(v, ctx) for v in over.values]
            return
        if _kind(over) != "RangeDefinition" or over.start is None or over.end is None:
            raise _refuse(
                st, "for 只支援 [a:b]、[a:步長:b] 與 {…}", "for supports [a:b], [a:step:b] and {…} only"
            )
        step = 1 if over.step is None else self.integer(over.step, ctx)
        if step == 0:
            raise _refuse(st, "步長不可為 0", "the step cannot be 0")
        # OpenQASM 的範圍包含終點 / an OpenQASM range includes its end
        yield from range(
            self.integer(over.start, ctx), self.integer(over.end, ctx) + (1 if step > 0 else -1), step
        )

    def branch(self, st: q3.BranchingStatement, ctx: _Context) -> None:
        if ctx.condition is not None:
            raise _refuse(st, "if 不可巢狀", "if cannot be nested")
        clbit, value = self.condition(st.condition, ctx)
        # if 裡只有閘，不會改寫古典位元，所以兩個分支各自帶條件即可 / the branches hold gates only and never write
        # a classical bit, so each branch simply carries its condition
        for body, when in ((st.if_block, value), (st.else_block, 1 - value)):
            self.block(body, self.nested(ctx, st, condition=ClassicalCondition(clbit, when)))

    def condition(self, cond: q3.Expression, ctx: _Context) -> tuple[int, int]:
        """``c``、``!c`` 或 ``c == 0/1`` → (clbit, 值) / → (clbit, value)."""
        node: Any = cond
        value = 1
        if _kind(node) == "UnaryExpression" and node.op.name == "!":
            node, value = node.expression, 0
        elif _kind(node) == "BinaryExpression" and node.op.name == "==":
            right = node.rhs
            value = int(right.value) if _kind(right) == "BooleanLiteral" else self.integer(right, ctx)
            node = node.lhs
        if _kind(node) == "IndexExpression" and _kind(node.collection) == "Identifier":
            found = self.resolve(self.bits, node.collection.name, [node.index], node, ctx)
        elif _kind(node) == "Identifier":
            found = self.resolve(self.bits, node.name, [], node, ctx)
        else:
            found = range(0)
        if value not in (0, 1) or len(found) != 1:
            raise _refuse(
                cond,
                "條件只支援單一位元：c、!c、c == 0 或 1",
                "conditions are on one bit: c, !c, c == 0 or 1",
            )
        return found[0], value

    def measurement(self, st: q3.QuantumMeasurementStatement, ctx: _Context) -> None:
        if st.target is None or _kind(st.measure) != "QuantumMeasurement":
            raise _refuse(st, "量測結果要存進 bit", "the outcome must be stored in a bit")
        self.measure(st.measure.qubit, st.target, st, ctx)  # type: ignore[union-attr]

    def measure(
        self,
        source: q3.IndexedIdentifier | q3.Identifier,
        target: q3.IndexedIdentifier | q3.Identifier,
        st: q3.Statement,
        ctx: _Context,
    ) -> None:
        self.unconditioned(st, ctx)
        qs, cs = self.targets(source, ctx), self.targets(target, ctx, bits=True)
        if len(qs) != len(cs):
            raise _refuse(st, "qubit 與 bit 數目不同", "the numbers of qubits and bits differ")
        self.spend(len(qs), st)
        self.ops += [_Op("measure", (q,), (), (c,), None, _line(st)) for q, c in zip(qs, cs, strict=True)]

    def reset(self, st: q3.QuantumReset, ctx: _Context) -> None:
        self.unconditioned(st, ctx)
        qs = self.targets(st.qubits, ctx)
        self.spend(len(qs), st)
        self.ops += [_Op("reset", (q,), (), (), None, _line(st)) for q in qs]

    def barrier(self, st: q3.QuantumBarrier, ctx: _Context) -> None:
        self.unconditioned(st, ctx)
        if not st.qubits:
            raise _refuse(st, "寫出 barrier 的 qubit", "name the qubits of the barrier")
        found = [self.targets(q, ctx) for q in st.qubits]  # type: ignore[arg-type]
        self.spend(sum(map(len, found)), st)
        self.ops.append(
            _Op("barrier", tuple(sorted({q for f in found for q in f})), (), (), None, ctx.line or _line(st))
        )

    def unconditioned(self, st: q3.Statement, ctx: _Context) -> None:
        if ctx.condition is not None:
            raise _refuse(
                st,
                "if 裡只能放單 qubit 閘；其他操作沒有條件化的物理實作",
                "only single-qubit gates may stand under if; nothing else has a conditioned implementation",
            )

    def gate(self, st: q3.QuantumGate, ctx: _Context) -> None:
        name = st.name.name
        if st.modifiers or st.duration is not None:
            raise _refuse(st, "不支援閘修飾詞與時長", "gate modifiers and durations are not supported")
        custom = self.gates.get(name)
        if custom is None and not _known(name):
            raise _unsupported(name, _line(st), "未定義的閘", "the gate is not defined")
        shape = (len(custom.qubits), len(custom.params)) if custom else _shape(name)
        params = tuple(self.finite(a, ctx) for a in st.arguments)
        targets = [self.targets(q, ctx) for q in st.qubits]
        if (len(targets), len(params)) != shape:
            raise _refuse(
                st,
                f"{name} 需要 {shape[0]} 個 qubit 與 {shape[1]} 個參數",
                f"{name} takes {shape[0]} qubit(s) and {shape[1]} parameter(s)",
            )
        if shape[0] != 1:
            self.unconditioned(st, ctx)
        width = max(len(t) for t in targets)
        if any(len(t) not in (1, width) for t in targets):
            raise _refuse(st, "暫存器長度不同", "the registers have different lengths")
        self.spend(width, st)
        line = ctx.line or _line(st)
        for i in range(width):  # 暫存器廣播 / register broadcast
            qubits = tuple(t[i] if len(t) > 1 else t[0] for t in targets)
            if len(set(qubits)) != len(qubits):
                raise _refuse(st, "同一個閘的 qubit 不可重複", "the qubits of one gate must differ")
            if custom is None:
                self.ops += _standard(name, qubits, params, ctx.condition, line)
                continue
            # 閘本體看得到全域 const，看不到呼叫處的迴圈變數 / a body sees global constants, not the caller's loop
            # variables
            values = {**self.constants, **dict(zip(custom.params, params, strict=True))}
            inner = self.nested(
                ctx, st, values=values, qubits=dict(zip(custom.qubits, qubits, strict=True)), line=line
            )
            self.block(custom.body, inner)

    # -- 名稱與算式 / names and expressions -------------------------------------------------------------

    def targets(
        self, ref: q3.IndexedIdentifier | q3.Identifier, ctx: _Context, *, bits: bool = False
    ) -> range:
        """一個運算元的編號 / the indices of one operand."""
        node: Any = ref
        if _kind(node) == "Identifier":
            name, indices = node.name, []
        elif _kind(node) == "IndexedIdentifier":
            name, indices = node.name.name, node.indices
        elif _kind(node) == "IndexExpression" and _kind(node.collection) == "Identifier":  # barrier q[0]
            name, indices = node.collection.name, [node.index]
        else:
            raise _refuse(ref)
        if ctx.qubits is not None:  # 閘本體只認得自己的 qubit / a gate body knows its own qubits only
            if indices or name not in ctx.qubits:
                raise _refuse(ref)
            return range(ctx.qubits[name], ctx.qubits[name] + 1)
        return self.resolve(self.bits if bits else self.qubits, name, indices, node, ctx)

    def resolve(
        self,
        table: dict[str, tuple[int, int | None]],
        name: str,
        indices: Sequence[Any],
        node: q3.QASMNode,
        ctx: _Context,
    ) -> range:
        if name not in table:
            raise _refuse(node, f"{name} 沒有宣告", f"{name} is not declared")
        offset, size = table[name]
        if not indices:
            return range(offset, offset + (size or 1))
        if size is None or len(indices) != 1 or not isinstance(indices[0], list) or len(indices[0]) != 1:
            raise _refuse(node, "索引只支援一個整數", "an index must be a single integer")
        k = self.integer(indices[0][0], ctx)
        if not 0 <= k < size:
            raise _refuse(node, f"索引 {k} 超出 0–{size - 1}", f"index {k} is outside 0–{size - 1}")
        return range(offset + k, offset + k + 1)

    def integer(self, node: q3.Expression, ctx: _Context) -> int:
        value = self.number(node, ctx)
        if not isinstance(value, int):
            raise _refuse(node, "這裡需要整數", "an integer is needed here")
        return value

    def finite(self, node: q3.Expression, ctx: _Context) -> float:
        return float(self.number(node, ctx))

    def number(self, node: q3.Expression, ctx: _Context) -> _Number:
        """求值；結果一定有限，整數在 64 位元內 / evaluate; always finite, integers within 64 bits."""
        try:
            value = self.evaluate(node, ctx)
        except (ArithmeticError, ValueError) as exc:  # 除以零、溢位、複數 / zero division, overflow, complex
            raise _refuse(node, "算式沒有有限的實數值", "the expression has no finite real value") from exc
        if not math.isfinite(value) or (isinstance(value, int) and not -_INT64 <= value < _INT64):
            raise _refuse(node, "算式沒有有限的實數值", "the expression has no finite real value")
        return value

    def evaluate(self, expr: q3.Expression, ctx: _Context) -> _Number:
        node: Any = expr
        kind = _kind(node)
        if kind in ("IntegerLiteral", "FloatLiteral"):
            return node.value  # type: ignore[no-any-return]
        if kind == "Identifier":
            if node.name in ctx.values:
                return ctx.values[node.name]
            if node.name in _CONST:
                return _CONST[node.name]
        elif kind == "UnaryExpression" and node.op.name == "-":
            return -self.number(node.expression, ctx)
        elif kind == "BinaryExpression" and node.op.name in _BINOPS:
            a, b = self.number(node.lhs, ctx), self.number(node.rhs, ctx)
            if node.op.name == "/" and isinstance(a, int) and isinstance(b, int) and not self.version2:
                if a % b:  # OpenQASM 3 的整數除法會捨去，多半不是作者的意思 / OpenQASM 3 truncates here
                    raise _refuse(
                        node,
                        f"OpenQASM 3 的整數除法會捨去小數；寫成 {a}.0/{b}",
                        f"OpenQASM 3 integer division drops the fraction; write {a}.0/{b}",
                    )
                return a // b
            return _BINOPS[node.op.name](a, b)
        raise _refuse(node)


def _power(a: _Number, b: _Number) -> _Number:
    size = math.pow(
        a, b
    )  # 負數的分數次方拋出 ValueError / raises ValueError for a fractional power of a negative
    return a**b if isinstance(a, int) and isinstance(b, int) and b >= 0 and abs(size) < _INT64 else size


_BINOPS: dict[str, Callable[[_Number, _Number], _Number]] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": lambda a, b: a / b,
    "**": _power,
}


def _known(gate: str) -> bool:
    return gate in _GATES or gate in _DECOMPOSED


def _shape(gate: str) -> tuple[int, int]:
    """(qubit 數, 參數數) / (number of qubits, number of parameters)."""
    return _DECOMPOSED[gate][:2] if gate in _DECOMPOSED else GATE_ARITY[_GATES[gate]]


def _standard(
    gate: str, qubits: tuple[int, ...], params: tuple[float, ...], cond: ClassicalCondition | None, line: int
) -> list[_Op]:
    """一個 stdgates.inc 閘的操作 / the operations of one stdgates.inc gate."""
    if cond is not None and cond.value == 1 and gate in _Z_ANGLE:
        fixed = _Z_ANGLE[gate]
        return [_Op("rz_if", qubits, params if fixed is None else (fixed,), (cond.clbit,), None, line)]
    if gate in _GATES:
        return [_Op(_GATES[gate], qubits, params, (), cond, line)]
    return [
        _Op(name, tuple(qubits[k] for k in where), values, (), cond, line)
        for name, where, values in _DECOMPOSED[gate][2](*params)
    ]


def from_qasm3(text: str, name: str = "qasm") -> QuantumCircuit:
    """把 OpenQASM 3 子集轉成 :class:`QuantumCircuit`（spec §19.2）。
    Convert an OpenQASM 3 subset to a :class:`QuantumCircuit` (spec §19.2).

    每個操作的 ``line`` 是它在原始碼的行號；自訂閘展開的操作取最外層呼叫的行號 / each operation's ``line`` is its
    line in the source; operations expanded from a user-defined gate take the line of the outermost call.

    Args:
        text: OpenQASM 3 原始碼 / the OpenQASM 3 source.
        name: 電路名稱 / circuit name.
    Returns:
        電路；qubit 與 bit 依宣告順序攤平編號 / the circuit, registers flattened in declaration order.
    Raises:
        QASMUnsupported: 子集以外的語法（錯誤碼 CIRC-E002）/ syntax outside the subset.
    """
    program, version2 = _parse(text)
    ex = _Expander(version2)
    try:
        ex.block(program.statements, _Context(ex.constants))
    except RecursionError as exc:
        raise _unsupported("nested too deeply", 1, *_FLATTEN) from exc
    if ex.n_q == 0:
        raise _unsupported("no qubit declared", 1, "至少宣告一個 qubit", "declare at least one qubit")
    qc = QuantumCircuit(ex.n_q, ex.n_c, name=name)
    for op in ex.ops:
        try:
            qc.append(op.name, op.qubits, op.params, op.clbits, op.condition, line=op.line)
        except CircuitError as exc:
            raise _unsupported(op.name, op.line, exc.hint_zh, exc.hint_en) from exc
    return qc
