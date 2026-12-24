"""QEC-14：``qcsope qec`` 只提供能在 FBQC 晶格上執行的解碼器。

QEC-14: ``qcsope qec`` offers only decoders that can run on an FBQC lattice.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from qcsope.cli import _DECODERS, main

P2 = Path(__file__).resolve().parents[2] / "devices/photonic/p2_fbqc_small.qhdl.yaml"


def _argv(decoder: str, out: Path) -> list[str]:
    argv = ["qec", "--device", str(P2), "--preset", "ideal", "--d", "2", "--rounds", "2", "--shots", "5"]
    return [*argv, "--detail-shots", "2", "--decoder", decoder, "--out", str(out)]


@pytest.mark.parametrize("decoder", _DECODERS)
def test_bug_qec_14_every_offered_decoder_works(decoder: str, tmp_path: Path) -> None:
    assert main(_argv(decoder, tmp_path / "r" / decoder)) == 0


def test_bug_qec_14_lookup_is_not_offered(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as err:
        main(_argv("lookup", tmp_path / "r" / "lk"))
    assert err.value.code == 2
    assert "invalid choice: 'lookup'" in capsys.readouterr().err
