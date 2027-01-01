"""授權檢查腳本（spec §23.2 授權規則）/ the licence check (spec §23.2, licence rules)."""

from __future__ import annotations

import sys
from email.message import Message
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import check_licenses as cl


@pytest.mark.parametrize(
    ("licence", "ok"),
    [
        ("MIT", True),
        ("Apache 2.0 Software License", True),
        ("BSD-3-Clause AND 0BSD AND MIT", True),
        ("PSF-2.0", True),
        ("MIT OR GPL-3.0-or-later", True),
        ("MIT AND GPL-3.0-or-later", False),
        ("GPL-3.0-or-later", False),
        ("GNU GENERAL PUBLIC LICENSE", False),
        ("GNU Lesser General Public License v3 (LGPLv3)", False),
        ("AGPLv3+", False),
        ("LGPL-2.1", False),
        ("CC BY-NC-ND 4.0", False),
        ("", False),
    ],
)
def test_allowed(licence: str, ok: bool) -> None:
    assert cl.allowed(licence) is ok


def _meta(**fields: str | list[str]) -> Message:
    m = Message()
    for k, v in fields.items():
        for x in [v] if isinstance(v, str) else v:
            m[k.replace("_", "-")] = x
    return m


def test_licence_of_prefers_the_clearest_field() -> None:
    bsd = "License :: OSI Approved :: BSD License"
    assert cl.licence_of(_meta(License_Expression="MIT", Classifier=bsd)) == "MIT"
    # scipy 把隨附函式庫的 GPL 例外說明放進 License 全文 / scipy's full text mentions GPL for bundled libraries
    assert cl.licence_of(_meta(License="Copyright\n GPLv3 with exception", Classifier=bsd)) == "BSD License"
    assert cl.licence_of(_meta(License="\n  Apache 2\n more")) == "Apache 2"
    assert cl.licence_of(_meta(Name="x")) == ""


def test_spec_23_2_core_dependencies_are_permissive() -> None:
    found = cl.check()
    assert {"numpy", "scipy", "pyyaml", "jsonschema", "attrs"} <= {f.name for f in found}
    assert [f for f in found if not f.ok] == []


def test_main_fails_on_a_forbidden_licence(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        cl, "check", lambda extras: [cl.Finding("klayout", "0.30", "GPL-3.0-or-later", False)]
    )
    assert cl.main([]) == 1
    assert "klayout" in capsys.readouterr().err
