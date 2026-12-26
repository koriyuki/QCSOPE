"""只有外部資料才能做的驗證（``qcsope data verify``）/ checks that only external data make possible.

C12：GHZ-3 論文晶片的實測矩陣 / the measured matrix of the GHZ-3 paper's chip (``chen2024_chip_unitary``)::

    unitary_schema: "1.0"
    matrix: unitary.csv            # 每列 row,col,re,im；row = 輸出模式，col = 輸入模式 / row = output, col = input
    inputs: [0, 1, 2, 3, 4, 5]     # 6 個光子的輸入模式 / input modes of the six photons
    qubits: [[1, 2], [3, 4], [5, 0]]        # 每個 qubit 的 (|0⟩, |1⟩) 輸出模式 / output modes of |0⟩ and |1⟩
    herald: {6: 1, 8: 1, 10: 1}    # 預告模式 → 光子數；其他輸出為 0 / herald mode → photons; all others 0
    hom_visibility: 0.87           # 選填；省略時用論文值 / optional; the paper's value when omitted

光子間的可區分性採用 OBB 模型：每個光子以 √M 的機率處於共同內部態，否則處於各自獨有的態。保真度取 GHZ 相對相位的
最大值。Partial distinguishability follows the orthogonal-bad-bit model: each photon is in the common internal
state with probability √M and in a state of its own otherwise. The fidelity is maximised over the GHZ phase.

Test C：CZ 晶片的實驗資料 / lab data of the CZ chip (``cz_chip_dataset``)
    資料集資料夾；裝置是資料夾內的 ``device.qhdl.yaml``，沒有時為內建的 ``p1_postselected_cz``。以
    :class:`~qcsope.integration.twin.TwinBuilder` 擬合全部流程；7 個流程都有資料且沒有缺少物理效應才算通過。
    A dataset folder. The device is its ``device.qhdl.yaml``, or the built-in ``p1_postselected_cz``. All routines
    are fitted with the twin builder; it passes when all seven have data and no physics is missing.
"""

from __future__ import annotations

import csv
import itertools
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from numpy.typing import NDArray

from qcsope.calibration.calset import DEFAULT_ORDER
from qcsope.calibration.literature import load_literature
from qcsope.errors import HardwareError
from qcsope.hardware import load_device
from qcsope.hardware.yamlio import safe_load
from qcsope.integration.datapack import DataPack
from qcsope.integration.dataset import MeasurementDataset
from qcsope.integration.twin import TwinBuilder
from qcsope.kernels import kernel

__all__ = ["ChipUnitary", "Verification", "verify_references"]

ComplexArray = NDArray[np.complex128]
_N = 6


@dataclass(frozen=True)
class ChipUnitary:
    """晶片的實測傳輸矩陣與模式配置 / a chip's measured transfer matrix and its mode assignment."""

    matrix: ComplexArray
    inputs: tuple[int, ...]
    qubits: tuple[tuple[int, int], ...]
    herald: Mapping[int, int]
    hom_visibility: float | None = None

    @staticmethod
    def load(path: str | Path) -> ChipUnitary:
        """讀取並檢查 / read and check.

        Raises:
            HardwareError: HW-E008。
        """
        p = Path(path)
        try:
            doc = safe_load(p.read_text(encoding="utf-8"))
            if str(doc["unitary_schema"]) != "1.0":
                raise ValueError(f"unitary_schema {doc['unitary_schema']}")
            with (p.parent / str(doc["matrix"])).open(encoding="utf-8-sig", newline="") as f:
                rows = [(int(r["row"]), int(r["col"]), float(r["re"]), float(r["im"]))
                        for r in csv.DictReader(f)]  # fmt: skip
            u = np.full((1 + max(r[0] for r in rows), 1 + max(r[1] for r in rows)), np.nan, np.complex128)
            for i, j, re, im in rows:
                if min(i, j) < 0:
                    raise ValueError("negative mode index")
                u[i, j] = complex(re, im)
            v = doc.get("hom_visibility")
            out = ChipUnitary(
                u,
                tuple(int(x) for x in doc["inputs"]),
                tuple((int(a), int(b)) for a, b in doc["qubits"]),
                {int(k): int(n) for k, n in doc["herald"].items()},
                None if v is None else float(v),
            )
            out._check()
        except (OSError, yaml.YAMLError, AttributeError, KeyError, TypeError, ValueError) as exc:
            raise HardwareError(
                "HW-E008",
                f"{p.name}：晶片矩陣無法使用（{type(exc).__name__}: {exc}）",
                f"{p.name}: unusable chip matrix ({type(exc).__name__}: {exc})",
                "檔案需要 unitary_schema: '1.0'、matrix（含 row、col、re、im 欄的 CSV）、inputs、qubits 與"
                " herald",
                "the file needs unitary_schema: '1.0', matrix (a CSV with the columns row, col, re, im), "
                "inputs, qubits and herald",
            ) from exc
        return out

    def _check(self) -> None:
        m_out, m_in = self.matrix.shape
        rails = [m for q in self.qubits for m in q]
        if len(self.inputs) != _N or len(set(self.inputs)) != _N or not set(self.inputs) <= set(range(m_in)):
            raise ValueError(f"inputs must be six distinct modes below {m_in}")
        if len(self.qubits) != 3 or len(set(rails)) != _N:
            raise ValueError("qubits must be three pairs of distinct modes")
        if set(rails) & set(self.herald) or not {*rails, *self.herald} <= set(range(m_out)):
            raise ValueError(f"herald and qubit modes must be distinct and below {m_out}")
        if min(self.herald.values()) < 1 or sum(self.herald.values()) != _N - 3:
            raise ValueError("the herald must hold three photons")
        if self.hom_visibility is not None and not 0.0 <= self.hom_visibility <= 1.0:
            raise ValueError("hom_visibility must lie in [0, 1]")
        used = self.matrix[np.ix_([*rails, *self.herald], self.inputs)]
        if not np.all(np.isfinite(used)):
            raise ValueError("matrix entries of the used modes are missing")
        # 傳輸不可放大光；容許量測誤差 5 % / a passive chip cannot amplify; 5 % for measurement error
        if float(np.linalg.norm(used, 2)) > 1.05:
            raise ValueError("the matrix amplifies light (largest singular value > 1.05)")


