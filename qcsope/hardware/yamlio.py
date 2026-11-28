"""QHDL 的 YAML 讀取：YAML 1.2 數字規則的 safe loader。

YAML loading for QHDL: a safe loader with YAML 1.2 number rules.

PyYAML 遵循 YAML 1.1，``1.2e4``（指數無正負號）會被讀成字串；spec §6.1 規定 QHDL 是 YAML 1.2，
因此這裡加入 1.2 的浮點數規則。只使用 ``SafeLoader``（spec §23.5：不得任意建構物件）。
PyYAML follows YAML 1.1, where ``1.2e4`` (unsigned exponent) is read as a string; spec §6.1 says QHDL
is YAML 1.2, so the 1.2 float rule is added here. Only ``SafeLoader`` is used (spec §23.5).
"""

from __future__ import annotations

import re
from typing import Any

import yaml

__all__ = ["safe_load"]


class _QHDLLoader(yaml.SafeLoader):
    """SafeLoader + YAML 1.2 浮點數 / SafeLoader with YAML 1.2 floats."""


_FLOAT_12 = re.compile(
    r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?
    |[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)
    |\.[0-9_]+(?:[eE][-+]?[0-9]+)?
    |[-+]?\.(?:inf|Inf|INF)
    |\.(?:nan|NaN|NAN))$""",
    re.VERBOSE,
)
_QHDLLoader.add_implicit_resolver("tag:yaml.org,2002:float", _FLOAT_12, list("-+0123456789."))


def safe_load(text: str) -> Any:
    """以 YAML 1.2 數字規則安全載入 / safely load with YAML 1.2 number rules."""
    return yaml.load(text, Loader=_QHDLLoader)
