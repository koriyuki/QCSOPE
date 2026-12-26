"""通道萃取（spec §9.2–§9.4 的 CP3 子集）：由 T0 物理模擬重建量測 instrument。物理層：不得匯入理想閘。

Channel extraction (CP3 subset of spec §9.2–§9.4): reconstruct measurement instruments from T0
physics. Must not import ideal gates.

CP3 提供單光子量測基元 ``dr_measure``（MZI + 2 探測器）與 ``pol_measure``（波片 + PBS + 2 探測器）：
Instrument(1→0)，outcome = {"0", "1", "erased", "invalid"}；以及靜態旋轉 ``dr_rotate``
（:func:`extract_rotation`，Instrument(1→1)，outcome = {"ok", "erased"}）。步驟 / steps (§9.3)：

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
import os
import time
import uuid
import zipfile
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar

import numpy as np
from numpy.typing import NDArray

from qcsope.engines.t0.detection import click_pattern_distribution, detector_occupations
from qcsope.engines.t0.fock import FockEngine, MixedInput
from qcsope.engines.t0.network import NetworkBuilder, PortMode, check_overrides
from qcsope.hardware import RealizedDevice, ResolvedParam, RuntimeState
from qcsope.hardware.canonical import sha256_of
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample
from qcsope.physics.models import source_wavelength
from qcsope.provenance.trace import ApproximationStep, ProvenanceTrace
from qcsope.provenance.version import qcsope_version
from qcsope.results.decode import SHOT_CLASSES, classify_clicks

__all__ = [
    "MEASUREMENT_OUTCOMES",
    "ROTATION_OUTCOMES",
    "Instrument",
    "Provenance",
    "effects_from_probabilities",
    "extract_measurement",
    "extract_rotation",
    "kraus_from_effect",
]

ComplexArray = NDArray[np.complex128]
MEASUREMENT_OUTCOMES = ("0", "1", "erased", "invalid")
ROTATION_OUTCOMES = ("ok", "erased")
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


# ------------------------------------------------------------------------------------- disk cache
#: 快取目錄參數：路徑、None（預設目錄）或 False（不快取）/ a path, None (default directory) or False (off).
CacheDir = str | Path | None | Literal[False]

_FINGERPRINT: list[str] = []  # 行程內只算一次 / computed once per process


def code_fingerprint() -> str:
    """qcsope 原始碼的 SHA-256：開發中未改版號的程式變更也會讓快取失效 / SHA-256 of the qcsope sources,
    so code changes without a version bump also invalidate the cache."""
    if not _FINGERPRINT:
        root = Path(__file__).resolve().parents[1]
        h = hashlib.sha256()
        for f in sorted(root.rglob("*.py")):
            h.update(str(f.relative_to(root)).encode())
            h.update(f.read_bytes())
        _FINGERPRINT.append(h.hexdigest())
    return _FINGERPRINT[0]


def channel_cache_dir(cache_dir: CacheDir = None) -> Path | None:
    """萃取快取目錄（spec §9.3 步驟 5）：None → ``$QCSOPE_CACHE_DIR`` 或 ``~/.qcsope/cache/channels/``；
    ``QCSOPE_CACHE_DIR`` 為空或 ``off`` 時不快取；False → 不快取。
    Channel cache directory: None → ``$QCSOPE_CACHE_DIR`` or ``~/.qcsope/cache/channels/`` (an empty or
    ``off`` value disables it); False → no caching."""
    if cache_dir is False:
        return None
    if cache_dir is not None:
        return Path(cache_dir)
    env = os.environ.get("QCSOPE_CACHE_DIR")
    if env is not None:
        return None if env.strip().lower() in ("", "0", "off", "none", "false") else Path(env)
    return Path.home() / ".qcsope" / "cache" / "channels"


def cache_file_for(key: str, cache_dir: CacheDir) -> Path | None:
    """鍵（``sha256:…``）對應的快取檔 / cache file of a key."""
    d = channel_cache_dir(cache_dir)
    return d / f"{key.split(':', 1)[-1]}.npz" if d is not None else None


def atomic_savez(path: Path, **arrays: Any) -> None:
    """寫到唯一的暫存檔再改名（多個行程同時寫同一鍵也安全）/ write to a unique temp file, then rename
    (safe when several processes write the same key)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{os.getpid()}.{uuid.uuid4().hex}.tmp.npz")
    np.savez(tmp, **arrays)
    try:
        retry_sharing(lambda: tmp.replace(path))
    except PermissionError:
        # Windows：另一個行程正讀著同一鍵（內容相同），保留它的檔案 / Windows: another process holds the
        # same key open (same content); keep its file
        tmp.unlink(missing_ok=True)
        if not path.exists():
            raise


