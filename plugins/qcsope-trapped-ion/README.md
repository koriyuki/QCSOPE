# qcsope-trapped-ion

**[中]** QCSOPE 的離子阱最小模型 plugin（spec §5.5、CP15 AC-15.2）：兩個 ¹⁷¹Yb⁺ 離子、共同的質心聲子模、Raman 雷射與螢光探測器；Raman 單 qubit 閘與 Mølmer–Sørensen 閘（含聲子模）由 Hamiltonian 與 Lindblad 主方程式求解。以 entry points 登錄，不修改核心。

**[EN]** Minimal trapped-ion plug-in for QCSOPE (spec §5.5, CP15 AC-15.2): two ¹⁷¹Yb⁺ ions sharing the centre-of-mass phonon mode, Raman lasers and a fluorescence detector; Raman single-qubit gates and the Mølmer–Sørensen gate (with the phonon mode) solved from the Hamiltonian and the Lindblad master equation. Registered through entry points, no core changes.

```bash
pip install -e plugins/qcsope-trapped-ion
```

## 效應詞彙 · Effect vocabulary (spec §5.5)

| 詞彙 Term | 定義 Definition |
|---|---|
| `trapped_ion:spin_dephasing` | 超精細 qubit 的 σz 去相位（T2）· σz dephasing of the hyperfine qubit |
| `trapped_ion:motional_heating` | 質心模加熱率 ṅ · centre-of-mass mode heating |
| `trapped_ion:thermal_motion` | 熱聲子分布 n̄ · thermal phonon occupation |
| `trapped_ion:debye_waller` | Lamb–Dicke 展開外的 Debye–Waller 因子 · Debye–Waller factor beyond Lamb–Dicke |
| `trapped_ion:spontaneous_raman_scattering` | Raman 光束的自發散射 · spontaneous scattering from Raman beams |
| `trapped_ion:detection_error` | 螢光偵測的泊松閾值錯誤 · Poisson-threshold detection error |
| `trapped_ion:temperature_scaled_heating` | L2：加熱率隨電極溫度 (T/T_ref)^β 縮放 · L2 heating rate scaled with electrode temperature |
| `trapped_ion:ac_stark_shift` | L2：Raman 光束的差分 AC Stark 位移 δ_AC = κΩ · L2 differential AC Stark shift |
| `trapped_ion:depumping` | L2：偵測期間明態被泵到暗態 · L2 bright-state depumping during detection |
