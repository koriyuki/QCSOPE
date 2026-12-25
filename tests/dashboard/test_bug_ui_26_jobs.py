"""長時間執行的儀表板不會保留所有做過的 job（bug.md UI-26）。

A long-lived dashboard does not keep every job it has ever run (bug.md UI-26).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest

from qcsope.dashboard import jobs
from qcsope.dashboard.jobs import JobManager


def _until(ready: Callable[[], bool]) -> None:
    for _ in range(1000):
        if ready():
            return
        time.sleep(0.01)
    raise AssertionError("timed out / 逾時")


def test_bug_ui_26_old_finished_jobs_are_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "MAX_FINISHED_JOBS", 4)

    def knob(name: str, value: float) -> dict[str, Any]:
        if value < 0:
            raise ValueError("refused")
        return {"value": value}

    monkeypatch.setattr(jobs, "_knob", knob)
    jm = JobManager()
    ids: list[str] = []
    for i in range(12):  # 成功與失敗的都算 / both done and failed ones count
        ids.append(jm.submit({"knob": "chip_temperature", "value": -1.0 if i % 3 == 0 else float(i)})["id"])
        _until(lambda: jm.get(ids[-1])["status"] in ("done", "failed"))
        # 不到上限時一個也不刪 / none is dropped below the limit
        for k in ids[-4:]:
            jm.get(k)
    assert jm.get(ids[-1])["result"] == {"value": 11.0}
    for k in ids[:-4]:
        with pytest.raises(KeyError):
            jm.get(k)
    jm.shutdown()
