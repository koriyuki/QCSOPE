"""效能預算 bench（spec §24.6、AC-16.2）：``qcsope bench``。

Performance-budget benchmarks (spec §24.6, AC-16.2): ``qcsope bench``.

每個工作負載量測「設定」（裝置載入、編譯、通道萃取；T1 工作負載含一次性的 instrument 萃取暖身 shot）
與「執行」兩段，全部使用 ``literature_2026`` 雜訊配置（不得以 ideal 裝置代替，EDR DEF-PHYS-003）。
``full`` 模式跑完整的 shot 數，是唯一能判定「在預算內」的量測。``quick`` 模式只跑部分 shot 並以 shot 數
線性外推，外推值只是估計：``within_budget`` 為 None（未驗證），不得當成達標。
Each workload times a setup phase (device load, compilation, channel extraction; for T1 workloads also
one warm-up shot that performs the cached instrument extraction) and a run phase, always on the
``literature_2026`` noise configuration (never an ideal device, EDR DEF-PHYS-003). Only ``full`` mode,
which runs every shot, can decide the budget verdict. ``quick`` runs a fraction of the shots and
extrapolates linearly; the extrapolation is an estimate only and its ``within_budget`` is None
(unverified), never a pass.
"""

from __future__ import annotations

import json
import math
import os
import platform
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from qcsope.jsontypes import as_list, as_str
from qcsope.rng import make_generator

__all__ = ["WORKLOADS", "BenchResult", "Workload", "run_bench", "write_report"]

ROOT = Path(__file__).resolve().parents[1]
DEVICES = ROOT / "devices" / "photonic"
Mode = Literal["quick", "full"]


@dataclass(frozen=True, slots=True)
class Workload:
    """§24.6 的一列 / one row of §24.6."""

    key: str
    name_zh: str
    name_en: str
    budget_s: float
    full_units: int
    quick_units: int
    unit: str
    nightly_only: bool = False


@dataclass(frozen=True, slots=True)
class BenchResult:
    """一個工作負載的結果 / the result of one workload."""

    key: str
    budget_s: float
    setup_s: float
    run_s: float
    units_run: int
    full_units: int
    estimated_s: float
    extrapolated: bool
    #: 只有完整量測才有判定；外推時為 None / a verdict exists only for full measurements
    within_budget: bool | None
    note: str = ""

    @property
    def predicted_over_budget(self) -> bool:
        """外推估計已超出預算（外推只能證明超標，不能證明達標；SPEC-API-011）/ the extrapolated
        estimate already exceeds the budget (an extrapolation can show failure, never success)."""
        return self.extrapolated and self.estimated_s > self.budget_s

    @property
    def verdict(self) -> str:
        if self.within_budget is None:
            return "predicted_over_budget" if self.predicted_over_budget else "unverified_extrapolation"
        return "within_budget" if self.within_budget else "over_budget"

    def to_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "budget_s": self.budget_s,
            "setup_s": round(self.setup_s, 3),
            "run_s": round(self.run_s, 3),
            "units_run": self.units_run,
            "full_units": self.full_units,
            "estimated_s": round(self.estimated_s, 3),
            "extrapolated": self.extrapolated,
            "within_budget": self.within_budget,
            "verdict": self.verdict,
            "note": self.note,
        }


