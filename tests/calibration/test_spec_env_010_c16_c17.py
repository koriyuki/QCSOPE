"""SPEC-ENV-010：§22 C16（電路層閾值量級，Fowler 2012）與 C17（光子 feed-forward 延遲，Prevedel 2007）。

SPEC-ENV-010: §22 C16 (circuit-level threshold scale, Fowler 2012) and C17 (photonic feed-forward
latency, Prevedel 2007). Both data files are verified, so these tests gate CI.

* C16：週期 RHG 叢集在標準電路層去極化雜訊（製備、每個 CZ、量測各為 p）下，以 T2 frame 模擬並用
  UF 解碼；d = 3 與 d = 5 的邏輯錯誤率曲線交點 p* 必須與 Fowler 的 p_th = 0.57 % 同量級（√10 倍內）。
  C16: the periodic RHG cluster under standard circuit-level depolarizing noise, frame-simulated
  with T2 and UF-decoded; the crossing p* of the d = 3 and d = 5 curves must be within a factor √10
  of Fowler's p_th = 0.57 %.
* C17：把 Prevedel 的各級延遲寫進 p2 的 QHDL（探測器、邏輯、EOM 驅動、Pockels 上升），
  ``device_feedforward`` 讀出的 §5.4 鏈加上論文的傳輸延遲（光纖 15 ns + 同軸 17.5 ns，§5.4 鏈不含）
  必須在 145 ± 3 ns 的 2σ 內；由 145 ns 推得的延遲光纖長度與論文的 30 m 同量級。
  C17: Prevedel's stage latencies written into the p2 QHDL; the §5.4 chain read by
  ``device_feedforward`` plus the paper's transport delays (not part of the §5.4 chain) must lie
  within 2σ of 145 ± 3 ns, and the delay-fibre length for 145 ns matches the paper's 30 m in scale.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from fbqc_helpers import p2_device

from qcsope.calibration.literature import load_literature
from qcsope.hardware.registry import BIBLIOGRAPHY
from qcsope.physics.electronics import device_feedforward
from qcsope.qec import UnionFindDecoder, decode_batch, device_qec_model
from qcsope.qec.circuit import rhg_circuit_noise_samples, rhg_cluster
from qcsope.rng import make_generator
from qcsope.units import parse_quantity

LIT = load_literature()
C_LIGHT = 299_792_458.0


def test_spec_env_010_verified_papers_are_verified_references() -> None:
    """data/literature 中已核對的論文若在文獻表中，不得仍標 needs_verify（否則 manifest 誤報）。
    A paper whose data are verified must not stay ``needs_verify`` in the bibliography."""
    for name, paper in LIT.items():
        if name in BIBLIOGRAPHY and paper.data and all(d.verified for d in paper.data.values()):
            assert not BIBLIOGRAPHY[name].needs_verify, name


# ------------------------------------------------------------------------------------------- C16
def _p_logical(l: int, p: float, shots: int) -> tuple[float, float]:  # noqa: E741
    cl = rhg_cluster(l)
    ep, fp, ed, fd = rhg_circuit_noise_samples(cl, p, shots, make_generator(16, (l, round(p * 1e5))))
    dec = UnionFindDecoder()
    a, _ = decode_batch(dec, cl.lattice.primal, fp, ep, cuts=[0, 1, 2])
    b, _ = decode_batch(dec, cl.lattice.dual, fd, ed, cuts=[0, 1, 2])
    f = a.any(axis=1) | b.any(axis=1)
    pl = float(f.mean())
    return pl, math.sqrt(max(pl * (1 - pl), 1e-12) / shots)


def test_spec_env_010_c16_circuit_level_threshold_scale() -> None:
    d = LIT["Fowler2012"].data["C16"]
    assert d.verified
    assert d.tolerance == "order"
    grid = (0.002, 0.003, 0.004, 0.005, 0.006, 0.008, 0.012)
    shots = 3000
    curves = {d_: [_p_logical(d_, p, shots) for p in grid] for d_ in (3, 5)}
    print({d_: [round(v, 4) for v, _ in c] for d_, c in curves.items()})
    diff = np.array([curves[5][i][0] - curves[3][i][0] for i in range(len(grid))])
    se = np.array([math.hypot(curves[5][i][1], curves[3][i][1]) for i in range(len(grid))])
    # 低於閾值時距離越大越好、高於閾值時越差（都要統計顯著）/ significant on both sides
    assert diff[0] < -3 * se[0], (diff[0], se[0])
    assert diff[-1] > 3 * se[-1], (diff[-1], se[-1])
    k = int(np.flatnonzero(diff > 0)[0])  # 第一個 d = 5 較差的點 / first point where d = 5 is worse
    lo, hi = math.log(grid[k - 1]), math.log(grid[k])
    p_star = math.exp(lo + (hi - lo) * (-diff[k - 1]) / (diff[k] - diff[k - 1]))
    print(f"p* = {p_star:.4%}  (Fowler 2012: {d.value:.2%})")
    assert d.value / math.sqrt(10) < p_star < d.value * math.sqrt(10)


# ------------------------------------------------------------------------------------------- C17
def _ns(v: Any) -> float:
    return parse_quantity(v, "time")


def _prevedel_edit(doc: dict[str, Any]) -> None:
    mp = LIT["Prevedel2007"].from_paper
    for c in doc["components"]:
        if c["type"] in ("snspd", "spad"):
            c["design"] = {**c["design"], "readout_latency": mp["detector_delay"]}
        elif c["type"] == "eo_phase_modulator":
            c["design"] = {**c["design"], "rise_time": mp["pockels_rise_time"]}
        elif c["id"] == "tt0":
            # 論文沒有時間標記器：偵測脈衝直接進邏輯 / no time tagger: pulses go straight to the logic
            c["design"] = {**c["design"], "latency": {"value": 0, "unit": "ns"}}
        elif c["id"] == "fpga0":
            c["design"] = {**c["design"], "io_latency": mp["logic"], "dac_latency": mp["eom_driver"]}


def test_spec_env_010_c17_prevedel_feedforward_chain() -> None:
    d = LIT["Prevedel2007"].data["C17"]
    mp = LIT["Prevedel2007"].from_paper
    assert d.verified
    stages = [_ns(mp[k]) for k in ("fibre_to_detector", "detector_delay", "logic", "eom_driver")]
    stages += [_ns(mp[k]) for k in ("pockels_rise_time", "coaxial_cables")]
    assert abs(sum(stages) - d.value) < 1e-15  # 拆解加總 = 145 ns / the breakdown sums to the total
    rd = p2_device("literature_2026", edit=_prevedel_edit)
    ff = device_feedforward(rd, "fpga")
    assert ff.sources["readout"] != "spec_default"
    assert ff.sources["dac"] == "fpga0"
    model = device_qec_model(rd)
    t_chain = model.chain.t_ff(model.latency.t_fixed_s)
    # 模型鏈 = 探測器 + 邏輯（I/O + 一個 FPGA 時脈）+ EOM 驅動 + Pockels / model chain
    expected = _ns(mp["detector_delay"]) + _ns(mp["logic"]) + 1 / 250e6 + _ns(mp["eom_driver"])
    expected += _ns(mp["pockels_rise_time"])
    assert abs(t_chain - expected) < 1e-15
    transport = _ns(mp["fibre_to_detector"]) + _ns(mp["coaxial_cables"])
    total = t_chain + transport
    print(f"model chain {t_chain * 1e9:.1f} ns + transport {transport * 1e9:.1f} ns = {total * 1e9:.1f} ns")
    assert abs(total - d.value) <= d.bound()


def test_spec_env_010_c17_delay_fibre_and_p2_scale() -> None:
    """論文 145 ns → 延遲光纖 L = c·t/n_g（n_g 1.47）與 30 m 同量級；p2 本身的鏈與 145 ns 同量級。
    145 ns of feed-forward needs L = c t / n_g of fibre, the scale of the paper's 30 m; p2's own chain
    is within an order of magnitude of 145 ns."""
    d = LIT["Prevedel2007"].data["C17"]
    fibre = LIT["Prevedel2007"].data["C17_delay_fibre"]
    length = C_LIGHT * d.value / 1.47
    print(f"L_delay = {length:.1f} m (paper: {fibre.value:.0f} m)")
    assert fibre.value / math.sqrt(10) < length < fibre.value * math.sqrt(10)
    model = device_qec_model(p2_device("literature_2026"))
    t_p2 = model.chain.t_ff(model.latency.t_fixed_s)
    print(f"p2 literature_2026 t_ff = {t_p2 * 1e9:.1f} ns")
    assert d.value / 10 < t_p2 < d.value * 10
