"""零件選型用的敏感度（spec §12.6.2、§17）/ sensitivities for part selection (spec §12.6.2, §17).

以 H·H 電路（正確結果必為 0）計算 :func:`~qcsope.analysis.noise_budget.noise_budget` 的 ``sensitivity``
方法，並登錄給 ``qcsope.integration.suggest_parts``（整合層在分析層之下，不能反向匯入）。
Runs the ``sensitivity`` method of :func:`~qcsope.analysis.noise_budget.noise_budget` on the circuit H·H
(whose correct outcome is always 0) and registers it for ``qcsope.integration.suggest_parts`` (the
integration layer sits below analysis and cannot import it).
"""

from __future__ import annotations

from collections.abc import Mapping

from qcsope.analysis.noise_budget import noise_budget
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.hardware import Device
from qcsope.integration.suggest import register_sensitivity
from qcsope.results import Result

__all__ = ["device_sensitivity"]


def device_sensitivity(device: Device, objective: str) -> Mapping[str, float]:
    """``型別.參數`` → ∂metric/∂ln(參數)（精確機率）/ ``type.param`` → ∂metric/∂ln(param), from exact
    probabilities.

    Args:
        objective: ``success_probability`` 或 ``fidelity``（見 ``suggest_parts``）。
    """
    qc = QuantumCircuit(1)
    qc.h(0)
    qc.h(0)
    qc.measure_all()
    rejected = objective == "success_probability"

    def metric(r: Result) -> float:
        return float(r.probabilities(include_rejected=rejected).get("0", 0.0))

    nb = noise_budget(
        VirtualBackend(device, seed=0), qc, metric, "sensitivity", shots=None, metric_name=objective
    )
    return {k: v.value for k, v in nb.contributions.items()}


register_sensitivity(device_sensitivity)
