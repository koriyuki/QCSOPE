"""本機網頁儀表板（spec §20，CP9 v1：Results、Noise budget、Failure rates）。

Local web dashboard (spec §20; CP9 v1: Results, Noise budget, Failure rates).

>>> from qcsope.dashboard import write_run_bundle, serve   # doctest: +SKIP
>>> write_run_bundle("runs", result, ideal=ideal)           # doctest: +SKIP
>>> serve("runs")                                           # http://127.0.0.1:8765  # doctest: +SKIP
"""

from qcsope.dashboard.api import RunNotFoundError, RunStore
from qcsope.dashboard.bundle import SCHEMAS, jsonable, read_json, write_run_bundle
from qcsope.dashboard.server import HOST, create_app, serve, static_dir

__all__ = [
    "HOST",
    "SCHEMAS",
    "RunNotFoundError",
    "RunStore",
    "create_app",
    "jsonable",
    "read_json",
    "serve",
    "static_dir",
    "write_run_bundle",
]
