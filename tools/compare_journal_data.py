"""用目前的模擬器重算期刊原始數據中的量，列出差距 / recompute quantities of published raw data and list the gaps.

    python tools/compare_journal_data.py            # 有哪些原始檔就算哪些 / whatever raw files are present
    python tools/compare_journal_data.py --write    # 另外寫入 data/journal/results.json

規則 / rules:

* 「量測」一律由原始檔重算，不抄論文數字；論文數字另列 ``published`` 以核對我們的讀法。
  "measured" is always recomputed from the raw file; the paper's own number is listed as ``published``.
* 模擬器只吃論文寫明的條件（``inputs``），不調任何參數去貼近數據。``kind`` 說明比較的性質：
  The simulator gets only conditions the paper states (``inputs``); nothing is tuned. ``kind`` is

  - ``prediction``：輸入都與被比較的量無關 / no input was derived from the compared quantity
  - ``consistency``：某個輸入來自同一份數據（例如論文由同一組 HOM 推得的去相位）/ an input comes from the same data
  - ``model_gap``：模擬器沒有這個效應，照現有模型算出的值 / the simulator lacks the effect

* 判定是機械式的（spec §22：2σ 內）/ the verdict is mechanical: ``agree`` within 2σ, ``close`` within 5 %,
  otherwise ``off``; ``score`` 是評分（例如保真度），``no_prediction`` 表示模擬器算不出來。
  ``score`` marks a figure of merit such as a fidelity, ``no_prediction`` a quantity the simulator cannot give.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter

sys.path.insert(0, str(Path(__file__).resolve().parent))

from journal_data import COMMITTED, load_object_npy, manifest, path_of, verify

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork, MixedInput
from qcsope.hardware import ResolvedParam
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.physics.sources.spdc import (
    JointSpectrum,
    SPDCSource,
    heralded_g2,
    joint_spectral_amplitude,
    multimode_pair_distribution,
    phase_matching,
)

F = NDArray[np.float64]
Row = dict[str, Any]
C0 = 299_792_458.0
PAIRS = [(a, b) for a in range(6) for b in range(a + 1, 6)]


def params(values: dict[str, float]) -> dict[str, ResolvedParam]:
    return {k: ResolvedParam(k, v, None, "design", "journal") for k, v in values.items()}  # type: ignore[arg-type]


def row(
    dataset: str,
    quantity: str,
    measured: float,
    ours: float | None,
    kind: str,
    *,
    sigma: float | None = None,
    misfit: float | None = None,
    published: str = "",
    inputs: str = "",
    note: str = "",
) -> Row:
    """一列比較；``misfit`` 為多點曲線的 rms 差，判定時取代平均值的差 / one comparison; ``misfit`` is the rms
    difference of a curve and replaces the difference of the means in the verdict."""
    diff = None if ours is None else ours - measured
    rel = diff / measured if diff is not None and measured else None
    size = misfit if misfit is not None else abs(diff) if diff is not None else math.inf
    if diff is None:
        verdict = "no_prediction"
    elif kind == "score":
        verdict = "score"
    elif sigma and size <= 2 * sigma:
        verdict = "agree"
    elif rel is not None and size <= 0.05 * abs(measured):
        verdict = "close"
    else:
        verdict = "off"
    return {
        "dataset": dataset,
        "quantity": quantity,
        "kind": kind,
        "measured": measured,
        "sigma": sigma,
        "published": published,
        "ours": ours,
        "difference": diff,
        "relative": rel,
        "z": diff / sigma if sigma and diff is not None else None,
        "verdict": verdict,
        "inputs": inputs,
        "note": note,
    }


# ------------------------------------------------------------------ Nature Photonics 2025: photonic chip
def two_photon(u: NDArray[np.complex128], inp: tuple[int, int], overlap: float) -> F:
    """兩光子的無碰撞輸出分布（批次）/ collision-free two-photon output distributions of many unitaries.

    與 FockEngine 相同的公式，向量化以處理十萬個矩陣；:func:`engine_check` 核對兩者一致。
    The FockEngine formula, vectorized for 10⁵ matrices; :func:`engine_check` compares the two.
    """
    a, b = inp
    p = np.empty((len(u), len(PAIRS)))
    for k, (c, d) in enumerate(PAIRS):
        x, y = u[:, c, a] * u[:, d, b], u[:, d, a] * u[:, c, b]
        p[:, k] = np.abs(x) ** 2 + np.abs(y) ** 2 + 2.0 * overlap * np.real(x * y.conj())
    out: F = p / p.sum(axis=1, keepdims=True)
    return out


def engine_check(u: NDArray[np.complex128], inp: tuple[int, int], overlap: float) -> float:
    """FockEngine 與 :func:`two_photon` 的最大差 / largest difference between the engine and the formula."""
    eng, eye = FockEngine(), np.eye(6, dtype=np.complex128)
    x = math.sqrt(overlap)
    gram = np.array([[1.0, x], [x, 1.0]], dtype=np.complex128)
    worst = 0.0
    for m, ref in zip(u, two_photon(u, inp, overlap), strict=True):
        net = LinearOpticalNetwork(m, tuple("abcdef"), tuple("ghijkl"))
        dist, _ = eng.mixed_output_distribution(net, [MixedInput(1.0, (eye[inp[0]], eye[inp[1]]), gram)])
        p = np.array([dist.get(tuple(int(i in pr) for i in range(6)), 0.0) for pr in PAIRS])
        worst = max(worst, float(np.abs(p / p.sum() - ref).max()))
    return worst


def load_phoquks(conv: str, n: int) -> tuple[NDArray[np.complex128], tuple[int, int], F, F]:
    r = load_object_npy(
        path_of("phoquks2025", f"allkernels_iterations5state{conv}w6d6n_photons2N{n}_results.npy")
    )
    a, b = (i for i, v in enumerate(r["state"]) if v)
    u = r["unitary"]
    filled = np.abs(u).sum((3, 4)) > 0  # 只有 i > j 的核矩陣元有量測 / only i > j was measured
    # 檔案中矩陣的列是輸入埠 / rows of the stored matrices are input ports
    return u[filled].transpose(0, 2, 1), (a, b), r["q_cc_exp"][filled], r["c_cc_exp"][filled]


def fidelity(p: F, q: F) -> F:
    """論文的保真度 Σ√(pq)；扣背景後為負的機率沒有定義（NaN），與論文同樣略過 / the paper's fidelity; negative
    background-subtracted probabilities have none (NaN) and are skipped, as in the paper."""
    with np.errstate(invalid="ignore"):
        out: F = np.sqrt(p * q).sum(axis=1)
    return out


def phoquks() -> list[Row]:
    out = []
    for conv, label in (("Cent", "centre inputs"), ("Left", "left inputs")):
        stats: dict[str, list[F]] = {k: [] for k in ("fq", "fc", "tq", "tc", "t0")}
        num = den = sim = 0.0
        n_cfg = n_neg = 0
        for n in (40, 60, 80, 100):
            u, inp, q, c = load_phoquks(conv, n)
            ok = np.isfinite(q).all(axis=1) & np.isfinite(c).all(axis=1)
            u, q, c = u[ok], q[ok], c[ok]
            pq, pc = two_photon(u, inp, 0.972), two_photon(u, inp, 0.0)
            p1 = two_photon(u, inp, 1.0)
            stats["fq"].append(fidelity(pq, q))
            stats["fc"].append(fidelity(pc, c))
            stats["tq"].append(0.5 * np.abs(pq - q).sum(axis=1))
            stats["tc"].append(0.5 * np.abs(pc - c).sum(axis=1))
            stats["t0"].append(0.5 * np.abs(p1 - pc).sum(axis=1))
            # 量測的干涉幅度投影到理論干涉項（正規化差的最小平方）/ projection of the measured
            # interference (quantum − classical, both measured) on the ideal one
            num += float(((q - c) * (p1 - pc)).sum())
            sim += float(((pq - pc) * (p1 - pc)).sum())
            den += float(((p1 - pc) ** 2).sum())
            n_cfg += len(q)
            n_neg += int((q < 0).any(axis=1).sum())
        s = {k: np.concatenate(v) for k, v in stats.items()}
        note = f"{n_cfg} programmed unitaries, {n_neg} with a negative (background-subtracted) probability"
        published = {
            "Cent": ("0.9816 ± 0.0148 (ideal photons, N=100 file)", "0.9934 ± 0.0048 (N=100 file)")
        }.get(conv, ("", ""))
        inputs = "programmed unitary; indistinguishability 0.972 (paper)"
        for key, pub, what, inp_txt in (
            ("q", published[0], "indistinguishable photons", inputs),
            ("c", published[1], "distinguishable photons", "programmed unitary"),
        ):
            f = s["f" + key]
            tv = s["t" + key]
            out.append(
                row(
                    "phoquks2025",
                    f"{label}, {what}: mean fidelity with our distribution",
                    1.0,
                    float(np.nanmean(f)),
                    "score",
                    published=pub,
                    inputs=inp_txt,
                    note=f"{note}; std {float(np.nanstd(f)):.4f}. 'measured' = 1 is perfect agreement",
                )
            )
            out.append(
                row(
                    "phoquks2025",
                    f"{label}, {what}: mean total variation distance",
                    0.0,
                    float(np.mean(tv)),
                    "prediction",
                    sigma=0.007,
                    inputs=inp_txt,
                    note="sigma = distance expected from counting 5e4 pairs; "
                    f"95th percentile {float(np.percentile(tv, 95)):.3f}; ideal quantum vs classical "
                    f"distributions differ by {float(np.mean(s['t0'])):.3f}",
                )
            )
        out.append(
            row(
                "phoquks2025",
                f"{label}: interference amplitude relative to ideal photons",
                num / den,
                sim / den,
                "prediction",
                published="0.9720 ± 0.0044 (HOM of the source)",
                inputs="indistinguishability 0.972 (paper)",
                note="measured = projection of (quantum - classical) counts on the ideal interference term; "
                "chip errors also lower it",
            )
        )
    return out


# ------------------------------------------------------------------ quantum dots
def _qd(level: str, scheme: str, **values: float) -> tuple[float, float, float]:
    """(g2, 全部光子的 HOM 重疊, 一般光子的重疊) / (g2, HOM overlap of all photons, of regular photons)."""
    qd = QuantumDotSource("qd", level, {"phonon.model": "none", "excitation.scheme": scheme})
    p = qd.properties(params({k.replace("__", "."): v for k, v in values.items()}))
    return p.g2, p.indistinguishability * (1.0 - p.extra_photon_fraction) ** 2, p.indistinguishability


def _ratio(a: float, b: float) -> tuple[float, float]:
    r = a / b
    return r, r * math.sqrt(1.0 / a + 1.0 / b)


def wein() -> list[Row]:
    def total(name: str) -> float:
        return float(np.loadtxt(path_of("wein2022", name)).sum())

    g2, s_g2 = _ratio(total("g2_8ps_sim_d01.txt"), total("g2_8ps_unc_d01.txt"))
    # 37 次重複量測（同一 π 脈衝）/ the 37 repeats with one π pulse
    ish = np.loadtxt(path_of("wein2022", "g2HOM_ISH_all.txt"))[:37]
    hom = float(np.average(ish[:, 1], weights=ish[:, 2]))
    s_hom = float(ish[:, 1].std(ddof=1) / math.sqrt(len(ish)))
    tau = 136e-12
    out = []
    for level in ("L1", "L2"):
        g, m_tot, _ = _qd(
            level,
            "resonant_pi_pulse",
            radiative_lifetime=tau,
            pure_dephasing_rate_0K=0.11 / tau,
            excitation__pulse_fwhm=20e-12,
            excitation__pulse_area=math.pi,
        )
        out.append(
            row(
                "wein2022",
                f"g2(0), one pi pulse ({level})",
                g2,
                g,
                "prediction",
                sigma=s_g2,
                published="0.063 ± 0.002",
                inputs="T1 = 136 ps, pulse FWHM 20 ps",
                note="the paper calls the pulse '~20 ps' and suspects about 0.02 of background in g2, which we do not model"
                + (
                    "; the L1 coefficient 0.42 holds for pulse/T1 <= 0.1, here 0.147" if level == "L1" else ""
                ),
            )
        )
        out.append(
            row(
                "wein2022",
                f"g2HOM, one pi pulse ({level})",
                hom,
                0.5 * (1.0 + g - m_tot),
                "consistency",
                sigma=s_hom,
                published="0.145 ± 0.004",
                inputs="T1, pulse FWHM; dephasing 0.11/T1, which the paper derived from its HOM data",
            )
        )
    return out


def _histogram(dataset: str, name: str, delimiter: str | None) -> tuple[F, F]:
    d = np.loadtxt(path_of(dataset, name), delimiter=delimiter, skiprows=1)
    return d[:, 0], d[:, 1]


def _centre(t: F, c: F, period: float, half: float) -> tuple[float, float]:
    """中央峰／遠側峰平均（|k| = 2…11）與統計誤差 / centre peak over the mean far side peak."""
    area = [float(c[np.abs(t - k * period) <= half].sum()) for k in range(-11, 12)]
    far = [a for k, a in zip(range(-11, 12), area, strict=True) if abs(k) >= 2]
    r = area[11] / float(np.mean(far))
    return r, r * math.sqrt(1.0 / area[11] + 1.0 / sum(far))


def pigtail() -> list[Row]:
    period, half = 1e6 / 79.21, 640.0  # 79.21 MHz；±640 ps = 20 個 64 ps 時槽寬 / 20 bins of 64 ps
    g2, s_g2 = _centre(*_histogram("pigtail2025", "g2_140-D1_08-06_data.txt", ","), period, half)
    r, s_r = _centre(*_histogram("pigtail2025", "HOM_140-D1_data.txt", ","), period, half)
    values = {
        "radiative_lifetime": 80e-12,
        "excitation__pulse_fwhm": 10e-12,
        "excitation__pulse_area": math.pi,
    }
    g, m_tot, _ = _qd("L2", "resonant_pi_pulse", **values)
    why = (
        "the experiment uses phonon-assisted excitation (laser 0.8 nm off resonance), which we do not have; "
        "resonant pi pulse used instead; window ±640 ps reproduces the published numbers"
    )
    inputs = "T1 = 80 ps, pulse 10 ps, no dephasing"
    return [
        row(
            "pigtail2025",
            "g2(0) (L2)",
            g2,
            g,
            "model_gap",
            sigma=s_g2,
            published="0.013 ± 0.001",
            inputs=inputs,
            note=why,
        ),
        row(
            "pigtail2025",
            "raw HOM visibility (L2)",
            1.0 - 2.0 * r,
            m_tot - g,
            "model_gap",
            sigma=2.0 * s_r,
            published="0.950 ± 0.001",
            inputs=inputs,
            note=why,
        ),
    ]


def vienna() -> list[Row]:
    """只核對我們讀原始檔的方法；論文沒有壽命與脈寬，無法預測 / only checks our reading of the raw files:
    the paper gives neither lifetime nor pulse width, so nothing can be predicted."""
    g2, s_g2 = _centre(*_histogram("vienna_hcf", "g2.txt", None), 12500.0, 6249.0)
    r, s_r = _centre(*_histogram("vienna_hcf", "hom.txt", None), 12500.0, 6249.0)
    pub = "paper value used as reference"
    return [
        row(
            "vienna_hcf",
            "g2(0), our reduction of the raw file",
            0.0214,
            g2,
            "reduction_check",
            sigma=max(s_g2, 1e-4),
            note=pub,
        ),
        row(
            "vienna_hcf",
            "HOM visibility, our reduction",
            0.9296,
            1 - 2 * r,
            "reduction_check",
            sigma=max(2 * s_r, 3e-4),
            note=pub,
        ),
    ]


def _sheet(dataset: str, name: str, sheet: str) -> list[list[Any]]:
    from openpyxl import load_workbook

    ws = load_workbook(path_of(dataset, name), read_only=True, data_only=True)[sheet]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def kaplan() -> list[Row]:
    out = []
    t, c = (np.array(v, dtype=float) for v in _sheet("kaplan2023", "Main_Text_Fig3.xlsx", "filtered"))
    # 80 MHz（12.5 ns）；檔案涵蓋 ±31 ns，邊峰為 ±1、±2 / 80 MHz; side peaks ±1 and ±2 are in range
    area = {k: float(c[np.abs(t - 12.5 * k) <= 3.0].sum()) for k in range(-2, 3)}
    far = sum(v for k, v in area.items() if k)
    out.append(
        row(
            "kaplan2023",
            "PNC3 filtered g2(0)",
            area[0] / (far / 4),
            None,
            "model_gap",
            sigma=area[0] / (far / 4) * math.sqrt(1 / area[0] + 1 / far),
            published="0.05 (Fig. 3 caption)",
            note="non-resonant excitation of a nanocrystal is not modelled",
        )
    )
    for k in (1, 2, 3):
        try:
            rows = _sheet("kaplan2023", "Main_Text_Fig4.xlsx", f"PNC{k}HOM")
        except FileNotFoundError:
            return out
        t, perp, para = (np.array(v, dtype=float) for v in rows)
        # 中央峰以最近的極小值為界；用相鄰峰作歸一 / centre peak up to the nearest minima, normalized to the
        # neighbouring peaks
        mid, side = np.abs(t) <= 850.0, (np.abs(t) > 850.0) & (np.abs(t) <= 2700.0)
        scale = [1.0 / float(np.min(v[v > 1e-6])) for v in (perp, para)]  # 每個計數的歸一值 / one count
        n = [
            (float(v[mid].sum()) * s, float(v[side].sum()) * s)
            for v, s in zip((perp, para), scale, strict=True)
        ]
        ratio = (n[1][0] / n[1][1]) / (n[0][0] / n[0][1])
        # 檔案對 τ = 0 對稱化，獨立計數只有一半 / the file is symmetrized: half the counts are independent
        err = ratio * math.sqrt(sum(2.0 / x for pair in n for x in pair))
        out.append(
            row(
                "kaplan2023",
                f"PNC{k} raw HOM visibility",
                1.0 - ratio,
                None,
                "model_gap",
                sigma=err,
                published="corrected values up to 0.56 ± 0.12",
                note="needs the coherence time T2 of each nanocrystal, which is not in the data set",
            )
        )
    return out


def basel() -> list[Row]:
    fig4 = _sheet("basel_cascade", "Figure_4.xlsx", "Main_plot")[1:]
    out = []
    names = {
        1: ("XX photon, cavity on XX", 0.02),
        2: ("X photon, cavity on XX", 0.06),
        3: ("X photon, cavity on X", 0.01),
        4: ("XX photon, cavity on X", 0.03),
    }
    tau_x = 484e-12
    for col, (label, err) in names.items():
        data = np.array([(r[0], r[col]) for r in fig4 if r[col] is not None], dtype=float)
        if col in (2, 3):  # 我們的模型偵測 X 光子 / our model detects the X photon
            ours = np.array(
                [
                    _qd(
                        "L1",
                        "two_photon",
                        radiative_lifetime=tau_x,
                        biexciton_lifetime=float(x) * tau_x,
                        excitation__pulse_fwhm=5e-12,
                    )[2]
                    for x in data[:, 0]
                ]
            )
            note = "QuantumDotSource L1, two_photon scheme"
        else:
            ours = 1.0 / (1.0 + data[:, 0])
            note = "closed formula only: the source model has no XX photon output"
        d = ours - data[:, 1]
        note += (
            f"; {len(d)} points, V {data[:, 1].min():.3f}-{data[:, 1].max():.3f}, rms {float(np.sqrt(np.mean(d**2))):.4f}, "
            f"largest |difference| {float(np.abs(d).max()):.4f}"
        )
        out.append(
            row(
                "basel_cascade",
                f"{label}: mean HOM visibility",
                float(data[:, 1].mean()),
                float(ours.mean()),
                "prediction",
                sigma=err,
                misfit=float(np.sqrt(np.mean(d**2))),
                published="error of the headline point used as σ",
                inputs="measured lifetime ratio",
                note=note,
            )
        )
    for label, tx, txx, meas, err in (
        ("cavity on X", 43.1e-12, 267.5e-12, 0.008, 0.001),
        ("cavity on XX", 477e-12, 38.1e-12, 0.011, 0.001),
    ):
        g, _, _ = _qd(
            "L2",
            "two_photon",
            radiative_lifetime=tx,
            biexciton_lifetime=txx,
            biexciton_binding_energy=690e9,
            excitation__pulse_fwhm=5e-12,
        )
        out.append(
            row(
                "basel_cascade",
                f"g2(0) of the X photon, {label} (L2)",
                meas,
                g,
                "prediction",
                sigma=err,
                published="same (value read from the paper, not from raw counts)",
                inputs="lifetimes (Fig. 2 file), pulse 5 ps, X-XX splitting 690 GHz",
            )
        )
    return out


# ------------------------------------------------------------------ SPDC
def _hz(lam: float, dlam: float) -> float:
    return C0 * dlam / lam**2


def _apparent_schmidt(js: JointSpectrum, lam0: float) -> float:
    """以論文的光譜儀解析度（0.96、1.12 nm）量到的 √JSI 的 Schmidt 數 / Schmidt number of the √JSI as seen with
    the paper's spectrometer resolution."""
    step = float(js.omega_s[1] - js.omega_s[0])
    blur = [2 * math.pi * _hz(lam0, w) / 2.354820045 / step for w in (0.96e-9, 1.12e-9)]
    pad = [(math.ceil(5 * b),) * 2 for b in blur]
    seen = gaussian_filter(np.pad(np.abs(js.jsa) ** 2, pad), blur, mode="constant", truncate=5.0)
    lam = np.linalg.svd(np.sqrt(seen), compute_uv=False) ** 2
    return float(lam.sum() ** 2 / (lam**2).sum())


