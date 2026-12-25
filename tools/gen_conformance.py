"""產生 kernel conformance 向量 ``tests/conformance/<kernel>.npz``（spec §8.6、§23.5 規則 6）。

Generate the kernel conformance vectors ``tests/conformance/<kernel>.npz`` from the NumPy reference.

格式（語言中立，只有 NPZ 陣列）/ format (language-neutral, plain NPZ arrays):
標頭 ``schema``（= ``SCHEMA``）、``version``（= ``VERSION``）、``kernel``（kernel 名稱）與 ``n_cases``
（spec §27.D：交換格式有 schema 與版本）；第 i 個案例的輸入 ``c{i}.in.{k}.{name}``（k 為參數位置）、
輸出 ``c{i}.out.{j}``。Header ``schema``, ``version``, ``kernel`` and ``n_cases`` (§27.D: versioned
schemas); case i's inputs ``c{i}.in.{k}.{name}`` and outputs ``c{i}.out.{j}``.
就地 kernel（frame_*）的輸出是更新後的陣列 / in-place kernels output the updated arrays.

用法 / usage: ``python tools/gen_conformance.py``（固定種子，可重現 / fixed seeds, reproducible）。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from qcsope.kernels import NUMPY_KERNELS

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tests" / "conformance"

Case = list[tuple[str, Any]]
#: conformance 向量的 schema 名稱與版本（spec §27.D）/ schema name and version of the vectors
SCHEMA = "qcsope.kernel_conformance"
VERSION = "1"

# spec §27.D 的「最大尺寸」：引擎實際送進 kernel 的上限（附加在各案例表的最後）。大陣列用稀疏或有規律的內容，
# 檔案才小 / §27.D "largest size": the largest inputs the engines pass, appended to each table; big arrays
# are sparse or regular so that the files stay small.
MAX_MODES = 64  # FockEngine.max_modes (§8.1)
MAX_PHOTONS = 8  # FockEngine.max_photons (§8.1)
MAX_SV_QUBITS = 16  # T3 (§4.3)


def _crand(rng: np.random.Generator, *shape: int) -> np.ndarray:
    return np.asarray(rng.normal(size=shape) + 1j * rng.normal(size=shape), dtype=np.complex128)


def _state(rng: np.random.Generator, n: int) -> np.ndarray:
    v = _crand(rng, 2**n)
    return np.asarray(v / np.linalg.norm(v), dtype=np.complex128)


def cases_permanent(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = [[("a", np.zeros((0, 0), dtype=np.complex128))]]
    for n in (1, 2, 3, 4, 5, 7, 9, 12, 14):
        out.append([("a", _crand(rng, n, n))])
    out.append([("a", np.ones((6, 6), dtype=np.complex128))])  # perm = 6! = 720
    return out


def cases_ryser(rng: np.random.Generator) -> list[Case]:
    return [c for c in cases_permanent(rng) if c[0][1].shape[0] <= 10]


def cases_permanent_batch(rng: np.random.Generator) -> list[Case]:
    sizes = ((0, 3), (1, 0), (4, 1), (5, 2), (7, 4), (3, 6), (4, MAX_PHOTONS))
    return [[("a", _crand(rng, m, n, n))] for m, n in sizes]


def _sparse_state(rng: np.random.Generator, n: int) -> np.ndarray:
    """2^n 個振幅中只有 32 個非零（含頭尾）/ only 32 of 2^n amplitudes are non-zero, both ends included."""
    at = np.unique(np.concatenate([[0, 2**n - 1], rng.integers(0, 2**n, size=30)]))
    psi = np.zeros(2**n, dtype=np.complex128)
    psi[at] = _crand(rng, at.size)
    return np.asarray(psi / np.linalg.norm(psi), dtype=np.complex128)


def cases_sv_1q(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n in (1, 2, 3, 5, 8):
        for q in sorted({0, n // 2, n - 1}):
            out.append([("psi", _state(rng, n)), ("q", np.int64(q)), ("k", _crand(rng, 2, 2))])
    for q in (0, MAX_SV_QUBITS - 1):
        out.append([("psi", _sparse_state(rng, MAX_SV_QUBITS)), ("q", np.int64(q)), ("k", _crand(rng, 2, 2))])
    return out


def cases_sv_2q(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n in (2, 3, 5, 7):
        for q0, q1 in {(0, 1), (1, 0), (0, n - 1), (n - 1, 0), (n - 2, n - 1)}:
            if q0 != q1:
                out.append(
                    [
                        ("psi", _state(rng, n)),
                        ("q0", np.int64(q0)),
                        ("q1", np.int64(q1)),
                        ("k", _crand(rng, 4, 4)),
                    ]
                )
    out.sort(key=lambda c: (len(c[0][1]), int(c[1][1]), int(c[2][1])))
    n = MAX_SV_QUBITS
    for q0, q1 in ((0, n - 1), (n - 1, 0)):
        psi, k = _sparse_state(rng, n), _crand(rng, 4, 4)
        out.append([("psi", psi), ("q0", np.int64(q0)), ("q1", np.int64(q1)), ("k", k)])
    return out


def cases_sv_measure(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    z1 = np.array([[0, 1], [0, 0]], dtype=np.complex128)
    for n in (1, 2, 4, 6):
        for q in sorted({0, n - 1}):
            # 秩 1 的隨機量測算符 |u⟩⟨v| 與完整投影 |1⟩⟨1|（EDR DEF-PHYS-010.5）/ random rank-1 operator
            # and the full projector |1⟩⟨1|
            rank1 = np.outer(_crand(rng, 2), _crand(rng, 2).conj())
            out.append([("psi", _state(rng, n)), ("q", np.int64(q)), ("p", rank1)])
            out.append(
                [("psi", _state(rng, n)), ("q", np.int64(q)), ("p", np.diag([0, 1]).astype(np.complex128))]
            )
            out.append([("psi", _state(rng, n)), ("q", np.int64(q)), ("p", z1)])
    zero = np.zeros(4, dtype=np.complex128)
    zero[0] = 1.0
    out.append([("psi", zero), ("q", np.int64(1)), ("p", z1)])  # 機率 0 / probability 0
    for q in (0, MAX_SV_QUBITS - 1):
        out.append([("psi", _sparse_state(rng, MAX_SV_QUBITS)), ("q", np.int64(q)), ("p", z1)])
    return out


def _frames(rng: np.random.Generator, n: int, w: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    g = [
        rng.integers(0, 2**63, size=(n, w), dtype=np.uint64) * np.uint64(2)
        + rng.integers(0, 2, size=(n, w), dtype=np.uint64)
        for _ in range(3)
    ]
    return g[0], g[1], g[2]


#: 大尺寸 frame 案例的 qubit 數 / qubits of the large frame cases
LARGE_FRAME = 1024


def _u64(*shape: int) -> np.ndarray:
    return np.zeros(shape, dtype=np.uint64)


def _sparse_words(rng: np.random.Generator, n: int, w: int) -> np.ndarray:
    """約 n 個字各有一個位元 / about n of the words hold one bit."""
    a = _u64(n, w)
    a[rng.integers(0, n, size=n), rng.integers(0, w, size=n)] = np.uint64(1) << rng.integers(
        0, 64, size=n, dtype=np.uint64
    )
    return a


def cases_frame_cz(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n, w, p in ((1, 1, 0), (2, 1, 1), (4, 3, 2), (6, 2, 5)):
        x, z, _ = _frames(rng, n, w)
        pairs = np.array([rng.choice(n, size=2, replace=False) for _ in range(p)], dtype=np.int64).reshape(
            -1, 2
        )
        out.append([("x", x), ("z", z), ("pairs", pairs)])
    # n = 0、沒有 shot（w = 0）、大尺寸 / n = 0, no shots (w = 0) and a large layer
    out.append([("x", _u64(0, 1)), ("z", _u64(0, 1)), ("pairs", np.zeros((0, 2), dtype=np.int64))])
    out.append([("x", _u64(3, 0)), ("z", _u64(3, 0)), ("pairs", np.array([[0, 2]], dtype=np.int64))])
    x, z = _sparse_words(rng, LARGE_FRAME, 16), _sparse_words(rng, LARGE_FRAME, 16)
    pairs = np.stack([np.arange(LARGE_FRAME - 1), np.arange(1, LARGE_FRAME)], axis=1).astype(np.int64)
    out.append([("x", x), ("z", z), ("pairs", pairs)])
    return out


def cases_frame_inject(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n, w in ((1, 1), (3, 2), (5, 1)):
        x, z, e = _frames(rng, n, w)
        probs = rng.uniform(0, 0.3, size=(n, 4))
        probs[0] = (0.0, 0.0, 0.0, 0.0) if n > 1 else probs[0]
        out.append(
            [
                ("x", x),
                ("z", z),
                ("e", e),
                ("probs", probs),
                ("rand", rng.integers(0, 2**64, size=(n, w, 4), dtype=np.uint64)),
            ]
        )
    # n = 0 與大尺寸（低機率的實際情形）/ n = 0 and a large layer (realistic small probabilities)
    for n, w in ((0, 1), (LARGE_FRAME, 1)):
        out.append(
            [
                ("x", _u64(n, w)),
                ("z", _u64(n, w)),
                ("e", _u64(n, w)),
                ("probs", np.tile([1e-3, 2e-3, 1e-3, 2e-2], (n, 1))),
                ("rand", (np.arange(4 * n * w, dtype=np.uint64) << np.uint64(40)).reshape(n, w, 4)),
            ]
        )
    return out


def _uf_graph(rng: np.random.Generator, rows: int, cols: int, p_err: float, p_er: float) -> Case:
    """平面網格（左右兩欄連到邊界頂點）/ a grid whose left and right columns touch boundary vertices."""
    nv = rows * cols + 2
    left, right = rows * cols, rows * cols + 1
    edges = []
    for r in range(rows):
        for c in range(cols):
            v = r * cols + c
            if c + 1 < cols:
                edges.append((v, v + 1))
            if r + 1 < rows:
                edges.append((v, v + cols))
        edges.append((left, r * cols))
        edges.append((r * cols + cols - 1, right))
    e = np.array(edges, dtype=np.int64)
    err = rng.random(len(e)) < p_err
    erased = rng.random(len(e)) < p_er
    err |= erased & (rng.random(len(e)) < 0.5)
    syn = np.zeros(nv, dtype=bool)
    for k in np.flatnonzero(err):
        syn[e[k, 0]] ^= True
        syn[e[k, 1]] ^= True
    bnd = np.zeros(nv, dtype=bool)
    bnd[[left, right]] = True
    syn[bnd] = False
    return [("edges", e), ("erased", erased), ("syndrome", syn), ("boundary", bnd)]


def cases_uf(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = [_uf_graph(rng, 3, 3, 0.0, 0.0)]  # 空 syndrome / empty syndrome
    for rows, cols, pe, pr in (
        (3, 3, 0.1, 0.0),
        (5, 4, 0.08, 0.1),
        (5, 5, 0.05, 0.3),
        (9, 8, 0.06, 0.1),
        (13, 12, 0.04, 0.05),
    ):
        for _ in range(3):
            out.append(_uf_graph(rng, rows, cols, pe, pr))
    # 沒有邊界的環（缺陷成對）/ a ring without boundary (paired defects)
    ring = np.array([(k, (k + 1) % 8) for k in range(8)], dtype=np.int64)
    syn = np.zeros(8, dtype=bool)
    syn[[1, 5]] = True
    out.append(
        [
            ("edges", ring),
            ("erased", np.zeros(8, dtype=bool)),
            ("syndrome", syn),
            ("boundary", np.zeros(8, dtype=bool)),
        ]
    )
    # 沒有頂點、單一頂點、大圖 / no vertex, one vertex, a large graph
    no_edges = np.zeros((0, 2), dtype=np.int64)
    for nv in (0, 1):
        flags = np.zeros(nv, dtype=bool)
        out.append([("edges", no_edges), ("erased", flags[:0]), ("syndrome", flags), ("boundary", flags)])
    out.append(_uf_graph(rng, 40, 39, 0.04, 0.05))
    return out


def cases_lindblad(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for d, k in ((1, 0), (1, 1), (2, 0), (2, 2), (3, 1), (6, 3), (16, 4)):
        a = _crand(rng, d, d)
        rho = a @ a.conj().T
        rho /= np.trace(rho)
        h = _crand(rng, d, d)
        h = 0.5 * (h + h.conj().T)
        out.append([("rho", rho), ("h", h), ("ls", _crand(rng, k, d, d))])
    return out


def cases_sellmeier(rng: np.random.Generator) -> list[Case]:
    # 熔融石英（Malitson 1965）與隨機係數 / fused silica and random coefficients
    silica = (np.array([0.6961663, 0.4079426, 0.8974794]), np.array([0.0684043, 0.1162414, 9.896161]) ** 2)
    out: list[Case] = [[("lam_um", np.linspace(0.4, 1.6, 7)), ("b", silica[0]), ("c", silica[1])]]
    out.append([("lam_um", np.array([0.925])), ("b", np.zeros(0)), ("c", np.zeros(0))])
    for j in (1, 2, 3):
        out.append(
            [
                ("lam_um", rng.uniform(0.5, 2.0, size=5)),
                ("b", rng.uniform(0.1, 2.0, size=j)),
                ("c", rng.uniform(0.0, 0.1, size=j)),
            ]
        )
    for lam in (np.zeros(0), np.linspace(0.4, 1.6, 2001)):
        out.append([("lam_um", lam), ("b", silica[0]), ("c", silica[1])])
    return out


def _contraction(rng: np.random.Generator, m: int, scale: float) -> np.ndarray:
    a = _crand(rng, m, m)
    return np.asarray(scale * a / np.linalg.norm(a, 2), dtype=np.complex128)


def cases_dilate(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = [[("s", np.zeros((1, 1), dtype=np.complex128))]]
    q, _ = np.linalg.qr(_crand(rng, 3, 3))
    out.append([("s", np.asarray(q, dtype=np.complex128))])  # 么正 / unitary
    for m, sc in ((1, 0.5), (2, 0.9), (4, 0.7), (5, 1.0)):
        out.append([("s", _contraction(rng, m, sc))])
    out.append([("s", np.zeros((0, 0), dtype=np.complex128))])
    # 接近么正：每個奇異值的損失 1e-10 到 1e-3（C-07）/ nearly unitary: losses 1e-10 … 1e-3 (C-07)
    for m, lo, hi in ((1, 1e-10, 1e-10), (3, 1e-10, 1e-10), (4, 1e-10, 1e-3), (6, 1e-6, 1e-4)):
        w, _ = np.linalg.qr(_crand(rng, m, m))
        v, _ = np.linalg.qr(_crand(rng, m, m))
        out.append([("s", np.asarray((w * np.sqrt(1.0 - np.geomspace(lo, hi, m))) @ v, dtype=np.complex128))])
    # 最大尺寸：2×2 有損耦合器的直和 / the largest size: a direct sum of lossy 2×2 couplers
    big = np.zeros((MAX_MODES, MAX_MODES), dtype=np.complex128)
    for k in range(0, MAX_MODES, 2):
        big[k : k + 2, k : k + 2] = _contraction(rng, 2, float(rng.uniform(0.5, 0.95)))
    out.append([("s", big)])
    return out


def cases_fock(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for m, s in ((2, (1, 1)), (3, (1, 1, 1)), (3, (2, 0, 1)), (4, (0, 2, 0, 1))):
        q, _ = np.linalg.qr(_crand(rng, m, m))
        n = sum(s)
        outs = [t for t in np.ndindex(*(n + 1,) * m) if sum(t) == n]
        outs.append(tuple([n + 1] + [0] * (m - 1)))  # 光子數不同 → 0 / wrong photon number
        out.append([("u", np.asarray(q, dtype=np.complex128)), ("s", np.array(s, dtype=np.int64)),
                    ("outs", np.array(outs, dtype=np.int64))])  # fmt: skip
    # M = 0、M = 1、真空輸入 / M = 0, M = 1 and the vacuum input
    small: list[tuple[np.ndarray, list[int], np.ndarray]] = [
        (np.zeros((0, 0), dtype=np.complex128), [], np.zeros((2, 0), dtype=np.int64)),
        (np.array([[np.exp(0.7j)]]), [3], np.array([[3], [2]], dtype=np.int64)),
        (np.linalg.qr(_crand(rng, 3, 3))[0], [0, 0, 0], np.array([[0, 0, 0], [1, 0, 0]], dtype=np.int64)),
    ]
    # 最大尺寸：64 模態、8 光子，8 模態的干涉儀與直通波導 / the largest size: 64 modes and 8 photons, an
    # 8-mode interferometer spread over the chip, the other modes going straight through
    big = np.eye(MAX_MODES, dtype=np.complex128)
    at = np.linspace(0, MAX_MODES - 1, MAX_PHOTONS).astype(np.int64)
    big[np.ix_(at, at)] = np.linalg.qr(_crand(rng, MAX_PHOTONS, MAX_PHOTONS))[0]
    occ = np.zeros(MAX_MODES, dtype=np.int64)
    occ[at] = 1
    outs_big = np.zeros((4, MAX_MODES), dtype=np.int64)
    outs_big[0] = occ
    outs_big[1, at[0]] = MAX_PHOTONS
    outs_big[2, at[-2:]] = MAX_PHOTONS // 2
    outs_big[3, 1] = MAX_PHOTONS  # 直通波導收不到光子 / a straight waveguide receives no photon
    small.append((big, occ.tolist(), outs_big))
    for u, occ_in, targets in small:
        s_in = np.array(occ_in, dtype=np.int64)
        out.append([("u", np.asarray(u, dtype=np.complex128)), ("s", s_in), ("outs", targets)])
    return out


def _tableau(rng: np.random.Generator, n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    w = (n + 63) // 64
    words = [rng.integers(0, 2**64, size=(2 * n, w), dtype=np.uint64) for _ in range(2)]
    mask = np.uint64((1 << (n % 64)) - 1) if n % 64 else np.uint64(2**64 - 1)
    for a in words:
        a[:, -1] &= mask
    return words[0], words[1], rng.integers(0, 2, size=2 * n, dtype=np.uint64)


#: 大尺寸 tableau 案例的 qubit 數 / qubits of the large tableau case
LARGE_TABLEAU = 1000


def _identity_tableau(n: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """初始 tableau：destabilizer X_i、stabilizer Z_i，每第三列的相位為 1 / the |0…0⟩ tableau, with the
    phase of every third row set."""
    w = (n + 63) // 64
    xs, zs = _u64(2 * n, w), _u64(2 * n, w)
    q = np.arange(n)
    bit = np.uint64(1) << (q % 64).astype(np.uint64)
    xs[q, q // 64] = bit
    zs[n + q, q // 64] = bit
    zs[q, (n - 1 - q) // 64] |= np.uint64(1) << ((n - 1 - q) % 64).astype(np.uint64)
    return xs, zs, (np.arange(2 * n) % 3 == 0).astype(np.uint64)


def cases_tableau_1q(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n, q in ((1, 0), (3, 2), (70, 65), (130, 3)):
        xs, zs, r = _tableau(rng, n)
        out.append([("xs", xs), ("zs", zs), ("r", r), ("q", np.int64(q))])
    xs, zs, r = _identity_tableau(LARGE_TABLEAU)
    out.append([("xs", xs), ("zs", zs), ("r", r), ("q", np.int64(LARGE_TABLEAU - 1))])
    return out


def cases_tableau_cz(rng: np.random.Generator) -> list[Case]:
    out: list[Case] = []
    for n, a, b in ((2, 0, 1), (3, 2, 0), (70, 1, 66), (130, 129, 64)):
        xs, zs, r = _tableau(rng, n)
        out.append([("xs", xs), ("zs", zs), ("r", r), ("a", np.int64(a)), ("b", np.int64(b))])
    xs, zs, r = _identity_tableau(LARGE_TABLEAU)
    a, b = 0, LARGE_TABLEAU - 1
    out.append([("xs", xs), ("zs", zs), ("r", r), ("a", np.int64(a)), ("b", np.int64(b))])
    return out


GENERATORS: dict[str, Callable[[np.random.Generator], list[Case]]] = {
    "permanent_glynn": cases_permanent,
    "permanent_ryser": cases_ryser,
    "permanent_glynn_batch": cases_permanent_batch,
    "sv_apply_1q": cases_sv_1q,
    "sv_apply_2q": cases_sv_2q,
    "sv_measure_project": cases_sv_measure,
    "frame_cz_layer": cases_frame_cz,
    "frame_inject": cases_frame_inject,
    "uf_decode": cases_uf,
    "lindblad_rhs": cases_lindblad,
    "sellmeier_n": cases_sellmeier,
    "dilate_lossy": cases_dilate,
    "fock_amplitudes": cases_fock,
    "tableau_h": cases_tableau_1q,
    "tableau_s": cases_tableau_1q,
    "tableau_cz": cases_tableau_cz,
}

#: 就地 kernel：輸出為前幾個參數 / in-place kernels: outputs are the leading arguments
IN_PLACE: dict[str, int] = {
    "frame_cz_layer": 2,
    "frame_inject": 3,
    "tableau_h": 3,
    "tableau_s": 3,
    "tableau_cz": 3,
}


def run_case(fn: Callable[..., Any], name: str, args: list[Any]) -> list[np.ndarray]:
    """執行一個案例並回傳輸出陣列 / run one case and return its outputs."""
    args = [np.array(a, copy=True) for a in args]
    res = fn(*args)
    if name in IN_PLACE:
        return [np.asarray(a) for a in args[: IN_PLACE[name]]]
    if isinstance(res, tuple):
        return [np.asarray(r) for r in res]
    return [np.asarray(res)]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for k, (name, gen) in enumerate(GENERATORS.items()):
        rng = np.random.default_rng(1600 + k)
        cases = gen(rng)
        data: dict[str, Any] = {
            "schema": np.array(SCHEMA),
            "version": np.array(VERSION),
            "kernel": np.array(name),
            "n_cases": np.int64(len(cases)),
        }
        for i, case in enumerate(cases):
            for j, (arg, val) in enumerate(case):
                data[f"c{i}.in.{j}.{arg}"] = np.asarray(val)
            for j, o in enumerate(run_case(NUMPY_KERNELS[name], name, [v for _, v in case])):
                data[f"c{i}.out.{j}"] = o
        np.savez_compressed(OUT / f"{name}.npz", **data)
        print(f"{name}: {len(cases)} cases")


if __name__ == "__main__":
    main()
