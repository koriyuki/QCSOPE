"""SPEC-ENG-002（spec §8.6）：``sellmeier_n``、``dilate_lossy``、``fock_amplitudes``、``tableau_h／s／cz``
的語義（向量比對在 ``test_ac_16_1_conformance``）。SPEC-ENG-007：``frame_inject`` 的 ``rand: u64[n,w,4]``。

SPEC-ENG-002 (spec §8.6): semantics of the four kernel families (vector checks live in
``test_ac_16_1_conformance``). SPEC-ENG-007: ``frame_inject`` takes ``rand: u64[n,w,4]``.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from qcsope.engines.t0.fock import FockEngine, LinearOpticalNetwork
from qcsope.engines.t2.tableau import Tableau
from qcsope.kernels import (
    dilate_lossy,
    fock_amplitudes,
    frame_inject,
    sellmeier_n,
    tableau_cz,
    tableau_h,
    tableau_s,
)
from qcsope.kernels.frame import shot_uniforms
from qcsope.physics.materials import get_material


def test_spec_eng_002_sellmeier_matches_fused_silica() -> None:
    silica = get_material("SiO2")
    ax = silica.axis(None)
    assert ax.form == "sellmeier"
    assert ax.a == 1.0
    assert ax.d == 0.0
    lam = np.array([0.6328, 0.925, 1.55])
    got = sellmeier_n(lam, np.array(ax.b), np.array(ax.c))
    want = [silica.n(x * 1e-6) for x in lam]
    np.testing.assert_allclose(got, want, rtol=0, atol=1e-14)
    # Malitson：633 nm 的 n = 1.4570 / Malitson's value at 633 nm
    assert got[0] == pytest.approx(1.4570, abs=1e-4)
    assert np.isnan(sellmeier_n(np.array([1.0]), np.array([-3.0]), np.array([0.0]))[0])


def test_spec_eng_002_dilation_is_unitary_and_embeds_s() -> None:
    rng = np.random.default_rng(1)
    for m in (1, 3, 6):
        a = rng.normal(size=(m, m)) + 1j * rng.normal(size=(m, m))
        s = 0.8 * a / np.linalg.norm(a, 2)
        u = dilate_lossy(s)
        assert u.shape == (2 * m, 2 * m)
        np.testing.assert_allclose(u.conj().T @ u, np.eye(2 * m), atol=1e-12)
        np.testing.assert_array_equal(u[:m, :m], s)
    with pytest.raises(ValueError, match="square"):
        dilate_lossy(np.zeros((2, 3), dtype=np.complex128))


def test_spec_eng_002_fock_amplitudes_hom_and_engine() -> None:
    bs = np.array([[1, 1j], [1j, 1]], dtype=np.complex128) / math.sqrt(2)
    outs = np.array([[2, 0], [1, 1], [0, 2]], dtype=np.int64)
    amp = fock_amplitudes(bs, np.array([1, 1]), outs)
    assert abs(amp[1]) < 1e-15  # HOM
    np.testing.assert_allclose(np.abs(amp) ** 2, [0.5, 0.0, 0.5], atol=1e-14)
    # 與 FockEngine 一致（3 模式、3 光子）/ agrees with FockEngine
    rng = np.random.default_rng(2)
    q, _ = np.linalg.qr(rng.normal(size=(3, 3)) + 1j * rng.normal(size=(3, 3)))
    s = np.array([2, 0, 1])
    eye = np.eye(3, dtype=np.complex128)
    net = LinearOpticalNetwork(q, ("a", "b", "c"), ("x", "y", "z"))
    dist = FockEngine().output_distribution(net, [eye[0], eye[0], eye[2]])
    outs3 = np.array([t for t in itertools.product(range(4), repeat=3) if sum(t) == 3], dtype=np.int64)
    probs = np.abs(fock_amplitudes(q, s, outs3)) ** 2
    assert probs.sum() == pytest.approx(1.0, abs=1e-12)
    for t, p in zip(outs3, probs, strict=True):
        assert p == pytest.approx(dist.get(tuple(int(v) for v in t), 0.0), abs=1e-12)
    assert fock_amplitudes(q, s, np.array([[4, 0, 0]]))[0] == 0


def test_spec_eng_002_tableau_kernels_drive_the_t2_tableau() -> None:
    """Bell 態：H、CZ、H 後的穩定子為 XX、ZZ；kernel 與 Tableau 方法一致。
    Bell state from H, CZ, H; the kernels and the Tableau methods agree."""
    t = Tableau(2)
    t.h(0)
    t.h(1)
    t.cz(0, 1)
    t.h(1)
    assert sorted(str(p) for p in t.stabilizers()) == ["+XX", "+ZZ"]
    rng = np.random.default_rng(3)
    for _ in range(50):
        n = 4
        ref = Tableau(n)
        for _ in range(20):
            g = str(rng.choice(["h", "s", "cx"]))
            qs = rng.choice(n, 2, replace=False)
            ref.apply(g, (int(qs[0]), int(qs[1])) if g == "cx" else (int(qs[0]),))
        x, z, r = ref.x.copy(), ref.z.copy(), ref.r.copy()
        a, b = (int(v) for v in rng.choice(n, 2, replace=False))
        tableau_h(x, z, r, a)
        tableau_s(x, z, r, b)
        tableau_cz(x, z, r, a, b)
        ref.h(a)
        ref.s(b)
        ref.h(b)
        ref.cx(a, b)
        ref.h(b)
        assert np.array_equal(x, ref.x)
        assert np.array_equal(z, ref.z)
        assert np.array_equal(r, ref.r)
    with pytest.raises(ValueError, match="distinct"):
        tableau_cz(x, z, r, 1, 1)


def test_spec_eng_007_frame_inject_takes_u64_keys() -> None:
    n, w = 2, 300
    x = np.zeros((n, w), dtype=np.uint64)
    z, e = x.copy(), x.copy()
    keys = np.random.default_rng(8).integers(0, 2**64, size=(n, w, 4), dtype=np.uint64)
    u = shot_uniforms(keys)
    assert u.shape == (n, 64 * w, 4)
    assert u.min() >= 0.0
    assert u.max() < 1.0
    assert abs(u.mean() - 0.5) < 0.01
    # 不同通道、不同 shot 不相關 / channels and shots uncorrelated
    assert abs(np.corrcoef(u[0, :, 0], u[0, :, 1])[0, 1]) < 0.03
    assert abs(np.corrcoef(u[0, :-1, 0], u[0, 1:, 0])[0, 1]) < 0.03
    with pytest.raises(ValueError, match="u64"):
        frame_inject(x, z, e, np.zeros((n, 4)), keys[:, :, :3])


@pytest.mark.parametrize("backend", ["numpy", "cpp"])
def test_spec_eng_025_fock_amplitudes_shape_contract(backend: str) -> None:
    """``outs`` 必須是 i64[r, M]；M = 0 時回傳 r 個振幅 1（真空 → 真空）/ ``outs`` must be i64[r, M];
    with M = 0 there are r amplitudes of 1 (vacuum → vacuum) (SPEC-ENG-025)."""
    from qcsope.kernels import available_backends, get_kernel

    if backend not in available_backends():
        pytest.skip(f"{backend} backend not installed")
    f = get_kernel("fock_amplitudes", backend)  # type: ignore[arg-type]
    u = np.eye(2, dtype=np.complex128)
    with pytest.raises(ValueError, match=r"outs must be i64\[r, M\]"):
        f(u, np.array([1, 0]), np.array([1, 0]))  # 1-D
    with pytest.raises(ValueError, match=r"outs must be i64\[r, M\]"):
        f(u, np.array([1, 0]), np.zeros((2, 3), dtype=np.int64))
    out = f(
        np.zeros((0, 0), dtype=np.complex128), np.zeros(0, dtype=np.int64), np.zeros((3, 0), dtype=np.int64)
    )
    assert np.allclose(out, np.ones(3))