def lange() -> list[Row]:
    lam_p, length, filt = 1559.3e-9 / 2, 24.3e-3, 1.04e-9
    # 二倍頻高斯脈衝的頻寬為基頻的 √2 倍 / the SHG of a Gaussian pulse is √2 wider in frequency
    pump = _hz(1556.4e-9, 0.73e-9) * math.sqrt(2.0)
    base = {"pump_wavelength": lam_p, "crystal_length": length, "pump_bandwidth": pump, "temperature": 6.4}
    src = SPDCSource("s", "L2", {"crystal": "ppln", "phase_matching": "type_ii"})
    unf = src.spectrum(params(base))
    flt = src.spectrum(params({**base, "filter_bandwidth": _hz(2 * lam_p, filt)}))
    _, _, dk0, _ = phase_matching("ppln", "type_ii", lam_p, 6.4, 6.4, None, 1e3)  # Λ = 1 km：光柵項可忽略
    inputs = "24.3 mm PPLN, type II, 6.4 K, pump 0.73 nm at 1556.4 nm before doubling"
    jsi = np.loadtxt(path_of("lange2023", "Fig5b_MeasData.txt"), delimiter=",")
    lam = np.linalg.svd(np.sqrt(jsi), compute_uv=False) ** 2
    lam /= lam.sum()
    hom = np.loadtxt(path_of("lange2023", "Fig6a_MeasData.txt"), delimiter=",")
    # 偵測器對 13、14、23、24 分屬分束器兩側 / pairs 13, 14, 23, 24 lie on opposite outputs
    cc = hom[:, [6, 7, 8, 9]].sum(axis=1)
    # 掃描範圍不對稱（−16 … +11 ps），平台取離谷底 ≥ 9 ps 的點 / the scan is not centred: the plateau is
    # every point at least 9 ps from the minimum
    away = np.abs(hom[:, 0] - hom[int(cc.argmin()), 0]) >= 9.0
    out_level = float(cc[away].mean())
    vis = 1.0 - float(cc.min()) / out_level
    s_vis = float(math.sqrt(cc.min()) / out_level)
    c12s, cs, c1, c2 = 107.0, 1995535.0, 119498.0, 104037.0  # SourcePerformanceData.txt
    g2h = c12s * cs / (c1 * c2)
    # 平均對數由另一組計數（5 s，80 MHz）估計 / mean pairs per pulse from the separate 5 s run at 80 MHz
    mu = 333220.0 * 231974.0 / 37859.0 / (5.0 * 80e6)
    eta_h = 37859.0 / 333220.0
    ours_g2 = src.heralded_g2(params({**base, "pump_power": mu, "pair_generation_efficiency": 1.0}), eta_h)
    rows = [
        row("lange2023", "poling period (um)", 8.81, 2e6 * math.pi / abs(dk0), "prediction", inputs="wavelengths, 6.4 K",
            published="8.81 (design value of the working crystal)",
            note="o -> o + e since the type_ii table for LiNbO3 was corrected; the old values are the diagnosis rows"),
        row("lange2023", "apparent Schmidt number of sqrt(JSI)", float(1 / (lam**2).sum()), _apparent_schmidt(unf, 2 * lam_p),
            "prediction", published="2.72", inputs=inputs,
            note="ours includes the ~1 nm spectrometer resolution, as the raw count matrix does"),
        row("lange2023", "HOM visibility behind ~1 nm filters", vis, flt.exchange_overlap, "prediction", sigma=s_vis,
            published="0.663 ± 0.005 (Gaussian fit)", inputs=inputs + ", filters 1.04 nm"),
        row("lange2023", "heralded g2(0)", g2h, ours_g2, "prediction", sigma=g2h / math.sqrt(c12s),
            published="0.017 ± 0.002", inputs="mean pairs per pulse 5.1e-3 from the separate singles/coincidence run"),
    ]  # fmt: skip
    # 修正前的偏振表（e → e + o，d_eff = 0），保留作對照 / the table before the correction, kept for comparison
    from qcsope.physics.sources.spdc import _fwhm_hz_to_sigma, _k_prime, _mismatch

    axes = ("e", "e", "o")
    k = [
        _k_prime("LiNbO3", a, w, 6.4, None) for a, w in zip(axes, (lam_p, 2 * lam_p, 2 * lam_p), strict=True)
    ]
    old = [
        joint_spectral_amplitude(_fwhm_hz_to_sigma(pump), length, k[0] - k[1], k[0] - k[2], filter_sigma=f)
        for f in (None, _fwhm_hz_to_sigma(_hz(2 * lam_p, filt)))
    ]
    what = "diagnosis: what the simulator gave before the type_ii table of LiNbO3 was corrected"
    for quantity, ours in (
        ("poling period (um)", 2e6 * math.pi / abs(_mismatch("LiNbO3", axes, lam_p, 6.4, None))),
        ("apparent Schmidt number of sqrt(JSI)", _apparent_schmidt(old[0], 2 * lam_p)),
        ("HOM visibility behind ~1 nm filters", old[1].exchange_overlap),
        ("heralded g2(0)", heralded_g2(multimode_pair_distribution(mu, old[0].schmidt, 8)[0], eta_h)),
    ):
        ref = next(r for r in rows if r["quantity"] == quantity)
        rows.append(
            row("lange2023", quantity + " [before the fix, e -> e + o]", ref["measured"], ours, "diagnosis", sigma=ref["sigma"],
                published=ref["published"], inputs=ref["inputs"], note=what)
        )  # fmt: skip
    return rows


