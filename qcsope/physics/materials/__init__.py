"""材料色散（spec §7.1）/ material dispersion (spec §7.1)."""

from qcsope.physics.materials.sellmeier import (
    AIR,
    DispersionAxis,
    Material,
    air_index,
    get_material,
    group_index,
    material_names,
    refractive_index,
)

__all__ = [
    "AIR",
    "DispersionAxis",
    "Material",
    "air_index",
    "get_material",
    "group_index",
    "material_names",
    "refractive_index",
]
