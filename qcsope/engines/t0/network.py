"""由 QHDL 連線圖組裝線性光路（spec §9.3 步驟 1）。

Assemble a linear optical network from the QHDL connection graph (spec §9.3 step 1).

每個元件以 ``derive_dynamics`` 推導作用；光子沿連線傳播，振幅在探測器輸入端相干相加。
偏振以模式標籤後綴表示（``in.H``）：沒有偏振後綴的元件對每個偏振作用相同（純量）。
Each component derives its action with ``derive_dynamics``; photons propagate along connections and
amplitudes add coherently at detector inputs. Polarization is a mode-label suffix (``in.H``);
components without one act identically (as a scalar) on every polarization.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

import numpy as np

from qcsope.engines.t0.fock import LinearOpticalNetwork
from qcsope.errors import BackendError, choices
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.physics import (
    NOMINAL_ENVIRONMENT,
    EnvironmentSample,
    PhysicalComponent,
    build_component,
    component_params,
)
from qcsope.physics.base import C_LIGHT, ComponentAction, DetectorPOVM, ModeTransfer, SourceEmission
from qcsope.physics.components.fiber import FiberDelayLine
from qcsope.physics.materials import get_material
from qcsope.physics.models import override_error, override_value_error

__all__ = [
    "FIBER_CONNECTIONS",
    "NetworkBuilder",
    "PortMode",
    "check_overrides",
    "mode_label",
    "override_problems",
]

#: overrides 中代表所有光纖連線的鍵（連線不是元件；noise budget 的 ``delay_loss`` 以此理想化其損耗）/
#: the overrides key standing for every fiber connection (connections are not components; the noise
#: budget's ``delay_loss`` group idealizes their loss through it)
FIBER_CONNECTIONS = "@fiber_connections"

_MAX_DEPTH = 256


def override_problems(
    rd: RealizedDevice, overrides: Mapping[str, Mapping[str, float]] | None
) -> tuple[str, ...]:
    """每個不能作用的覆寫（未知的元件或參數、非物理值）的說明；都正確為空 / why each override cannot act (an
    unknown component or parameter, an unphysical value); empty when every one can."""
    bad = []
    for c, params in (overrides or {}).items():
        if c == FIBER_CONNECTIONS and set(params) <= {"loss"}:
            bad += [f"{c}.loss = {v:g} (must be ≥ 0)" for v in params.values() if not v >= 0.0]
        elif (why := override_error(rd, c, params) or override_value_error(rd, c, params)) is not None:
            bad.append(why)
    return tuple(bad)


def check_overrides(rd: RealizedDevice, overrides: Mapping[str, Mapping[str, float]] | None) -> None:
    """通道萃取的覆寫檢查（spec §3 P8）：拼錯的名稱不得沒有作用 / the override check of the channel
    extractions (spec §3 P8): a misspelt name must not be a silent no-op.

    Raises:
        ValueError: 未知的元件或參數，或非物理值 / unknown component or parameter, or unphysical value.
    """
    if bad := override_problems(rd, overrides):
        raise ValueError(f"無效的覆寫 / invalid overrides: {'; '.join(bad)}")


@dataclass(frozen=True, slots=True)
class PortMode:
    """一個埠上的一個偏振模式 / one polarization mode on one port."""

    port: str  # "元件.埠" / "component.port"
    pol: str = ""


def mode_label(cid: str, pol: str) -> str:
    """探測器模式標籤 / detector mode label."""
    return f"{cid}:{pol}" if pol else cid


class NetworkBuilder:
    """把裝置在一組控制設定與環境樣本下組成光路 / builds the device's optical network.

    Args:
        rd: 實際模擬的裝置實體 / the device instance being simulated.
        runtime: 控制設定（PIR 的 static settings 已寫入）/ control settings.
        env: 環境樣本 / environment sample.
        wavelength_m: 求值波長 / wavelength.
        overrides: 元件 id → 參數 → SI 值（noise budget 的理想化）/ per-component overrides.
    """

    def __init__(
        self,
        rd: RealizedDevice,
        runtime: RuntimeState | None = None,
        env: EnvironmentSample = NOMINAL_ENVIRONMENT,
        wavelength_m: float = 925e-9,
        overrides: Mapping[str, Mapping[str, float]] | None = None,
        fidelity: Mapping[str, str] | None = None,
    ) -> None:
        self.rd = rd
        self.runtime = runtime
        self.env = env
        self.wavelength_m = wavelength_m
        self.overrides = {k: dict(v) for k, v in (overrides or {}).items()}
        self.fidelity = dict(fidelity or {})
        self._models: dict[str, PhysicalComponent] = {}
        self._actions: dict[str, ComponentAction] = {}
        self._open_outputs: frozenset[str] = frozenset()

    # -- components ------------------------------------------------------------------------------
    def model(self, cid: str) -> PhysicalComponent:
        """元件模型（快取）/ component model (cached)."""
        if cid not in self._models:
            m = build_component(self.rd, cid)
            if cid in self.fidelity and self.fidelity[cid] != m.fidelity:
                m = type(m)(cid, self.fidelity[cid], m.settings)
            self._models[cid] = m
        return self._models[cid]

    def params(self, cid: str) -> dict[str, ResolvedParam]:
        """有效參數（含 runtime 與 overrides）/ effective parameters incl. runtime and overrides."""
        return component_params(self.rd, cid, self.runtime, self.overrides)

    def action(self, cid: str) -> ComponentAction:
        """元件作用（快取）/ component action (cached)."""
        if cid not in self._actions:
            self._actions[cid] = self.model(cid).derive_dynamics(
                self.params(cid), self.env, self.wavelength_m
            )
        return self._actions[cid]

    def components_of(self, kind: type) -> tuple[str, ...]:
        """作用為某型別的元件 / components whose action has the given type."""
        out = []
        for cid, comp in self.rd.device.components.items():
            try:
                act = self.action(cid)
            except Exception:
                del comp
                continue
            if isinstance(act, kind):
                out.append(cid)
        return tuple(sorted(out))

    def sources(self) -> tuple[str, ...]:
        """光源 / sources."""
        return self.components_of(SourceEmission)

    def detectors(self) -> tuple[str, ...]:
        """探測器 / detectors."""
        return self.components_of(DetectorPOVM)

    # -- propagation -----------------------------------------------------------------------------
    def _medium_factor(self, src_cid: str, length: float | None, medium: str | None) -> tuple[complex, float]:
        """連線介質的振幅與群延遲 / amplitude and group delay of a connection medium.

        光纖連線：群延遲 n_g L / c 在每個精度層級都存在（時序是物理事實）；L1 以上另有傳播相位與
        熔融石英的本徵 Rayleigh 散射損耗 α = A/λ⁴（連線沒有自己的損耗參數）。
        Fiber connections: the group delay n_g L / c exists at every fidelity level; above L0 they add
        the propagation phase and the intrinsic Rayleigh loss of fused silica (connections carry no
        loss parameter of their own).
        """
        if length is None or medium in (None, "electrical"):
            return 1.0 + 0j, 0.0
        if medium == "fiber":
            fiber = FiberDelayLine(f"{src_cid}->fiber", "L1")
            silica = get_material("SiO2")
            p = {
                "length": ResolvedParam("fiber.length", length, None, "design", "connection"),
                "loss": ResolvedParam(
                    "fiber.loss",
                    self.overrides.get(FIBER_CONNECTIONS, {}).get(
                        "loss", silica.rayleigh_attenuation(self.wavelength_m)
                    ),
                    None,
                    "design",
                    "SiO2 Rayleigh",
                ),
            }
            act = fiber.derive_dynamics(p, self.env, self.wavelength_m)
            if self.rd.device.components[src_cid].fidelity == "L0":
                return 1.0 + 0j, act.group_delay_s[0]
            return complex(act.matrix[0, 0]), act.group_delay_s[0]
        if self.rd.device.components[src_cid].fidelity == "L0":
            return 1.0 + 0j, length / C_LIGHT
        phase = 2.0 * math.pi * length / self.wavelength_m
        return complex(np.exp(1j * phase)), length / C_LIGHT

    def _propagate(
        self,
        mode: PortMode,
        amp: complex,
        delay: float,
        acc: dict[tuple[str, str], list[complex]],
        depth: int,
    ) -> None:
        if amp == 0 or depth > _MAX_DEPTH:
            if depth > _MAX_DEPTH:
                raise BackendError(
                    "BACK-E002",
                    "光路有迴圈",
                    "the optical network has a loop",
                    f"檢查 connections：由 {mode.port} 出發的光經過 {_MAX_DEPTH} 個元件仍沒有到達探測器；移"
                    "除繞回前面元件的連線",
                    f"look at connections: light from {mode.port} passed {_MAX_DEPTH} parts without "
                    "reaching a detector; remove the connection that leads back to an earlier part",
                )
            return
        cid, _, pname = mode.port.partition(".")
        comp = self.rd.device.components.get(cid)
        if comp is None:
            raise BackendError(
                "BACK-E002",
                f"沒有元件 {cid}",
                f"no component {cid}",
                f"把埠寫成 <元件 id>.<埠>；此裝置的元件：{choices(self.rd.device.components, cid)}",
                "write the port as <component id>.<port>; components of this device: "
                f"{choices(self.rd.device.components, cid)}",
            )
        port = comp.port(pname)
        kind = port.kind if port is not None else ("optical_out" if pname.startswith("out") else "optical_in")
        if kind == "optical_out":
            if mode.port in self._open_outputs:
                # 基元的輸出 qubit 模式（不接探測器）/ a primitive's output-qubit mode (no detector)
                self._record(acc, (mode.port, mode.pol), amp, delay)
                return
            for e in self.rd.device.graph.outgoing(mode.port):
                f, d = self._medium_factor(cid, e.length_m, e.medium)
                self._propagate(PortMode(e.dst, mode.pol), amp * f, delay + d, acc, depth + 1)
            return
        act = self.action(cid)
        if isinstance(act, DetectorPOVM):
            self._record(acc, (cid, mode.pol), amp, delay)
            return
        if not isinstance(act, ModeTransfer):
            raise BackendError(
                "BACK-E002",
                f"{cid} 不是線性光學元件",
                f"{cid} is not a linear-optical component",
                f"{cid} 是 {comp.type}；把光路的連線改接到分光器、相移器、波片、光纖或探測器",
                f"{cid} is a {comp.type}; connect the optical path to a splitter, phase shifter, wave "
                "plate, fiber or detector instead",
            )
        resolved = any("." in m for m in act.modes_in)
        label = f"{pname}.{mode.pol}" if resolved else pname
        if label not in act.modes_in:
            raise BackendError(
                "BACK-E002",
                f"{cid} 沒有輸入模式 {label}（偏振元件需要有偏振的光子）",
                f"{cid} has no input mode {label} (polarization components need polarized photons)",
                f"{cid} 接受的輸入模式：{', '.join(act.modes_in)}；給光源設定偏振，或把連線改到這些埠",
                f"input modes of {cid}: {', '.join(act.modes_in)}; give the source a polarization, or "
                "connect to one of these ports",
            )
        col = act.modes_in.index(label)
        for j, out in enumerate(act.modes_out):
            s = complex(act.matrix[j, col])
            if s == 0:
                continue
            if "." in out:
                p_out, pol_out = out.split(".", 1)
            else:
                p_out, pol_out = out, mode.pol
            self._propagate(
                PortMode(f"{cid}.{p_out}", pol_out), amp * s, delay + act.group_delay_s[j], acc, depth + 1
            )

    @staticmethod
    def _record(
        acc: dict[tuple[str, str], list[complex]], key: tuple[str, str], amp: complex, delay: float
    ) -> None:
        # [振幅, Σ w·延遲, Σ w]（後兩者以實部儲存）/ [amplitude, Σ w·delay, Σ w] (real parts)
        slot = acc.setdefault(key, [0j, 0j, 0j])
        w = abs(amp) ** 2
        slot[0] += amp
        slot[1] += w * delay
        slot[2] += w

    def network(
        self,
        starts: Sequence[PortMode],
        detector_modes: Sequence[tuple[str, str]] | None = None,
        open_outputs: Sequence[str] = (),
    ) -> LinearOpticalNetwork:
        """由起始模式到探測器模式（與開放輸出埠）的轉換矩陣 / transfer matrix to detector modes.

        Args:
            open_outputs: 不接探測器、作為輸出模式保留的埠（``元件.埠``），標籤為埠名 /
                unconnected ports kept as output modes, labelled by the port name.
        """
        self._open_outputs = frozenset(open_outputs)
        cols: list[dict[tuple[str, str], list[complex]]] = []
        for st in starts:
            acc: dict[tuple[str, str], list[complex]] = {}
            self._propagate(st, 1.0 + 0j, 0.0, acc, 0)
            cols.append(acc)
        keys = sorted({k for c in cols for k in c}) if detector_modes is None else list(detector_modes)
        s = np.zeros((len(keys), len(starts)), dtype=np.complex128)
        delays = np.zeros(len(keys))
        for i, k in enumerate(keys):
            wsum, dsum = 0.0, 0.0
            for j, c in enumerate(cols):
                if k in c:
                    s[i, j] = c[k][0]
                    dsum += c[k][1].real
                    wsum += c[k][2].real
            delays[i] = dsum / wsum if wsum > 0 else 0.0
        in_delays = np.zeros(len(starts))
        for j, c in enumerate(cols):
            w = sum(v[2].real for k, v in c.items() if k in keys)
            d = sum(v[1].real for k, v in c.items() if k in keys)
            in_delays[j] = d / w if w > 0 else 0.0
        labels_in = tuple(f"{st.port}:{st.pol}" if st.pol else st.port for st in starts)
        labels_out = tuple(mode_label(c, p) for c, p in keys)
        return LinearOpticalNetwork(s, labels_in, labels_out, delays, in_delays)

    def spectral_network(
        self,
        starts: Sequence[PortMode],
        wavelengths_m: Sequence[float],
        detector_modes: Sequence[tuple[str, str]] | None = None,
        open_outputs: Sequence[str] = (),
    ) -> LinearOpticalNetwork:
        """頻率格點上的光路：每個波長重新推導所有元件作用（spec §7.2、§7.8、§8.1）。
        The network on a frequency grid: every component action is re-derived at each wavelength.

        傳播相位 φ(ω) = n_eff(ω) ω L / c（含群延遲與 GVD）、波片延遲 Γ(λ) 等色散都來自元件模型本身；
        回傳的 ``S`` 為本建構器波長的矩陣，``spectral[k]`` 為 ``wavelengths_m[k]`` 的矩陣，輸出模式
        以中心波長的模式為準。Dispersion (propagation phase incl. group delay and GVD, waveplate
        retardance Γ(λ), …) comes from the component models themselves; ``S`` is the matrix at this
        builder's wavelength and ``spectral[k]`` the one at ``wavelengths_m[k]``, on the centre
        network's output modes.
        """
        centre = self.network(starts, detector_modes, open_outputs)
        keys = [
            (lab.split(":", 1)[0], lab.split(":", 1)[1]) if ":" in lab else (lab, "")
            for lab in centre.modes_out
        ]
        if detector_modes is not None:
            keys = list(detector_modes)
        mats = []
        for lam in wavelengths_m:
            nb = NetworkBuilder(self.rd, self.runtime, self.env, float(lam), self.overrides, self.fidelity)
            mats.append(nb.network(starts, keys, open_outputs).S)
        return replace(centre, spectral=np.stack(mats).astype(np.complex128))