# ------------------------------------------------------------------ SNSPD
def _detector(eta: float, *, levels: int = 1, jitter_fwhm: float = 0.0) -> DetectorPOVM:
    return DetectorPOVM(eta, 0.0, jitter_fwhm / 2.354820045, "d", "L1", (), pnr=levels > 1, pnr_levels=levels)


def _poisson(mu: float, n_max: int) -> F:
    n = np.arange(n_max + 1)
    logp = n * math.log(mu) - mu - np.array([math.lgamma(k + 1.0) for k in n]) if mu > 0 else None
    return np.exp(logp) if logp is not None else np.eye(1, n_max + 1)[0]


def multiplexed(p_bin: float, bins: int) -> F:
    """k 個時槽點擊的機率（各時槽獨立，相干態分光）/ P(k bins click); a split coherent state gives independent bins."""
    return np.array([math.comb(bins, k) * p_bin**k * (1 - p_bin) ** (bins - k) for k in range(bins + 1)])


def snspd_clicks() -> list[Row]:
    out = []
    p = np.load(path_of("schapeler_tmd", "tmd_P_8bin.npy"), allow_pickle=False)
    mu = np.load(path_of("schapeler_tmd", "tmd_mpn.npy"), allow_pickle=False)
    ref = int(np.argmin(np.abs(mu - 0.1)))
    eta = -math.log(p[ref, 0]) / mu[ref]
    det = _detector(eta)
    for i in np.argsort(mu):
        if mu[i] < 0.5:
            continue
        n_max = int(mu[i] / 8 + 12 * math.sqrt(mu[i] / 8 + 1))
        click = float(_poisson(mu[i] / 8, n_max) @ det.povm_diagonal(n_max, 0.0)[1])
        ours = multiplexed(click, 8)
        k = np.arange(9)
        out.append(
            row("schapeler_tmd", f"8-bin detector, mean photons {mu[i]:.2f}: mean clicks", float(p[i] @ k), float(ours @ k),
                "prediction", inputs=f"efficiency {eta:.3f} from the mean-photon-number 0.10 run only; equal bins",
                note=f"total variation distance {0.5 * float(np.abs(ours - p[i]).sum()):.4f}")
        )  # fmt: skip
    q = np.load(path_of("schapeler_tmd", "pnr_P_EMG_4+.npy"), allow_pickle=False)
    mu = np.load(path_of("schapeler_tmd", "pnr_mpn.npy"), allow_pickle=False)
    det = _detector(0.91, levels=4)
    for i in range(len(mu)):
        if not 0 < mu[i] <= 10:
            continue
        ours = det.pnr_povm(60, 0.0) @ _poisson(float(mu[i]), 60)
        k = np.arange(5)
        sig = 0.05 * mu[i] * abs(  # 平均光子數校準 ±5 % / mean-photon-number calibration ±5 %
            float(k @ det.pnr_povm(60, 0.0) @ (_poisson(1.01 * mu[i], 60) - _poisson(0.99 * mu[i], 60)))
            / (0.02 * mu[i])
        )  # fmt: skip
        out.append(
            row("schapeler_tmd", f"photon-number-resolving SNSPD, mean photons {mu[i]:.0f}: mean reading (0..4+)",
                float(q[i] @ k), float(ours @ k), "prediction", sigma=sig, inputs="efficiency 0.91 (manufacturer)",
                note=f"total variation distance {0.5 * float(np.abs(ours - q[i]).sum()):.4f}")
        )  # fmt: skip
    return out


