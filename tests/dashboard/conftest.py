"""儀表板測試的 run bundle 夾具 / run-bundle fixtures for the dashboard tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fbqc_helpers import bell, p2_backend

from qcsope.analysis import NoiseBudget
from qcsope.analysis.fbqc import fbqc_failure_rates
from qcsope.compiler.compile import CompileOptions
from qcsope.results import Estimate, ModelUncertainty
from qcsope.validation.ideal import ideal_distribution


def _est(v: float, se: float) -> Estimate:
    return Estimate(v, v - 2 * se, v + 2 * se, se, 1000, "weighted")


@pytest.fixture(scope="session")
def runs_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from qcsope.dashboard import write_run_bundle

    root = tmp_path_factory.mktemp("runs")
    vb = p2_backend("ideal")
    prog = vb.compile(bell(), CompileOptions(multiplexing=64))
    res = vb.run(prog, 300, 1).result()
    nb = NoiseBudget(
        "P(00|11 | accepted)",
        _est(0.86, 0.01),
        _est(1.0, 0.0),
        {
            "distinguishability": _est(0.07, 0.01),
            "phase_error": _est(0.06, 0.01),
            "dark_counts": _est(-0.001, 0.01),
        },
        "ablation",
        accepted={"full": 1e-21, "ideal": 4e-5, "distinguishability": 2e-21},
    )
    mu = ModelUncertainty("P(00)", 0.5, (0.49, 0.51), (0.49, 0.51), 0.01, 0.02, 2)
    write_run_bundle(
        root,
        res,
        run_id="bell-full",
        ideal=ideal_distribution(bell().to_ir()),
        success_keys=("00", "11"),
        noise_budget=nb,
        failure_rates=fbqc_failure_rates(prog, vb.realized),
        model_uncertainty=mu,
    )
    write_run_bundle(root, res, run_id="bell-bare")
    # AC-10.4：用已知答案編譯的 Shor / Shor compiled with the known answer
    from qcsope.algorithms import shor_circuit, shor_success_keys

    qc = shor_circuit(15, 7, "compiled")
    shor = vb.run(vb.compile(qc, CompileOptions(multiplexing=64)), 8, 2).result()
    write_run_bundle(
        root,
        shor,
        run_id="shor-compiled",
        ideal=ideal_distribution(qc.to_ir()),
        success_keys=shor_success_keys(),
    )
    return root
