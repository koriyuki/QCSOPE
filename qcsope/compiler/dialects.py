"""PIR 方言與架構專屬路徑產生器（spec §5.5、§10.6、§11；CP15）。

PIR dialects and architecture-specific path generators (spec §5.5, §10.6, §11; CP15).

每種架構有自己的 Physical IR 指令集（「方言」）與 JSON Schema：光量子是內建的 ``qcsope.pir/0.1``
（觸發光源、開關、偵測視窗），超導與離子阱由 plugin 以 ``qcsope.pir_dialects`` 加入。編譯器把同一個
LogicalIR 交給該架構的路徑產生器（``qcsope.path_generators``），得到 :class:`ArchitectureProgram`。
Every architecture has its own Physical IR instruction set ("dialect") and JSON Schema: photonics is
the built-in ``qcsope.pir/0.1``; superconducting and trapped-ion dialects come from plug-ins. The same
LogicalIR goes to that architecture's path generator and yields an :class:`ArchitectureProgram`.

PIR 只含控制量與時序，不含量子態或矩陣（spec §11）/ a PIR holds controls and timing only.
"""

from __future__ import annotations

import hashlib
import json
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

import jsonschema

from qcsope.compiler.paths import OpPath, PathGenerator
from qcsope.compiler.pir import pir_schema
from qcsope.errors import BackendError, CompileError, PIRError, choices
from qcsope.frontend import LogicalIR, QuantumCircuit, lower_conditions, prepare_circuit
from qcsope.hardware import RealizedDevice
from qcsope.hardware.registry.plugins import add_unique, plugin_objects
from qcsope.jsontypes import JSONObject, as_list, as_object
from qcsope.provenance.trace import ProvenanceTrace

__all__ = [
    "PATH_GENERATORS",
    "PIR_DIALECTS",
    "ArchitecturePathGenerator",
    "ArchitectureProgram",
    "DialectPIR",
    "PIRDialect",
    "load_dialect_plugins",
    "path_generator",
    "pir_dialect",
]


class QubitCount(Protocol):
    """方言在已知模型上可用的 qubit 數 / the qubit count a dialect offers on a known model."""

    def __call__(self, known: RealizedDevice, /) -> int: ...


@dataclass(frozen=True, slots=True)
class PIRDialect:
    """一種 PIR 方言 / one PIR dialect.

    Attributes:
        name: 方言名稱（通常等於架構名稱）/ dialect name (usually the architecture).
        architecture: QHDL ``device.architecture``。
        schema: JSON Schema（draft 2020-12）。
        operations: 指令名稱 / instruction names.
        description_zh / description_en: 說明 / description.
    """

    name: str
    architecture: str
    schema: JSONObject
    operations: tuple[str, ...]
    description_zh: str = ""
    description_en: str = ""
    encoding: str = ""
    n_qubits: QubitCount | None = None

    def validate(self, doc: Mapping[str, Any]) -> None:
        """以方言的 schema 驗證 / validate against the dialect schema.

        Raises:
            PIRError: PIR-E001。
        """
        try:
            jsonschema.validate(dict(doc), dict(self.schema))
        except jsonschema.ValidationError as exc:
            raise PIRError(
                "PIR-E001",
                f"PIR 不符合 {self.name} 方言的 schema：{exc.message}",
                f"the PIR does not match the {self.name} dialect schema: {exc.message}",
                f"錯誤位於 {'/'.join(map(str, exc.absolute_path)) or '最外層'}；修正產生此 PIR 的 plugin，或"
                "更新該 plugin 套件",
                f"the error is at {'/'.join(map(str, exc.absolute_path)) or 'the top level'}; fix the "
                "plug-in that wrote this PIR, or update its package",
            ) from exc


@dataclass(frozen=True, slots=True)
class DialectPIR:
    """某個方言的 Physical IR 文件 / a Physical IR document in some dialect."""

    dialect: str
    doc: JSONObject

    def to_json(self) -> dict[str, Any]:
        return json.loads(json.dumps(self.doc))  # type: ignore[no-any-return]

    def dumps(self) -> str:
        return json.dumps(self.doc, indent=1, sort_keys=True, ensure_ascii=False)

    def sha256(self) -> str:
        return hashlib.sha256(self.dumps().encode("utf-8")).hexdigest()

    @property
    def instructions(self) -> tuple[JSONObject, ...]:
        return tuple(as_object(i) for i in as_list(self.doc.get("instructions")))


