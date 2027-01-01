# 用 S 參數檔描述元件 · Parts described by S-parameter files

**[中]** 波導、定向耦合器與 MZI 可以直接使用光學模擬軟體或網路分析儀匯出的 S 矩陣，取代內建的解析模型；沒有解析模型的
被動光路（分光器、交叉、整個干涉網路）也可以整塊用一個檔案描述。沒有寫檔案的元件不變。
**[EN]** A waveguide, a directional coupler or an MZI can use the S-matrix exported by a photonic simulator or a network
analyser instead of the built-in analytic model. A passive circuit without an analytic model (a splitter, a crossing, a
whole interferometer mesh) can be described by one file as a whole. Parts without a file are unchanged.

```bash
pip install "qcsope[photonics]"     # scikit-rf，讀寫 Touchstone 檔 / reads and writes Touchstone files
```

## 1. 指定檔案 · Name the file

```yaml
  - id: dc_a
    type: directional_coupler
    fidelity: L1
    design:
      gap: {value: 300, unit: nm}             # 版圖仍使用這些尺寸 / the layout still uses these dimensions
      length: {value: 20, unit: um}
      waveguide: {ref: wg}
      s_parameters:
        file: sparams/dc_a.s4p                # 相對於這個 QHDL 檔的資料夾 / relative to the folder of this QHDL file
        ports: [in0, in1, out0, out1]         # 依檔案的埠順序 / in the port order of the file
        time_convention: auto                 # 可省略 / may be left out
```

**[中]**
- **格式**：Touchstone `.sNp`（1.x）或 `.ts`（2.0），內容為 S 參數，頻率由低到高，每個檔案埠是一個模式。
- **`ports`**：檔案的第 1、2、… 埠各是元件的哪一個埠，沒有使用的檔案埠寫 `null`。兩埠檔案可省略（第 1 埠為輸入），
  註解中有相同埠名的檔案也可省略。
- **`time_convention`**：`exp(+jwt)`（網路分析儀）或 `exp(-iwt)`（Tidy3D、QCSOPE）。`auto` 由群延遲的正負判斷，因為光不會
  在進入之前離開；相位幾乎不隨頻率改變而無法判斷時，會要求你寫明。
- **參考平面**要在元件的兩端，相位包含整段傳播延遲。註解另外給群延遲的檔案（相位已扣除延遲）會被拒絕。
- MZI 的 `coupler_a`、`coupler_b` 所用的 `directional_coupler` template 也可以有檔案，兩臂與加熱器仍用解析模型。

載入時數值會存進裝置：雜湊涵蓋檔案內容，run bundle、what-if 與子行程都不再需要原檔或 scikit-rf。

**[EN]**
- **Format**: Touchstone `.sNp` (1.x) or `.ts` (2.0) with S-parameters, ascending frequencies and one mode per file port.
- **`ports`**: which port of the component file port 1, 2, … is, with `null` for a file port that is not used. It may be
  left out for a two-port file (port 1 is the input) and for a file whose comments hold the same port names.
- **`time_convention`**: `exp(+jwt)` (network analysers) or `exp(-iwt)` (Tidy3D, QCSOPE). `auto` decides by the sign of the
  group delay, since light cannot leave before it enters; if the phases hardly change with frequency, you are asked to
  state it.
- The **reference planes** belong at the ends of the part, with the full propagation delay in the phases. A file whose
  comments give the group delay separately (and whose phases lack it) is refused.
- The `directional_coupler` templates used as `coupler_a` and `coupler_b` of an MZI may have a file too; arms and heaters
  then stay analytic.

Loading stores the numbers in the device: its hash covers the content of the file, and run bundles, what-if and worker
processes need neither the file nor scikit-rf.

## 2. 檢查 · What is checked

| 檢查 · check | 不符時 · otherwise |
|---|---|
| 被動：最大奇異值 σ_max ≤ 1 + 10⁻⁶ · passive: largest singular value σ_max ≤ 1 + 10⁻⁶ | 拒絕，被動元件不能放大光 · refused: a passive part cannot amplify light |
| 波長在檔案的頻帶內 · the wavelength is inside the band of the file | 拒絕，絕不外推 · refused, never extrapolated |
| 取樣夠密：共同相位每步不到 1/4 圈，估計的內插誤差 ≤ 10⁻³ · close samples: less than a quarter turn of common phase per step and an estimated interpolation error ≤ 10⁻³ | 拒絕，並說明需要的間隔與點數 · refused; the message states the spacing and the number of points needed |
| 延遲為正，而且符合波導的長度（群折射率 1–6）· a positive delay that fits the length of a waveguide (group index 1–6) | 警告 QHDL-W004 · warning QHDL-W004 |
| 每個元件埠剛好對應一個檔案埠 · every component port has exactly one file port | 拒絕 QHDL-E004 · refused, QHDL-E004 |

**[中]** 取樣點上的矩陣與檔案完全相同；之間先分出共同延遲，再以三次樣條內插。間隔 Δf 要小於 1/(4τ)，τ 是元件的群延遲：
5 mm 的氮化矽波導 τ ≈ 33 ps，所以 Δf < 7.5 GHz。**檔案看不出來的情形**：兩條路徑的延遲差乘上 Δf 剛好是整數時，取樣後的
曲線看起來完全平滑。請讓 Δf 小於最大延遲差倒數的一半。兩個取樣的檔案只適合整個頻帶都不變的矩陣。
**[EN]** At a sample the matrix is exactly that of the file. In between, the common delay is separated first and the rest is
interpolated by cubic splines. The spacing Δf has to stay below 1/(4τ), where τ is the group delay of the part: a 5 mm
silicon-nitride waveguide has τ ≈ 33 ps, so Δf < 7.5 GHz. **What a file cannot reveal**: when the delay difference of two
paths times Δf is a whole number, the sampled curve looks perfectly smooth. Keep Δf below half the inverse of the largest
delay difference. A file with two samples only suits a matrix that is constant over the band.

