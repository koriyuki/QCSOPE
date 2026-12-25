"""QHDL 硬體描述：解析、驗證、五層狀態解析（spec §6，CP1）。

QHDL hardware description: parsing, validation, five-layer state resolution (spec §6, CP1).

主要入口 / main entry points::

    from qcsope.hardware import load_device, validate_qhdl
    dev = load_device("devices/photonic/p1_small.qhdl.yaml")
    rd = dev.realize(seed=7)
    rd.resolve("wg_003.loss")   # → ResolvedParam(value_si, uncertainty_si, source_layer, …)
"""

from qcsope.hardware.device import (
    DEFAULT_PRESET,
    ENVIRONMENT_INJECTION_KEYS,
    Device,
    RealizedDevice,
    ResolvedParam,
    RuntimeState,
    SourceLayer,
    TwinLevel,
    device_from_mapping,
    load_device,
    validate_qhdl,
)
from qcsope.hardware.diagnostics import Diagnostic, DiagnosticList, QHDLValidationError
from qcsope.hardware.overlays import (
    CalibrationOverlay,
    FabricationOverlay,
    InstanceOverlay,
    Overlay,
    load_overlay,
)
from qcsope.hardware.registry import REGISTRY, get_spec

__all__ = [
    "DEFAULT_PRESET",
    "ENVIRONMENT_INJECTION_KEYS",
    "REGISTRY",
    "CalibrationOverlay",
    "Device",
    "Diagnostic",
    "DiagnosticList",
    "FabricationOverlay",
    "InstanceOverlay",
    "Overlay",
    "QHDLValidationError",
    "RealizedDevice",
    "ResolvedParam",
    "RuntimeState",
    "SourceLayer",
    "TwinLevel",
    "device_from_mapping",
    "get_spec",
    "load_device",
    "load_overlay",
    "validate_qhdl",
]
