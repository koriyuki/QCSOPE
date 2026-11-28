"""物理模型：材料、波導、元件、光源、探測器、環境（spec §7，CP2–CP4）。

Physics models: materials, waveguides, components, sources, detectors, environment (spec §7, CP2-CP4).

CP2 提供線性光學：材料色散、模式求解、波導、耦合器、熱光相移器、MZI、EO、光纖、自由空間、
波片、PBS 與損耗擴張。物理層不得使用理想閘矩陣（spec P1、§23.4）。
CP2 provides linear optics: material dispersion, mode solving, waveguides, couplers, thermo-optic
shifters, MZIs, EO, fiber, free space, wave plates, PBS and the loss dilation. The physics layer
never uses ideal gate matrices.

::

    from qcsope.hardware import load_device
    from qcsope.physics import build_component, component_params, NOMINAL_ENVIRONMENT
    rd = load_device("devices/photonic/p1_single_qubit.qhdl.yaml").realize(0)
    mzi = build_component(rd, "mzi_q0")
    action = mzi.derive_dynamics(component_params(rd, "mzi_q0"), NOMINAL_ENVIRONMENT, 925e-9)
"""

from qcsope.physics.base import ComponentAction, ModeTransfer, PhysicalComponent
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.linear import dilate, max_singular_value, survival_probabilities, unitarity_error
from qcsope.physics.models import MODEL_REGISTRY, build_component, component_params, component_settings

__all__ = [
    "MODEL_REGISTRY",
    "NOMINAL_ENVIRONMENT",
    "ComponentAction",
    "EnvironmentSample",
    "ModeTransfer",
    "PhysicalComponent",
    "build_component",
    "component_params",
    "component_settings",
    "dilate",
    "max_singular_value",
    "survival_probabilities",
    "unitarity_error",
]