WORKLOADS: tuple[Workload, ...] = (
    Workload("h_mvp", "H 閘 MVP（T0）", "H gate MVP (T0)", 10.0, 10_000, 10_000, "shots"),
    Workload("hom_scan", "HOM 掃描 50 點", "HOM scan, 50 points", 60.0, 50, 50, "points × 10⁴ shots"),
    Workload(
        "ghz3_extraction",
        "GHZ-3 產生器通道萃取（L1）",
        "GHZ-3 generator extraction (L1)",
        300.0,
        1,
        1,
        "extractions",
    ),
    Workload("bell_fbqc_t1", "Bell（FBQC，T1）", "Bell (FBQC, T1)", 120.0, 10_000, 2_000, "shots"),
    Workload("grover2_t1", "Grover-2（T1）", "Grover-2 (T1)", 600.0, 10_000, 1_000, "shots"),
    Workload("grover3_t1", "Grover-3（T1）", "Grover-3 (T1)", 3600.0, 10_000, 200, "shots"),
    Workload(
        "shor15_t1",
        "Shor-15 iterative（T1）",
        "Shor-15 iterative (T1)",
        36_000.0,
        1_000,
        20,
        "accepted shots",
    ),
    Workload("qec_d3", "QEC d = 3 記憶（T2）", "QEC d = 3 memory (T2)", 3600.0, 1_000_000, 2_000, "shots"),
    Workload("qec_d5", "QEC d = 5 記憶（T2）", "QEC d = 5 memory (T2)", 21_600.0, 1_000_000, 500, "shots"),
    Workload("shor15_t3", "Shor-15 含 QEC（T3）", "Shor-15 with QEC (T3)", 3600.0, 10_000, 2_000, "shots"),
)

#: 所有工作負載使用的雜訊配置 / the noise configuration of every workload
PRESET = "literature_2026"


def _h_mvp(units: int) -> tuple[float, float, str]:
    from qcsope.backends import VirtualBackend
    from qcsope.frontend import QuantumCircuit
    from qcsope.hardware import load_device

    t0 = time.perf_counter()
    vb = VirtualBackend(load_device(DEVICES / "p1_single_qubit.qhdl.yaml", preset="literature_2026"), seed=0)
    qc = QuantumCircuit(1, 1)
    qc.h(0)
    qc.measure(0, 0)
    prog = vb.compile(qc)
    t1 = time.perf_counter()
    vb.run(prog, units, 1).result()
    return t1 - t0, time.perf_counter() - t1, "literature_2026"


def _hom_scan(units: int) -> tuple[float, float, str]:
    from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork
    from qcsope.engines.t0.wavepacket import ExponentialWavepacket, gram_matrix

    s2 = 1 / math.sqrt(2)
    bs = np.array([[s2, 1j * s2], [1j * s2, s2]], dtype=np.complex128)
    net = LinearOpticalNetwork(bs, ("i0", "i1"), ("o0", "o1"))
    ports = [np.eye(2, dtype=np.complex128)[k] for k in range(2)]
    rng = make_generator(0)
    t0 = time.perf_counter()
    eng = FockEngine()
    t1 = time.perf_counter()
    gamma = 1 / 150e-12
    for delay in np.linspace(-1e-9, 1e-9, units):
        g = gram_matrix([ExponentialWavepacket(gamma, 0.0), ExponentialWavepacket(gamma, float(delay))])
        dist = eng.output_distribution(net, ports, g)
        keys = list(dist)
        p = np.array([dist[k] for k in keys])
        rng.multinomial(10_000, p / p.sum())
    return t1 - t0, time.perf_counter() - t1, "FockEngine, Lorentzian photons"


def _ghz3(units: int) -> tuple[float, float, str]:
    from qcsope.channels.primitives import extract_preparation
    from qcsope.hardware import load_device

    t0 = time.perf_counter()
    rd = load_device(DEVICES / "p1_primitives.qhdl.yaml", preset="literature_2026").realize(0)
    t1 = time.perf_counter()
    for _ in range(units):
        # 冷啟動預算（§24.6）：關掉預設的磁碟快取，量的是萃取本身 / cold-start budget: the default
        # disk cache is off, so this times the extraction itself
        extract_preparation(rd, "ghz3_heralded", cache_dir=False)
    return t1 - t0, time.perf_counter() - t1, "p1_primitives literature_2026; not disk-cached"