def snspd_arrival() -> list[Row]:
    h = np.load(path_of("schapeler_arrival", "histograms.npy"), allow_pickle=False).astype(float)
    mu = np.load(path_of("schapeler_arrival", "mpn_incident.npy"), allow_pickle=False)
    t = np.arange(h.shape[1], dtype=float)
    mean = (h @ t) / np.maximum(h.sum(axis=1), 1.0)
    click = h.sum(axis=1) / 570000.0
    one, many = int(np.argmin(np.abs(mu - 1))), int(np.argmin(np.abs(mu - 16)))
    bright = int(np.argmax(mu))
    return [
        row("schapeler_arrival", "mean arrival-time shift, 1 -> 16 mean photons (ps)", float(mean[many] - mean[one]), 0.0,
            "model_gap", inputs="jitter 19 ps FWHM", note="our click time does not depend on the photon number"),
        row("schapeler_arrival", "click probability at 1 mean photon", float(click[one]), 1 - math.exp(-0.91 * float(mu[one])),
            "prediction", sigma=0.05 * 0.91 * math.exp(-0.91), inputs="efficiency 0.91 (manufacturer)"),
        row("schapeler_arrival", f"click probability at {mu[bright]:.0f} mean photons", float(click[bright]), 1.0, "model_gap",
            inputs="efficiency 0.91", note="the real detector stops responding (latching); ours has no such limit"),
    ]  # fmt: skip