_T = TypeVar("_T")


def retry_sharing(fn: Callable[[], _T], attempts: int = 20, wait_s: float = 0.05) -> _T:
    """Windows 的共用違規（另一個行程正在改名或讀取同一快取檔）會短暫拋 ``PermissionError``：重試。
    Windows sharing violations (another process renaming or reading the same cache file) raise a
    transient ``PermissionError``: retry."""
    for k in range(attempts):
        try:
            return fn()
        except PermissionError:
            if k == attempts - 1:
                raise
            time.sleep(wait_s * (k + 1))
    raise AssertionError("unreachable")


#: 截斷、空白或內容損壞的 .npz 會引發的例外 / what a truncated, empty or damaged .npz can raise
_CORRUPT = (
    OSError, EOFError, ValueError, LookupError, TypeError, NotImplementedError, RuntimeError,
    zipfile.BadZipFile, zlib.error,
)  # fmt: skip


def read_cache(path: Path | None, load: Callable[[Path], _T]) -> _T | None:
    """讀取快取檔；沒有快取、檔案不存在或損壞（例如寫入中斷、磁碟滿）時回傳 None，由呼叫者重算並覆寫。
    Read a cache file; None without a cache, without the file or when it is damaged (an interrupted write,
    a full disk), so that the caller recomputes and overwrites it."""
    if path is None or not path.exists():
        return None
    try:
        return retry_sharing(lambda: load(path))
    except _CORRUPT:
        return None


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

    def save_npz(self, path: str | Path) -> Path:
        """存成 NPZ（Choi 矩陣 + provenance；allow_pickle=False，spec §21.1 ``channels/``）。
        Save as NPZ (Choi matrices + provenance; for the run bundle's ``channels/``)."""
        from qcsope.channels.primitives import _save_instrument

        p = Path(path)
        _save_instrument(p, self)
        return p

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
    wavelength_m: float | None = None,
    windows: Mapping[str, tuple[float, float]] | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    seed: int = 0,
    engine: FockEngine | None = None,
    cache_dir: CacheDir = None,
) -> Instrument:
    """萃取單光子量測 instrument（dr_measure / pol_measure）/ extract a single-photon measurement.

    Args:
        rail_ports: |0⟩、|1⟩ 的輸入模式（``(埠, 偏振)``）/ input modes of |0⟩ and |1⟩.
        rails: (bit 0 探測器, bit 1 探測器) / (bit-0 detector, bit-1 detector).
        runtime: 控制設定 / control settings.
        windows: 偵測視窗（只用寬度計算暗計數；假設光子點擊全在視窗內）/ detection windows (only
            the widths are used, for dark counts; photon clicks are assumed inside).
        cache_dir: 快取目錄（spec §9.3 步驟 5，鍵為輸入的 SHA-256）；None = 預設目錄
            （:func:`channel_cache_dir`），False = 不快取 / cache directory keyed by the SHA-256 of all
            inputs; None = the default directory, False = no caching.

    Raises:
        ValueError: ``overrides`` 含未知的元件或參數，或非物理值 / ``overrides`` name an unknown component or
            parameter, or give an unphysical value.
    """
    check_overrides(rd, overrides)
    if wavelength_m is None:
        wavelength_m = source_wavelength(rd, overrides=overrides)
    key = sha256_of(
        {
            "kind": "single_photon_measurement",
            "device": rd.simulation_hash(),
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
            "code": code_fingerprint(),
        }
    )
    cache_file = cache_file_for(key, cache_dir)
    cached = read_cache(cache_file, _load_cached)
    if cached is not None:
        return cached
    eng = engine or FockEngine(2)
    nb = NetworkBuilder(rd, runtime, env, wavelength_m, overrides)
    starts = [PortMode(p, pol) for p, pol in rail_ports]
    net = nb.network(starts)
    occ0 = detector_occupations(
        net, [MixedInput(1.0, (np.array([1.0, 0.0], dtype=np.complex128),))], eng, rails
    )
    dets = occ0.detectors
    resp = {d: nb.action(d) for d in dets}
    assert all(isinstance(r, DetectorPOVM) for r in resp.values())
    eff = np.array([r.efficiency for r in resp.values() if isinstance(r, DetectorPOVM)])
    widths = {d: (windows or {}).get(d, (0.0, 1e-9))[1] for d in dets}
    p_dark = np.array([r.dark_probability(widths[d]) for d, r in resp.items() if isinstance(r, DetectorPOVM)])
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