@dataclass(frozen=True, slots=True)
class ArchitectureProgram:
    """plugin 架構上編譯好的程式 / a compiled program on a plug-in architecture.

    Attributes:
        architecture: QHDL ``device.architecture``。
        logical_ir: 輸入電路 / the input circuit.
        physical_ir: 方言 PIR / the dialect PIR.
        diagnostics: 編譯警告 / compile warnings.
        metadata: 編譯細節（純量）/ compile details (scalars).
        plan: 路徑產生器給模擬器的已知模型資訊（例如每個閘的預測保真度）/ known-model details for the
            simulator's report (e.g. predicted gate fidelities).
        op_paths: 每個邏輯操作由哪條路徑、哪些元件實作（§9.5；空 = 產生器沒有記錄，trace 改列整個程式）/
            the path and components that implement each logical op (§9.5; empty = the generator does not
            record them and the traces list the whole program).
    """

    architecture: str
    logical_ir: LogicalIR
    physical_ir: DialectPIR
    diagnostics: tuple[str, ...] = ()
    metadata: JSONObject = field(default_factory=dict)
    plan: JSONObject = field(default_factory=dict)
    op_paths: tuple[OpPath, ...] = ()
    #: 編譯時使用的控制系統模型（:meth:`trace` 用）/ the control model the program was compiled
    #: against (used by :meth:`trace`).
    model: RealizedDevice | None = field(default=None, repr=False, compare=False)

    def trace(self, op_index: int) -> ProvenanceTrace:
        """第 ``op_index`` 個邏輯操作的 provenance trace（spec §9.5；參數取自編譯模型）。
        Provenance trace of logical op ``op_index`` (parameters from the compile model).

        Raises:
            LookupError: 沒有該操作或程式沒有編譯模型 / no such op, or no compile model.
        """
        from qcsope.compiler.provenance import program_trace

        if self.model is None:
            raise LookupError("program has no compile model / 程式沒有編譯模型")
        return program_trace(self, self.model, op_index)


#: 方言名稱 → 方言（內建光量子；plugin 由 :func:`load_dialect_plugins` 填入）/ dialects
PIR_DIALECTS: dict[str, PIRDialect] = {
    "photonic": PIRDialect(
        "photonic",
        "photonic",
        pir_schema(),
        ("trigger_source", "set_switch", "detect_window", "set_eo_phase"),
        "光量子 PIR（觸發光源、開關、偵測視窗、EO 相位）",
        "photonic PIR (source triggers, switches, detection windows, EO phases)",
    )
}


class ArchitecturePathGenerator(PathGenerator):
    """plugin 架構的路徑產生器（spec §5.5 ``qcsope.path_generators``、§10.6）。

    Path generator of a plug-in architecture. :meth:`candidates` lists the candidate physical paths of
    one native operation (§10.6); :meth:`compile` lowers a whole LogicalIR, choosing one candidate
    per operation with :func:`~qcsope.compiler.paths.select_path`, and returns the dialect PIR.
    """

    #: QHDL ``device.architecture``
    architecture: str = ""

    @abstractmethod
    def compile(self, ir: LogicalIR, known: RealizedDevice, options: Any = None) -> ArchitectureProgram:
        """以控制系統的已知模型編譯 / compile against the control system's known model."""

    def __call__(self, ir: LogicalIR, known: RealizedDevice, options: Any = None) -> ArchitectureProgram:
        return self.compile(ir, known, options)


#: 架構 → 路徑產生器 / architecture → path generator
PATH_GENERATORS: dict[str, ArchitecturePathGenerator] = {}
_LOADED = False