def optica() -> list[Row]:
    d = np.load(path_of("optica2026", "reduced_clicks.npz"), allow_pickle=False)
    mu, n, clicks = d["mean_photons"], d["triggers"].astype(float), d["clicks"].astype(float)
    dark = clicks[0] / n[0]
    i1 = int(np.argmin(np.abs(mu - 1.0)))
    w = -np.log(
        (1 - clicks[i1] / n[i1]) / (1 - dark)
    )  # 每個時槽的 效率 × 分光比 / efficiency × split per bin
    out = []
    for i in range(len(mu)):
        if mu[i] <= 1.0:
            continue
        ours = float((1 - (1 - dark) * np.exp(-w * mu[i])).sum())
        meas = float(clicks[i].sum() / n[i])
        out.append(
            row("optica2026", f"1024-bin detector, mean photons {mu[i]:.0f}: mean clicks per pulse train", meas, ours,
                "prediction" if mu[i] < 100 else "model_gap",
                inputs=f"per-bin efficiency from the mean-photon-number 1 run (total {w.sum():.3f}) and the dark run",
                note=f"effective efficiency in the data {float(-np.log1p(-clicks[i] / n[i]).sum() / mu[i]):.3f}")
        )  # fmt: skip
    return out


MOLECULES = (
    "formaldehyde",
    "formic_acid",
    "methylene_singlet",
    "methylene_triplet",
    "naphthalene",
    "p_benzyne_singlet",
    "p_benzyne_triplet",
    "pyridazine",
)


