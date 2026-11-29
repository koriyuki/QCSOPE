"""Pauli-frame kernel（spec §8.6）：CZ 層與雜訊注入，uint64 封裝的 shot 位元。

Pauli-frame kernels (spec §8.6): a CZ layer and noise injection on uint64-packed shot bits.

封裝：shot s 在字 s // 64 的第 s % 64 位元（與 ``qcsope.engines.t2.frame.pack_bits`` 相同）。
Packing: shot s is bit s % 64 of word s // 64 (as ``qcsope.engines.t2.frame.pack_bits``). 這兩個 kernel
就地修改 X、Z、E（ABI 規定回傳 None）/ both kernels update X, Z, E in place (the ABI returns None).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["frame_cz_layer", "frame_inject"]

U64 = NDArray[np.uint64]


def frame_cz_layer(x: U64, z: U64, pairs: NDArray[np.int64]) -> None:
    """依序對每一對 (a, b) 傳遞 CZ：Z_a ^= X_b、Z_b ^= X_a / propagate CZ for each pair, in order."""
    for a, b in np.asarray(pairs, dtype=np.int64).reshape(-1, 2):
        xa = x[a].copy()
        z[a] ^= x[b]
        z[b] ^= xa


def _bits_to_words(bits: NDArray[np.bool_]) -> U64:
    n, s = bits.shape
    w = s // 64
    by = np.packbits(bits.reshape(n, w, 64), axis=-1, bitorder="little")
    return np.ascontiguousarray(by.view(np.uint64).reshape(n, w))


def frame_inject(x: U64, z: U64, e: U64, probs: NDArray[np.float64], rand: NDArray[np.float64]) -> None:
    """每個 qubit、每個 shot 注入 Pauli 與 erasure；亂數由呼叫端給定。

    Inject a Pauli and an erasure per qubit and shot from caller-supplied uniforms.

    Args:
        x, z, e: u64[n, w]（就地更新 / updated in place）。
        probs: f64[n, 4] = (p_x, p_y, p_z, p_erasure)。
        rand: f64[n, 64·w, 4]，[0, 1) 均勻亂數 / uniforms in [0, 1):
            u0 < p_x → X；p_x ≤ u0 < p_x + p_y → Y；p_x + p_y ≤ u0 < p_x + p_y + p_z → Z；
            u1 < p_e → erasure（E 位元設為 1），並以 u2 < ½ 加 X、u3 < ½ 加 Z（均勻 Pauli）。

    §8.6 的 ``rand: u64[n,w,4]`` 改為每個 shot 的 f64 均勻數：機率門檻需要逐 shot 的亂數，而浮點比較
    在各語言間位元一致。/ §8.6's ``rand: u64[n,w,4]`` becomes per-shot f64 uniforms: thresholds need a
    uniform per shot, and float comparisons are bit-identical across languages.
    """
    n, w = x.shape
    pr = np.asarray(probs, dtype=np.float64).reshape(n, 4)
    u = np.asarray(rand, dtype=np.float64).reshape(n, 64 * w, 4)
    px, py, pz, pe = (pr[:, k : k + 1] for k in range(4))
    u0 = u[..., 0]
    is_x = u0 < px
    is_y = (u0 >= px) & (u0 < px + py)
    is_z = (u0 >= px + py) & (u0 < px + py + pz)
    hit = u[..., 1] < pe
    fx = (is_x | is_y) ^ (hit & (u[..., 2] < 0.5))
    fz = (is_z | is_y) ^ (hit & (u[..., 3] < 0.5))
    x ^= _bits_to_words(fx)
    z ^= _bits_to_words(fz)
    e |= _bits_to_words(hit)
