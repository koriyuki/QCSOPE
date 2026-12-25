"""QHDL 的 YAML 讀取：YAML 1.2 數字與布林規則、不接受重複 key 的 safe loader。

YAML loading for QHDL: a safe loader with YAML 1.2 number and boolean rules that refuses duplicate keys.

PyYAML 遵循 YAML 1.1，``1.2e4``（指數無正負號）會被讀成字串；spec §6.1 規定 QHDL 是 YAML 1.2，
因此這裡以 1.2 的規則取代：``010`` 是 10、``0o17`` 是 15、``12:30`` 是字串（底線分隔仍接受）；布林只有 ``true`` 與
``false``，``yes``／``no``／``on``／``off`` 是字串。
YAML 1.2 要求對應表的 key 唯一；重複時報錯（``<<`` 合併除外）。只使用 ``SafeLoader``（spec §23.5：不得任意建構物件）。
PyYAML follows YAML 1.1, where ``1.2e4`` (unsigned exponent) is read as a string; spec §6.1 says QHDL
is YAML 1.2, so the 1.2 rules replace them: ``010`` is 10, ``0o17`` is 15 and ``12:30`` a string
(underscore separators stay accepted); only ``true`` and ``false`` are booleans, ``yes`` / ``no`` / ``on`` /
``off`` are strings. YAML 1.2 demands unique mapping keys, so a
duplicate is an error (``<<`` merges excepted). Every failure is a ``yaml.YAMLError``. Only ``SafeLoader``
is used (spec §23.5).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

__all__ = ["load_file", "safe_load"]


class _QHDLLoader(yaml.SafeLoader):
    """SafeLoader + YAML 1.2 數字、布林 + 唯一 key / SafeLoader with YAML 1.2 numbers, booleans, unique keys."""

    def compose_mapping_node(self, anchor: Any) -> yaml.MappingNode:
        node = super().compose_mapping_node(anchor)
        seen: dict[tuple[str, str], Any] = {}
        for key, _ in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag == "tag:yaml.org,2002:merge":
                continue
            first = seen.setdefault((key.tag, key.value), key.start_mark)
            if first is not key.start_mark:
                raise yaml.constructor.ConstructorError(
                    f"第一個在第 {first.line + 1} 行 / first defined on line {first.line + 1}",
                    first,
                    f"重複的 key '{key.value}' / duplicate key '{key.value}'",
                    key.start_mark,
                )
        return node

    def construct_yaml_int(self, node: yaml.ScalarNode) -> int:
        text = str(self.construct_scalar(node)).replace("_", "")
        return int(text, {"0o": 8, "0x": 16}.get(text[:2], 10))


_FLOAT_12 = re.compile(
    r"""^(?:[-+]?(?:[0-9][0-9_]*)\.[0-9_]*(?:[eE][-+]?[0-9]+)?
    |[-+]?(?:[0-9][0-9_]*)(?:[eE][-+]?[0-9]+)
    |[-+]?\.[0-9][0-9_]*(?:[eE][-+]?[0-9]+)?
    |[-+]?\.(?:inf|Inf|INF)
    |\.(?:nan|NaN|NAN))$""",
    re.VERBOSE,
)
_INT_12 = re.compile(r"^(?:[-+]?[0-9][0-9_]*|0o[0-7]+|0x[0-9a-fA-F]+)$")
_BOOL_12 = re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$")
_FLOAT, _INT, _BOOL = (f"tag:yaml.org,2002:{t}" for t in ("float", "int", "bool"))
# 移除 YAML 1.1 的數字與布林規則（八進位 010、六十進位 12:30、yes/no/on/off）/ drop the YAML 1.1 number and
# boolean rules (octal 010, base-60 12:30, yes/no/on/off)
_QHDLLoader.yaml_implicit_resolvers = {
    first: [(tag, rx) for tag, rx in rules if tag not in (_FLOAT, _INT, _BOOL)]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_QHDLLoader.add_implicit_resolver(_INT, _INT_12, list("-+0123456789"))
_QHDLLoader.add_implicit_resolver(_FLOAT, _FLOAT_12, list("-+0123456789."))
_QHDLLoader.add_implicit_resolver(_BOOL, _BOOL_12, list("tTfF"))
# YAML 1.1 的二進位、集合等型別不是任何 QHDL 欄位的值 / no QHDL field holds the YAML 1.1 binary, set or pair types
_NOT_QHDL = frozenset(f"tag:yaml.org,2002:{t}" for t in ("binary", "omap", "pairs", "set"))
_QHDLLoader.yaml_constructors = {
    tag: make for tag, make in yaml.SafeLoader.yaml_constructors.items() if tag not in _NOT_QHDL
}
_QHDLLoader.add_constructor(_INT, _QHDLLoader.construct_yaml_int)


def safe_load(text: str) -> Any:
    """以 YAML 1.2 數字與布林規則安全載入 / safely load with YAML 1.2 number and boolean rules.

    Raises:
        yaml.YAMLError: 語法錯誤、重複的 key、無法轉換的值（如 ``2027-13-45``）、``!!binary`` 等標籤、巢狀過深 /
            syntax errors, duplicate keys, values that cannot be converted (such as ``2027-13-45``), tags
            such as ``!!binary``, too deep nesting.
    """
    try:
        return yaml.load(text, Loader=_QHDLLoader)
    except RecursionError as exc:
        raise yaml.YAMLError("巢狀過深 / nested too deeply") from exc
    except (ValueError, OverflowError) as exc:
        raise yaml.YAMLError(f"無法轉換的值 / a value cannot be converted: {exc}") from exc


def load_file(path: Path) -> Any:
    """讀取 UTF-8 的 YAML 檔 / load a UTF-8 YAML file.

    Raises:
        OSError: 無法讀取 / unreadable file.
        yaml.YAMLError: 不是 UTF-8（例如以 cp950 或 UTF-16 儲存），或 :func:`safe_load` 的錯誤 / not UTF-8
            (saved as cp950 or UTF-16, say), or any :func:`safe_load` error.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise yaml.YAMLError(
            f"檔案不是 UTF-8，請以 UTF-8 另存 / the file is not UTF-8, save it as UTF-8 ({exc})"
        ) from exc
    return safe_load(text)
