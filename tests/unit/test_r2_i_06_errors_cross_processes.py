"""R2-I-06（附帶發現）：工作行程中的 QCSOPE 錯誤必須回到主行程；修正前錯誤無法還原，
``multiprocessing.Pool`` 永遠等待（``workers`` ≥ 2 的執行遇到任何錯誤就當住）。

R2-I-06 (found on the way): a QCSOPE error raised in a worker process must reach the parent. Before the
fix it could not be unpickled and ``multiprocessing.Pool`` waited for ever, so any error in a run with
``workers`` ≥ 2 hung it.
"""

from __future__ import annotations

import copy
import multiprocessing
import pickle

import pytest

from qcsope import errors
from qcsope.errors import QCSOPEError, SimulationError


def _all(cls: type[QCSOPEError]) -> list[type[QCSOPEError]]:
    return [cls, *(d for s in cls.__subclasses__() for d in _all(s))]


@pytest.mark.parametrize("cls", [c for c in _all(QCSOPEError) if c.__module__ == errors.__name__])
def test_r2_i_06_every_error_survives_pickling(cls: type[QCSOPEError]) -> None:
    own_code = "__init__" in vars(cls) and cls is not QCSOPEError
    texts = ("訊息", "message", "建議", "hint")
    err = cls(*texts) if own_code else cls("TEST-E001", *texts)  # type: ignore[call-arg]
    err.extra = 3  # type: ignore[attr-defined]
    for back in (pickle.loads(pickle.dumps(err)), copy.copy(err)):
        assert type(back) is cls
        assert str(back) == str(err)
        assert back.args == err.args
        assert vars(back) == vars(err)


def _fail(_: int) -> None:
    raise SimulationError("SIM-E001", "太多光子", "too many photons")


def test_r2_i_06_an_error_in_a_worker_process_reaches_the_parent() -> None:
    with multiprocessing.get_context("spawn").Pool(1) as pool, pytest.raises(SimulationError) as e:
        pool.map_async(_fail, [0]).get(timeout=120)
    assert e.value.code == "SIM-E001"