def coherent_spectrum(beta: F, freq: F, cut: float = 1e-10) -> dict[int, float]:
    """各模式為相干態時的能量分布 P(Σ n_i ω_i) / energy distribution of coherent states in every mode.

    光子數讀數由光子數解析偵測器的 POVM 給出（損耗由較大的位移補償，如論文）/ readings come from the
    photon-number-resolving POVM; loss is compensated by larger displacements, as in the paper.
    """
    # 能量以整數（1e-5 /cm，檔案的精度）為鍵，避免捨入把同一條譜線拆成兩條 / energies are integer keys in
    # 1e-5/cm, the precision of the files, so that rounding cannot split one line into two
    povm = _detector(1.0, levels=40).pnr_povm(40, 0.0)
    out = {0: 1.0}
    for b, w in zip(beta, freq, strict=True):
        if b * b <= 1e-4:  # 論文略過這些模式 / modes the experiment leaves out
            continue
        p = povm @ _poisson(float(b * b), 40)
        nxt: dict[int, float] = {}
        for e, q in out.items():
            for n, pn in enumerate(p):
                if q * pn > cut:
                    k = e + n * round(float(w) * 1e5)
                    nxt[k] = nxt.get(k, 0.0) + q * float(pn)
        out = nxt
    return out


def vibronic() -> list[Row]:
    out = []
    for m in MOLECULES:
        try:
            spectra = np.load(path_of("npjqi2026", f"{m}_spectra.npz"), allow_pickle=False)
        except FileNotFoundError:
            continue
        par = np.load(path_of("npjqi2026", f"{m}_parameters.npz"), allow_pickle=False)
        ours = coherent_spectrum(par["Displ_beta"], par["freq_final"])
        meas: dict[int, float] = {}
        for e, q in spectra["Photonic_Measurement"]:
            k = round(float(e) * 1e5)
            meas[k] = meas.get(k, 0.0) + float(q)
        keys = ours.keys() | meas.keys()
        tv = 0.5 * sum(abs(ours.get(k, 0.0) - meas.get(k, 0.0)) for k in keys)
        fid = sum(math.sqrt(ours.get(k, 0.0) * meas.get(k, 0.0)) for k in keys)
        text = f"total variation distance {tv:.4f}, similarity sum sqrt(pq) {fid:.4f}"
        inputs = "displacements and frequencies of the molecule (repository)"
        out.append(
            row(
                "npjqi2026",
                f"{m}: probability of no photon",
                meas[0],
                ours[0],
                "prediction",
                inputs=inputs,
                note=text,
            )
        )
        out.append(
            row(
                "npjqi2026",
                f"{m}: mean vibrational energy (1/cm)",
                sum(1e-5 * k * q for k, q in meas.items()),
                sum(1e-5 * k * q for k, q in ours.items()),
                "prediction",
                inputs=inputs,
                note=text,
            )
        )
    if not out:
        raise FileNotFoundError("npjqi2026")
    return out