## 3. 檔案取代什麼 · What the file replaces

| 不再作用 · no longer act | 仍然作用 · still act |
|---|---|
| 幾何、材料、製程變異、L1–L3 的差別 · geometry, materials, fabrication spread, the differences between L1, L2 and L3 | 加熱器、晶片溫度對相移器的影響，以及校正、注入或覆寫的損耗、分光比與相位 · heaters, the effect of the chip temperature on the phase shifters, and a loss, splitting ratio or phase that is calibrated, injected or overridden |

**[中]**
- L0 是理想元件，不讀檔案；L1、L2、L3 都使用檔案。寫了不再作用的製程或量測值會有警告，注入到這樣的參數是錯誤
  （EXP-E004）。
- MZI 的檔案是**加熱器都關閉、293.15 K** 時的矩陣；加熱器、溫度與校正在它上面作用。檔案本身不隨溫度改變。
- 校正優先於檔案：波導的 `loss` 是**總**衰減，耦合器的 `coupling_angle` 取代分光比，MZI 的相位偏移取代檔案的相位。
- `s_parameter_loss_scale`（預設 1）把檔案的損耗（dB）乘上一個倍數，0 是最接近的無損元件。noise budget 用它計算損耗的
  貢獻；分光比與相位的誤差在檔案裡分不開，所以不列入。

**[EN]**
- L0 is the ideal part and does not use the file; L1, L2 and L3 all do. Fabrication or measured values that no longer act
  give a warning, and injecting on such a parameter is an error (EXP-E004).
- The file of an MZI is its matrix with **both heaters off at 293.15 K**; heaters, temperature and calibrations act on top of
  it. The file itself does not change with temperature.
- A calibration wins over the file: `loss` of a waveguide is its **total** attenuation, `coupling_angle` of a coupler replaces
  the splitting ratio, and the phase offsets of an MZI replace the phases of the file.
- `s_parameter_loss_scale` (1 by default) multiplies the loss of the file (in dB); 0 is the nearest lossless part. The noise
  budget uses it for the contribution of the loss. Errors of splitting ratio and phase cannot be told apart in a file and
  are left out.

## 4. 任意的被動光路 · Any passive circuit

```yaml
  - id: splitter_tree
    type: photonic_subcircuit
    fidelity: L1
    design:
      s_parameters: {file: sparams/tree.s6p, ports: [west, null, n0, n1, n2, n3]}
    ports:
      west: {kind: optical_in}
      n0: {kind: optical_out}
      n1: {kind: optical_out}
      n2: {kind: optical_out}
      n3: {kind: optical_out}
```

**[中]** 埠由你宣告，可以有任意多個輸入與輸出。L0 使用最接近檔案的無損矩陣。QHDL 不知道它的內部，所以匯出的版圖只有一個
標明 `BLACK BOX` 的方塊與埠的位置；製作前要換成真正的 cell。綁定零件（`binding`）只用於選型、BOM 與組裝，S 矩陣一律取自檔案。
**[EN]** You declare the ports, as many inputs and outputs as needed. L0 uses the lossless matrix nearest to the file. The QHDL
does not know its inside, so an exported layout only has a block marked `BLACK BOX` with the positions of the ports; the
real cell has to take its place before fabrication. A part bound to it (`binding`) only serves selection, the BOM and the
assembly; the S-matrix always comes from the file.

## 5. 匯出模型 · Export a model

```python
from qcsope.hardware import load_device
from qcsope.integration import export_s_parameters

chip = load_device("devices/photonic/p1_single_qubit.qhdl.yaml").realize(seed=0)
path = export_s_parameters(chip, "mzi_q0", "mzi_q0", bandwidth_m=10e-9)
print(path)  # mzi_q0.s4p
```

**[中]** 任何線性光學元件都可以匯出，包含這個實體的製程偏差；不指定 `points` 時，取樣數自動加到足以內插。檔案是
`exp(+jwt)`、無反射、加熱器關閉、293.15 K，註解含埠名，所以讀回來不必再寫 `ports`。
**[EN]** Any linear-optical component can be exported, with the fabrication deviations of this instance. Without `points` the
number of samples grows until interpolation is accurate enough. The file follows `exp(+jwt)`, has no reflections and is
taken with the heaters off at 293.15 K; its comments hold the port names, so `ports` is not needed to read it back.

## 6. 限制 · Limits

**[中]** 光只由輸入走到輸出：反射回輸入埠或進入沒有使用的埠的光算損耗，元件之間的多次反射不計。每個埠只有一個模式與一個
偏振。矩陣不隨時間與溫度改變，也沒有非線性。
**[EN]** Light only travels from the inputs to the outputs: what is reflected into an input or sent to an unused port counts as
loss, and multiple reflections between parts are not included. Each port carries one mode and one polarization. The matrix
changes with neither time nor temperature, and there is no nonlinearity.