#: 靜態旋轉的 T0 → T1 步驟：單光子在線性光路中的轉移是精確的（沒有截斷），丟棄光子內部頻譜模式
#: （色散造成的頻寬平均去相位不在 2×2 轉移矩陣中）；誤差上界未知 / the T0 → T1 step of a static
#: rotation: single-photon linear transfer is exact (no truncation); internal spectral modes are
#: discarded (bandwidth-averaged dispersion dephasing is not in the 2×2 transfer); bound unknown.
ROTATION_STEP = ApproximationStep(
    "T0", "T1", "instrument_extraction", ("internal_spectral_modes", "fine_grained_timing_correlations"), None
)


def extract_rotation(
    rd: RealizedDevice,
    rail_ports: tuple[tuple[str, str], tuple[str, str]],
    out_ports: tuple[str, str],
    runtime: RuntimeState | None = None,
    env: EnvironmentSample = NOMINAL_ENVIRONMENT,
    wavelength_m: float | None = None,
    overrides: Mapping[str, Mapping[str, float]] | None = None,
    seed: int = 0,
    cache_dir: CacheDir = None,
) -> Instrument:
    """萃取 ``dr_rotate(θ, φ)``：靜態光路（例如 MZI）對 dual-rail qubit 的 instrument(1→1)（spec §9.4）。
    Extract ``dr_rotate(θ, φ)``: the instrument(1→1) of a static circuit (e.g. an MZI) on a dual-rail
    qubit.

    (θ, φ) 由控制設定給出（``runtime``；編譯器以 ``synthesize_mzi`` 把角度換成驅動）。單光子在線性
    光路中：留在兩條輸出軌的振幅 K_ok = S[輸出軌, 輸入軌]（2×2，精確）；光子離開輸出軌（損耗或進入
    其他埠）為預告的 erasure，effect E = I − K_ok†K_ok。總和 TP、各 outcome CP-TNI 由 σ_max(S) ≤ 1
    保證。
    (θ, φ) come from the control settings (``runtime``; the compiler turns angles into drives with
    ``synthesize_mzi``). For one photon in a linear circuit the amplitude to stay in the two output
    rails is K_ok = S[out rails, in rails] (2×2, exact); leaving the rails (loss or another port) is
    a heralded erasure with effect E = I − K_ok†K_ok.

    Args:
        rail_ports: |0⟩、|1⟩ 的輸入模式（``(埠, 偏振)``）/ input modes of |0⟩ and |1⟩.
        out_ports: |0⟩、|1⟩ 的輸出埠（``元件.埠``，保留為開放輸出）/ output ports of |0⟩ and |1⟩.
        cache_dir: 快取目錄（鍵為全部輸入的 SHA-256）/ cache directory.

    Raises:
        ValueError: 輸出埠出現多個偏振模式（dual-rail 需要每軌單一模式），或 ``overrides`` 無效 / an output
            rail carries more than one polarization mode, or invalid ``overrides``.
    """
    check_overrides(rd, overrides)
    if wavelength_m is None:
        wavelength_m = source_wavelength(rd, overrides=overrides)
    key = sha256_of(
        {
            "kind": "single_photon_rotation",
            "device": rd.simulation_hash(),
            "fidelity": dict(rd.device.fidelity_levels()),
            "rail_ports": [list(x) for x in rail_ports],
            "out_ports": list(out_ports),
            "control": dict(runtime.snapshot()) if runtime is not None else {},
            "env": {k: [float(x) for x in np.ravel(v)] for k, v in sorted(env.values.items())},
            "wavelength_m": wavelength_m,
            "overrides": {k: dict(v) for k, v in sorted((overrides or {}).items())},
            "version": qcsope_version(),
            "seed": seed,
            "code": code_fingerprint(),
        }
    )
    cache_file = cache_file_for(key, cache_dir)
    cached = read_cache(cache_file, _load_rotation)
    if cached is not None:
        return cached
    nb = NetworkBuilder(rd, runtime, env, wavelength_m, overrides)
    net = nb.network([PortMode(p, pol) for p, pol in rail_ports], None, open_outputs=out_ports)
    rows: list[int] = []
    for port in out_ports:
        hits = [i for i, (lab_port, _) in enumerate(_mode_keys(net.modes_out)) if lab_port == port]
        if len(hits) > 1:
            raise ValueError(f"output rail {port} carries several polarization modes / 輸出軌有多個偏振模式")
        rows.append(hits[0] if hits else -1)
    k_ok = np.zeros((2, 2), dtype=np.complex128)
    for b, r in enumerate(rows):
        if r >= 0:
            k_ok[b, :] = net.S[r, :]
    comps = tuple(sorted({p.split(".", 1)[0] for p, _ in rail_ports} | set(nb._actions)))
    control = dict(runtime.snapshot()) if runtime is not None else {}
    prov = Provenance(
        rd.hash(),
        comps,
        {k: float(x) for k, x in control.items()},
        {c: nb.model(c).fidelity for c in comps},
        {c: type(nb.model(c)).__name__ for c in comps},
        qcsope_version(),
        seed,
    )
    params: list[ResolvedParam] = []
    for cid in comps:
        params.extend(nb.params(cid).values())
    included = tuple(sorted({e for cid in comps for e in nb.model(cid).effects_included()}))
    instr = _rotation_instrument(k_ok, prov, included, tuple(params))
    if cache_file is not None:
        path = cache_file
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_savez(path, k_ok=k_ok, meta=np.array(json.dumps(_meta(instr), sort_keys=True)))
        return _load_rotation(path)
    return instr