def load_dialect_plugins() -> None:
    """載入 ``qcsope.pir_dialects`` 與 ``qcsope.path_generators``（只做一次）/ load the plug-in groups."""
    global _LOADED
    if _LOADED:
        return
    for name, obj in plugin_objects("qcsope.pir_dialects").items():
        d = obj() if callable(obj) and not isinstance(obj, PIRDialect) else obj
        if not isinstance(d, PIRDialect):
            raise TypeError(f"qcsope.pir_dialects:{name} must be a PIRDialect / 須為 PIRDialect")
        add_unique(PIR_DIALECTS, d.name, d, "PIR dialect")
    for name, obj in plugin_objects("qcsope.path_generators").items():
        gen = obj() if isinstance(obj, type) and issubclass(obj, ArchitecturePathGenerator) else obj
        if not isinstance(gen, ArchitecturePathGenerator):
            raise TypeError(
                f"qcsope.path_generators:{name} must be an ArchitecturePathGenerator / 須為 ArchitecturePathGenerator"
            )
        PATH_GENERATORS.setdefault(name, gen)
    _LOADED = True


def pir_dialect(name: str) -> PIRDialect:
    """依名稱取得方言 / a dialect by name.

    Raises:
        CompileError: COMP-E071，未知方言 / unknown dialect.
    """
    if name not in PIR_DIALECTS:
        load_dialect_plugins()
    if name not in PIR_DIALECTS:
        raise CompileError(
            "COMP-E071",
            f"未知的 PIR 方言 '{name}'",
            f"unknown PIR dialect '{name}'",
            f"已安裝的方言：{choices(PIR_DIALECTS, name)}；其他架構要先安裝其 plugin 套件",
            f"installed dialects: {choices(PIR_DIALECTS, name)}; another architecture needs its plug-in "
            "package first",
        )
    return PIR_DIALECTS[name]


def path_generator(architecture: str) -> ArchitecturePathGenerator:
    """架構的路徑產生器 / the path generator of an architecture.

    Raises:
        CompileError: COMP-E071，沒有已安裝的 plugin / no installed plug-in.
    """
    if architecture not in PATH_GENERATORS:
        load_dialect_plugins()
    if architecture not in PATH_GENERATORS:
        raise CompileError(
            "COMP-E071",
            f"架構 '{architecture}' 沒有已安裝的路徑產生器 plugin",
            f"no path-generator plug-in is installed for architecture '{architecture}'",
            f"安裝對應的 plugin 套件，例如 pip install -e plugins/qcsope-{architecture.replace('_', '-')}",
            f"install the plug-in package, e.g. pip install -e plugins/qcsope-{architecture.replace('_', '-')}",
        )
    return PATH_GENERATORS[architecture]


def architecture_of(rd: RealizedDevice) -> str:
    """QHDL ``device.architecture`` / the device architecture."""
    return str((rd.device.raw.get("device") or {}).get("architecture", "photonic"))


def compile_architecture(
    circuit: QuantumCircuit | LogicalIR, known: RealizedDevice, options: Any = None
) -> ArchitectureProgram:
    """以架構的路徑產生器編譯並驗證 PIR（非光量子架構；``qcsope.compiler.compile`` 與後端共用）。
    Compile with the architecture's path generator and validate the PIR (non-photonic architectures;
    shared by ``qcsope.compiler.compile`` and the backends)."""
    ir = lower_conditions(prepare_circuit(circuit))
    arch = architecture_of(known)
    prog = path_generator(arch)(ir, known, options)
    if not isinstance(prog, ArchitectureProgram):
        raise BackendError(
            "BACK-E003",
            f"{arch} 的路徑產生器沒有回傳 ArchitectureProgram",
            f"the {arch} path generator did not return an ArchitectureProgram",
            f"得到 {type(prog).__name__}；讓 plugin 的產生器回傳 ArchitectureProgram",
            f"got {type(prog).__name__}; make the plug-in's generator return an ArchitectureProgram",
        )
    if prog.op_paths and len(prog.op_paths) != len(prog.logical_ir.ops):
        raise BackendError(
            "BACK-E003",
            f"{arch} 的路徑產生器為 {len(prog.logical_ir.ops)} 個操作給了 {len(prog.op_paths)} 個 op_paths",
            f"the {arch} path generator gave {len(prog.op_paths)} op_paths for {len(prog.logical_ir.ops)} ops",
            "在 plugin 中為每個邏輯操作（barrier 也算）給一項 op_paths，或整個留空",
            "in the plug-in, give one op_paths entry per logical op (barriers included), or leave it empty",
        )
    pir_dialect(prog.physical_ir.dialect).validate(prog.physical_ir.doc)
    return prog if prog.model is not None else replace(prog, model=known)
