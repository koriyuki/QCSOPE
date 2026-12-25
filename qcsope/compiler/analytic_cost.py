"""P4.5 成本的 L1 解析層（spec §10.6 ``cost_model_tier="analytic"``，§4.1 L1 列）。

L1 analytic tier of the P4.5 cost (spec §10.6 ``cost_model_tier="analytic"``; §4.1 L1 row: efficiency
chain, analytic g2 and M).

每個基元以「L0 組合機率 × 效率鏈」估計，不做多光子模擬 / every primitive is estimated as its L0
combinatorial probability times an efficiency chain, without a multi-photon simulation:

* 效率鏈 / efficiency chain：光源的單光子機率 p₁（光源 L1 模型的光子數分布）× 晶片透射（實現裝置
  的單光子傳遞矩陣 Σ_o |S_oi|²，含 L1 傳播與元件損耗）× 探測器效率（探測器 POVM）/ the source's
  single-photon probability p₁ × the chip transmission from the single-photon transfer matrix × the
  detector efficiency.
* 資源態 / resource states：2n 光子 GHZ-n 的 L0 預告機率 p₀ = 1/2^{2n−1}，真預告再乘上所有光子的效率
  / the L0 herald probability p₀ = 1/2^{2n−1} times every photon's efficiency for a true herald.
* fusion：II 為 1/2，Bell 對輔助 boosted 為 3/4；輔助 Bell 對以同一公式的預告後存在率加權，缺席時記為
  erasure / the boosted fusion's ancilla pair is weighted by its post-herald presence; absent → erasure.
* 量測模組 / measurement modules：單光子傳遞矩陣與探測器效率直接給出 erasure 與錯誤率（單光子量測沒有
  多光子干涉，除暗計數外與 T0 相同）/ the single-photon transfer matrix and the detector efficiencies
  give the erasure and error rates exactly (no multi-photon interference; equal to T0 but dark counts).

適用範圍與近似（spec P11、§7.17）/ validity and approximations:

* 光子遺失後形成的假預告不做多光子計算：真預告機率 p_true 一階正確，預告後的存在率只給區間
  [p_true / (p_true + 1 − η_all), η_o^{n_o}]，取中點，半寬計入不確定度 / heralds formed after a photon
  loss are not computed multi-photon: the true-herald probability is right to first order, and the
  post-herald presence is only bracketed; the midpoint is used and the half-width enters the uncertainty.
* 不可區分性 M < 1 的保真度只給區間：每個光子以 (1 − M)/2 的機率破壞干涉是下界，1 是上界；取中點，
  半寬計入不確定度 / for M < 1 the fidelity is only bracketed: each photon spoiling the interference
  with probability (1 − M)/2 is the lower bound and 1 the upper; the midpoint is used and the half-width
  enters the uncertainty.
* 參數不確定度（QHDL ``uncertainty``）以有限差分傳遞到每個量 / parameter uncertainties propagate by
  finite differences.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from qcsope.channels.primitives import P1_PRIMITIVES, PrimitiveRef
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.errors import CompileError
from qcsope.hardware import RealizedDevice
from qcsope.physics.base import DetectorPOVM, SourceEmission
from qcsope.physics.env_model import EnvironmentModel

__all__ = ["AnalyticCostModel", "AnalyticQuality", "ideal_fusion_success", "ideal_herald_probability"]

#: 不確定度來源：模型近似（保真度區間）/ uncertainty source of the L1 approximation itself
MODEL_TERM = "model:indistinguishability_bracket"
#: 不確定度來源：忽略的假預告（存在率區間）/ uncertainty source of the neglected false heralds
HERALD_TERM = "model:false_herald_bracket"

Overrides = Mapping[str, Mapping[str, float]]


def ideal_herald_probability(n_qubits: int) -> float:
    """2n 光子 GHZ-n（或 Bell 對 n = 2）的 L0 預告機率 1/2^{2n−1} / L0 herald probability."""
    return 1.0 / 2.0 ** (2 * n_qubits - 1)


def ideal_fusion_success(boosted: bool) -> float:
    """L0 fusion 成功率：線性光學 1/2，Bell 對輔助 3/4（Grice 2011）/ L0 fusion success."""
    return 0.75 if boosted else 0.5


@dataclass(frozen=True, slots=True)
class AnalyticQuality:
    """一個量的名義值與各不確定度來源造成的變化 / nominal values and their shift per uncertainty source.

    ``values`` 與 :func:`~qcsope.channels.primitives.preparation_quality` 等的元組同序；``deltas`` 是
    來源 → 同形狀的 1σ 變化 / ``values`` follows the tuples of ``preparation_quality`` etc.; ``deltas``
    maps a source to the 1σ change of each value.
    """

    values: tuple[float, ...]
    deltas: Mapping[str, tuple[float, ...]]

    def sigma(self) -> tuple[float, ...]:
        """各來源的平方和開根 / root-sum-square over the sources."""
        n = len(self.values)
        return tuple(math.sqrt(sum(d[i] ** 2 for d in self.deltas.values())) for i in range(n))


@dataclass(frozen=True, slots=True)
class _Chain:
    p1: float  # 光源單光子機率 / source single-photon probability (1 without a source)
    m: float  # 光源不可區分性 / source indistinguishability (1 without a source)
    t_in: tuple[float, ...]  # 每個輸入行的晶片透射（到探測器或開放輸出）/ chip transmission per input
    eta_det: float  # 探測器平均效率 / mean detector efficiency


class AnalyticCostModel:
    """以 L1 解析式計算基元品質（含不確定度）/ primitive qualities from L1 formulas, with uncertainty.

    Args:
        rd: 實現的裝置（與 T0 萃取用的相同）/ realized device (the one T0 extraction would use).
        inventory: ``ModuleInstruments.inv``（模組 → 基元）/ the FBQC inventory.
        wavelength_m: 波長 / wavelength.
        controls: 量測模組的控制合成（``ModuleInstruments.controls``）/ measurement control synthesis.
        ports: 量測模組的埠（``ModuleInstruments._ports`` 與 ``module_prefix``）/ measurement ports.
    """

    def __init__(
        self,
        rd: RealizedDevice,
        inventory: Any,
        wavelength_m: float,
        controls: Any,
        ports: Any,
    ) -> None:
        self.rd = rd
        self.inv = inventory
        self.wavelength_m = wavelength_m
        self._controls = controls
        self._ports = ports
        self._env = EnvironmentModel.from_device(rd).nominal()
        self._cache: dict[Any, Any] = {}

    # -- parameter uncertainty ----------------------------------------------------------------------
    def _uncertain_params(self, components: Sequence[str]) -> list[tuple[str, str, float, float]]:
        """(元件, 參數, 值, σ)：有 QHDL 不確定度的參數 / parameters that carry a QHDL uncertainty."""
        out = []
        for cid in components:
            comp = self.rd.device.components.get(cid)
            if comp is None:
                continue
            nb = NetworkBuilder(self.rd, self.rd.device.runtime_state(), self._env, self.wavelength_m)
            for name, rp in nb.params(cid).items():
                sig = rp.uncertainty_si
                if sig is not None and sig > 0 and math.isfinite(sig):
                    out.append((cid, name, rp.value_si, sig))
        return out

    def _propagate(
        self, components: Sequence[str], fn: Any, extra: Mapping[str, tuple[float, ...]] | None = None
    ) -> AnalyticQuality:
        """名義值 fn(None) 與每個不確定參數 +1σ 的變化 / nominal fn(None) and the change at +1σ."""
        nominal = tuple(float(x) for x in fn(None))
        deltas: dict[str, tuple[float, ...]] = {}
        for cid, name, value, sig in self._uncertain_params(components):
            shifted = tuple(float(x) for x in fn({cid: {name: value + sig}}))
            deltas[f"{cid}.{name}"] = tuple(b - a for a, b in zip(nominal, shifted, strict=True))
        deltas.update(extra or {})
        return AnalyticQuality(nominal, deltas)

    # -- efficiency chain ---------------------------------------------------------------------------
    def _chain(self, prim: PrimitiveRef, overrides: Overrides | None) -> _Chain:
        nb = NetworkBuilder(
            self.rd, self.rd.device.runtime_state(), self._env, self.wavelength_m, overrides or None
        )
        starts = [PortMode(p) for pair in prim.qubits_in for p in pair] + [PortMode(p) for p in prim.ancillas]
        outs = [p for pair in prim.qubits_out for p in pair]
        net = nb.network(
            starts, [(d, "") for d in prim.detectors] + [(p, "") for p in outs], open_outputs=outs
        )
        s = np.asarray(net.S, dtype=np.complex128)
        t_in = tuple(float(x) for x in (np.abs(s) ** 2).sum(axis=0))
        p1, m = 1.0, 1.0
        if prim.source is not None and prim.ancillas:
            em = nb.action(prim.source)
            if not isinstance(em, SourceEmission):
                raise TypeError(f"{prim.source} is not a source / 不是光源")
            p1 = float(sum(p for occ, p in em.distribution.items() if sum(occ) >= 1))
            m = float(em.internal.get("indistinguishability", em.internal.get("purity", 1.0)))
        effs = []
        for d in prim.detectors:
            act = nb.action(d)
            if isinstance(act, DetectorPOVM):
                effs.append(float(act.efficiency))
        eta = float(np.mean(effs)) if effs else 1.0
        return _Chain(p1, min(max(m, 0.0), 1.0), t_in, eta)

    @staticmethod
    def _fidelity_bracket(n_photons: int, m: float) -> tuple[float, float]:
        """(中點, 半寬)：下界 1 − n(1 − M)/2，上界 1 / (midpoint, half-width) of [1 − n(1−M)/2, 1]."""
        lower = max(1.0 - n_photons * (1.0 - m) / 2.0, 0.0)
        return 0.5 * (1.0 + lower), 0.5 * (1.0 - lower)

    def _prep_values(
        self, prim: PrimitiveRef, overrides: Overrides | None, edge: bool = False
    ) -> tuple[float, ...]:
        """(p_h, 假預告比例, 保真度, 保真度半寬)；``edge`` 取存在率區間的上端 / (herald, false fraction,
        fidelity, fidelity half-width); ``edge`` takes the top of the presence bracket.

        真預告 p_true = p₀ η_h^{n_h} η_o^{n_o}。預告後輸出光子都在的比例（存在率）介於
        p_true / (p_true + 1 − η_all) 與 η_o^{n_o} 之間：假預告需要至少一個光子遺失（機率 1 − η_all），
        上端忽略假預告。取中點 / the true-herald probability is p₀ η_h^{n_h} η_o^{n_o}; the fraction of
        heralds with every output photon present lies between p_true / (p_true + 1 − η_all) (a false
        herald needs a lost photon) and η_o^{n_o} (no false heralds); the midpoint is used.
        """
        c = self._chain(prim, overrides)
        n_q = len(prim.qubits_out)
        n_ph = prim.n_photons
        n_out = n_q  # 每個輸出 qubit 一個光子 / one photon per output qubit
        n_h = n_ph - n_out
        t = float(np.mean(c.t_in)) if c.t_in else 1.0
        eta_h = c.p1 * t * c.eta_det
        eta_o = c.p1 * t
        p_true = ideal_herald_probability(n_q) * eta_h**n_h * eta_o**n_out
        hi = eta_o**n_out
        all_survive = eta_h**n_h * eta_o**n_out
        lo = p_true / (p_true + 1.0 - all_survive) if p_true > 0 else 0.0
        present = hi if edge else 0.5 * (lo + hi)
        p_h = p_true / present if present > 0 else 0.0
        fid, half = self._fidelity_bracket(n_ph, c.m)
        return p_h, 1.0 - present, fid, half

    @staticmethod
    def _primitive(name: str, what: str) -> PrimitiveRef:
        """解析的 L1 鏈只認得 P1 基元；plug-in 產生器（``plugin:…``）沒有解析模型 / the analytic L1
        chain knows the P1 primitives only; plug-in generators (``plugin:…``) have no analytic model.

        Raises:
            CompileError: COMP-E020。
        """
        prim = P1_PRIMITIVES.get(name)
        if prim is None:
            raise CompileError(
                "COMP-E020",
                f"解析成本模型沒有 {what}（{name}）的模型",
                f"the analytic cost model has no model of {what} ({name})",
                "使用 cost_model_tier='T0_extracted'",
                "use cost_model_tier='T0_extracted'",
            )
        return prim

    # -- public qualities ---------------------------------------------------------------------------
    def preparation(self, kind: str) -> AnalyticQuality:
        """(預告機率, 假預告比例, 保真度)，與 ``preparation_quality`` 同義 / same meaning as T0's."""
        key = ("prep", kind)
        if key not in self._cache:
            prim = self._primitive(self.inv.generators[kind][0], f"generator '{kind}'")
            nom = self._prep_values(prim, None)
            top = self._prep_values(prim, None, edge=True)
            self._cache[key] = self._propagate(
                prim.components,
                lambda ov: self._prep_values(prim, ov)[:3],
                {MODEL_TERM: (0.0, 0.0, nom[3]), HERALD_TERM: (top[0] - nom[0], top[1] - nom[1], 0.0)},
            )
        q: AnalyticQuality = self._cache[key]
        return q

    def _fusion_values(
        self, prim: PrimitiveRef, overrides: Overrides | None, edge: bool = False
    ) -> tuple[float, ...]:
        c = self._chain(prim, overrides)
        n_in = 2 * len(prim.qubits_in)
        # 輸入光子：每個 qubit 一個光子，平均兩條軌的透射 / one input photon per qubit, rails averaged
        t_in = [0.5 * (c.t_in[2 * k] + c.t_in[2 * k + 1]) for k in range(n_in // 2)]
        detect_in = math.prod(t * c.eta_det for t in t_in)
        boosted = prim.ancilla_state is not None or bool(prim.ancillas)
        p0 = ideal_fusion_success(boosted)
        if not boosted:
            p_s = p0 * detect_in
            return p_s, 1.0 - detect_in, 1.0, 0.0
        anc_t = c.t_in[n_in:]
        if prim.ancilla_state is not None:
            gen = P1_PRIMITIVES[prim.ancilla_state]
            _, f_false, f_anc, half_anc = self._prep_values(gen, overrides, edge)
            present = 1.0 - f_false
            n_anc = len(gen.qubits_out)
            t_anc = [0.5 * (anc_t[2 * k] + anc_t[2 * k + 1]) for k in range(n_anc)]
            fid, half = f_anc, half_anc
        else:
            present = c.p1 ** len(anc_t)
            t_anc = list(anc_t)
            fid, half = self._fidelity_bracket(len(anc_t) + n_in // 2, c.m)
        detect = detect_in * math.prod(t * c.eta_det for t in t_anc)
        p_s = p0 * present * detect
        return p_s, 1.0 - present * detect, fid, half

    def fusion(self, kind: str) -> AnalyticQuality:
        """(成功機率, erasure 機率, 成功時解碼正確率)，與 ``fusion_quality`` 同義 / as ``fusion_quality``."""
        key = ("fusion", kind)
        if key not in self._cache:
            prim = self._primitive(self.inv.fusion_primitive(kind), f"fusion '{kind}'")
            comps = list(prim.components)
            if prim.ancilla_state is not None:
                comps += list(P1_PRIMITIVES[prim.ancilla_state].components)
            if prim.source is not None:
                comps.append(prim.source)
            nom = self._fusion_values(prim, None)
            top = self._fusion_values(prim, None, edge=True)
            self._cache[key] = self._propagate(
                comps,
                lambda ov: self._fusion_values(prim, ov)[:3],
                {MODEL_TERM: (0.0, 0.0, nom[3]), HERALD_TERM: (top[0] - nom[0], top[1] - nom[1], 0.0)},
            )
        q: AnalyticQuality = self._cache[key]
        return q

    def _meas_values(self, kind: str, angle: float, overrides: Overrides | None) -> tuple[float, float]:
        ports, dets = self._ports(kind)
        rt = self.rd.device.runtime_state()
        if kind != "mz":
            for k, v in self._controls(kind, angle).items():
                rt.set(k, v, 0.0)
        nb = NetworkBuilder(self.rd, rt, self._env, self.wavelength_m, overrides or None)
        net = nb.network([PortMode(p, pol) for p, pol in ports], [(d, "") for d in dets])
        s = np.asarray(net.S, dtype=np.complex128)
        eff = []
        for d in dets:
            act = nb.action(d)
            eff.append(float(act.efficiency) if isinstance(act, DetectorPOVM) else 1.0)
        rows = [s[i] for i in range(len(dets))]
        if kind == "mz":
            inputs = [
                (0, np.array([1.0, 0.0], dtype=np.complex128)),
                (1, np.array([0.0, 1.0], dtype=np.complex128)),
            ]
        else:
            inputs = [
                (bit, np.array([1.0, sign * np.exp(1j * angle)], dtype=np.complex128) / math.sqrt(2.0))
                for bit, sign in ((0, 1.0), (1, -1.0))
            ]
        err = tot = p_er = 0.0
        for bit, v in inputs:
            p = [eff[j] * float(abs(rows[j] @ v) ** 2) for j in range(2)]
            p_er += 0.5 * (1.0 - p[0] - p[1])
            err += 0.5 * p[1 - bit]
            tot += 0.5 * (p[0] + p[1])
        return p_er, (err / tot if tot > 0 else 0.0)

    def measurement(self, kind: str, angle: float) -> AnalyticQuality:
        """(erasure 機率, 點擊時錯誤率)；``mz`` 為 Z 基底 / (erasure, error given a click); ``mz`` in Z."""
        key = ("meas", kind, round(float(angle) % (2 * math.pi), 9))
        if key not in self._cache:
            ports, dets = self._ports(kind)
            comps = sorted({p.split(".", 1)[0] for p, _ in ports} | set(dets))
            self._cache[key] = self._propagate(comps, lambda ov: self._meas_values(kind, angle, ov))
        q: AnalyticQuality = self._cache[key]
        return q