def ghz_statistics(chip: ChipUnitary, visibility: float) -> tuple[float, float]:
    """(每次觸發的成功機率, 對 GHZ-3 的保真度) / (success probability per trigger, fidelity to GHZ-3)."""
    good = math.sqrt(visibility)
    herald = [m for m, n in sorted(chip.herald.items()) for _ in range(n)]
    norm = math.prod(math.factorial(n) for n in chip.herald.values())
    configs = [
        [chip.qubits[q][b] for q, b in enumerate(bits)] for bits in itertools.product((0, 1), repeat=3)
    ]
    blocks = [chip.matrix[np.ix_([*c, *herald], chip.inputs)] for c in configs]
    diag = np.zeros(8)
    coherence = 0.0 + 0.0j
    for bad in itertools.product((False, True), repeat=_N):
        ones = [i for i, b in enumerate(bad) if b]
        rest = [i for i, b in enumerate(bad) if not b]
        weight = good ** len(rest) * (1.0 - good) ** len(ones)
        if weight == 0.0:
            continue
        # 可區分的光子各自走到某個輸出位置，彼此不干涉；其餘的一起干涉 / every distinguishable photon goes to
        # its own output slot without interfering; the others interfere together
        for slots in itertools.permutations(range(_N), len(ones)):
            left = [s for s in range(_N) if s not in slots]
            amp = [_amplitude(u, slots, ones, left, rest) for u in blocks]
            diag += weight * np.abs(np.array(amp)) ** 2
            coherence += weight * amp[0] * np.conj(amp[7])
    total = float(np.sum(diag))
    if total <= 0.0:
        return 0.0, 0.0
    return total / norm, float((diag[0] + diag[7]) / 2.0 + abs(coherence)) / total


def _amplitude(
    u: ComplexArray, slots: Sequence[int], ones: Sequence[int], left: Sequence[int], rest: Sequence[int]
) -> complex:
    a = complex(np.prod(u[list(slots), list(ones)])) if ones else 1.0 + 0.0j
    return a * complex(kernel("permanent_glynn")(u[np.ix_(left, rest)])) if rest else a


@dataclass(frozen=True, slots=True)
class Verification:
    """一項外部驗證的結果 / the outcome of one external check.

    Attributes:
        status: ``"passed"``、``"failed"`` 或 ``"missing"``（沒有真實資料，尚未驗證）/ ``"missing"``: no real data,
            not verified yet.
    """

    key: str
    status: str
    text: str


def verify_references(pack: DataPack, cz_device: Path) -> list[Verification]:
    """用資料包的參考資料執行驗證 / run the checks with the pack's reference data.

    Args:
        cz_device: 資料集沒有附裝置檔時使用的 QHDL / the QHDL file used when the dataset brings none.

    Raises:
        HardwareError: HW-E008，資料格式錯誤 / malformed data.
    """
    given: Mapping[str, Any] = pack.doc.get("reference") or {}
    out = []
    checks: dict[str, Callable[[Path], tuple[bool, str]]] = {
        "chen2024_chip_unitary": _verify_c12,
        "cz_chip_dataset": lambda p: _verify_cz(p, cz_device),
    }
    for key, check in checks.items():
        if not given.get(key):
            out.append(Verification(key, "missing", "沒有資料，尚未驗證 / no data; not verified yet"))
            continue
        ok, text = check(pack.path(str(given[key])))
        if not pack.is_real:  # 替代資料的結果不算驗證 / results on stand-in data verify nothing
            out.append(Verification(key, "missing", f"替代資料，不算驗證 / stand-in data only: {text}"))
        else:
            out.append(Verification(key, "passed" if ok else "failed", text))
    return out


def _verify_c12(path: Path) -> tuple[bool, str]:
    paper = load_literature()["Chen2024"]
    c12 = paper.data["C12"]
    chip = ChipUnitary.load(path)
    quoted = paper.from_paper["hom_visibility_photon1_vs_others"]
    v = chip.hom_visibility if chip.hom_visibility is not None else float(np.mean(np.asarray(quoted)))
    p, f = ghz_statistics(chip, v)
    assert isinstance(c12.tolerance, float)
    return (
        abs(f - c12.value) < c12.tolerance,
        f"F = {f:.4f}, 論文 / paper {c12.value} ± {c12.tolerance}; M = {v:.3f}, "
        f"成功機率 / success {p:.3g}（未含多光子雜訊 / without multi-photon noise）",
    )


def _verify_cz(path: Path, default: Path) -> tuple[bool, str]:
    data = MeasurementDataset.load(path)
    own = path / "device.qhdl.yaml"
    device = load_device(own if own.is_file() else default)
    _, _, report = TwinBuilder().fit(device.realize(0).known(), data)
    have = {s.routine for s in data.scans}
    lacking = [r for r in DEFAULT_ORDER if r not in have]
    text = f"{len(have)}/7 個流程有資料 / routines with data"
    if lacking:
        text += f"; 缺少 / lacking: {', '.join(lacking)}"
    if report.missing_physics:
        text += (
            f"; 模型可能缺少物理效應 / the model may be missing physics: {', '.join(report.missing_physics)}"
        )
    return not lacking and report.model_is_adequate and data.source == "hardware", f"{text}; {data.source}"
