# qcsope-superconducting

**[中]** QCSOPE 的超導 transmon 最小模型 plugin（spec §5.5、CP15 AC-15.1）：transmon（Duffing 振子，含 |2⟩）、可調耦合器、讀出共振腔、控制線；DRAG 單 qubit 閘、flux-pulse CZ，以 Lindblad 主方程式（T1、Tφ）求解。以 entry points 登錄，不修改核心。

**[EN]** Minimal superconducting transmon plug-in for QCSOPE (spec §5.5, CP15 AC-15.1): transmons (Duffing oscillators including |2⟩), a tunable coupler, readout resonators and control lines; DRAG single-qubit gates and a flux-pulse CZ solved with the Lindblad master equation (T1, Tφ). Registered through entry points, no core changes.

```bash
pip install -e plugins/qcsope-superconducting
```

```python
from qcsope.backends import VirtualBackend
vb = VirtualBackend("devices/superconducting/sc_minimal.qhdl.yaml", preset="ideal", fabrication="known")
print(vb.compile(bell).physical_ir.dumps())   # superconducting PIR dialect
```

**[中]** 編譯器以控制系統已知的頻率（設計值或校正值）產生脈衝；模擬使用實體的真實頻率。`fabrication="sampled"`（預設）時兩者相差約 20 MHz，未校正的閘會失諧。先量測 `max_frequency` 並寫入 calibration overlay，或以 `fabrication="known"` 執行。

**[EN]** The compiler makes pulses at the frequencies the control system knows (design or calibrated); the simulation uses the instance's true ones. With `fabrication="sampled"` (the default) they differ by about 20 MHz, so uncalibrated gates are off resonance. Put a measured `max_frequency` into a calibration overlay, or run with `fabrication="known"`.

## 效應詞彙 · Effect vocabulary (spec §5.5)

| 詞彙 Term | 定義 Definition |
|---|---|
| `superconducting:energy_relaxation` | T1 能量弛豫（Lindblad 降階算符 √(1/T1)·a）· T1 energy relaxation |
| `superconducting:pure_dephasing` | Tφ 純去相位（√(2/Tφ)·n）· pure dephasing |
| `superconducting:leakage` | 跳出計算子空間到 \|2⟩ 以上 · population leaving the computational subspace |
| `superconducting:readout_assignment_error` | 有限 SNR 造成的讀出指派錯誤 · assignment error from finite SNR |
| `superconducting:readout_relaxation` | 讀出期間的 T1 弛豫 · relaxation during readout |
| `superconducting:flux_detuning` | 磁通偏移造成的頻率失諧 · frequency detuning from flux offset |
| `superconducting:thermal_excitation` | L2：溫度 T 熱浴的熱激發（n_th = 1/(e^{hf/kT} − 1)）與 Boltzmann 初態 · L2 thermal excitation from a bath at T |
