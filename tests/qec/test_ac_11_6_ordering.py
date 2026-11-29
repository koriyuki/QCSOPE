"""AC-11.6：低於閾值 p_L(d=5) < p_L(d=3) < p_L(未編碼)；高於閾值時順序相反（兩者都測）。

AC-11.6: below threshold p_L(d=5) < p_L(d=3) < p_L(unencoded); above threshold the order reverses.

同一個裝置（理想 + boosted fusion 的 SNSPD 效率 0.995，L1）：未編碼 6-ring 網路每個結果的 erasure
≈ 15 %，高於 C14 閾值；(2,2) Shor 編碼後 ≈ 6 %，低於閾值。時空體積為 d × d × d（Bartolucci 2023 的
L³ 慣例），未編碼的對照是同樣層數的裸 qubit。
One device (ideal + 99.5 %-efficient boosted-fusion SNSPDs at L1): unencoded ≈ 15 % erasure per
outcome (above threshold), (2,2)-encoded ≈ 6 % (below). Spacetime volume d × d × d (the paper's L³
convention); the unencoded reference is a bare qubit over the same number of layers.
"""

from __future__ import annotations

from conftest import near_threshold_device

from qcsope.qec import device_qec_model, memory_experiment


def _run(resource: str, d: int, shots: int, model):  # type: ignore[no-untyped-def]
    return memory_experiment(near_threshold_device(), d, d, shots, resource=resource, model=model, seed=d)


def test_ac_11_6_below_threshold_ordering() -> None:
    model = device_qec_model(near_threshold_device())
    r3 = _run("ring6_encoded22", 3, 2000, model)
    r5 = _run("ring6_encoded22", 5, 2000, model)
    assert r5.p_logical.high < r3.p_logical.low
    assert r3.p_logical.high < r3.p_unencoded


def test_ac_11_6_above_threshold_ordering() -> None:
    model = device_qec_model(near_threshold_device())
    r3 = _run("ring6", 3, 1500, model)
    r5 = _run("ring6", 5, 1500, model)
    assert r5.p_logical.low > r3.p_logical.high
    assert r3.p_logical.low > r3.p_unencoded
