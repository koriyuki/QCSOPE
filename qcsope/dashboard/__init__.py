"""本機網頁儀表板（spec §20）。v1（CP9）：Results、Noise budget、Failure rates；v2（CP13）：Device 3D、
QEC、Experiments、Calibration、Provenance、Twin。

Local web dashboard (spec §20). v1 (CP9): Results, Noise budget, Failure rates; v2 (CP13): Device 3D,
QEC, Experiments, Calibration, Provenance, Twin.

>>> from qcsope.dashboard import write_run_bundle, serve   # doctest: +SKIP
>>> write_run_bundle("runs", result, ideal=ideal)           # doctest: +SKIP
>>> serve("runs")                                           # http://127.0.0.1:8765  # doctest: +SKIP
"""

from qcsope.dashboard.api import RunNotFoundError, RunStore
from qcsope.dashboard.bundle import SCHEMAS, jsonable, read_json, write_document_bundle, write_run_bundle
from qcsope.dashboard.devices import DeviceStore, device_layout, device_twin
from qcsope.dashboard.jobs import JobManager
from qcsope.dashboard.reports import (
    calibration_report,
    experiments_doc,
    provenance_doc,
    qec_doc,
    qec_provenance_doc,
)
from qcsope.dashboard.server import HOST, create_app, serve, static_dir

__all__ = [
    "HOST",
    "SCHEMAS",
    "DeviceStore",
    "JobManager",
    "RunNotFoundError",
    "RunStore",
    "calibration_report",
    "create_app",
    "device_layout",
    "device_twin",
    "experiments_doc",
    "jsonable",
    "provenance_doc",
    "qec_doc",
    "qec_provenance_doc",
    "read_json",
    "serve",
    "static_dir",
    "write_document_bundle",
    "write_run_bundle",
]