def _fbqc(circuit: Callable[[], Any], preset: str) -> Callable[[int], tuple[float, float, str]]:
    def run(units: int) -> tuple[float, float, str]:
        from qcsope.backends import VirtualBackend
        from qcsope.compiler.compile import CompileOptions
        from qcsope.hardware import load_device

        t0 = time.perf_counter()
        vb = VirtualBackend(
            load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset=preset), tier="T1", seed=3
        )
        prog = vb.compile(circuit(), CompileOptions(multiplexing=64))
        # 一次性的 instrument 萃取（T0 → T1，之後快取）算在設定段 / the one-time instrument extraction
        # (T0 → T1, cached afterwards) belongs to the setup phase, not to the per-shot run phase
        vb.run(prog, 1, 0).result()
        t1 = time.perf_counter()
        res = vb.run(prog, units, 1).result()
        sampling = res.manifest.get("sampling")
        note = f"P2 {preset}, sampling={sampling}"
        if sampling == "fusions":
            # 條件化樣本不是實際被接受的 shot / conditioned samples are not physically accepted shots
            note += f", conditioned samples (log10 accepted = {res.manifest['log10_accepted_fraction']:.1f})"
        return t1 - t0, time.perf_counter() - t1, note

    return run


def _bell() -> Any:
    from qcsope.frontend import QuantumCircuit

    qc = QuantumCircuit(2, 2, name="bell")
    qc.h(0)
    qc.cx(0, 1)
    qc.measure(0, 0)
    qc.measure(1, 1)
    return qc


def _grover(n: int, marked: str) -> Callable[[], Any]:
    def make() -> Any:
        from qcsope.algorithms import grover

        return grover(n, marked)

    return make


def _shor() -> Any:
    from qcsope.algorithms import shor_circuit

    return shor_circuit(15, 7, "iterative")


def _qec(d: int) -> Callable[[int], tuple[float, float, str]]:
    def run(units: int) -> tuple[float, float, str]:
        from qcsope.hardware import load_device
        from qcsope.qec.experiment import device_qec_model, memory_experiment

        t0 = time.perf_counter()
        rd = load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset=PRESET).realize(1)
        model = device_qec_model(rd)
        t1 = time.perf_counter()
        res = memory_experiment(rd, d, d, units, model=model, seed=1)
        return (
            t1 - t0,
            time.perf_counter() - t1,
            f"P2 {PRESET}, rounds = {d}, union-find, p_L = {res.p_logical.value:.3g}",
        )

    return run


def _shor_t3(units: int) -> tuple[float, float, str]:
    import tempfile

    from qcsope.backends import VirtualBackend
    from qcsope.compiler import QECOptions
    from qcsope.hardware import load_device
    from qcsope.logical import build_logical_error_model

    run_dir = tempfile.mkdtemp(prefix="qcsope-bench-")
    dev = load_device(DEVICES / "p2_fbqc_small.qhdl.yaml", preset=PRESET)
    lem = build_logical_error_model(dev.realize(1), 3, shots=1500, run_dir=run_dir)  # 不計時 / excluded
    t0 = time.perf_counter()
    vb = VirtualBackend(
        dev, tier="T3", seed=1, qec=QECOptions(d=3, shots=1500, run_dir=run_dir), logical_error_model=lem
    )
    t1 = time.perf_counter()
    res = vb.run(_shor(), units).result()
    warn = (
        "; QEC-W001 above threshold"
        if any(as_str(w).startswith("QEC-W001") for w in as_list(res.manifest["warnings"]))
        else ""
    )
    return (
        t1 - t0,
        time.perf_counter() - t1,
        f"P2 {PRESET}, d = 3, error-model build excluded (spec §24.6){warn}",
    )


RUNNERS: dict[str, Callable[[int], tuple[float, float, str]]] = {
    "h_mvp": _h_mvp,
    "hom_scan": _hom_scan,
    "ghz3_extraction": _ghz3,
    "bell_fbqc_t1": _fbqc(_bell, "literature_2026"),
    "grover2_t1": _fbqc(_grover(2, "11"), "literature_2026"),
    "grover3_t1": _fbqc(_grover(3, "101"), "literature_2026"),
    "shor15_t1": _fbqc(_shor, "literature_2026"),
    "qec_d3": _qec(3),
    "qec_d5": _qec(5),
    "shor15_t3": _shor_t3,
}


