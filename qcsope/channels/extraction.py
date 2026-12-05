"""通道萃取（spec §9.2–§9.4 的 CP3 子集）：由 T0 物理模擬重建量測 instrument。物理層：不得匯入理想閘。

Channel extraction (CP3 subset of spec §9.2–§9.4): reconstruct measurement instruments from T0
physics. Must not import ideal gates.

CP3 提供單光子量測基元 ``dr_measure``（MZI + 2 探測器）與 ``pol_measure``（波片 + PBS + 2 探測器）：
Instrument(1→0)，outcome = {"0", "1", "erased", "invalid"}。步驟 / steps (§9.3)：

1. 以 ``NetworkBuilder`` 由基元輸入模式（|0⟩、|1⟩ 的軌）組裝光路。
2. 對 |0⟩、|1⟩、|+⟩、|+i⟩ 四個輸入以 T0 計算各點擊樣式的精確機率，經解碼規則對應到 outcome。
3. 線性反演 E_m = a I + b·σ；若有負特徵值（數值誤差），以截斷再整體正規化 S^{-1/2} E_m S^{-1/2}
   投影回 CP-TNI 且總和 TP（從不把單一 outcome 投影成 CPTP）。
4. 由特徵分解得到 Kraus 算符 K = √λ ⟨v|。
5. 可選的磁碟快取：以全部輸入的 SHA-256 為鍵，命中時位元相同 / optional disk cache keyed by the
   SHA-256 of all inputs; hits are bit-identical.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t0.detection import click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.canonical import sha256_of
from qcsope.physics.base import DetectorResponse
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace
from qcsope.provenance.version import qcsope_version
from qcsope.results.decode import SHOT_CLASSES, classify_clicks

__all__ = [
    "MEASUREMENT_OUTCOMES",
    "Instrument",
    "Provenance",
    "effects_from_probabilities",
    "extract_measurement",
    "kraus_from_effect",
]

ComplexArray = NDArray[np.complex128]
MEASUREMENT_OUTCOMES = ("0", "1", "erased", "invalid")
_PAULI = (
    np.eye(2, dtype=np.complex128),
    np.array([[0, 1], [1, 0]], dtype=np.complex128),
    np.array([[0, -1j], [1j, 0]], dtype=np.complex128),
    np.array([[1, 0], [0, -1]], dtype=np.complex128),
)
# 萃取輸入態：|0⟩、|1⟩、|+⟩、|+i⟩ 的振幅 / tomography input amplitudes
_INPUTS: tuple[tuple[complex, complex], ...] = (
    (1.0, 0.0),
    (0.0, 1.0),
    (2**-0.5, 2**-0.5),
    (2**-0.5, 1j * 2**-0.5),
)


@dataclass(frozen=True, slots=True)
class Provenance:
    """萃取來源（spec §9.2）/ extraction provenance."""

    device_hash: str
    component_ids: tuple[str, ...]
    control: Mapping[str, float]
    fidelity_levels: Mapping[str, str]
    model_versions: Mapping[str, str]
    qcsope_version: str
    seed: int


@dataclass(frozen=True, slots=True)
class Instrument:
    """量子 instrument：outcome → Kraus 算符（spec §9.2）/ quantum instrument: outcome → Kraus ops.

    不變量：每個 outcome CP-TNI（Σ K†K ≤ I），所有 outcome 總和 TP（= I）。
    Invariants: each outcome CP-TNI, the sum over outcomes TP.
    """

    n_qubits_in: int
    n_qubits_out: int
    outcomes: Mapping[str, tuple[ComplexArray, ...]]
    erasure_outcomes: frozenset[str]
    classical_bits: Mapping[str, tuple[int, ...]]
    provenance: Provenance
    probabilities_by_input: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    effects_included: tuple[str, ...] = ()
    params: tuple[ResolvedParam, ...] = ()
    approximations: tuple[ApproximationStep, ...] = ()
    name: str = ""

    def choi(self, outcome: str) -> ComplexArray:
        """J_m = Σ_k vec(K) vec(K)†（列優先 vec，索引 j·d_in + i）/ Choi matrix (row-major vec)."""
        d = 2 ** (self.n_qubits_in + self.n_qubits_out)
        out = np.zeros((d, d), dtype=np.complex128)
        for k in self.outcomes[outcome]:
            v = np.asarray(k, dtype=np.complex128).reshape(-1)
            out += np.outer(v, v.conj())
        return out

    def instrument_hash(self) -> str:
        """Kraus 決定的 effect／Choi 與 provenance 的 SHA-256 / hash of the Choi matrices and provenance."""
        h = hashlib.sha256()
        for m in sorted(self.outcomes):
            h.update(m.encode())
            h.update(np.round(self.choi(m), 12).astype(np.complex128).tobytes())
        h.update(json.dumps(_provenance_json(self.provenance), sort_keys=True).encode())
        return "sha256:" + h.hexdigest()

    def trace(
        self,
        logical_op: str | None = None,
        logical_op_index: int | None = None,
        *,
        twin_level: str = "V1",
        compiled_path_id: str = "primitive",
        effects_excluded: tuple[str, ...] = (),
        independence_assumptions: tuple[str, ...] = (),
    ) -> ProvenanceTrace:
        """此 instrument 的 provenance trace（spec §9.5）/ provenance trace of this instrument."""
        return ProvenanceTrace(
            logical_op_index,
            logical_op or self.name or "instrument",
            self.provenance.component_ids,
            compiled_path_id,
            self.params,
            self.effects_included,
            effects_excluded,
            (self.instrument_hash(),),
            self.approximations,
            independence_assumptions,
            twin_level,
            dict(self.provenance.fidelity_levels),
        )

    def effect(self, outcome: str) -> ComplexArray:
        """E_m = Σ_k K_mk† K_mk."""
        d = 2**self.n_qubits_in
        out = np.zeros((d, d), dtype=np.complex128)
        for k in self.outcomes[outcome]:
            out += k.conj().T @ k
        return out

    def effects(self) -> dict[str, ComplexArray]:
        return {m: self.effect(m) for m in self.outcomes}

    def probability(self, outcome: str, rho: ComplexArray) -> float:
        """Born 機率 p(m|ρ) = Tr(Σ_k K ρ K†) / Born probability."""
        return float(sum(np.trace(k @ rho @ k.conj().T).real for k in self.outcomes[outcome]))

    def tp_error(self) -> float:
        """‖Σ_m E_m − I‖ 的最大元素 / max-abs deviation from trace preservation."""
        d = 2**self.n_qubits_in
        total = sum((self.effect(m) for m in self.outcomes), np.zeros((d, d), dtype=np.complex128))
        return float(np.max(np.abs(total - np.eye(d))))

    def max_effect_eigenvalue(self, outcome: str) -> float:
        return float(np.max(np.linalg.eigvalsh(self.effect(outcome))))


def effects_from_probabilities(
    probs: Sequence[Mapping[str, float]], outcomes: Sequence[str]
) -> dict[str, ComplexArray]:
    """由 |0⟩、|1⟩、|+⟩、|+i⟩ 的機率線性反演 effect / linear inversion from the four input states."""
    out: dict[str, ComplexArray] = {}
    for m in outcomes:
        p0, p1, pp, pi = (float(p.get(m, 0.0)) for p in probs)
        a = 0.5 * (p0 + p1)
        coeffs = (a, pp - a, pi - a, 0.5 * (p0 - p1))
        out[m] = sum(
            (c * s for c, s in zip(coeffs, _PAULI, strict=True)), np.zeros((2, 2), dtype=np.complex128)
        )
    return _project(out)


def _project(effects: dict[str, ComplexArray]) -> dict[str, ComplexArray]:
    """截斷負特徵值並整體正規化為 TP（只在需要時）/ clip negative eigenvalues and renormalize (if needed)."""
    if all(float(np.min(np.linalg.eigvalsh(e))) >= -1e-13 for e in effects.values()):
        return effects
    clipped = {}
    for m, e in effects.items():
        w, v = np.linalg.eigh(0.5 * (e + e.conj().T))
        clipped[m] = (v * np.clip(w, 0.0, None)) @ v.conj().T
    s = sum(clipped.values(), np.zeros((2, 2), dtype=np.complex128))
    w, v = np.linalg.eigh(s)
    s_inv_half = (v * (1.0 / np.sqrt(np.clip(w, 1e-300, None)))) @ v.conj().T
    return {m: s_inv_half @ e @ s_inv_half for m, e in clipped.items()}


def kraus_from_effect(effect: ComplexArray, tol: float = 1e-15) -> tuple[ComplexArray, ...]:
    """1→0 instrument 的 Kraus 算符 K = √λ ⟨v|（形狀 1×2）/ Kraus operators of a 1→0 outcome."""
    w, v = np.linalg.eigh(0.5 * (effect + effect.conj().T))
    out = []
    for lam, vec in zip(w, v.T, strict=True):
        if lam > tol:
            out.append(np.sqrt(lam) * vec.conj().reshape(1, -1))
    return tuple(np.asarray(k, dtype=np.complex128) for k in out)


def extract_measurement(
    rd: RealizedDevice,
    rail_ports: tuple[tuple[str, str], tuple[str, str]],
    rails: tuple[str, str],
    runtime: RuntimeState | None = None,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    wavelength_m: float = 925e-9,
    windows: Mapping[str, tuple[float, float]] | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    seed: int = 0,
    engine: FockEngine | None = None,
    cache_dir: str | Path | None = None,
) -> Instrument:
    """萃取單光子量測 instrument（dr_measure / pol_measure）/ extract a single-photon measurement.

    Args:
        rail_ports: |0⟩、|1⟩ 的輸入模式（``(埠, 偏振)``）/ input modes of |0⟩ and |1⟩.
        rails: (bit 0 探測器, bit 1 探測器) / (bit-0 detector, bit-1 detector).
        runtime: 控制設定 / control settings.
        windows: 偵測視窗（只用寬度計算暗計數；假設光子點擊全在視窗內）/ detection windows (only
            the widths are used, for dark counts; photon clicks are assumed inside).
        cache_dir: 快取目錄（spec §9.3 步驟 5，鍵為輸入的 SHA-256）；None 不快取 / cache directory
            keyed by the SHA-256 of all inputs; None disables caching.
    """
    key = sha256_of(
        {
            "kind": "single_photon_measurement",
            "device": rd.hash(),
            "fidelity": dict(rd.device.fidelity_levels()),
            "rail_ports": [list(x) for x in rail_ports],
            "rails": list(rails),
            "control": dict(runtime.snapshot()) if runtime is not None else {},
            "env": {k: [float(x) for x in np.ravel(v)] for k, v in sorted(env.values.items())},
            "wavelength_m": wavelength_m,
            "windows": {k: list(v) for k, v in sorted((windows or {}).items())},
            "overrides": {k: dict(v) for k, v in sorted((overrides or {}).items())},
            "version": qcsope_version(),
            "seed": seed,
            "provenance_fields": 1,  # 快取含 provenance 欄位（SPEC-PROV-004）/ cache holds provenance
        }
    )
    cache_file = Path(cache_dir) / f"{key.split(':', 1)[-1]}.npz" if cache_dir is not None else None
    if cache_file is not None and cache_file.exists():
        return _load_cached(cache_file)
    eng = engine or FockEngine(2)
    nb = NetworkBuilder(rd, runtime, env, wavelength_m, overrides)
    starts = [PortMode(p, pol) for p, pol in rail_ports]
    net = nb.network(starts)
    occ0 = detector_occupations(
        net, [MixedInput(1.0, (np.array([1.0, 0.0], dtype=np.complex128),))], eng, rails
    )
    dets = occ0.detectors
    resp = {d: nb.action(d) for d in dets}
    assert all(isinstance(r, DetectorResponse) for r in resp.values())
    eff = np.array([r.efficiency for r in resp.values() if isinstance(r, DetectorResponse)])
    widths = {d: (windows or {}).get(d, (0.0, 1e-9))[1] for d in dets}
    p_dark = np.array(
        [r.dark_probability(widths[d]) for d, r in resp.items() if isinstance(r, DetectorResponse)]
    )
    lbits = [(0, rails)]
    probs: list[dict[str, float]] = []
    for a0, a1 in _INPUTS:
        vec = np.array([a0, a1], dtype=np.complex128)
        occ = detector_occupations(net, [MixedInput(1.0, (vec,))], eng, rails)
        patterns, pp = click_pattern_distribution(occ.occupations, occ.probabilities, eff, p_dark)
        dec = classify_clicks(patterns, occ.detectors, lbits, (), 1)
        out = dict.fromkeys(MEASUREMENT_OUTCOMES, 0.0)
        for i in range(len(patterns)):
            c = int(dec.shot_class[i])
            out[str(int(dec.bits[i, 0])) if c == 0 else SHOT_CLASSES[c]] += float(pp[i])
        probs.append(out)
    effects = effects_from_probabilities(probs, MEASUREMENT_OUTCOMES)
    comps = tuple(sorted({p.split(".", 1)[0] for p, _ in rail_ports} | set(nb._actions)))
    control = dict(runtime.snapshot()) if runtime is not None else {}
    prov = Provenance(
        rd.hash(),
        comps,
        {k: float(v) for k, v in control.items()},
        {c: nb.model(c).fidelity for c in comps},
        {c: type(nb.model(c)).__name__ for c in comps},
        qcsope_version(),
        seed,
    )
    params: list[ResolvedParam] = []
    for cid in comps:
        params.extend(nb.params(cid).values())
    included = tuple(sorted({e for cid in comps for e in nb.model(cid).effects_included()}))
    instr = _measurement_instrument(effects, prov, probs, included, tuple(params))
    if cache_file is not None:
        _save_cached(cache_file, effects, instr)
    return instr


#: 單光子量測的 T0 → T1 步驟：兩個輸入模式的單光子以精確 Fock 計算（無截斷），丟棄光子內部頻譜模式與
#: 視窗內的細部時間（假設光子點擊全在視窗內）/ the T0 → T1 step of a single-photon measurement:
#: exact single-photon Fock calculation (no truncation); internal spectral modes and in-window timing
#: are discarded (photon clicks are assumed inside the window).
MEASUREMENT_STEP = ApproximationStep(
    "T0",
    "T1",
    "instrument_extraction",
    ("internal_spectral_modes", "fine_grained_timing_correlations"),
    0.0,
)


def _measurement_instrument(
    effects: Mapping[str, ComplexArray],
    prov: Provenance,
    probs: Sequence[Mapping[str, float]],
    included: tuple[str, ...],
    params: tuple[ResolvedParam, ...],
) -> Instrument:
    return Instrument(
        1,
        0,
        {m: kraus_from_effect(effects[m]) for m in MEASUREMENT_OUTCOMES},
        frozenset({"erased"}),
        {"0": (0,), "1": (1,), "erased": (), "invalid": ()},
        prov,
        {name: dict(p) for name, p in zip(("0", "1", "+", "+i"), probs, strict=True)},
        included,
        params,
        (MEASUREMENT_STEP,),
        "single_photon_measurement",
    )


def _provenance_json(prov: Provenance) -> dict[str, Any]:
    return {
        "device_hash": prov.device_hash,
        "component_ids": list(prov.component_ids),
        "control": dict(prov.control),
        "fidelity_levels": dict(prov.fidelity_levels),
        "model_versions": dict(prov.model_versions),
        "qcsope_version": prov.qcsope_version,
        "seed": prov.seed,
    }


def _save_cached(path: Path, effects: Mapping[str, ComplexArray], instr: Instrument) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = {
        "provenance": _provenance_json(instr.provenance),
        "probabilities": [dict(instr.probabilities_by_input[n]) for n in ("0", "1", "+", "+i")],
        "effects_included": list(instr.effects_included),
        "params": [
            {
                "path": p.path,
                "value_si": p.value_si,
                "uncertainty_si": p.uncertainty_si,
                "source_layer": p.source_layer,
                "source_ref": p.source_ref,
            }
            for p in instr.params
        ],
    }
    arrays: dict[str, Any] = {
        f"effect_{m}": np.asarray(effects[m], dtype=np.complex128) for m in MEASUREMENT_OUTCOMES
    }
    arrays["meta"] = np.array(json.dumps(meta, sort_keys=True))
    tmp = path.with_suffix(".tmp.npz")
    np.savez(tmp, **arrays)
    tmp.replace(path)


def _load_cached(path: Path) -> Instrument:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        effects = {m: np.asarray(z[f"effect_{m}"], dtype=np.complex128) for m in MEASUREMENT_OUTCOMES}
    pv = meta["provenance"]
    prov = Provenance(
        pv["device_hash"],
        tuple(pv["component_ids"]),
        pv["control"],
        pv["fidelity_levels"],
        pv["model_versions"],
        pv["qcsope_version"],
        int(pv["seed"]),
    )
    params = tuple(
        ResolvedParam(p["path"], p["value_si"], p["uncertainty_si"], p["source_layer"], p["source_ref"])
        for p in meta["params"]
    )
    return _measurement_instrument(
        effects, prov, meta["probabilities"], tuple(meta["effects_included"]), params
    )
