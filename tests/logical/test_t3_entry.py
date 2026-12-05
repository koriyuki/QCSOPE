"""T3 引擎入口（spec §8.5、§19.1）：後端不靜態匯入理想閘，經由登錄取得 T3 引擎。

The T3 entry point (spec §8.5, §19.1): backends obtain the T3 engine through registration instead of
statically importing ideal gates.
"""

from __future__ import annotations

import pytest

from qcsope.engines.t3 import entry
from qcsope.engines.t3.engine import T3Engine
from qcsope.rng import make_generator


def test_t3_engine_is_registered_by_the_package_import() -> None:
    assert isinstance(entry.t3_engine(make_generator(0)), T3Engine)


def test_t3_engine_unregistered_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(entry, "_FACTORY", [])
    with pytest.raises(LookupError, match="not registered"):
        entry.t3_engine(make_generator(0))