COMPARISONS: dict[str, Callable[[], list[Row]]] = {
    "phoquks2025": phoquks,
    "wein2022": wein,
    "kaplan2023": kaplan,
    "optica2026": optica,
    "npjqi2026": vibronic,
    "pigtail2025": pigtail,
    "basel_cascade": basel,
    "lange2023": lange,
    "schapeler_tmd": snspd_clicks,
    "schapeler_arrival": snspd_arrival,
    "vienna_hcf": vienna,
}


def compare(names: list[str] | None = None) -> tuple[list[Row], list[str]]:
    """(結果, 因缺原始檔而略過的資料集) / (rows, datasets skipped because the raw files are absent)."""
    rows, skipped = [], []
    for name, fn in COMPARISONS.items():
        if names and name not in names:
            continue
        try:
            rows += fn()
        except (FileNotFoundError, KeyError):
            skipped.append(name)
    return rows, skipped


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("datasets", nargs="*")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    rows, skipped = compare(a.datasets)
    for r in rows:
        rel = f"{100 * r['relative']:+8.1f}%" if r["relative"] is not None else "        "
        ours = "         -" if r["ours"] is None else f"{r['ours']:10.5g}"
        print(
            f"{r['verdict']:13} {r['kind']:15} {r['dataset']:17} {r['measured']:10.5g} {ours} {rel}  {r['quantity']}"
        )
    for s in skipped:
        print(f"skipped {s}: raw files missing, run `python tools/journal_data.py fetch {s}`")
    if a.write:
        if verify(committed_only=False) or a.datasets:
            print("not written: every raw file is needed")
            return 1
        (COMMITTED / "results.json").write_text(
            json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    assert set(COMPARISONS) == set(manifest()["datasets"]), "manifest and comparisons differ"
    sys.exit(main())
