"""真實硬體整合層（spec §12.6，CP17–CP19）。

Real-hardware integration layer (spec §12.6, CP17-CP19).

核心不認識任何廠商。零件、PDK、版圖與資料包都是可替換的資料；匯入本套件會把零件綁定的解析函式登錄到
:mod:`qcsope.hardware.binding`，之後 ``load_device`` 會套用目前作用中的資料包；S 參數檔的讀取函式則登錄到
:mod:`qcsope.hardware.s_parameters`。
The core knows no vendors. Parts, PDKs, layouts and data packs are replaceable data; importing this package
registers the binding resolver with :mod:`qcsope.hardware.binding`, after which ``load_device`` applies the
active data pack, and the reader of S-parameter files with :mod:`qcsope.hardware.s_parameters`.
"""

from __future__ import annotations

from qcsope.hardware.binding import register_binding_resolver
from qcsope.hardware.s_parameters import register_s_parameter_reader
from qcsope.integration.assembly import Assembly, assemble
from qcsope.integration.bom import BomLine, bom_lines, bom_warnings, export_bom
from qcsope.integration.catalog import PartBinding, PartCatalog, PartDefinition
from qcsope.integration.datapack import (
    DataPack,
    activate,
    active_pack,
    discover,
    open_pack,
    resolve_document,
)
from qcsope.integration.gdsfactory_layout import export_gdsfactory, gdsfactory_component, gdsfactory_pdk
from qcsope.integration.layout_io import LayoutGraph, LayoutIO, check_design_rules, check_layout_vs_qhdl
from qcsope.integration.pdk import PDKAdapter, YamlPDK, fabrication_overlay, load_pdk
from qcsope.integration.profiles import CapabilityProfile, ProfileRegistry, register_migration
from qcsope.integration.suggest import PartSubstitution, suggest_parts
from qcsope.integration.touchstone import export_s_parameters, read_touchstone

__all__ = [
    "Assembly",
    "BomLine",
    "CapabilityProfile",
    "DataPack",
    "LayoutGraph",
    "LayoutIO",
    "PDKAdapter",
    "PartBinding",
    "PartCatalog",
    "PartDefinition",
    "PartSubstitution",
    "ProfileRegistry",
    "YamlPDK",
    "activate",
    "active_pack",
    "assemble",
    "bom_lines",
    "bom_warnings",
    "check_design_rules",
    "check_layout_vs_qhdl",
    "discover",
    "export_bom",
    "export_gdsfactory",
    "export_s_parameters",
    "fabrication_overlay",
    "gdsfactory_component",
    "gdsfactory_pdk",
    "load_pdk",
    "open_pack",
    "register_migration",
    "resolve_document",
    "suggest_parts",
]

register_binding_resolver(resolve_document)
register_s_parameter_reader(read_touchstone)