def _rotation_instrument(
    k_ok: ComplexArray, prov: Provenance, included: tuple[str, ...], params: tuple[ResolvedParam, ...]
) -> Instrument:
    """由 K_ok 組成 dr_rotate instrument：erasure effect = I − K_ok†K_ok / assemble from K_ok."""
    e_erased = np.eye(2, dtype=np.complex128) - k_ok.conj().T @ k_ok
    w, v = np.linalg.eigh(0.5 * (e_erased + e_erased.conj().T))
    erased_kraus = []
    for lam, vec in zip(w, v.T, strict=True):
        if lam > 1e-15:
            k = np.zeros((2, 2), dtype=np.complex128)
            k[0, :] = np.sqrt(lam) * vec.conj()
            erased_kraus.append(k)
    probs: dict[str, dict[str, float]] = {}
    for name, (a0, a1) in zip(("0", "1", "+", "+i"), _INPUTS, strict=True):
        psi = np.array([a0, a1], dtype=np.complex128)
        p_ok = float(np.vdot(k_ok @ psi, k_ok @ psi).real)
        probs[name] = {"ok": p_ok, "erased": 1.0 - p_ok}
    return Instrument(
        1,
        1,
        {"ok": (k_ok,), "erased": tuple(erased_kraus)},
        frozenset({"erased"}),
        {"ok": (), "erased": ()},
        prov,
        probs,
        included,
        params,
        (ROTATION_STEP,),
        "dr_rotate",
    )


def _meta(instr: Instrument) -> dict[str, Any]:
    """快取的 provenance／參數欄位 / provenance and parameter fields of a cache file."""
    return {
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


def _from_meta(meta: Mapping[str, Any]) -> tuple[Provenance, tuple[ResolvedParam, ...]]:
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
    return prov, params


def _load_rotation(path: Path) -> Instrument:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        k_ok = np.asarray(z["k_ok"], dtype=np.complex128)
    prov, params = _from_meta(meta)
    return _rotation_instrument(k_ok, prov, tuple(meta["effects_included"]), params)


def _mode_keys(labels: Sequence[str]) -> list[tuple[str, str]]:
    """輸出模式標籤 → (埠, 偏振) / output mode label → (port, polarization)."""
    out = []
    for lab in labels:
        port, _, pol = lab.partition(":")
        out.append((port, pol))
    return out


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
    meta = _meta(instr)
    arrays: dict[str, Any] = {
        f"effect_{m}": np.asarray(effects[m], dtype=np.complex128) for m in MEASUREMENT_OUTCOMES
    }
    arrays["meta"] = np.array(json.dumps(meta, sort_keys=True))
    atomic_savez(path, **arrays)


def _load_cached(path: Path) -> Instrument:
    with np.load(path, allow_pickle=False) as z:
        meta = json.loads(str(z["meta"]))
        effects = {m: np.asarray(z[f"effect_{m}"], dtype=np.complex128) for m in MEASUREMENT_OUTCOMES}
    prov, params = _from_meta(meta)
    return _measurement_instrument(
        effects, prov, meta["probabilities"], tuple(meta["effects_included"]), params
    )
