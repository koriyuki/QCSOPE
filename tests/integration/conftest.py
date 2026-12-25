"""整合測試共用的 fixture / fixtures shared by the integration tests."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping

import pytest
from instrument_helpers import Bench, Hook, lossy_query

from qcsope.integration.drivers.transport import TcpTransport


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Bench]]:
    made: list[Bench] = []
    monkeypatch.setattr(TcpTransport, "query", lossy_query)

    def make(lose: Mapping[str, Hook] | None = None) -> Bench:
        made.append(Bench(lose or {}))
        return made[-1]

    yield make
    for b in made:
        b.close()
