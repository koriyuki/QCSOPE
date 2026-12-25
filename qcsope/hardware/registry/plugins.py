"""plugin 的 entry-point 探索（spec §5.5、§23.5 規則 3）。

Plug-in entry-point discovery (spec §5.5, §23.5 rule 3).

探索只發生在邊界：每一層在需要時呼叫 :func:`plugin_objects` 讀取自己的群組，結果填入該層的明確字典
（REGISTRY、MODEL_REGISTRY、PIR_DIALECTS…）。核心程式不以名稱動態派發。
Discovery happens only at the boundary: each layer reads its own group with :func:`plugin_objects`
when needed and fills its explicit dictionary. The core never dispatches dynamically by name.

群組 / groups:

* ``qcsope.components`` — 回傳 :class:`ComponentPlugin` 的函式 / a function returning a ComponentPlugin
* ``qcsope.physics_models`` — Hamiltonian / Lindblad 模型建構函式 / Hamiltonian/Lindblad model builders
* ``qcsope.path_generators`` — 架構專屬編譯器（§10.6）/ architecture-specific compilers
* ``qcsope.channel_extractors`` — 由物理模型求出程式的結果 / program outcomes from the physics
* ``qcsope.pir_dialects`` — 架構專屬 PIR 指令集 / architecture-specific PIR instruction sets

尚未安裝為套件的 plugin（例如測試）可以用 :func:`register_plugin_object` 直接登錄。
Plug-ins that are not installed as packages (e.g. in tests) can register with
:func:`register_plugin_object`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import entry_points
from typing import Any, ClassVar, Protocol, TypeVar

from qcsope.hardware.registry.fields import ComponentSpec

__all__ = [
    "ENTRY_POINT_GROUPS",
    "ComponentPlugin",
    "add_unique",
    "load_component_specs",
    "plugin_objects",
    "register_plugin_object",
    "reset_plugin_cache",
]

ENTRY_POINT_GROUPS: tuple[str, ...] = (
    "qcsope.components",
    "qcsope.physics_models",
    "qcsope.path_generators",
    "qcsope.channel_extractors",
    "qcsope.pir_dialects",
)


class ComponentModel(Protocol):
    """plugin 的物理模型類別（``PhysicalComponent`` 子類別；hardware 在 physics 之下，只能以協定表示）。
    A plug-in's physics model class (a ``PhysicalComponent`` subclass; hardware sits below physics,
    so it is a protocol)."""

    type_name: ClassVar[str]


@dataclass(frozen=True, slots=True)
class ComponentPlugin:
    """``qcsope.components`` 群組的內容 / content of the ``qcsope.components`` group.

    Attributes:
        specs: 元件型別規格 / component-type specs.
        models: type 名稱 → PhysicalComponent 子類別 / type name → PhysicalComponent subclass.
        effects: 此 plugin 的物理效應詞彙，皆為 ``<namespace>:<term>``（spec §5.5）/ the plug-in's
            physical-effect terms, all ``<namespace>:<term>`` (spec §5.5).
        namespace: 效應詞彙的命名空間 = plugin 的架構名 / effect namespace = the architecture name.
        noise_groups: noise budget 誤差群組 ``<namespace>:<group>`` → (元件型別, 參數, 理想值) 規則
            （spec §5.5、§17）；理想值 None = 控制系統所知的值，用來理想化抽樣的製程偏差 / noise-budget error
            groups ``<namespace>:<group>`` → rules of (component type, parameter, ideal value); the ideal
            value None is the value the control system knows, which idealizes a sampled fabrication deviation.
        noise_exclusions: 沒有辦法單獨理想化的誤差來源 ``<namespace>:<group>`` → (元件型別, 參數, 原因)；元件的
            該參數不為 0 時，noise budget 把它與原因列在 ``excluded`` / error sources that cannot be idealized
            on their own → (component type, parameter, reason); listed with the reason under ``excluded`` of
            a noise budget when a component has a non-zero value of the parameter.
    """

    specs: tuple[ComponentSpec, ...]
    models: Mapping[str, type[ComponentModel]] = field(default_factory=dict)
    effects: tuple[str, ...] = ()
    namespace: str = ""
    noise_groups: Mapping[str, tuple[tuple[str, str, float | None], ...]] = field(default_factory=dict)
    noise_exclusions: Mapping[str, tuple[str, str, str]] = field(default_factory=dict)


_MANUAL: dict[str, dict[str, Any]] = {g: {} for g in ENTRY_POINT_GROUPS}
_CACHE: dict[str, dict[str, Any]] = {}


def register_plugin_object(group: str, name: str, obj: Any) -> None:
    """不經 entry point 直接登錄 / register without an entry point.

    Raises:
        KeyError: 未知群組 / unknown group.
    """
    if group not in _MANUAL:
        raise KeyError(f"unknown plug-in group {group!r} / 未知的 plugin 群組")
    _MANUAL[group][name] = obj
    _CACHE.pop(group, None)


def reset_plugin_cache() -> None:
    """清除探索快取（測試用）/ clear the discovery cache (for tests)."""
    _CACHE.clear()


T = TypeVar("T")


def add_unique(table: dict[str, T], name: str, obj: T, what: str) -> None:
    """把 ``obj`` 以 ``name`` 填入字典；名稱已被別的物件占用時報錯，不默默忽略其中一個。
    Put ``obj`` into the table under ``name``; a name another object already holds is an error, so that
    neither is silently ignored.

    Raises:
        ValueError: 名稱已被占用 / the name is taken.
    """
    if table.setdefault(name, obj) != obj:
        raise ValueError(
            f"{what} {name!r} is already registered; a plug-in must use a name of its own (spec §5.5) / "
            "名稱已登錄，plugin 必須使用自己的名稱"
        )


def plugin_objects(group: str) -> dict[str, Any]:
    """群組中所有 plugin 物件（依名稱排序；手動登錄的優先）/ all plug-in objects of a group.

    Raises:
        KeyError: 未知群組 / unknown group.
        ValueError: 兩個已安裝的 plugin 使用同一個名稱 / two installed plug-ins use the same name.
    """
    if group not in _MANUAL:
        raise KeyError(f"unknown plug-in group {group!r} / 未知的 plugin 群組")
    if group not in _CACHE:
        found: dict[str, Any] = {}
        source: dict[str, str] = {}
        for ep in sorted(entry_points(group=group), key=lambda e: e.name):
            # 同一個套件可能被看到兩次（editable 安裝加上 PYTHONPATH）/ one package may be seen twice (an
            # editable install plus PYTHONPATH)
            if source.setdefault(ep.name, ep.value) != ep.value:
                raise ValueError(
                    f"two installed plug-ins define {group}:{ep.name}: {source[ep.name]} and {ep.value} / "
                    "兩個已安裝的 plugin 使用同一個名稱"
                )
            found[ep.name] = ep.load()
        found.update(_MANUAL[group])
        _CACHE[group] = found
    return dict(_CACHE[group])


def _of_architecture(architecture: str) -> list[ComponentPlugin]:
    """此架構的 plugin，群組名稱已檢查 / the architecture's plug-ins, with their group names checked.

    Raises:
        ValueError: 群組名稱沒有該 plugin 的命名空間 / a group name without the plug-in's namespace.
    """
    out = []
    for obj in plugin_objects("qcsope.components").values():
        plugin = obj() if callable(obj) else obj
        if not isinstance(plugin, ComponentPlugin) or plugin.namespace != architecture:
            continue
        for name in (*plugin.noise_groups, *plugin.noise_exclusions):
            if not name.startswith(f"{plugin.namespace}:"):
                raise ValueError(
                    f"noise group {name!r} must be namespaced {plugin.namespace!r}: (spec §5.5) / "
                    "誤差群組須帶 plugin 的命名空間"
                )
        out.append(plugin)
    return out


def plugin_noise_groups(architecture: str) -> dict[str, tuple[tuple[str, str, float | None], ...]]:
    """此架構的 plugin 所登錄的 noise budget 群組（spec §5.5）/ the noise-budget groups registered by
    the plug-ins of this architecture.

    Raises:
        ValueError: 群組名稱沒有該 plugin 的命名空間 / a group name without the plug-in's namespace.
    """
    return {
        name: tuple((str(t), str(q), None if v is None else float(v)) for t, q, v in rules)
        for plugin in _of_architecture(architecture)
        for name, rules in plugin.noise_groups.items()
    }


def plugin_noise_exclusions(architecture: str) -> dict[str, tuple[str, str, str]]:
    """此架構的 plugin 宣告為無法單獨理想化的誤差來源 / the error sources that the architecture's plug-ins
    declare impossible to idealize on their own.

    Raises:
        ValueError: 名稱沒有該 plugin 的命名空間 / a name without the plug-in's namespace.
    """
    return {k: v for plugin in _of_architecture(architecture) for k, v in plugin.noise_exclusions.items()}


def load_component_specs(registry: dict[str, ComponentSpec]) -> tuple[str, ...]:
    """把 ``qcsope.components`` 的規格填入 registry，並登錄其效應詞彙；回傳新加入的型別。
    Fill ``registry`` from the ``qcsope.components`` group and register its effect terms.

    Raises:
        TypeError: entry point 沒有回傳 ComponentPlugin / an entry point without a ComponentPlugin.
        ValueError: 命名空間不是 plugin 的架構名，或型別名稱已被核心或另一個 plugin 使用 / a namespace that is
            not the plug-in's architecture, or a type name the core or another plug-in already uses.
    """
    from qcsope.hardware.registry import register_spec  # 避免循環匯入 / avoid an import cycle
    from qcsope.provenance.vocabulary import register_effects

    added: list[str] = []
    owner: dict[str, str] = {}
    for entry, obj in plugin_objects("qcsope.components").items():
        plugin = obj() if callable(obj) else obj
        if not isinstance(plugin, ComponentPlugin):
            raise TypeError(
                "qcsope.components entry points must yield a ComponentPlugin / 須回傳 ComponentPlugin"
            )
        if plugin.effects or plugin.namespace or plugin.noise_groups or plugin.noise_exclusions:
            archs = {spec.architecture for spec in plugin.specs}
            if archs != {plugin.namespace}:
                raise ValueError(
                    f"effect namespace {plugin.namespace!r} must be the plug-in's architecture {sorted(archs)} "
                    "(spec §5.5) / 效應 namespace 須為 plugin 的架構名"
                )
        if plugin.effects:
            register_effects(plugin.namespace, plugin.effects)
        for spec in plugin.specs:
            name = spec.type_name
            if name in owner or registry.get(name, spec) != spec:
                other = f"plug-in {owner[name]!r}" if name in owner else "QCSOPE itself or an earlier plug-in"
                raise ValueError(
                    f"plug-in {entry!r} defines the component type {name!r}, which {other} already defines; "
                    "rename it or uninstall one of them (spec §5.5) / 元件型別名稱重複：請改名，或移除其中一個 "
                    "plugin"
                )
            owner[name] = entry
            if name not in registry:  # 重複載入時已在其中 / already there when loaded again
                register_spec(spec, registry)
                added.append(name)
    return tuple(added)