def run_bench(
    mode: Mode = "quick",
    keys: tuple[str, ...] | None = None,
    progress: Callable[[str], None] | None = None,
    time_limit_s: float | None = None,
) -> list[BenchResult]:
    """執行工作負載 / run the workloads.

    Args:
        mode: ``quick``（部分 shot 並外推）或 ``full`` / partial shots with extrapolation, or full.
        keys: 只跑這些工作負載 / run only these workloads.
        time_limit_s: 執行環境的時間上限（例如 GitHub 主機 runner 的 6 小時）。``full`` 模式下預算超過它的
            工作負載只跑能在上限內完成的比例，結果標為外推（未驗證，或外推已超標）並在 note 註明，而不是被
            runner 中途砍掉 / the environment's time limit (e.g. 6 h on GitHub-hosted runners). In
            ``full`` mode a workload whose budget exceeds it runs only the share that fits and is
            reported as an extrapolation (unverified, or predicted over budget) with a note, instead
            of being killed by the runner.
    """
    out: list[BenchResult] = []
    for w in WORKLOADS:
        if keys is not None and w.key not in keys:
            continue
        units = w.full_units if mode == "full" else w.quick_units
        capped = ""
        if mode == "full" and time_limit_s is not None and w.budget_s > time_limit_s:
            units = max(w.quick_units, int(w.full_units * 0.9 * time_limit_s / w.budget_s))
            capped = (
                f"; capped at {units}/{w.full_units} units by the {time_limit_s:.0f} s runner limit "
                f"(budget {w.budget_s:.0f} s)"
            )
        setup, run, note = RUNNERS[w.key](units)
        note += capped
        est = setup + run * (w.full_units / units)
        extrapolated = units < w.full_units
        res = BenchResult(
            w.key,
            w.budget_s,
            setup,
            run,
            units,
            w.full_units,
            est,
            extrapolated,
            None if extrapolated else est <= w.budget_s,
            note,
        )
        out.append(res)
        if progress is not None:
            progress(_line(w, res))
    return out


def _line(w: Workload, r: BenchResult) -> str:
    mark = {"within_budget": "✓", "over_budget": "✗", "predicted_over_budget": "✗"}.get(r.verdict, "?")
    ext = " (extrapolated estimate, unverified)" if r.extrapolated else ""
    return f"{mark} {w.name_en:<34} {r.estimated_s:10.1f} s{ext} / budget {w.budget_s:.0f} s"


def machine() -> dict[str, Any]:
    """量測機器 / the measuring machine."""
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "processor": platform.processor() or platform.machine(),
        "cpu_count": os.cpu_count(),
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS", ""),
        "reference_machine": "4C/8T x86-64, 16 GB, Windows 11 (spec §24.6)",
    }


def write_report(results: list[BenchResult], path: str | Path, mode: Mode) -> Path:
    """寫入 JSON 報告（``qcsope.bench/0.1``）/ write the JSON report."""
    from qcsope import __version__
    from qcsope.kernels import available_backends

    doc = {
        "schema": "qcsope.bench/0.1",
        "qcsope_version": __version__,
        "mode": mode,
        "machine": machine(),
        "kernel_backends": list(available_backends()),
        "preset": PRESET,
        "verified": not any(r.extrapolated for r in results),
        "all_within_budget": all(r.within_budget is True for r in results),
        # 外推估計已超標也算超標（與 CLI 結束碼一致，SPEC-API-011）/ an extrapolation already over
        # budget counts too (matching the CLI exit code)
        "any_over_budget": any(r.within_budget is False or r.predicted_over_budget for r in results),
        "results": [r.to_json() for r in results],
    }
    p = Path(path)
    p.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    return p
