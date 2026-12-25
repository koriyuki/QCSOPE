"""Pauli-frame kernel（spec §8.6）：CZ 層與雜訊注入，uint64 封裝的 shot 位元。

Pauli-frame kernels (spec §8.6): a CZ layer and noise injection on uint64-packed shot bits.

封裝：shot s 在字 s // 64 的第 s % 64 位元（與 ``qcsope.engines.t2.frame.pack_bits`` 相同）。
Packing: shot s is bit s % 64 of word s // 64 (as ``qcsope.engines.t2.frame.pack_bits``). 這兩個 kernel
就地修改 X、Z、E（ABI 規定回傳 None）/ both kernels update X, Z, E in place (the ABI returns None).
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

__all__ = ["frame_cz_layer", "frame_inject", "shot_uniforms", "splitmix64"]

U64 = NDArray[np.uint64]


def _check_frames(x: U64, **others: U64) -> None:
    """X 必須是 u64[n, w]，其他 frame 陣列的形狀與 X 相同 / X must be u64[n, w] and the others match it."""
    if x.ndim != 2:
        raise ValueError(f"X must be u64[n, w], got shape {x.shape} / X 須為 u64[n, w]")
    for name, a in others.items():
        if a.shape != x.shape:
            raise ValueError(
                f"{name.upper()} must have the shape of X {x.shape}, got {a.shape} / 形狀須與 X 相同"
            )


def frame_cz_layer(x: U64, z: U64, pairs: NDArray[np.int64]) -> None:
    """依序對每一對 (a, b) 傳遞 CZ：Z_a ^= X_b、Z_b ^= X_a / propagate CZ for each pair, in order.

    Raises:
        ValueError: 形狀不一致或索引超出範圍；此時陣列維持原狀 / inconsistent shapes or an index out of
            range; the arrays are then unchanged.
    """
    _check_frames(x, z=z)
    ab = np.asarray(pairs, dtype=np.int64)
    if ab.size % 2:
        raise ValueError("pairs must be i64[p, 2] / pairs 須為 i64[p, 2]")
    ab = ab.reshape(-1, 2)
    if np.any((ab < 0) | (ab >= x.shape[0])):
        raise ValueError("pair index out of range / pair 索引超出範圍")
    for a, b in ab:
        xa = x[a].copy()
        z[a] ^= x[b]
        z[b] ^= xa


def _bits_to_words(bits: NDArray[np.bool_]) -> U64:
    n, s = bits.shape
    w = s // 64
    by = np.packbits(bits.reshape(n, w, 64), axis=-1, bitorder="little")
    return np.ascontiguousarray(by.view(np.uint64).reshape(n, w))


_GAMMA = np.uint64(0x9E3779B97F4A7C15)
_M1 = np.uint64(0xBF58476D1CE4E5B9)
_M2 = np.uint64(0x94D049BB133111EB)


def splitmix64(v: U64) -> U64:
    """SplitMix64 的混合函式（Steele, Lea & Flood 2014），uint64 環繞運算 / the SplitMix64 finalizer."""
    zz = np.asarray(v, dtype=np.uint64)
    zz = (zz ^ (zz >> np.uint64(30))) * _M1
    zz = (zz ^ (zz >> np.uint64(27))) * _M2
    out: U64 = zz ^ (zz >> np.uint64(31))
    return out


def shot_uniforms(rand: U64) -> NDArray[np.float64]:
    """u64[n, w, 4] 的鍵 → 每個 shot 的 [0, 1) 均勻數 f64[n, 64w, 4]（計數器式，位元精確）。
    Keys u64[n, w, 4] → per-shot uniforms in [0, 1), f64[n, 64w, 4] (counter-based, bit-exact).

    shot 位元 b（0..63）的均勻數 / the uniform of shot bit b:
    u = (splitmix64(key + (b + 1)·γ) >> 11) · 2⁻⁵³，γ = 0x9E3779B97F4A7C15（uint64 環繞 / wrapping）。
    """
    keys = np.asarray(rand, dtype=np.uint64)
    n, w, _ = keys.shape
    steps = (np.arange(1, 65, dtype=np.uint64) * _GAMMA)[None, None, :, None]
    with np.errstate(over="ignore"):
        mixed = splitmix64(keys[:, :, None, :] + steps)  # (n, w, 64, 4)
    u = (mixed >> np.uint64(11)).astype(np.float64) * (1.0 / 9007199254740992.0)
    return u.reshape(n, 64 * w, 4)


def frame_inject(x: U64, z: U64, e: U64, probs: NDArray[np.float64], rand: U64) -> None:
    """每個 qubit、每個 shot 注入 Pauli 與 erasure；亂數由呼叫端給定（spec §8.6、§23.5 規則 5）。

    Inject a Pauli and an erasure per qubit and shot from caller-supplied randomness.

    Args:
        x, z, e: u64[n, w]（就地更新 / updated in place）。
        probs: f64[n, 4] = (p_x, p_y, p_z, p_erasure)。
        rand: u64[n, w, 4]：每個 (qubit, 字, 通道) 一個呼叫端給的 64 位元亂數鍵；字內 64 個 shot 的
            均勻數由 :func:`shot_uniforms` 的計數器式 SplitMix64 導出（kernel 本身不抽亂數）/ one
            caller-supplied random key per (qubit, word, channel); the 64 shots of a word get their
            uniforms from the counter-based SplitMix64 of :func:`shot_uniforms` (the kernel draws
            no randomness itself). 通道 / channels:
            u0 < p_x → X；p_x ≤ u0 < p_x + p_y → Y；p_x + p_y ≤ u0 < p_x + p_y + p_z → Z；
            u1 < p_e → erasure（E 位元設為 1），並以 u2 < ½ 加 X、u3 < ½ 加 Z（均勻 Pauli）。

    Raises:
        ValueError: 形狀不一致；此時陣列維持原狀 / inconsistent shapes; the arrays are then unchanged.
    """
    _check_frames(x, z=z, e=e)
    n, w = x.shape
    pr = np.asarray(probs, dtype=np.float64)
    if pr.size != 4 * n:
        raise ValueError(f"probs must be f64[{n}, 4], got {pr.shape} / probs 須為 f64[n, 4]")
    pr = pr.reshape(n, 4)
    keys = np.asarray(rand, dtype=np.uint64)
    if keys.shape != (n, w, 4):
        raise ValueError(f"rand must be u64[{n}, {w}, 4], got {keys.shape} / rand 須為 u64[n, w, 4]")
    u = shot_uniforms(keys)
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
