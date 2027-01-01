# 變更紀錄 · Changelog

**[中]** 格式依 [Keep a Changelog](https://keepachangelog.com/)；每個 checkpoint 完成時打 tag `cpNN`（spec §25.1）。
**[EN]** Format follows [Keep a Changelog](https://keepachangelog.com/); each completed checkpoint is tagged `cpNN` (spec §25.1).

## [Unreleased]

### 晶片版圖也能由 gdsfactory 產生 · Chip layouts made with gdsfactory (§23.6, PR-8)

- `qcsope layout export --engine gdsfactory`：轉彎用 Euler 彎，元件與走線各是有埠的 cell，可以在 gdsfactory 中接著加光柵耦合器、金屬走線與晶圓廠的元件；Python 介面是 `gdsfactory_component` 與 `gdsfactory_pdk`，用法在 docs/chip-layout.md · `qcsope layout export --engine gdsfactory`: bends are Euler bends, and every part and route is a cell with ports, so grating couplers, metal routes and foundry cells can be added in gdsfactory; in Python use `gdsfactory_component` and `gdsfactory_pdk`, explained in docs/chip-layout.md
- 需要非預設的選配 `qcsope[layout-gdsfactory]`（gdsfactory ≥ 9.45，MIT）。它會安裝 GPL-3.0 的 KLayout，所以核心、`[dev]` 與其他 extra 都不含它；預設引擎仍是 gdstk · needs the non-default extra `qcsope[layout-gdsfactory]` (gdsfactory ≥ 9.45, MIT). It installs KLayout (GPL-3.0), so neither the core nor `[dev]` nor any other extra contains it; gdstk stays the default engine
- 兩種引擎共用擺放與走線，因為 gdsfactory 沒有自動擺放。內建的 8 個裝置以兩種引擎匯出再讀回，連線都與 QHDL 相同，沒有違反設計規則，波導長度相差 < 1e-9 m；gdsfactory 自己由埠找出的連線也相同 · both engines share placement and routes, because gdsfactory has no automatic placer. Exported with either engine and read back, the 8 built-in devices have the connections of their QHDL, no design-rule violations and waveguide lengths within 1e-9 m; the netlist that gdsfactory itself finds from the ports is the same too
- **直角轉彎現在會被回報**：彎曲半徑的檢查以前看不到兩段長直線之間的直角 · **square corners are now reported**: the bend-radius check used to miss a corner between two long straight pieces
- 最小彎曲半徑 1–5000 µm 的製程都能匯出合格的版圖。以前只有約 40–150 µm 可以：更小時檢查被 1 nm 的座標捨入誤導，更大時耦合器與折疊的波導彎得太急。內建製程（50 µm）的檔案逐位元不變 · processes with a smallest bend radius of 1–5000 µm get valid layouts. Only about 40–150 µm used to work: below that the 1 nm rounding of the coordinates misled the check, above it couplers and folded waveguides were bent too tightly. Files for the built-in process (50 µm) are unchanged bit by bit

### 元件可以用 S 參數檔描述 · Parts described by S-parameter files (§23.6, PR-7)

- `waveguide`、`directional_coupler`、`mzi` 的 design 新增 `s_parameters: {file, ports, time_convention}`，直接使用 Lumerical、Tidy3D、Femwell 或網路分析儀匯出的 Touchstone 檔（選配 `qcsope[photonics]`，scikit-rf ≥ 1.8，BSD-3-Clause）；沒有寫檔案的元件不變，用法在 docs/s-parameters.md · `waveguide`, `directional_coupler` and `mzi` accept `s_parameters: {file, ports, time_convention}` in their design and then use a Touchstone file from Lumerical, Tidy3D, Femwell or a network analyser (optional extra `qcsope[photonics]`, scikit-rf ≥ 1.8, BSD-3-Clause); parts without a file are unchanged, and docs/s-parameters.md explains the use
- 新元件 `photonic_subcircuit`：任意多埠的被動光路，完全由檔案描述；版圖中是標明的黑盒子 · new component `photonic_subcircuit`: a passive circuit with any number of ports, described by a file alone; in layouts it is a marked black box
- 會拒絕：放大光的檔案（σ_max > 1 + 10⁻⁶）、頻帶外的波長（絕不外推）、取樣太疏而無法可靠內插的掃描（訊息說明需要幾點）· refused: files that amplify light (σ_max > 1 + 10⁻⁶), wavelengths outside the band (never extrapolated) and sweeps too coarse to interpolate reliably (the message says how many points are needed)
- 解析模型匯出成 `.sNp` 再匯入，整個頻帶相差 ‖ΔS‖_F < 10⁻⁹。加熱器、校正、noise budget、what-if、校正流程、版圖與 3D 組裝都能用於這些元件；檔案的數值存在裝置與 run bundle 中，所以重跑不需要原檔 · analytic models exported to `.sNp` and imported again agree to ‖ΔS‖_F < 10⁻⁹ over the whole band. Heaters, calibrations, noise budget, what-if, calibration routines, layouts and the 3D assembly work with such parts; the numbers of the file are stored in the device and in run bundles, so a re-run does not need the file
- 新增 `export_s_parameters`：把任何線性光學元件的模型寫成 Touchstone 檔 · new: `export_s_parameters` writes the model of any linear-optical component to a Touchstone file
- 沒有加入 sax 的 extra：sax 依賴 LGPL 的 klujax，不符合 spec §23.2 的授權規則；L1、L2 與 L3 解析模型都保留 · no extra for sax: it depends on klujax (LGPL), which the licence rule of spec §23.2 excludes; the analytic L1, L2 and L3 models all stay

### 真實儀器經由 QCoDeS 連線，寫入前一律由人確認 · Real instruments through QCoDeS; a person approves every write first (§23.6, PR-6)

- **只要有一台真實儀器，所有寫入在有人確認之前都被拒絕（HW-E009）**，包括雷射輸出開關、開關時序、觸發、同步與開始記錄；確認之前只能讀取。`qcsope calibrate` 會列出儀器、控制量與安全範圍並詢問；Python 呼叫 `lab.approve()`。以前只有 `qcsope loop run` 會問。不經 `open_lab`、自己組成的 `DriverSet` 沒有這些檢查，所以只能是模擬的實驗室，否則是 HW-E001。模擬的實驗室與預演不受影響 · **as soon as one instrument is real, every write is refused until a person has approved (HW-E009)**, including the emission of a laser, switch patterns, triggers, synchronising and the start of a recording; until then the instruments can only be read. `qcsope calibrate` lists the instruments, the controls and their safe ranges and asks; in Python call `lab.approve()`. So far only `qcsope loop run` asked. A `DriverSet` put together without `open_lab` has none of these checks, so it must be a simulated lab; otherwise it is HW-E001. Simulated labs and rehearsals are unaffected
- 新驅動 `qcodes-laser`、`qcodes-voltage`、`qcodes-heater`、`qcodes-monitor`（選配 `qcsope[lab]`，QCoDeS ≥ 0.57，MIT）：使用 QCoDeS 的 VISA 類別，或手冊上的指令。QCoDeS 在受保護的寫入以外送出的指令會被擋下（HW-E009），它記住的上一次設定不能當讀回（HW-E010）· new drivers `qcodes-laser`, `qcodes-voltage`, `qcodes-heater` and `qcodes-monitor` (optional extra `qcsope[lab]`, QCoDeS ≥ 0.57, MIT): they use the VISA classes of QCoDeS or the commands of a manual. Commands that QCoDeS sends outside a guarded write are refused (HW-E009), and a setting it merely remembers is no read-back (HW-E010)
- 內建的文字協定驅動改名為 `mock-scpi-*`，只接受 `sim://` 與本機的 TCP 位址，結果不再標成 `hardware`；舊名稱的錯誤訊息會說明怎麼改 · the built-in text-protocol drivers are now called `mock-scpi-*`, accept only `sim://` and TCP addresses of this computer, and their results are no longer labelled `hardware`; the error for an old name says what to write instead
- 廠商 SDK 的外掛：位址 `sdk://<序號>`、`transport.sdk(開啟, 關閉)` 與 `SdkSimulator`；規格與 Swabian Time Tagger 的完整範例在 docs/hardware.md。驅動介面版本 1.1，1.0 的外掛照常使用 · plug-ins on a vendor's SDK: addresses `sdk://<serial number>`, `transport.sdk(open, close)` and `SdkSimulator`; docs/hardware.md has the specification and a complete example for the Swabian Time Tagger. The driver interface is version 1.1, and plug-ins for 1.0 keep working
- 雷射開關也會讀回並比對；唯讀儀器的讀值存進 manifest 的 `lab_readings`；時間標記器記到的 shot 數與觸發的不同時是 HW-E003，以前少掉的 shot 會被當成沒有點擊 · the emission of a laser is read back and compared as well; readings of read-only instruments go into the manifest as `lab_readings`; when the time tagger saw another number of shots than were triggered it is HW-E003, where missing shots used to count as shots without clicks
- `check_plugin` 另外檢查：`create()` 不改變儀器，讀回值來自儀器而不是驅動的記憶，時間標記的順序不拘 · `check_plugin` also checks that `create()` changes nothing at the instrument and that read-backs come from the instrument instead of the driver's memory; time tags may come in any order

### 刪除 C++ 套件 · The C++ package is gone (§23.6, PR-5)

- 刪除 `cpp/`（`qcsope-cpp`）與環境變數 `QCSOPE_REQUIRE_CPP`、`QCSOPE_DISABLE_CPP`。安裝與執行都不再需要編譯器，CI 在沒有編譯器的容器檢查 · `cpp/` (`qcsope-cpp`) and the variables `QCSOPE_REQUIRE_CPP` and `QCSOPE_DISABLE_CPP` are gone. Nothing needs a compiler any more, which CI checks in a container without one
- `permanent_glynn_batch` 與 `fock_amplitudes` 改寫後比舊的 NumPy 版快 10–20 倍，與 C++ 版同級（6×6 每個約 1 µs），執行時間因此不變。單一大矩陣較慢：n = 14 約 1.3 ms，C++ 版約 0.4 ms · `permanent_glynn_batch` and `fock_amplitudes` were rewritten: 10–20 times faster than the old NumPy versions and level with C++ (about 1 µs per 6×6), so runs take as long as before. Single large matrices are slower: about 1.3 ms at n = 14 against 0.4 ms in C++
- 新增選配 `qcsope[fast-optics]`：The Walrus（≥ 0.22，Apache-2.0）的永久式登錄為後端 `thewalrus`，用來獨立核對；引擎一律使用 NumPy，因為引擎用的小矩陣整批計算時 NumPy 較快 · new optional extra `qcsope[fast-optics]`: the permanents of The Walrus (≥ 0.22, Apache-2.0) are registered as the backend `thewalrus`, an independent check; the engines always use NumPy, which is faster for the batches of small matrices they need
- kernel 註冊表：`kernel(name)` 一律回傳 NumPy 實作；移除 `preferred_backend` 與 `register_cpp_backend`；`available_backends(name)` 可只列出有某個 kernel 的後端 · kernel registry: `kernel(name)` always returns the NumPy implementation; `preferred_backend` and `register_cpp_backend` are gone; `available_backends(name)` lists the backends that have one kernel
- `sellmeier_n` 拒絕波長 ≤ 0 或 NaN，`dilate_lossy` 拒絕有增益的矩陣（σ_max > 1 + 1e-12），以前會算出沒有意義的數字 · `sellmeier_n` refuses wavelengths ≤ 0 or NaN and `dilate_lossy` refuses matrices with gain (σ_max > 1 + 1e-12); both used to return meaningless numbers

### 主方程式改由 QuTiP 計算 · Master equations solved by QuTiP (§23.6, PR-4)

- `mesolve`、`evolve_density`、`correlation_2op` 與量子點 L2 模型改用 QuTiP（≥ 5.0.3，BSD-3-Clause，新增核心相依），介面不變；刪除自寫的 RK45、固定步長 RK4 與 `lindblad_rhs` kernel（NumPy 與 C++）· `mesolve`, `evolve_density`, `correlation_2op` and the quantum-dot L2 models use QuTiP (≥ 5.0.3, BSD-3-Clause, a new core dependency) behind unchanged interfaces; the in-house RK45, the fixed-step RK4 and the `lindblad_rhs` kernel (NumPy and C++) are gone
- QuTiP 只在求解主方程式時載入；`qcsope validate` 與 L1 執行不載入它 · QuTiP is loaded only when a master equation is solved, never by `qcsope validate` or L1 runs
- 與凍結的舊版結果差 ‖Δρ‖_F < 1e-7，量子點的 (N, g², M) 相對差 < 1e-9。d > 12 的系統比以前準：固定步長的誤差約 1e-6，現在 < 1e-9 · against the frozen results of the old solver ‖Δρ‖_F < 1e-7, and the quantum-dot (N, g², M) agree within 1e-9. Systems with d > 12 are more accurate: the fixed steps had errors of about 1e-6, now < 1e-9
- 數值溢位時一律是 SIM-E002；以前 `evolve_density` 與 `expm_piecewise` 會傳回 NaN · an overflow is always SIM-E002; `evolve_density` and `expm_piecewise` used to return NaN

### OpenQASM 3 改用官方解析器 · OpenQASM 3 on the official parser (§23.6, PR-3)

- `from_qasm3` 以 `openqasm3`（≥ 1.0.2，Apache-2.0，新增核心相依，用到時才載入）解析；介面與 `QASMUnsupported`（CIRC-E002，附行號）不變 · `from_qasm3` parses with `openqasm3` (≥ 1.0.2, Apache-2.0, a new core dependency loaded on first use); the interface and `QASMUnsupported` (CIRC-E002, with the line) are unchanged
- 新增自訂 `gate`、`for`、`else` 與 `const`（`int`／`uint`／`float`）；展開上限為 10⁶ 步、巢狀 64 層 · new: user-defined `gate`, `for`, `else` and `const` (`int` / `uint` / `float`); expansion is limited to 10⁶ steps and 64 levels
- `LogicalOp.line` 記錄 QASM 原始碼行號，不進 JSON 與雜湊 · `LogicalOp.line` keeps the QASM source line, outside JSON and hashes
- 現在會拒絕：OpenQASM 3 中除不盡的整數除法（`1/2` 依規格是 0，舊版當成 0.5；請寫 `1.0/2`，OpenQASM 2 檔案不受影響）、先用後宣告的暫存器、連續分號 · now refused: inexact integer division in OpenQASM 3 (`1/2` is 0 by the standard, the old reader took 0.5; write `1.0/2`; OpenQASM 2 files are not affected), registers used before their declaration, and empty statements

### Stim 負責穩定子模擬，解碼改為整批進行 · Stim simulates stabilizers, decoding works in batches (§23.6, PR-2)

- `Tableau`、`FrameSimulator` 與穩定子編譯器改由 Stim 計算，介面與位元封裝不變；刪除 `tableau_*`、`frame_*` kernel（NumPy 與 C++）與它們的 conformance 向量；`stim`（≥ 1.16）成為核心相依（Apache-2.0）；`pymatching` 的最低版本改為 2.2.2，更舊的版本不能配合 NumPy 2。1000 個隨機 Clifford 電路與凍結的舊版結果一致 · `Tableau`, `FrameSimulator` and the stabilizer compiler run on Stim behind unchanged interfaces and bit packing; the `tableau_*` and `frame_*` kernels (NumPy and C++) and their conformance vectors are gone; `stim` (≥ 1.16) is a core dependency (Apache-2.0); `pymatching` must be at least 2.2.2, because older versions do not work with NumPy 2. 1000 random Clifford circuits agree with the frozen results of the old code
- 記憶實驗由 Stim 電路抽樣，相關錯誤、整個 shot 共用的原因與環境漂移都不平均。**同一個 seed 的樣本因此改變一次**，統計不變（與舊程式 100 次執行的平均比對）。Stim 有自己的亂數：同一個 seed 只在相同的 Stim 版本與平台上位元相同，Windows 與 Linux 的樣本不同但分佈相同；run manifest 因此新增 `stim` 版本 · memory experiments are sampled from Stim circuits; correlated errors, causes shared by a whole shot and environment drift are never averaged. **The samples of a given seed change once**; the statistics do not (compared with the means of 100 runs of the old code). Stim has random numbers of its own: a seed is bit-identical only with the same Stim version on the same platform, and Windows and Linux draw different samples of the same distribution; the run manifest therefore has a new field, the `stim` version
- 新增 `Decoder.decode_shots`（位元切片、整批）。MWPM 先解完只靠抹除叢集就能修正的 shot，再解能配成相鄰對的 shot，其餘交給 PyMatching；三者都是最小權重，以整數規劃核對 · new `Decoder.decode_shots` (bit-sliced, whole batches). MWPM first solves the shots that the erased clusters alone can correct, then those whose odd clusters pair up with neighbours, and PyMatching takes the rest; all three are of minimum weight, checked by integer programming
- 比 PR-1 之前的解碼器快 120–480 倍（d = 3、5、7，6 % 抹除與 3 % 翻轉，或 3 % 與 1 %）；等權重的修正不只一組時，選中的可能不同 · 120–480 times faster than the decoder before PR-1 (d = 3, 5, 7 with 6 % erasure and 3 % flips, or 3 % and 1 %); among corrections of equal weight the choice may differ
- `tools/qec_scale.py` 在 CI 執行 d = 3、5、7、11、15 各 10 萬 shots（抹除率 9.3 %，由 SNSPD 效率 0.98 推導），檢查每點 < 30 s、< 1 GB，且 p_L 隨 d 遞減 · `tools/qec_scale.py` runs 1e5 shots each at d = 3, 5, 7, 11, 15 in CI (9.3 % erasure, derived from an SNSPD efficiency of 0.98) and checks < 30 s and < 1 GB per point and a p_L that falls with d

### MWPM 解碼改用 PyMatching · MWPM decoding on PyMatching (spec 0.3.1, §23.6, PR-1)

- 刪除自寫的 blossom（`qec/blossom.py`）與 `uf_decode` kernel（NumPy 與 C++）；新增核心相依 `pymatching`（Apache-2.0，連帶安裝 networkx 與 matplotlib，用到 MWPM 時才載入）；Fusion Blossom 改為選配的比對參考 · the in-house blossom and the `uf_decode` kernel (NumPy and C++) are gone; new core dependency `pymatching` (Apache-2.0; it brings networkx and matplotlib and is loaded only when MWPM decodes); Fusion Blossom is the optional reference
- 匹配總權重與舊版相同；MWPM 在 d = 3、5、7 約快 7、25、80 倍（6 % 抹除與 3 % 翻轉，或 3 % 與 1 %）；union-find 的修正逐位元不變 · total matching weights equal the old decoder's; MWPM is about 7, 25 and 80 times faster at d = 3, 5 and 7 (6 % erasure with 3 % flips, or 3 % with 1 %); union-find corrections are bit-identical
- 硬體解碼延遲模型不變 · the hardware decoding latency model is unchanged
- 校正擬合收斂到捨入誤差：以前停在約 1e-8 的相對變化，換一種 OpenBLAS 核心，校正後的 TVD 會差到 1.8e-9，現在差 < 1e-13。`tests/golden` 的四個「校正後 TVD」因此重新凍結，變化 ≤ 8e-10 · calibration fits converge to rounding error: they used to stop at a relative change of about 1e-8, so another OpenBLAS kernel moved the TVD after calibration by up to 1.8e-9; now it moves by < 1e-13. The four "TVD after calibration" numbers in `tests/golden` were frozen again, with changes ≤ 8e-10

### 以開源套件替換自製模組：準備 · Open-source replacements: preparation (spec 0.3.0, §23.6)

- spec 0.3.0：八個替換 PR 的目標、規則與過渡期 · the targets, rules and transition of eight replacement PRs
- `tests/golden/be0f5ff.json`：替換前凍結的 H、Bell、Grover-2、Shor-15、d = 3／5 記憶實驗、noise budget、MockLab 校正前後 TVD、期刊比對與 conformance 向量；`tools/freeze_baseline.py` 比對 · outputs frozen before the replacements, compared by `tools/freeze_baseline.py`
- `tools/check_licenses.py`：CI 檢查核心與預設 extras 的所有直接與傳遞相依，不允許 GPL／AGPL／LGPL 與非商用授權 · CI checks the licences of all direct and transitive dependencies
- import 合約：求解套件只能由配接模組匯入 · solver packages may be imported only by their adapter modules

### 第三輪審查修正：模組之間的接線 · Round-3 fixes: the wiring between modules

清單見 `bug-3.md`（21 項）/ the list is in `bug-3.md` (21 items).

- **單次執行的覆寫與精度層級寫入裝置實體，所有模組讀同一個實體**：環境過程、FBQC 的延遲線、開關、時序、QEC 輸入、適用範圍檢查與 provenance 以前會漏掉它們 · **per-run overrides and fidelity levels go into the instance that every module reads**: environment processes, FBQC delay lines, switches, timing, QEC inputs, validity checks and provenance used to miss them (R3-01, 02, 11)
- **fusion 與產生器模組也有熱串擾、已知偏移的補償與固定環境**；以相位指令驅動的加熱器同樣發熱 · **fusion and generator modules have crosstalk, compensation of known offsets and the fixed environment**; heaters driven by a phase command heat their neighbours too (R3-03, 04, 06–08)
- **由 bundle 或 `Result` 重跑的分析使用原本的條件**：manifest 新增 `instance_state`、`control_state`、`run_settings`（只在與預設不同時寫入）。what-if、`qcsope budget`、`noise_budget()`、`tomography()` 與 `model_uncertainty()` 不再遺失覆寫、注入、校正與固定環境。實體與 manifest 不符又沒有記錄的舊 bundle 會被拒絕 · **analyses that run again from a bundle or a `Result` use the conditions of the run**: the manifest gains `instance_state`, `control_state` and `run_settings` (written only when they differ from the defaults), so what-if, `qcsope budget`, `noise_budget()`, `tomography()` and `model_uncertainty()` keep overrides, faults, calibration and a fixed environment. An older bundle whose instance cannot be rebuilt is refused (R3-16–18, 20)
- **時間標記器的 `jitter_rms` 與 `resolution` 影響時間戳與偵測視窗**：有標記器的裝置，同一個 seed 的時間戳與邊緣計數會改變一次 · **the time tagger's `jitter_rms` and `resolution` act on time stamps and detection windows**: on devices with a tagger, time stamps and edge counts for a given seed change once (R3-05)
- T0 光路以光源實際波長計算；`exact()` 與 `physics()` 接受 `settings.environment`；`extract_measurement` 含熱串擾 · the optics of T0 work at the source's actual wavelength; `exact()` and `physics()` honour `settings.environment`; `extract_measurement` includes crosstalk (R3-09, 10, 19, 21)
- noise budget 的群組補上 Stark 殘差、閃爍、吸收損耗與標記器抖動；FBQC 的 budget 使用 `calibrate()` 後的控制模型 · the noise-budget groups cover Stark residual, blinking, absorption and tagger jitter; the FBQC budget uses the control model after `calibrate()` (R3-13, 14)
- `resume()` 新增 `workers` 與 `cache_dir`；實驗室暗計數隨隱藏漂移改變 · `resume()` takes `workers` and `cache_dir`; the lab's dark counts follow the hidden drift (R3-12, 15)

### 熱光相移器的熱阻 · Thermo-optic shifter resistance

- **所有光子裝置的加熱器熱阻由 1.2e4 改為 3.2e3 K/W，P_π 由 7.9 mW 變為 ≈ 30 mW（925 nm、200 µm）**，與規格 0.2.10 §5.2 一致，也符合一般（非懸空）SiN 相移器的 20–30 mW（Yong 2022）。替代零件 `PS-THERMAL` 與示範 PDK 一併更新；校正平台的互熱阻維持自身的 5 %（600 → 160 K/W）。控制範圍仍是 0–60 mW，現在約等於 2π。**設計雜湊因此改變**：自己的 overlay 要更新 `design_hash` 或重新校正 · **every photonic device's heater resistance goes from 1.2e4 to 3.2e3 K/W, so P_π goes from 7.9 mW to ≈ 30 mW (925 nm, 200 µm)**, as in spec 0.2.10 §5.2 and in the 20–30 mW of ordinary (not suspended) SiN shifters (Yong 2022). The stand-in part `PS-THERMAL` and the demo PDK follow; the calibration bench keeps its mutual resistance at 5 % of the self resistance (600 → 160 K/W). The control range stays 0–60 mW, now about 2π. **Design hashes change**: update `design_hash` in your own overlays or calibrate again

### 結果的位元重現 · Bit-identical results

- **續跑與多 worker 的 T1 執行在所有機器上都位元相同**：約化密度矩陣不再經過 BLAS。OpenBLAS 在部分 CPU（Windows 上的 EPYC 9V74）對相同輸入偶爾差最後一位（1e-16 量級）。T1 約慢 10 % · **resumed and multi-worker T1 runs are bit-identical on every machine**: the reduced density matrix no longer goes through BLAS. On some CPUs (EPYC 9V74 on Windows) OpenBLAS now and then differs in the last bit (about 1e-16) for the same input. T1 is about 10 % slower
- 量測模組的控制量只由角度決定；以前先問控制量再量測會差 1e-13 · a measurement module's controls depend on the angle alone; asking for the controls before measuring used to change them by 1e-13

### 期刊原始數據比對 · Comparison with raw journal data

- **`data/journal/` 收錄 11 份公開的量測原始數據**（Nature Photonics、Optica、npj Quantum Information 等），附來源、授權與 SHA-256；`tools/journal_data.py` 下載並核對，`tools/compare_journal_data.py` 用目前的模型重算並把差距寫入 `results.json`。沒有調整任何模型參數 · **`data/journal/` holds 11 published sets of raw measurements** with source, licence and SHA-256; `tools/journal_data.py` fetches and checks them, `tools/compare_journal_data.py` recomputes the quantities with the current models and writes the gaps to `results.json`. No model parameter was changed
- **修正 PPLN 的 `type_ii` 偏振**：由 e → e + o（d_eff = 0）改為 o → o + e。與低溫 PPLN 實驗（PRA 108, 023701）比較，極化週期由 721 µm 變為 8.78 µm（實際 8.81 µm），HOM 可見度由 0.968 變為 0.809（量測 0.663，仍高估 22 %，原因未明，沒有調參數）；預告式 g²(0) 由 0.0158 變為 0.0115（量測 0.0172 ± 0.0017），原本的相符是巧合。使用 PPLN type-II 的裝置結果會改變 · **corrected the polarizations of `type_ii` in PPLN**: o → o + e instead of e → e + o (d_eff = 0). Against a cryogenic PPLN experiment (PRA 108, 023701) the poling period goes from 721 to 8.78 µm (real: 8.81 µm) and the HOM visibility from 0.968 to 0.809 (measured 0.663: still 22 % too high, cause unknown, nothing tuned); the heralded g²(0) goes from 0.0158 to 0.0115 (measured 0.0172 ± 0.0017), so the earlier agreement was a coincidence. Results of devices with type-II PPLN change

### 第二輪審查修正（三）：後端、實驗、糾錯、訊息與複核 · Round-2 audit fixes (3): backends, experiments, QEC, messages, review

- **重複使用結果資料夾時不會混到上一次的檔案，也不會刪掉你自己的檔案**：manifest 的 `files` 記錄 QCSOPE 寫的每個檔案與 SHA-256，存入另一次執行時只刪除或取代有記錄且沒改過的檔案。資料夾若是舊版本的 run、不是 QCSOPE 的 `manifest.json`，或含有未完成的可續跑工作，會在寫入前以 BACK-E003 拒絕，請換一個資料夾 · **reusing a result folder neither mixes in files of the previous run nor deletes your own**: `files` in the manifest records every file QCSOPE wrote with its SHA-256, and saving another run removes or replaces only recorded, unchanged files. A folder with a run of an older version, a `manifest.json` that is not QCSOPE's or an unfinished resumable job is refused with BACK-E003 before anything is written: use another folder (R2-H-01, E-04, 05, 18, V-03, V-04)
- 載入再存檔會保留全部文件；只接受本版讀得懂的 schema；可續跑的執行記錄編譯選項；`Job.id` 不再重複 · load and save keeps every document; only the schema this version reads is accepted; resumable runs record their compile options; `Job.id` is unique (R2-E-06, 10, 12, 13)
- **沒有效果的故障注入是 EXP-E001 或 EXP-E004**，不再默默無效（`ideal` 裝置上幾乎都是；`dead_time` 需要 L2 探測器）；掃描被忽略的參數是 `ValueError`；溫度設定與注入的先後不影響結果 · **an injection without effect is EXP-E001 or EXP-E004** instead of doing nothing (nearly all on `ideal` devices; `dead_time` needs an L2 detector); sweeping an ignored parameter is a `ValueError`; the order of temperature steps and injections no longer matters (R2-E-01, 07, F-11)
- **FBQC 的 `model_uncertainty` 不再低估**：以前每個取樣裝置都把自己的誤差校正掉 · **`model_uncertainty` of FBQC runs is no longer too small**: every sampled device used to calibrate its own errors away (R2-E-02)
- 加權結果用 Wilson 區間（95 % 區間以前只涵蓋 64 %），接受率類指標有統計誤差，`class_fraction` 與 `accepted_fraction` 一致 · weighted results use Wilson intervals (a 95 % interval used to cover 64 %), acceptance metrics have a statistical error, and `class_fraction` agrees with `accepted_fraction` (R2-E-03, 08, 09, 14)
- **`VirtualBackend` 的後七個參數只能用關鍵字**，順序依 §12.4；無效的選項、非整數或負的 shots 與 seed 是錯誤（`--seed -1` 結束碼 2）；`RealBackend(drivers=…)` 可直接接受 `MockLab` · **the last seven parameters of `VirtualBackend` are keyword-only**, in the order of §12.4; invalid options and shots or seeds that are no whole numbers or negative are errors (`--seed -1` exits with 2); `RealBackend(drivers=…)` accepts a `MockLab` (R2-E-11, 16, 17)
- 經由實驗室驅動讀到的點擊，`true_cause` 一律是 −1（未知）· clicks read through lab drivers always have `true_cause` −1 (unknown) (R2-E-15)
- 沒有 `__main__` 保護的多 worker 腳本是錯誤，worker 意外結束時執行以 BACK-E003 結束，不再無止盡等待 · a multi-worker script without a `__main__` guard is an error, and a run whose workers die ends with BACK-E003 instead of hanging (R2-E-19)
- **層析用自己的一組已校正光學元件**，量到的是電路本身的閘：E4 的相干性下降由 2.5e-7 變為 1.8e-4，與獨立計算一致；E2 的損失係數符合 sin²(2δ)。`state_tomography` 對取樣執行套用 `settings` · **tomography has its own calibrated optics**, so it sees the circuit's gate: the coherence drop of E4 is 1.8e-4 instead of 2.5e-7, as an independent calculation gives, and E2 follows sin²(2δ). `state_tomography` applies `settings` to sampled runs (R2-F-01, 07, I-08)
- 預設實驗 E6–E8 一律經由 `VirtualBackend`；趨勢判定需要至少 1e-4 的相對變化 · presets E6–E8 run through `VirtualBackend`; a trend needs a relative change of at least 1e-4 (R2-I-07)
- **QEC 資源數計入資源態的組裝**：6-ring、d = 3、M = 146 的光子 324 → 972、fusion 162 → 486。組裝 fusion 的失敗與誤差仍未模擬，結果與報告會明說 · **QEC resource counts include the assembly of the resource states**: 324 → 972 photons and 162 → 486 fusions for the 6-ring at d = 3, M = 146. Failures and errors of the assembly fusions are still not simulated, and results and reports say so (R2-F-05)
- **`qcsope run`、`resume`、`qec` 印出接受率與警告**，錯誤率高於閾值時有 QEC-W001；儀表板同樣顯示。新增 `qcsope qec --curve`（p_L 對 p）· **`qcsope run`, `resume` and `qec` print the acceptance and the warnings**, with QEC-W001 above the threshold; the dashboard shows them too. New: `qcsope qec --curve` (p_L against p) (R2-F-06, H-07, H-15)
- RHG 晶格用自己的閾值 24.9 %；多參數掃描每個參數各有閾值估計；無法判定時寫「無法判定」· the RHG lattice has its own threshold, 24.9 %; a sweep of several parameters gives one estimate each; an open verdict is called undecided (R2-F-02, 03, 04, 08, 10)
- Shor、層析與 `model_uncertainty` 的子執行有獨立的 seed：同一個 seed 的結果會改變一次 · sub-runs of Shor, tomography and `model_uncertainty` have independent seeds: results for a given seed change once (R2-F-09)
- **什麼都沒量到的校正不再提高 twin 等級**，空的步驟清單是 CAL-E002 · **a calibration that measured nothing no longer raises the twin level**, and an empty list of routines is CAL-E002 (R2-H-06)
- **每個錯誤與警告都附中英文修正提示**（補上 407 處），有測試把關；電路 API 的錯誤型別是 CIRC-E001/E002 · **every error and warning has a fix hint in both languages** (407 added), checked by a test; wrong argument types in the circuit API are CIRC-E001/E002 (R2-A-12)
- **模組很少的裝置**：節點間的 fusion 會等空的模組（以前是 COMP-E030），自動 M 找得到夾在不可行區間中的解且編譯較快，`max_resources` 不再誤判為不可行。隨附裝置的結果不變 · **devices with few modules**: fusions between nodes wait for a free module (COMP-E030 before), automatic M finds solutions between infeasible ranges and compiles faster, and `max_resources` no longer refuses feasible plans. Results of the shipped devices do not change (R2-V-01, 02, 05)

### 第二輪審查修正（二）：真實硬體整合、儀表板、外掛、測試 · Round-2 audit fixes (2): real hardware, dashboard, plug-ins, tests

- **硬體安全：電光驅動電壓不論單位都要通過安全限制**（省略單位視為 V、kV/mV 會換算、其他單位是 PIR-E003），且整個 PIR 在第一次寫入前就檢查完；靜態設定標了非 SI 單位也是 PIR-E003 · **hardware safety: electro-optic drive voltages pass the safety limits in every unit** (none means V, kV/mV are converted, others are PIR-E003), and the whole PIR is checked before the first write; a static setting tagged with a non-SI unit is PIR-E003 (R2-G-04)
- **硬體安全：查詢途中按 Ctrl-C 後重新連線**，之後的讀值不再錯位；序列埠在中斷後最多多等一個 `timeout_s` · **hardware safety: a query interrupted by Ctrl-C drops its connection**, so later read-backs are no longer another channel's; after an interrupt a serial port may wait up to one more `timeout_s` (R2-G-01)
- **硬體安全：閉環校正結束、失敗或中斷後，輸出都回到初始值**，回不去的逐一列為 `[CRITICAL]`；接受的校正保留。`RealBackend.run` 失敗時也會還原 · **hardware safety: outputs go back to their initial values when the closed loop ends, fails or is interrupted**; what cannot be restored is listed as `[CRITICAL]`; the accepted calibration stays. A failed `RealBackend.run` restores as well (R2-G-03)
- LVS 檢查加熱器與電極的位置；載板、機櫃的尺寸檢查；`assemble` 不再無止盡執行 · LVS checks where heaters and electrodes are; cavity and rack sizes are checked; `assemble` always ends (R2-G-02, 06, 07)
- **嚴格資料包缺少真實 PDK 或外形時是 HW-E010** · **a strict pack without a real PDK or shapes is HW-E010** (R2-G-05); CSV 中互相矛盾的列與未知零件型別是錯誤，沒改過的安全範本算替代資料 · contradictory CSV rows and unknown part types are errors, and an unedited safety template counts as stand-in (R2-G-08 – 10, R2-H-17)
- **已存的 run 不受目前資料包影響**，`budget` 與 what-if 不再誤報雜湊不符 · **a saved run does not depend on the active data pack**; `budget` and what-if no longer report a false hash mismatch (R2-H-02)
- 儀表板各頁只顯示所選執行與裝置的內容；損壞的執行顯示原因、QEC 動畫會取消、沒有資料的圖改為說明、Twin 頁含該次校正 · dashboard pages show the chosen run and device only: a damaged run shows its reason, the QEC animation is cancelled, charts without data say so, the Twin page includes the run's own calibration (R2-H-03, 04, 05, 09 – 12, 16)
- `qcsope qec --shots` 只接受正整數；README 的 fusion 抹除率改為程式目前的數字（實體約 90 %、編碼後約 99.95 %）· `qcsope qec --shots` takes positive whole numbers only; the README gives the current fusion erasure (about 90 % physical, 99.95 % encoded) (R2-H-08, 13)
- **外掛：L0 元件不帶製程偏差**，`ideal` 的 Bell 態是 0.5/0.5；其他層級在實際頻率與校正不同時警告 · **plug-ins: L0 parts take no fabrication deviation**, so an `ideal` Bell state is 0.5/0.5; other levels warn when the real frequency differs from the calibrated one (R2-I-01)
- 超導外掛以 dressed 頻率驅動，殘餘耦合的誤差約小 10 倍，`COMP-W070` 涵蓋整個電路（PIR 雜湊因此改變）· the superconducting plug-in drives at dressed frequencies: the error of a residual coupling is about 10 times smaller, and `COMP-W070` covers the whole circuit (its PIR hashes change) (R2-I-03)
- 外掛的 noise budget 含讀出、頻率偏差等群組，全部理想化後等於理想值；trace 列出每個操作實際用到的元件；型別名稱重複是錯誤 · plug-in noise budgets include read-out and frequency groups and reach the ideal value; traces list the parts each op uses; duplicate type names are errors (R2-I-02, 04, 10)
- **多光子基元與 FBQC 模組改用光源的波長**，以前一律 925 nm；隨附裝置都是 925 nm，結果不變 · **multi-photon primitives and FBQC modules use the source's wavelength** instead of a fixed 925 nm; the shipped devices are at 925 nm and do not change (R2-I-05)
- 理想閘只在 `gatedefs`，防護涵蓋執行緒、外掛與 `validation`；**worker 行程中的 QCSOPE 錯誤會正常傳回，以前主程式會永遠等待** · ideal gates live only in `gatedefs`, and the guard covers threads, plug-ins and `validation`; **a QCSOPE error in a worker process reaches the caller; the parent used to wait for ever** (R2-I-06)
- bench 的 `hom_scan` 量測真實的校正平台；CI 有覆蓋率下限（93.9 %）且瀏覽器測試不能默默略過；多個驗收測試改為檢查條文本身 · the `hom_scan` bench measures the real calibration bench; CI has a coverage floor (93.9 %) and cannot silently skip browser tests; several acceptance tests now check what their text asks (R2-I-05, 09, 11, R2-H-14)

### 第二輪審查修正（一）：編譯器、引擎、硬體描述、物理 · Round-2 audit fixes (1): compiler, engines, hardware description, physics

[bug-2.md](bug-2.md) 列出全部項目與重現方式 / lists every item with its reproduction.

- **加熱器的 `range` 必須有功率單位**（漏寫或寫成 V 是 QHDL-E010），以前會下達 47.5 W 並成為安全上限 · **a heater `range` needs a power unit** (missing or `V` is QHDL-E010); it used to command 47.5 W and become the safety limit (R2-A-01)
- 製程偏差以模板的標稱值為準 · fabrication deviations take their nominal from the template (R2-A-02)
- **M 在每個精度層級都是兩個一般光子的重疊，再激發的額外光子可區分**：L1 裝置的 HOM 可見度降低約 g2（5 ps 脈衝 0.979 → 0.959）。Tomm 2021 的 M 因此不再是 L2 的無擬合預測（0.989 對 0.975），改以殘餘純去相位擬合；g2 仍是無擬合預測 · **M is the overlap of two regular photons at every fidelity level, and the re-excitation photon is distinguishable**: HOM visibility of L1 devices drops by about g2 (0.979 → 0.959 at 5 ps). Tomm 2021's M is therefore no longer a no-fit prediction of L2 (0.989 against 0.975) but fitted with a residual pure dephasing; g2 still is one (R2-B-01)
- SPDC 的 signal 與 idler 頻率偏移反號，單獨一對光子用 JSA 的交換重疊；簡併 type-0/I 加入二階色散；波長超出 Sellmeier 範圍為 QHDL-W004（B1 的 405 nm 泵浦會出現此警告）· SPDC signal and idler shift in opposite directions and a lone pair uses the JSA exchange overlap; degenerate type-0/I has second-order dispersion; wavelengths outside the Sellmeier fit give QHDL-W004 (B1's 405 nm pump now does) (R2-B-02, 04, 05)
- **沒有模型的激發方式是 PHYS-E002**，不再默默當成共振激發 · **excitation schemes without a model are PHYS-E002** instead of silently resonant (R2-B-03)
- **QHDL 檢查更嚴格，以前默默忽略的輸入現在是錯誤**：對不到晶片的校正（E014）、校正的未知欄位（E012）、`fbqc`/`gate_model` 的懸空參照（E009）、`medium` 的拼錯字、yes/no/on/off 布林值、非物理的有效期與 `f_rep`、缺少搭配參數的色散或閃爍欄位（E011）· **stricter QHDL checks; input that used to be ignored is now an error**: calibrations that match no chip (E014), unknown calibration fields (E012), dangling `fbqc`/`gate_model` references (E009), misspelt `medium`, yes/no/on/off booleans, unphysical validity and `f_rep`, dispersion or blinking fields without their companion (E011) (R2-A-03, 05, 06, 08, 13, 15, R2-B-07, 09)
- **p1_small 與 b1_polarization 的時間標記器與 FPGA 數值改為 §5.2 的預設，設計雜湊因此改變**：自己的 overlay 要更新 `design_hash` · **p1_small and b1_polarization use the §5.2 values for the time tagger and FPGA, so their design hashes change**: update `design_hash` in your own overlays (R2-A-11)
- 新增表列振動頻譜 `vibration.psd_table`、校正條件的保存、`mdeg`/`mdB`、全部 stdgates 閘與單位元 `if`、NumPy 數值的 override · new: tabulated vibration spectra `vibration.psd_table`, kept calibration conditions, `mdeg`/`mdB`, every stdgates gate and one-bit `if` in OpenQASM, NumPy numbers in overrides (R2-A-04, 07, 09, 10, 14, 16, 17)
- 每種元件都有實驗文獻；free-space 溫度、`dn_dT: 0` 生效；不使用的參數有說明 · every component type cites an experiment; the free-space temperature and `dn_dT: 0` take effect; unused parameters say so (R2-A-19, R2-B-06, 08, 10)
- **旋轉用最短的 J 分解**（spec §10.3）：理想裝置上 `rx` 的成功率 0.157 → 0.566（M = 64），節點與前饋更少 · **rotations use the shortest J form** (spec §10.3): `rx` succeeds with 0.566 instead of 0.157 on an ideal device (M = 64), with fewer nodes and less feed-forward (R2-D-03)
- **自動 M 以排程後的成功率求解，排程計入重試時間與等待損耗**，不再誤報 COMP-E030/E040/E060；預估成功率可能比以前低，但更誠實。硬性限制在排程後重新檢查 · **automatic M is solved on the scheduled success, and the schedule counts retry time and waiting loss**: no more false COMP-E030/E040/E060; predicted success can be lower than before but is honest. Hard limits are checked again after scheduling (R2-D-01, 02, 04, 05, 06)
- SPDC 裝置直接路線的預估成功率含預告機率；`duration_s`、`entangling_route="auto"`、`fusion_boosting=0`、熱光模組的角度修正 · predicted success of SPDC devices includes the herald; fixes for `duration_s`, `entangling_route="auto"`, `fusion_boosting=0` and the angles of thermo-optic modules (R2-D-07 – 10, 12)
- **時槽內偏移必須在 [0, 時槽)**：以前存下、偏移為負的 PIR 檔是 PIR-E003，請重新編譯 · **in-slot offsets must lie in [0, slot)**: saved PIR files with negative offsets are PIR-E003, compile again (R2-D-11)
- T1 條件化組裝的權重精確；erasure 記錄正確；T3 支援 16 個邏輯 qubit，分批執行 · exact weights for conditioned assembly in T1, correct erasure records, T3 runs 16 logical qubits in batches (R2-C-01, 02, 06, 10)
- C++ 與 NumPy kernel 都檢查形狀與索引（以前 C++ 會越界寫入或當掉）；損壞的快取檔會重算；不可能的 Gram 矩陣、權重與機率是錯誤；萃取函式的參數順序依 §9.3，`extract_preparation` 的 `control` 只能用關鍵字 · C++ and NumPy kernels check shapes and indices (C++ used to write out of bounds or crash); damaged cache files are recomputed; impossible Gram matrices, weights and probabilities are errors; extraction functions take the §9.3 parameter order, with `control` of `extract_preparation` keyword-only (R2-C-03, 04, 05, 07, 08, 09, 11, 12, R2-A-18)

### 命令列、儀表板與文件修正 · Command-line, dashboard and documentation fixes

- **以 wheel 安裝（不是 editable）也能使用**：`devices/` 與 `data/literature/` 隨套件附上（wheel 中為 `qcsope/_data/`，以 `qcsope.resources.data_dir("devices")` 取得位置），CI 在 Windows 與 Linux 上實際建置、安裝並在 repo 之外執行 · **a wheel install (not editable) works**: `devices/` and `data/literature/` come with the package (`qcsope/_data/` in the wheel; `qcsope.resources.data_dir("devices")` gives the folder), and CI builds, installs and runs it outside the repository on Windows and Linux (UI-01)
- `runs/` 中壞掉的 bundle 不再讓儀表板停擺：略過並列出原因（啟動訊息、`/api/status`、頁面頂端）；`calibrate --save-data` 寫在 `runs/` 的資料集不當成 run；bundle 檔案先寫暫存檔再改名，讀取者不會看到寫到一半的檔案；Windows 上檔案被別的程式開著時會重試 10 秒 · a damaged bundle in `runs/` no longer stops the dashboard: it is skipped and listed with the reason (start-up message, `/api/status`, top of the page); datasets that `calibrate --save-data` put into `runs/` are not taken for runs; bundle files are written to a temporary file and renamed, so readers never see half a file; on Windows the rename is retried for 10 s while another program holds the file open (UI-02)
- 儀表板 API：不合法的請求與損壞的檔案回 4xx 與說明，不再是 HTTP 500；符號連結的 run 資料夾可以讀取 · dashboard API: malformed requests and damaged files answer 4xx with a reason instead of HTTP 500; run folders that are symbolic links can be read (UI-14)
- **切換資料包後，實驗旋鈕與預設實驗 E1–E8 使用新的資料包**（以前沿用最先使用的那個）；E7 的 Grover 與 E8 的 P2 裝置也跟著資料包走。內建替代資料的結果不變 · **after a data-pack switch the experiment knobs and presets E1–E8 use the new pack** (they kept the first one used); the P2 devices of E7's Grover run and of E8 follow the pack as well. Results with the built-in stand-in data are unchanged (UI-03)
- **所有 `--device` 命令共用同一個預設 preset `literature_2026`**：以前 `bom`、`suggest`、`assemble`、`lab`、`twin`、`loop`、`layout` 的預設是不套用，照 docs/hardware.md 操作時 `twin fit` 以另一個模型擬合校正資料（mzi_a 相位差 47σ）。要舊行為請加 `--preset none`。資料集記錄量測時的 preset，`twin fit` 沿用它，不同時警告；檔案沒有定義預設 preset 時使用檔案本身的值並告知 · **every `--device` command shares the default preset `literature_2026`**: `bom`, `suggest`, `assemble`, `lab`, `twin`, `loop` and `layout` used none, so following docs/hardware.md fitted a twin with another model than the calibration (mzi_a phase 47σ off). Pass `--preset none` for the old behaviour. Datasets record their preset, `twin fit` uses it and warns about a different one; a file that does not define the default preset is used as written, with a notice (UI-04)
- **QEC 頁顯示模擬採用的解碼延遲**：平均值直接取自結果，分布是 [shot][層]，不再一律套用 union-find 的時序（MWPM 曾小 16000 倍）；單位自動選擇。舊版寫出的逐層延遲不正確，頁面會要求重新執行 `qcsope qec` · **the QEC page shows the decode latency that the simulation used**: the mean comes from the result and the distribution is [shot][layer] instead of union-find timing for every decoder (MWPM was ×16 000 too small), in a fitting unit; the per-layer latencies of bundles written by earlier versions are wrong and the page asks for a new `qcsope qec` run (UI-05)
- **儀表板只接受本機頁面的請求**：`Host` 必須是 `127.0.0.1`、`localhost` 或 `[::1]`（連接埠不限），否則 403；會改變狀態的請求若來自別的網站為 403，內容不是 `application/json` 為 415。以前任何網頁都能切換資料包 · **the dashboard answers to its own local page only**: `Host` must be `127.0.0.1`, `localhost` or `[::1]` (any port), otherwise 403; a request that changes state gets 403 when another site sent it and 415 when its body is not `application/json`. Any web page could switch the data pack before (UI-06)
- **run bundle 裡的文字不會再被當成腳本執行**：在顯示的地方轉義，圖樣 SVG 以圖片顯示，頁面另有 Content-Security-Policy · **text in a run bundle is no longer run as a script**: it is escaped where it is shown, the pattern SVG is shown as an image, and the page has a Content-Security-Policy (UI-07)
- 切換資料包後 Device 頁保持可用，並停在同一個裝置 · the Device page keeps working after a data-pack switch and stays on the same device (UI-10)
- 較慢的 what-if 結果不再出現在之後選的 run 底下 · a late what-if result no longer appears under the run selected since (UI-11)
- 程式庫寫出的 T2 bundle（`QECOptions(run_dir=…)`）有 QEC 頁，Results 頁顯示 p_L 與 shot 數，不再是「shots undefined」 · T2 bundles written by the library (`QECOptions(run_dir=…)`) have a QEC page, and the Results page shows p_L and the shots instead of "shots undefined" (UI-13)
- 錯誤訊息包含伺服器說明的原因；沒有外形的裝置在 Machine 頁說明原因並停用按鈕 · error messages carry the server's reason; the Machine page says why a device has no view and disables its controls (UI-15)
- p_L 對 p 圖把沒有任何失敗的點畫在 95% 上限，沒有曲線時顯示說明 · the p_L against p chart draws points without a failure at their 95% upper limit, and says so when there is no curve (UI-22)
- `qcsope run` 與 `qcsope resume` 的 bundle 含理想分布（≤ 8 qubit 的電路）、TVD 與保真度、編譯後的圖樣與 FBQC 失敗率，Run 頁與 Results 頁不再顯示空白或錯誤的說明；計數不變 · bundles of `qcsope run` and `qcsope resume` hold the ideal distribution (circuits up to 8 qubits), TVD and fidelity, the compiled pattern and the FBQC failure rates, so the Run and Results pages no longer show gaps or a wrong explanation; the counts do not change (UI-08)
- **校正頁只在同一個物理量上與真值比較**：有效參數（MZI 條紋的探測效率、EO V_π 掃描的偏移、HOM 的長度差）標為「有效參數」而沒有 z；熱串擾以 K/W 列出並與真值比較。以前正確的校正會顯示 z ≈ 1500。舊的校正 bundle 要重新執行才會更新 · **the calibration page compares with the truth only for the same quantity**: effective parameters (detection efficiency of the MZI fringe, offset of the EO V_π sweep, length difference of the HOM dip) are labelled as such and carry no z; thermal cross-talk is listed and compared in K/W. A correct calibration used to show z ≈ 1500. Older calibration bundles change only when run again (UI-09)
- what-if 滑桿只列出有作用的元件：理想（L0）元件不再提供滑桿，沒有任何滑桿時頁面說明原因；`bundle_what_if` 對沒有作用的滑桿拋出 `ValueError` · what-if sliders are offered only where they have an effect: none for ideal (L0) components, with a reason on the page when there is none at all; `bundle_what_if` raises `ValueError` for a slider without effect (UI-12)
- README「真實零件」段落的命令照順序執行即可：需要模擬儀器的命令排在 `data use public` 之前 · the commands of the README block "Real parts" work in the order given: those that need the simulated instruments come before `data use public` (UI-16)
- `qcsope budget --metric` 與 what-if 的 `metric_key` 只接受可能的結果（0/1，位元數相同），以前會存下全為零的 budget；`loop run --max-loops`、`suggest --top` 與 `dashboard --port` 的不合理數字由引數檢查擋下 · `qcsope budget --metric` and the what-if `metric_key` accept only possible outcomes (0/1 characters, the right number of bits) instead of saving an all-zero budget; numbers out of range for `loop run --max-loops`, `suggest --top` and `dashboard --port` are refused as arguments (UI-17, UI-18)
- `.py` 電路檔可以 import 同資料夾的模組 · `.py` circuit files can import modules next to them (UI-19)
- 從 stdin 讀入的腳本（`python - < file`）自動改為循序，不再無止盡地重啟 worker；明確要求多個 worker 時為 `ValueError` · scripts read from stdin (`python - < file`) run serially instead of restarting workers forever; asking for several workers there is a `ValueError` (UI-20)
- Windows 上可以把範例與檢查工具的輸出重導到檔案；系統編碼沒有的字元印成「?」 · on Windows the output of the examples and check tools can be redirected to a file; characters the system encoding lacks are printed as "?" (UI-21)
- **低亮度預告光源的精確機率**：`exact()` 在接受率很低時自動納入更多光源組態；以前 `compare_sources` 在泵浦 ≤ 2 mW 時多光子差異為 0，0.2 mW 時 P(success | accepted) 為 0.5。5 mW 以上的結果不變。`ExecutionSettings` 多了 `w_min` · **exact probabilities of dim heralded sources**: `exact()` includes more source configurations when few shots are accepted; `compare_sources` used to report no multi-photon effect at pump powers up to 2 mW, and P(success | accepted) = 0.5 at 0.2 mW. Results at 5 mW and above do not change. `ExecutionSettings` has a new field `w_min` (UI-23)
- 裝置沒有的 `fusion_kind` 與不在 (0, 1) 的 `synthesis_epsilon` 為說明清楚的 `ValueError` · a `fusion_kind` the device lacks and a `synthesis_epsilon` outside (0, 1) raise a clear `ValueError` (UI-24, UI-25)
- 儀表板只保留最近 200 個完成的 job · the dashboard keeps the last 200 finished jobs only (UI-26)

### 真實硬體整合修正 · Real-hardware integration fixes

- 儀器失敗之後：連線作廢並在下一個指令重新開啟；每個動過的控制量都會還原，一台儀器失敗不影響其他台；沒有還原的控制量逐一列在錯誤訊息（`NOT restored`，命令列也會印出）。還原時只寫回初始值。觸發失敗時停止時間標記器並恢復雷射輸出；閉環校正失敗時，基準電路設定的控制量也會寫回初始值。新增 `LabSession.touched`、`RealBackend.restore()` · after an instrument failure the connection is reopened by the next command, every touched control is restored even when one instrument keeps failing, and controls that could not be restored are named in the error (`NOT restored`, also on the command line). Recovery only writes the initial values. A failed trigger stops the time tagger and brings laser emission back; a failed closed loop also puts back the controls set by its benchmarks. New: `LabSession.touched`, `RealBackend.restore()` (INT-01, 02, 31, 34)
- **安全限制檔的鍵對不到可寫入的欄位時是 HW-E010**（拼錯的 id、`type:mzi.power`、萬用字元），以前默默忽略。元件 id 必須存在於裝置中；`type:` 鍵可涵蓋裝置沒有的型別 · **a safety-file key that matches no writable field is HW-E010** (misspelt ids, `type:mzi.power`, globs); such limits used to be ignored silently. Component ids must exist in the device; `type:` keys may name types the device lacks (INT-03)
- `qcsope calibrate --save-data` 在量測前先檢查資料夾；校正中途失敗時，已完成的掃描仍會存下 · `qcsope calibrate --save-data` checks its folder before measuring, and finished scans are saved even when a later step fails (INT-06)
- 驅動指令一律送出一般數字（以前 NumPy 數值會送成 `np.float64(…)`）；連線前就在儀器錯誤佇列裡的舊錯誤不再算到第一個指令；`COUN?` 的不合理計數為 HW-E003 · driver commands always carry plain numbers (NumPy values used to go out as `np.float64(…)`), errors already in an instrument's queue are no longer blamed on the first command, and impossible `COUN?` counts are HW-E003 (INT-07, 32, 33)
- **匯出的 GDS 不再把不同波導疊在一起**：每條走線有自己的位置，不同連線只會以足夠大的夾角交叉；晶片略大（例如 p1_primitives 6.1 × 6.4 → 6.8 × 6.6 mm），先前匯出的 p1_primitives 與 p2_fbqc_small 版圖請重新匯出。`check_design_rules` 會回報不同波導的重疊、過小的間隙、夾角小於 25° 的相交、穿過其他元件的走線 · **the exported GDS no longer lays separate waveguides on top of each other**: every run has its own position and different connections only cross, at a proper angle; chips grow a little (p1_primitives 6.1 × 6.4 → 6.8 × 6.6 mm). Export p1_primitives and p2_fbqc_small again. `check_design_rules` reports separate waveguides that overlap, come closer than the minimum gap, meet at less than 25° or run through another component (INT-04)
- `check_layout_vs_qhdl` 也檢查元件內部：波導被切斷或刪除、加熱器或電極不見、移位或縮放、元件縮放或重複放置、尺寸量不出來，以及波導層上不是 path 的圖形（`LayoutGraph.problems`）。`layout --adopt` 會列出採用後仍不一致的尺寸（MZI 的耦合器來自共用 template，無法逐一採用）· `check_layout_vs_qhdl` also checks inside components: cut or missing waveguides, missing, displaced or scaled heaters and electrodes, components placed scaled or twice, dimensions that cannot be measured, and shapes on the waveguide layer that are not paths (`LayoutGraph.problems`). `layout --adopt` lists what still differs after adoption (MZI couplers come from shared templates and cannot be adopted one by one) (INT-05, 19)
- **零件檔的數字若是文字（`"0.92"`、`0,92`、`<100`）、非有限值或超出物理範圍，是 HW-E005 並指出檔案與欄位**；以前改用 min/max 或在載入裝置時才失敗。`data check` 現在以載入裝置時的同一套規則檢查綁定、操作點與 PDK 數值 · **a part-file number that is text (`"0.92"`, `0,92`, `<100`), not finite or outside the physical range is HW-E005 naming the file and field**; it used to be replaced by min/max or to fail only when a device was loaded. `data check` now applies the same rules to bindings, operating points and PDK values as a device load (INT-08, 09)
- 資料包檔案的常見錯誤（清單寫成文字、缺少單位、YAML 語法錯、非 UTF-8）一律回報檔名與欄位，不再噴出 traceback · ordinary mistakes in pack files (a list given as text, a missing unit, YAML syntax, a file that is not UTF-8) are reported with file and field instead of a traceback (INT-10)
- **針對特定裝置的綁定優先於 `"*"` 的樣式**（以前較早寫的樣式勝出）；綁定用到的操作點寫入零件紀錄 · **a binding for a specific device wins over the patterns under `"*"`** (the pattern written first used to win), and the part record names the operating point of the binding (INT-12, 35)
- `data use` 的選擇在每個資料夾都有效；環境變數 `QCSOPE_DATAPACK` 仍優先時會提醒；`standin` 與 `public` 是保留名稱；`data list` 標出壞的資料包並列出其他的；產生的 README 步驟 6 指向資料包內 · the choice made with `data use` holds in every folder, with a warning while `QCSOPE_DATAPACK` still wins; `standin` and `public` are reserved names; `data list` marks a broken pack and lists the others; step 6 of the generated README points into the pack (INT-13, 20, 21, 22, 30)
- `parts/` 中的 CSV 與 JSON 也會載入；空白列略過，重複的規格、量測參數或零件是錯誤（以前取最後一個）；JSON 可帶 BOM · CSV and JSON files in `parts/` are loaded too; empty rows are skipped, and a repeated spec, metrology parameter or part is an error (the last one used to win); JSON may start with a BOM (INT-18, 26, 27)
- `parts --where`：文字值取整段（`manufacturer=QCSOPE-StandIn`、`part_number=SNSPD-FIBER`）；未知的規格、不合的單位與重複的條件是錯誤；換成別的單位寫的相等值找得到 · `parts --where` takes text values whole (`manufacturer=QCSOPE-StandIn`, `part_number=SNSPD-FIBER`); an unknown spec, a wrong unit or a repeated condition is an error; a limit equal to the part's value matches in every unit (INT-17, 36)
- 整機組裝檔：區塊內也只需寫要改的鍵；自動擺放的設備避開所有固定的設備；用不到的固定位置列為 HW-E007；光學元件的 `yaw` 生效；`support` 的 `per`／`every` 對落地設備也有效，同一機架的多項設備依序往上放 · assembly file: only the keys that change are needed inside a block as well; automatic equipment keeps clear of every fixed body; a fixed place that cannot be used is listed as HW-E007; `yaw` of optics takes effect; `per`/`every` of `support` also work on the floor, and several items per rack are stacked (INT-11, 14, 24, 25)
- `assemble --out` 與 `layout --adopt` 會建立輸出資料夾 · `assemble --out` and `layout --adopt` create the output folder (INT-23)
- **校正與 `twin fit` 不再寫入資料決定不了的參數**：點擊數少於參數數、相位不確定度涵蓋整個週期、P_π 或 V_π 的不確定度大於值本身為 CAL-E001；探測器效率與耦合角決定不了時略過並提醒（例如 CZ 晶片讀出 MZI 的探測器以前寫成效率 1.0 ± 94） · **calibration and `twin fit` no longer write parameters the data do not determine**: fewer clicks than parameters, a phase uncertain over the whole period, or a P_π or V_π uncertain by more than its value is CAL-E001; an undetermined detector efficiency or coupling angle is left out with a warning (the read-out detectors of the CZ chip used to get an efficiency of 1.0 ± 94) (INT-15)
- **每顆晶片有自己的閉環校正紀錄**：預設資料夾為 `runs/loops/<裝置>/<晶片>`（以前所有晶片共用 `runs/loops/<裝置>`；只屬於一顆晶片的舊紀錄仍會接續）；接續別的晶片或別種實驗室的紀錄為 HW-E008；`loop status` 與 `rollback` 接受 `--instance` · **every chip has its own closed-loop history**: the default folder is `runs/loops/<device>/<chip>` (all chips used to share `runs/loops/<device>`; an old history of a single chip is still continued); continuing the history of another chip or another kind of lab is HW-E008; `loop status` and `rollback` take `--instance` (INT-16)
- 校正紀錄：沒有時區的時間視為 UTC；overlay 檔遺失、損壞或寫出後被改過為 HW-E008；中斷的最後一次寫入只略過那一筆 · calibration history: times without a zone are UTC; a missing, damaged or later edited overlay file is HW-E008; an interrupted last write costs only that entry (INT-28, 29, 37, 38)
- 命令列：找不到檔案、沒有權限與 YAML 語法錯誤改為一行說明；程式本身的錯誤仍顯示 traceback · command line: missing files, permission problems and YAML syntax errors are one-line messages; real programming errors still show a traceback (INT-10)
- **儀器讀回值與要求值不符是嚴重警告 `[CRITICAL]`**（例如要求 10 mW、讀回 2 mW）：每個控制量一次，寫明兩個值，發生時立刻顯示（`logging` 的 `qcsope.lab`），也出現在命令列的總結、`LabConnection.warnings`、校正結果、執行的 manifest、`log.jsonl` 與閉環報告，儀表板以紅色橫幅顯示；工作照常繼續。允差是 `lab.yaml` 每台儀器的 `readback_tolerance`（安全範圍的比例，預設 0.01）。**超過允差的掃描改用讀回值擬合**：以前用要求值，加熱電源低 10 % 時 P_π 錯 11 %，EO 電壓卡在 0 V 時仍寫出 V_π；現在數值正確，完全不動的控制量是 CAL-E001。電路執行仍寫入要求的值，不替儀器補償 · **a read-back that differs from the request is a critical warning, `[CRITICAL]`** (10 mW requested, 2 mW read back, for example): once per control, with both values, right away (`logging` logger `qcsope.lab`) and in the summary on the command line, in `LabConnection.warnings`, the calibration result, the run manifest, `log.jsonl` and the closed-loop report, and in a red banner on the dashboard; the work goes on. The tolerance is `readback_tolerance` of each instrument in `lab.yaml` (a fraction of the safe range, 0.01 by default). **A scan beyond the tolerance is fitted with the values read back**: with the requested ones, a heater supply 10 % low made P_π 11 % wrong, and an EO voltage stuck at 0 V still gave a V_π; the values are now right, and a control that never moves is CAL-E001. Circuits still write the requested values and do not compensate for the instrument (INT-39)

### 裝置與物理修正 · Device and physics fixes

- 快取 key 包含全部模擬輸入（`runtime:` 的值、環境、完整的基元定義）；舊的快取檔不再被讀取。manifest 新增 `simulation_hash` 與 `runtime_settings`；`Device.hash()` 不變 · cache keys hold every simulation input (`runtime:` values, environment, the whole primitive definition), old cache files are never read again, and the manifest records `simulation_hash` and `runtime_settings`; `Device.hash()` is unchanged (HW-01, PHYS-08)
- `environment` 區塊完整驗證：單位錯、裸數字、拼錯的 key、非物理值都是錯誤，不再默默忽略 · the `environment` block is fully validated; wrong units, bare numbers, misspelt keys and unphysical values are errors instead of being dropped (HW-02, PHYS-16)
- SPDC：自然相位失配為負時極化方向正確；聯合光譜的網格依兩軸各自的寬度並加密到能解析泵浦與相位匹配（純度不再高估）；不支援的相位匹配型式為 PHYS-E002；未給溫度時以 293.15 K 計 · SPDC: correct poling order for a negative natural mismatch, a joint-spectrum grid that resolves both axes (purity no longer overestimated), PHYS-E002 for unsupported phase-matching types (PHYS-01, 04, 05, 20)
- L3 波導與 MZI 的群折射率、色散使用不隨波長改變的網格（約移動 0.2 %）；MZI 計入 `waveguide.absorption`；驅動功率在 L0 也優先於相位指令；負的相位指令改用等價的 mod 2π；PBS 的 0 dB 消光比為 50/50 · L3 group index and dispersion use a wavelength-independent mesh (about 0.2 % change), the MZI includes `waveguide.absorption`, a drive power beats the phase command at L0 too, negative phase commands wrap modulo 2π, and a 0 dB PBS splits 50/50 (PHYS-02, 09, 13, 14, 18)
- 量子點給了 `spectral_diffusion_correlation_time` 時，頻譜擴散只以頻率漂移計一次，不再同時降低 M；沒有激發時 g2 = 0、M = 1 而不是除以零 · with `spectral_diffusion_correlation_time` given, a quantum dot's spectral diffusion counts once, as a frequency drift; nothing excited gives g2 = 0, M = 1 instead of a division by zero (PHYS-03, 12)
- 前饋鏈的 EO 級取最慢的零件，含 `eo_switch.switching_time`；`qd_spin_cluster` 設定接受 `{value, unit}` 並拒絕未知 key；頻譜格點計入 SPDC 的溫度失諧 · the EO stage of the feed-forward chain takes the slowest part including `eo_switch.switching_time`; `qd_spin_cluster` settings honour units and refuse unknown keys; spectral grids include the SPDC temperature detuning (PHYS-06, 07, 11)
- 通道萃取：`photon_g2` 的分支權重總和為 1；超出 [0, 1] 的機率、長度不符與未知控制 key 為 `ValueError`；環境軸的重複格點自動去除；恢復型探測器的 `count_rate` 在零與極高計數率都正確 · extraction: `photon_g2` branches sum to 1, invalid probabilities, lengths and control keys raise `ValueError`, repeated grid points are dropped, and `count_rate` of recovery detectors is right at zero and very high rates (PHYS-10, 15, 17, 19)

### QHDL 與電路前端修正 · QHDL and circuit front-end fixes

以前被默默接受的 QHDL 檔現在可能報錯；`qcsope validate <檔案>` 會列出所有問題。
QHDL files that used to be accepted silently may now be refused; `qcsope validate <file>` lists every problem.

- YAML 依 1.2：重複的 key 是錯誤（以前後者勝出）、`010` 是 10、`0o17` 是 15、`12:30` 是字串；非 UTF-8 或損壞的檔案回報檔名與 QHDL-E011，不再噴出 traceback · YAML follows 1.2: duplicate keys are errors (the last used to win), `010` is 10, `0o17` is 15 and `12:30` a string; non-UTF-8 and malformed files give a QHDL-E011 naming the file (HW-07, 08, 20)
- `include`：對應表區塊逐 key 合併、主檔優先；兩個 include 對同一項給不同的值為 QHDL-E002（presets 仍是後者勝出）；被 include 的檔案所列的 overlay 以該檔的資料夾為準；空的 overlay 檔為 QHDL-E011 · includes merge key by key with the including file winning, two includes that disagree are QHDL-E002 (later presets still win), overlay paths follow the file that lists them, and an empty overlay is QHDL-E011 (HW-09, 10, 22)
- 一個光學輸出接到兩個輸入為 QHDL-E005（雷射與電訊號可以分接）；`thermal.crosstalk` 在載入時檢查，包含相移器是否存在；`validate` 也檢查每個 preset · one optical output feeding two inputs is QHDL-E005 (lasers and electrical signals may fan out), `thermal.crosstalk` is checked at load including that the shifters exist, and `validate` checks every preset (HW-03, 06, 13)
- 製程抽樣不會離開物理範圍（超出時重抽；範圍內的樣本不變），分布的中心值也必須合乎物理 · fabrication samples stay in the physical range (redrawn when outside, samples inside are unchanged) and a distribution's centre must be physical (HW-04, 18)
- 沒寫單位的 `range` 以數量的單位計入 hash；沒有時區的時間一律視為 UTC；`dB / cm` 可以有空格 · a `range` without a unit enters the hash in the quantity's unit, naive times are UTC everywhere, and `dB / cm` may contain spaces (HW-12, 19, 21)
- `QuantumCircuit` 接受 NumPy 整數，拒絕非整數或超出範圍的索引（含 `barrier`）與錯誤的 clbit 數；`compose` 保留較大的 clbit 數與兩邊的 metadata · `QuantumCircuit` takes NumPy integers and refuses non-integer or out-of-range indices (`barrier` too) and wrong clbit counts; `compose` keeps the larger clbit count and both metadata (HW-05, 11, 14)
- `from_qasm3`：兩種註解不再互相吃掉程式；壞角度為 `QASMUnsupported`；接受 `ℇ` 與 `rx(pi/2)q[0];`。manifest 的 `git_commit` 不再記錄使用者自己的 repo · `from_qasm3` handles mixed comments, refuses bad angles with `QASMUnsupported` and accepts `ℇ` and `rx(pi/2)q[0];`; `git_commit` in the manifest is never the user's own repository (HW-15, 16, 17)

### 執行與結果修正 · Execution and result fixes

- 量子點閃爍或泵浦漂移時，超過 64 shots 的 T1 執行不再於合併時當掉；各區塊換到共同的存活機率再合併，此時結果帶權重 · T1 runs of more than 64 shots work with a blinking source or pump drift; chunks are merged on a common survival probability and the result is then weighted (ENG-01)
- `job.json` 保存模擬的裝置實體：故障注入或參數抽樣的執行續跑後與未中斷時位元相同；損壞的檢查點為 BACK-E003 · `job.json` stores the simulated instance, so runs with injected faults or sampled parameters resume bit-identically; damaged checkpoints raise BACK-E003 (ENG-03, 12)
- `run_resumable` 拒絕寫入已有執行的資料夾（請用 `resume` 或新資料夾）；檢查點資料夾名稱只留安全字元 · `run_resumable` refuses a folder that already holds a run (use `resume` or a new folder); checkpoint folder names keep safe characters only (ENG-06, 07)
- `ExecutionSettings` 中不存在的元件、參數或精度層級一律為 BACK-E003（含 noise budget 的 `what_if`）；T1 也拒絕它用不到的欄位 · unknown components, parameters or fidelity levels in `ExecutionSettings` (and in a noise budget's `what_if`) raise BACK-E003; T1 also refuses fields it does not use (ENG-08, QEC-11)
- `configure()` 會重新推導 T3 邏輯錯誤模型；自帶的 `logical_error_model` 在 `with_realized`、`experiment()`、`model_uncertainty` 中保留，並拒絕元件 overrides · `configure()` derives the T3 logical error model again; a supplied `logical_error_model` is kept by `with_realized`, `experiment()` and `model_uncertainty`, and refuses component overrides (ENG-02, 14, QEC-07)
- 量子點光子在色散光路中的自動頻率格點改為加密到收斂；只影響光程差與同調長度相當（mm–cm）的電路 · the automatic frequency grid for quantum-dot photons is refined until converged; only circuits whose path differences approach the coherence length (mm–cm) change (ENG-05)
- 精確結果的 `success_probability`、`class_fraction`、`fidelity_to`、`tvd_to` 由機率直接計算；`model_uncertainty` 需要 `n_ensemble` ≥ 1；`mesolve` 與時間單位無關；所有架構都檢查 `shots`；覆寫 run bundle 不再殘留舊檔，也能存回裝置來源的 bundle · exact results get exact statistics, `model_uncertainty` needs `n_ensemble` ≥ 1, `mesolve` no longer depends on the time unit, every architecture validates `shots`, and overwriting a run bundle leaves nothing stale and works when the device came from it (ENG-04, 09, 10, 11, 13, 15)

### 架構外掛修正 · Architecture plug-in fixes

- 離子阱：Mølmer–Sørensen 校正收斂到最小值，失諧的正負號由固定規則決定，不再隨電腦的捨入誤差改變（Windows nightly 失敗的原因）· trapped ion: the Mølmer–Sørensen calibration converges to its minimum and the sign of the detuning follows a fixed rule instead of round-off, which differed between machines and broke the Windows nightly (PLUG-01)
- 模擬器使用裝置真實的 qubit 與聲子模頻率，編譯器使用已知的頻率，兩者之差成為失諧。未校正的 `fabrication="sampled"` 超導裝置（預設，σ = 20 MHz）結果因此明顯變差；請校正 `max_frequency` 或用 `fabrication="known"`。PIR 方言 `superconducting/0.2` 與 `trapped_ion/0.2` 記錄參考頻率，舊的 PIR 檔需重新編譯 · the simulators use the device's true qubit and phonon-mode frequencies while the compiler uses the known ones, so the difference becomes a detuning. Uncalibrated `fabrication="sampled"` superconducting devices (the default, σ = 20 MHz) give clearly worse results: calibrate `max_frequency` or use `fabrication="known"`. The PIR dialects are now `superconducting/0.2` and `trapped_ion/0.2`; recompile older PIR files (PLUG-03)
- 離子 L2 的已知光頻移由雷射頻率補償：Bell parity 由約 0.981 變為 0.9992；只有光頻移與已知值不同時才有誤差 · the known light shift of the ion L2 model is compensated by the laser frequency: Bell parity goes from about 0.981 to 0.9992, and only a light shift that differs from the known one causes an error (PLUG-05)
- 外掛一致性測試加入對相位敏感的電路，並列出沒有執行的檢查 · the plug-in conformance suite runs phase-sensitive circuits and lists checks that did not run (PLUG-07)
- transmon 的 T2 > 2·T1 給出 QHDL-W004；`max_coupling: 0` 為 COMP-E020 · T2 > 2·T1 on a transmon gives QHDL-W004; `max_coupling: 0` is COMP-E020 (PLUG-09, 11)
- `ExecutionSettings.overrides` 的 NaN 與超出物理範圍的值在所有架構都是 BACK-E003 · NaN and values outside the physical range in `ExecutionSettings.overrides` are BACK-E003 on every architecture (PLUG-10)

### 校正修正 · Calibration fixes

- `mzi_fringe`：單軌條紋分不出耦合角 θ 與 π/2 − θ。以前一律寫 θ ≤ 45° 並只附統計誤差，真值超過 45° 時差到約 100σ；現在寫最接近模型的解，模型與製程公差排除不了的其他解計入 σ（50/50 設計約 ±0.01–0.16 rad），四組解列在 `data["coupling_angle_solutions"]`。單軌的可見度不受影響；`model_uncertainty` 因此變寬。已用其他量測寫入 `coupling_angle` 時會沿用該分支 · a single-rail fringe cannot tell a coupling angle θ from π/2 − θ. The routine always wrote θ ≤ 45° with only the statistical error, up to about 100σ off; it now writes the solution nearest the model and includes in σ those the model and its fabrication tolerance cannot rule out (about ±0.01–0.16 rad for a 50/50 design), with all four listed in `data["coupling_angle_solutions"]`. Single-rail visibilities are unaffected and `model_uncertainty` bands become wider. A `coupling_angle` measured another way keeps its branch (PLUG-02)
- 資料無法決定的參數為 CAL-E001，不再回傳 σ = 0 或極大的 σ；`hom_dip` 與 `source_tuning` 需要 5σ 以上、位於掃描範圍內的 dip 才寫入 · parameters the data cannot determine are CAL-E001 instead of σ = 0 or a huge σ; `hom_dip` and `source_tuning` write a result only for a dip above 5σ inside the scan (PLUG-04)
- `source_tuning` 接受負的 Stark 係數；`thermal_crosstalk` 不超過加熱器宣告的 `range`；`LiteratureDatum.deviation()` 對只要求量級的數據回傳 log₁₀ 比值 · `source_tuning` takes negative Stark coefficients, `thermal_crosstalk` stays within the heaters' declared `range`, and `LiteratureDatum.deviation()` returns the log₁₀ ratio for order-of-magnitude data (PLUG-06, 12, 13)
- nightly 上傳測試產生的 run bundle（以前上傳的是空資料夾）· nightly uploads the run bundles of its tests (it used to upload an empty folder) (PLUG-14)

### QEC、分析與演算法修正 · QEC, analysis and algorithm fixes

- `noise_budget` 在 T3 可用預設群組：固定環境也會傳進邏輯錯誤模型；`fusion_failure`（T3）與 SPDC 的 `source_multiphoton`（T3、FBQC）列在 `excluded` 並附原因。`shots=None` 用在 FBQC 或 T3 是清楚的 BACK-E003，不再是 AttributeError · `noise_budget` works at T3 with the default groups: a fixed environment now reaches the logical error model, and `fusion_failure` (T3) and SPDC `source_multiphoton` (T3, FBQC) are listed in `excluded` with a reason. `shots=None` on FBQC or T3 is a clear BACK-E003 instead of an AttributeError (QEC-01)
- `noise_budget` 的 `ideal` 與 inclusion 基準永遠是所有適用群組都理想；`groups` 只決定列出哪些。以前選部分群組時兩者都不對，inclusion 回傳的其實是 ablation 值 · `ideal` and the inclusion baseline of `noise_budget` always idealize every applicable group; `groups` only selects what is listed. With a subset both used to be wrong, and inclusion returned the ablation values (QEC-06)
- 閾值交點：兩個碼距估計相等的點（都零失敗或都飽和）不再當成交點，兩側都要有超過統計起伏的差異，否則回傳 None · threshold crossing: points where both distances have equal estimates (no failures, or saturated) are no longer a crossing; both sides must differ by more than the noise, otherwise the result is None (QEC-02)
- 只有一種延遲線長度的裝置也計入解碼緩衝損耗（以前是 0）· devices with a single delay-line length now have decoder-buffering loss (it was 0) (QEC-03)
- `memory_experiment(sweep=…)`：掃描 FPGA／解碼器參數會改變延遲；不存在或沒有作用的元件與參數、不合物理的值、空的數值列表都是 ValueError · sweeping FPGA or decoder parameters changes the latency; unknown or ineffective components and parameters, unphysical values and empty lists are a ValueError (QEC-05)
- 邏輯模型的 run bundle 含 `resource`、`execution_settings` 與錯誤模型的雜湊，不同的模型不再互相覆寫；bundle id 因此改變 · the run bundles of a logical model record `resource`, `execution_settings` and a hash of the error model, so different models no longer overwrite each other; bundle ids change (QEC-04)
- `shor_factor` 新增 `p_success_per_shot_interval` 與 `p_success_given_accepted_interval`（95 %，計入「成功就停」）。`p_success_per_shot` 仍是 spec §19.1 定義的經驗比例，文件現在寫明它偏高 · `shor_factor` reports 95 % intervals that account for stopping at the first success. `p_success_per_shot` is still the empirical fraction of spec §19.1; its documentation now says that it is biased upwards (QEC-08)
- `Experiment` 注入後的值不合物理（效率 > 1、負的暗計數、NaN、g2 > 1 …）是 EXP-E003 · an injection that ends at an unphysical value (efficiency > 1, negative dark counts, NaN, g2 > 1 …) is EXP-E003 (QEC-12)
- 錯誤的引數改為清楚的 ValueError：Shor 變體、Grover 迭代次數、解碼器、蒸餾方式、shots < 1、解碼器時脈倍率 ≤ 0、`fbqc_noise_budget(step=…)`；斷層掃描拒絕古典控制的閘與中途量測（以前默默丟掉）· clear ValueErrors for wrong arguments: Shor variant, Grover iterations, decoder, distillation, shots < 1, decoder clock factor ≤ 0, `fbqc_noise_budget(step=…)`; tomography refuses classically controlled gates and mid-circuit measurements, which it used to drop (QEC-09, 10, 15, 17)
- `erase_or_flip` 群組的邊際機率（解碼權重、i.i.d. 對照）改正；`compare_sources` 的泵浦掃描含該功率的 `p_multi`；`qcsope qec --decoder lookup` 移除（它在任何 FBQC 晶格上都不能執行）· corrected marginals of `erase_or_flip` groups (decoder weights, i.i.d. comparison); the pump sweep of `compare_sources` includes `p_multi` at each power; `qcsope qec --decoder lookup` is gone (it could not run on any FBQC lattice) (QEC-13, 14, 16)

### 編譯器修正 · Compiler fixes

- 所有路線共用同一個前端檢查：沒有量測的電路會在末端量測每個 qubit；沒寫入的 clbit 為 0；同一 clbit 寫多次時最後一次有效；直接傳入的 `LogicalIR` 與 `QuantumCircuit` 一樣受檢查（CIRC-E001／E002）；`measure` 必須剛好有一個 clbit · every route shares one front end: circuits without measurements are measured at the end, unwritten clbits read 0, the last writer of a clbit wins, a raw `LogicalIR` is validated, and `measure` needs exactly one clbit (COMP-03, 04, 05, 16, 17)
- postselected CZ 路線：沒有量測的 qubit 也必須符合，否則結果是錯的；新增 `PostselectedProgram.cost`，預估成功率就是符合機率；`max_photon_loss`、`min_fidelity`、`min_success_probability`、`max_resources` 現在有效；單 qubit 電路預設即可在此晶片編譯 · post-selected CZ: unmeasured qubits must coincide too (results were wrong), the program has a `cost`, the limits apply, and one-qubit circuits compile by default (COMP-01, 06, 18)
- FBQC：`multiplexing="auto"` 對每個 M 重新選路徑，並用裝置真正的產生器數當上限；資源以每個時槽計算，不再以整個程式累計；資源態在時槽格點上產生，光源在這些時槽觸發，因此預估延遲與損耗會略有變動 · FBQC: automatic multiplexing re-selects paths per M up to the device's own generator count, modules are counted per time slot, and resource states are born (and triggered) on the slot grid, so predicted latency and loss move slightly (COMP-02, 09, 10, 13, 15)
- `CompileOptions` 建立時檢查每個欄位，錯誤的名稱或數值為 `ValueError`；`detection_window_s` 對三條路線都有效 · `CompileOptions` checks every field on construction; `detection_window_s` reaches all three routes (COMP-11, 12)
- provenance：操作編號對應使用者的電路、最後一段旋轉指向最後一層、列出量測模組，只有真的前饋時才寫前饋鏈 · provenance indexes the user's circuit, names the right rotation layer and the measurement module, and claims feed-forward only where it happens (COMP-07, 08, 14)

### 命令列的多工度 · Multiplexing on the command line

- `qcsope run`／`qcsope compile` 新增 `--multiplexing M`：以前在 `p2_fbqc_small` 上執行多 qubit 電路一律得到 COMP-E030，因為命令列只能用 `auto`。用在非 FBQC 路線時直接報錯 · new `--multiplexing M` for `run` and `compile`; multi-qubit circuits on `p2_fbqc_small` always failed with COMP-E030 because the command line only had `auto`. Refused on non-FBQC routes
- `qcsope budget --exact` 用在 FBQC 的 run 時給出明確訊息 · a clear message when `budget --exact` is used on an FBQC run
- README 的 Grover 與 Shor 範例補上 `CompileOptions(multiplexing=…)`，照抄即可執行 · the README's Grover and Shor examples now pass `CompileOptions(multiplexing=…)` and run as written

### 公開真實資料包 · Public real data pack

- 新增內建資料包 `public`（`qcsope data use public`）：23 種零件中有 19 種換成廠商公開型錄、產品頁或論文的規格，逐一附來源網址；沒有公開資料的 4 種沿用替代值並標示。預設仍是 `standin` · new built-in `public` pack with sourced specs for 19 of 23 part types; the default stays `standin`
- 零件規格可寫 `derived: "怎麼算的"`：標出資料表沒有直接寫、而是推算的值，`PartDefinition.derived` 保留說明，`qcsope data check` 逐一列出 · specs can be marked `derived`, and `qcsope data check` lists them

### CP19 閉環校正 · Closed-loop calibration

- `qcsope.integration.closed_loop.ClosedLoopCalibrator`：量測 → 擬合 → 更新校正 → 重新編譯 → 以基準電路驗證，真實與虛擬結果的 TVD 低於門檻才接受；變差時退回原本的校正 · the measure–fit–recompile–verify loop
- 預設需要人工確認：掃描前與寫入新控制量前各一次，每次確認只對該份內容有效；驅動層另外擋下範圍外的寫入（HW-E009）· human approval before scans and before new controls, enforced again in the driver layer
- `CalibrationHistory`：每次循環是一個帶時間戳的版本（overlay、報告、量測資料），可回到任一版本，紀錄只增不減 · versioned history with rollback
- `DriftTracker`：依校正過期時間（QHDL-W003）與量測到的漂移率排程下一次校正，未達 3σ 的變化不算漂移 · drift-driven scheduling
- `qcsope loop run|status|rollback`；`--auto` 只能用在模擬的實驗室 · new commands; `--auto` on simulated labs only
- `qcsope data verify`：放入 GHZ-3 論文晶片的實測矩陣（C12）或 CZ 晶片的實驗資料（Test C）後，直接執行這兩項目前無法做的驗證；沒有真實資料時標示「尚未驗證」· runs the two checks that need outside data as soon as the data are in the pack
- `RealBackend.run(settle_s=)`：觸發前多等熱暫態消失。加熱器改變後只等 5 τ 時殘餘 0.7 %，足以讓 TVD 差 0.02 · extra settling time before the trigger

### CP18 真實儀器驅動與數位分身 · Instrument drivers and digital twins

- 驅動外掛 `qcsope.drivers`（`driver_api` 1.0，不符為 HW-E002）；TCP、序列埠、VISA 連線（失敗為 HW-E003）；雷射、電壓源、加熱器、旋轉台、平移台、時間標記器、FPGA 七個 SCPI 參考驅動，各附協定模擬器與 `check_plugin` 符合性測試 · driver plug-ins, transports and seven reference drivers with protocol simulators
- 資料包的 `drivers`（儀器連線）與 `safety`（安全限制）決定 `open_lab(device)` 開啟模擬器還是真實儀器；真實資料包缺少設定時直接報錯，不退回模擬器 · the data pack decides between simulators and real instruments
- 每次寫入先過 `SafetyLimits`（HW-E001，沒有限制的欄位拒絕寫入），儀器讀回值寫入 `RuntimeState`；預演模式檢查並列出所有寫入但不連線；校正中斷時還原控制量 · safety limits, read-back state and dry run
- `MeasurementDataset`（`manifest.json` + CSV）與 `TwinBuilder`：以同一份校正程式分析儀器即時資料或存檔資料，寫出含不確定度的 instance／calibration overlay；`model_discrepancy` 超過門檻時報告「模型可能缺少物理效應」· twins from datasets, with missing-physics detection
- `qcsope lab check|drivers`、`qcsope calibrate [--dry-run] [--save-data]`（不加 `--mocklab` 時使用資料包的儀器）、`qcsope twin fit`；說明見 `docs/hardware.md` · new commands

### CP17 真實零件、PDK 與晶片版圖 · Real parts, PDK and chip layout

- 新套件 `qcsope.integration`（spec §12.6）：23 個光子元件型別各有 capability profile（`snspd/1.0`…）與跨 major 遷移；`PartCatalog` 讀 `*.part.yaml`（CSV／JSON 由 `qcsope.part_importers` 外掛匯入），`spec_point` 為 typ／min／max／distribution，每個值的 `source_ref` 記錄零件版本與檔案 sha256 · part catalog with versioned capability profiles
- **資料包（一鍵切換）**：一個資料夾放一台機器的全部外部資料（零件、PDK、量測、安全限制、參考資料），以 `qcsope data use <名稱>`、環境變數 `QCSOPE_DATAPACK` 或儀表板選單切換；程式與 QHDL 檔不用改。內建 `standin` 為替代資料，一律標示且不會使 `twin_level` 升到 V2；`qcsope data init／check／status` 建立範本、檢查並列出仍缺的真實資料；`QCSOPE_DATAPACK_STRICT=1` 或 `fallback: error` 時缺資料直接報錯 · one-step switch between stand-in and real data
- `PDKAdapter`（`qcsope.pdks` 外掛）：層堆疊 → 材料、元件模型 → design、統計變異與製程角 → fabrication；`LayoutIO` 匯出／匯入 GDS，`check_layout_vs_qhdl` 比對元件、連線與尺寸，`check_design_rules` 檢查線寬、間隙與彎曲半徑（需要 `pip install qcsope[layout]`）· PDK adapters and GDS round trip
- `qcsope bom`、`parts`、`suggest`、`layout`；`suggest_parts` 以 §17 的敏感度排序零件替換；run manifest 新增 `data_pack` · BOM export and part suggestions
- **整機 3D 組裝**：儀表板新增「整機 Machine」頁，`qcsope assemble` 在指令列檢查。由 QHDL 自動排出機架、冷凍機、光源、光學桌、晶片模組、光纖與電纜；零件 `mechanical` 區塊給尺寸與 CAD（STEP／STL／GLB，STEP 需要 `pip install qcsope[cad]`），沒給時用標明「非廠商 CAD」的替代外型。固定位置重疊、零件放不進容器、光纖太短、CAD 單位錯誤一律回報 HW-E007 與差多少 mm，不強行組裝 · the whole machine in 3D, with strict assembly checks
- 隨附的示意 overlay 標為 `attestation: {origin: example}`，使用真實資料包時略過，不會蓋過真實資料表 · example overlays never hide real datasheets
- 修正：以 YAML anchor 共用區塊的元件，overrides／preset 改一個會連帶改變其他元件；現在各自獨立 · fixed: overriding one component changed all components sharing its YAML anchor
- 修正：離子阱 MS 閘的紅／藍失諧在已知模型中平手（差 1e-8），選哪一側取決於 CPU 的捨入；改為固定的平手規則 · fixed: ion-trap path choice depended on floating-point rounding

### 工程缺失書 EDR-2026-001 修正 · Engineering deficiency fixes

- SPEC-ENV-001：晶片與室溫漂移改為 OU 共享過程（σ = `residual_std`／`fluctuation_std`，τ = 新的 QHDL 鍵 `correlation_time`；未給時用 60 s／600 s 並記入 `EnvironmentModel.assumptions`）；振動改為同一光學桌所有自由空間／光纖元件共用的 1/f PSD 過程（`OneOverFProcess`：頻帶內對數均分的 OU 疊加，rms = `amplitude_rms`；`white` 以 OU 近似，`table` 報 PHYS-E001）；不再有每次抽樣獨立的高斯；每個過程可逐步推進，T1 以 `EnvironmentModel.stream` 讓相鄰軌跡相隔一個 shot（§7.16 規則 3），宣告 `independence_assumption` 時才用平穩抽樣 · shared OU drift and 1/f vibration
- SPEC-ENV-005：EO 相位調變器與 EO 開關的 L2 真的計算 erf 切換邊緣：V_eff = V_prev + (V − V_prev)·F(switch_elapsed; t_r)，新 runtime 欄位 `voltage_previous`、`switch_elapsed`（未給時取 §5.4 鏈預留的 t_r）；PIR 執行時記錄步階前的電壓 · L2 EO erf switching edge
- SPEC-QHDL-003：所有元件的 `failure_modes()` 改為 §18 效果名稱，且正好等於該型別可注入的效果 · failure modes are injectable §18 effects
- SPEC-QHDL-004（部分）：`qd_single_photon_source` 註冊表層級改為 L0–L2，`fidelity: L3` 現在拋出 QHDL-E007 · QD L3 rejected
- SPEC-QHDL-002：`PhysicalComponent` 補齊 §6.5 介面：`spec`、`get_geometry()`（長度／角度類 design 參數，穿透 template，不含波長）、`get_material_parameters()`、`get_control_parameters()`、`set_control_parameters()`（非 runtime 欄位 QHDL-E013、非物理值 QHDL-E006，全有或全無）、`calibrate(CalibrationData) -> CalibrationRecord`（非 calibration 欄位 QHDL-E012；runtime／實驗注入仍優先）；`build_component` 綁定 §6.3 解析後的參數；`DetectorResponse` 改名為 §6.5 的 `DetectorPOVM` · full §6.5 component interface
- SPEC-QHDL-004（部分）：新增 `pulsed_laser` 模型 `PulsedLaser`，回傳 `ClassicalTiming`（時脈 = `repetition_rate`，未給時為 NaN；振盪器抖動列為未建模）· pulsed-laser clock model
- SPEC-QHDL-004（spec 0.2.3 §6.5 規則 1–3）：低溫平台與馬達旋轉台成為 `PhysicalComponent`（`qcsope.physics.stages`），回傳新的 `EnvironmentAction`（確定值 `values`、每次抽樣誤差 σ `spreads`、`targets`）；環境模型由它們取得 `cryo_temperature` 與 `<波片>.angle_error`（量化殘差 + 旋轉台校正 `offset` + 重複性誤差，旋轉台 L0 為理想定位）；新 §27.H 詞彙 `stage_positioning_error`；移除舊的環境輔助類別 · cryostat and rotation stages as components with `EnvironmentAction`
- SPEC-ENG-001：`qcsope.engines.lindblad.mesolve`（H 可為常數或 `Callable[[t], H]`；`rk45` = Dormand–Prince 5(4) 自適應步長，`expm_piecewise` = 分段 Liouvillian 指數，時變 H 用 4 階 commutator-free Magnus 片段與自適應片長）與 `correlation_2op`（量子回歸定理）；積分失敗（非有限值、步長崩潰、超過步數上限）拋出 SIM-E002；測試含 trace < 1e-9、正定性與 Torrey 解析阻尼 Rabi · master-equation solver per §8.2
- SPEC-ENG-003：新增 `dr_rotate(θ, φ)` 萃取 `extract_rotation`：靜態光路對 dual-rail qubit 的 Instrument(1→1)，outcome `ok`（K = S[輸出軌, 輸入軌]，單光子精確）與預告的 `erased`（E = I − K†K）；可選磁碟快取（命中位元相同）；`qcsope.validation.ideal.ideal_mzi_unitary` 為 L0 參考 · `dr_rotate` instrument
- SPEC-ENG-004：PIR `decoding.logical_bits[*].frame` 保留（`LogicalBit.frame`、`frame_x`、`frame_z`，依 JSON 原樣的鍵位元一致往返）；MBQC 編譯器寫出每個輸出位元的 Pauli frame（X 依賴 = T1 引擎翻轉輸出的 signal）；點擊解碼改用 `PhysicalIR.rail_bits()`，遇到非空 X frame 時拋出 BACK-E003 而不是丟掉 frame · PIR Pauli frame kept and never silently dropped
- SPEC-ENG-005：`RealBackend` 繼承 `QuantumBackend`，新增 `configure()`（換裝置時清除舊裝置的 calibration overlay 與已載入的 PIR）與 `experiment()`（軟體無法對實驗室硬體注入故障，所以注入作用在控制模型的數位分身上，結果標示為虛擬後端，實驗室不被觸碰）；依 spec §19.1 把 `Experiment` 與效果表移到 `qcsope.experiment.core`（以 `InjectableBackend` Protocol 回呼後端、不匯入 `qcsope.backends`，位於後端之下），移除 `backends.virtual -> experiment` 的 `ignore_imports` 豁免 · `RealBackend` is a `QuantumBackend`; experiment core below the backends
- spec §19.1（EDR：不得有 `ignore_imports`）：後端經由 `qcsope.engines.t3.entry.t3_engine` 取得 T3 引擎（T3 引擎匯入時登錄，`qcsope` 套件匯入它），不再靜態匯入理想閘；移除最後一個 `ignore_imports`，並以測試確保合約不帶豁免；執行期 `QCSOPE_FORBID_IDEAL` 守衛不變 · last `ignore_imports` removed
- SPEC-ENG-010：`CompilerPass` ABC、`CompileContext`（裝置、已知模型、選項、calibration 來源、診斷）與 `run_passes`；單 qubit 直接路徑改為 P1／P2／P4.5／P5／P6 五個 pass（`DIRECT_PASSES`，保留每個 pass 的輸出）；FBQC 路徑搜尋的上下文改名 `PathSearchContext` 並改為 frozen（少一個 `# mojo: mutable-state`）；`synthesize_eo_pm`（L1 解析反解 V = (φ − offset)·V_π/π，取範圍內 |V| 最小分支，再以元件模型 LM 精修；範圍外 COMP-E050），`mx_eo` 模組改用它；`VirtualBackend(workers=, cache_dir=)`：T0 環境批次以 `multiprocessing`（spawn）平行，結果與 worker 數無關且位元相同，`"auto"` 只在第一批物理計算 ≥ 2 s 時開 worker；`cache_dir` 傳到 T1 的 fusion／量測 instrument 萃取與 `extract_measurement` · compiler passes, EO phase synthesis, parallel workers and channel cache
- SPEC-API-006：移除 `# mojo: mutable-state` 豁免（spec §23.5 規則 2）：`Result`、`CalibrationSet`、`SweepResult`、T1 的 `TrajectoryState`／`PauliFrame` 與萃取的 `_Simulation` 改為 frozen（後端以 `dataclasses.replace` 附上 `rerun`／`origin`；T1 每次作用產生新的軌跡狀態，Pauli frame 是軌跡的區域變數，`record=True` 時寫入 `records[i]["frame"]`）；`tools/mojo_audit.py` 不再接受 pragma；`[dev]` 加入 `playwright` 與 `pytest-benchmark`（§23.2）· no mutable-dataclass exemption; `[dev]` completed
- SPEC-API-007（spec §23.1、§24.4）：儀表板前端移到 repo 的 `web/`（wheel 以 hatch `force-include` 打包成 `qcsope/dashboard/static`，`static_dir()` 在原始碼樹中回傳 `web/`）；`cpp/` 改用 CMake + pybind11（`CMakeLists.txt`，scikit-build-core，移除 `setup.py`）；`bench-full.yml` 改名 `bench.yml`；nightly 與 ci 一樣安裝 plug-in 與 `./cpp` · repository layout and workflows per §23.1
- SPEC-API-002（spec §19.1）：`MeasurementPattern.draw(path=None)` 回傳 MBQC 圖的 SVG（量測次序 × 邏輯線、CZ 邊、X signal 依賴）並可寫檔；`PhysicalIR.to_json(path=None)` 給檔名時寫出 `*.pir.json`（取代 `to_file`）；`qs.algorithms` 由頂層匯出 · §19.1 example works line by line
- SPEC-API-001（spec §19.2、§19.3）：CLI 補齊 `compile`（寫出 `*.pir.json`）、`run`（寫出 run bundle，含 `circuit.json` 與套用 preset 後、讀回同一 device_hash 的 `device.qhdl.yaml`）、`qec`（FBQC 記憶實驗，`--decoder uf|mwpm|lookup`，`--shots 1e6` 形式，逐 shot 延遲分布取 `--detail-shots`）、`budget`（由 bundle 的電路與裝置重跑 ablation／inclusion，寫入 `noise_budget.json`）、`calibrate --mocklab`（沒有 `--mocklab` 時說明需要 CP17 的硬體 driver）；`qs.from_qasm3` 讀 OpenQASM 3 子集（`qubit`、`bit`、stdgates.inc、`measure`、`reset`、`if` 下的 z 軸旋轉 → `rz_if`），其餘拋出 `QASMUnsupported`（CIRC-E002）；`QuantumCircuit.from_ir` · all nine §19.3 subcommands and the §19.2 OpenQASM 3 subset
- SPEC-API-004（spec §21.1）：`Result.save` 寫出 §21.1 的完整 run bundle（`manifest.json`、`device.qhdl.yaml`、`realized_device.json`、`circuit.json`、`program.pir.json`、`channels/`（T1 萃取的 instrument `<hash>.npz` + `index.json`）、`events/part-0000.npz`、`results.json`、`provenance.jsonl`、`progress.json`、`log.jsonl`），每份 JSON 與每行 JSONL 都有 `schema`，NaN／inf 寫成 null；舊版無 schema 的配置由 `qcsope.results.bundle.migrate_bundle` 轉換、`Result.load` 讀取時自動遷移；所有後端（T0、T1、T3、plugin、實驗室、QEC 記憶）的 manifest 經 `qcsope.provenance.manifest.run_manifest` 補齊 §21.1 欄位（`git_commit`、`python`、`numpy`、`platform`、`seed_sequence_spawn_key`、`shots_requested`／`shots_completed`、`compile_options`、`warnings`…）並檢查齊全；`platform` 依規格改為執行平台（例如 `win_amd64`），模擬的裝置平台改記在 `device_platform`；儀表板 bundle 建立在 `Result.save` 上，Provenance 頁改由 `provenance.jsonl`（或 QEC 的近似鏈）組成；`RealizedDevice.to_json()`、`Instrument.save_npz()`、`PreparationInstrument.save_npz()` · full §21.1 run bundle
- SPEC-API-003（spec §20.2）：儀表板新增 Run 頁（電路表、MBQC 圖樣 SVG 與 fusion 網路摘要（`ir.json`，`write_run_bundle(program=...)`）、Physical IR 指令時序、光子事件時間軸（依 true_cause 上色）與各探測器點擊數）；`GET /api/runs/{id}/events?offset&limit`（分頁的欄式 EventBatch，limit ≤ 10 000，附全部事件的點擊統計）；Noise budget 頁的 what-if 滑桿（探測器效率、光源光纖耦合、暗計數率、波導損耗；`GET /api/runs/{id}/what_if` 列出滑桿，`POST /api/experiments {"run", "what_if"}` 由 bundle 的 `circuit.json` 與 `device.qhdl.yaml` 重建後端，以 `ExecutionSettings.overrides` 經物理引擎重跑並與同 seed 的基準比較，只支援 T0）；`qcsope.analysis.what_if`；`qcsope budget` 改用同一個 bundle 重建函式 · Run page, what-if sliders and the paged events API
- SPEC-QEC-006（spec §16.2、§3 P8）：`FactorReport` 新增 `p_correct_r_given_accepted`（連分數得到真實週期 r 的機率質量；a = 7 理想值 0.5）、`tvd_to_ideal`（各次執行平均的條件分布對 `ideal_distribution`）、`abstraction_level`、`tier`、`resources`（T3 為 §15 QEC 硬體資源估算）、`threshold_verdict` 與 `warnings`；`random.Random` 早已改為 `qcsope.rng` · honest Shor reporting fields
- SPEC-EXP-001（spec §17）：`noise_budget` 新增 `sensitivity`（∂metric/∂ln(param) 中央差分，2P 次模擬；效率在 +h 會超過 1 時用後向差分並標示）；`metric` 改為 `Callable[[Result], float]`（`shots=None` 時為只含精確機率的 `Result.from_probabilities`；機率型指標用 `probability_metric` 包裝）；`jitter_and_deadtime` 加入 `snspd.reset_time`／`spad.dead_time`；`fusion_failure`（固有）在 FBQC 路線以反事實計算（T1 `run_pattern(ideal_fusion=True)`：fusion 權重改為「未 erasure」機率），T0 路線則列在新的 `NoiseBudget.excluded`（不再靜默略過）；未知群組拋 ValueError · sensitivity, fusion_failure, dead time, Result metric
- SPEC-QEC-002（spec §14.4）：記憶實驗的解碼器時序改由 `decoder.hardware_latency_model()` 取得（演算法與 `c_work`），再以 `DecoderLatencyModel.on_hardware` 套上裝置 FPGA 的固定延遲、時脈與週期係數；定點迭代與 QHDL 讀出延遲已於 PR-B 完成 · decoder timing via hardware_latency_model
- SPEC-QEC-003（spec §14.2）：`lattice_error_model(eta_per_photon=...)` 接受每個 fusion（float[F]）或每個光子（float[F, 2]）的透射；`syndrome_error_model` 逐光子換算延遲線損耗（不再取平均），並以 `LatticeErrorModel.with_erasure_groups()` 把「兩個結果都抹除」的機率表示為 `photon_loss` `CorrelatedErrorGroup`（單元 = fusion，精確的重新參數化）；`device_qec_model` 對泵浦以外的共享環境過程（例如晶片溫度 OU）在 ±4σ 檢查 fusion 翻轉率，有作用時以 Gauss–Hermite 節點做平均／變異數配對，`lattice_model` 加入 `env:<過程>` 翻轉群組（`ModuleInstruments.fusion_at`／`process_env`）· per-photon delays, photon-loss groups, drift flip groups
- SPEC-QEC-004（spec §7.16、§14.6）：解碼器 backlog 佇列逐層：`LatencyStats.buffer_time_per_layer_s`（Lindley 等待在每層內對 shot 平均），自洽定點迭代改為每層向量，`lattice_model` 依 `FBQCLattice.fusion_layer()` 讓依賴光子的緩衝損耗隨所在層而定（過載時延遲與損耗在時間上相關）· per-layer backlog queue and buffering loss
- SPEC-QEC-001（spec §14.3）：`qcsope.qec.circuit.ring6_network` 以 T2 完整模擬 6-ring 資源態製備（6-cycle graph state）與 type-II fusion 網路（Bartolucci 2023 的加倍座標幾何；`ring6_frame_samples`、`ring6_tableau_samples`、`ring6_syndrome_model`）；d = 2、3 的邏輯錯誤率與 `ring6` syndrome 圖模型在 3σ 內一致，無雜訊時每個 FCC 檢查節點的實際結果奇偶為定值。電路層模擬發現 `build_fbqc_lattice(..., "ring6")` 的 primal／dual 配對（同節點的 t ↔ t+3）與 fusion 幾何不符；改為依 fusion 位置配對（`_DUAL_TO_PRIMAL`）。RHG 交叉驗證保留 · 6-ring network circuit-level cross-check; primal/dual fusion pairing fixed
- SPEC-QEC-005（spec §15）：新的 `qcsope.qec.blocks` 由明確的 6-ring fusion 圖樣建立邏輯區塊（Bombin et al. 2023 的 logical block template）：以 ring 穩定子的 GF(2) 條件推導檢查算子、logical membrane 與 correlator，並驗證距離。`cnot_block`（lattice surgery，ZZ 再 XX 合併，2d 層）、`hadamard_block`（時間方向 domain wall）、`phase_block`（輔助 patch 中的 domain wall + twist，twist 上 Y 量測，2d 層、4d³）分別給出 CNOT、H、S 的 correlator，故障距離 = d。`build_logical_error_model` 的 `h`、`s`、`cnot` 通道改為以裝置的 fusion 錯誤抽樣這些區塊並解碼，每個區塊寫入自己的 run bundle（`qec/block.json`）並列入 `derived_from` · logical H, S and CNOT from T2 simulations of explicit 6-ring logical blocks
- SPEC-ENG-006：`Result` 補齊 §13.3：`timing`（`TimingReport`：實際時間、模擬機器時間、最長 feed-forward 鏈與每條規則的延遲，FBQC／MBQC manifest 新增 `feed_forward_latency_s`、`feed_forward_latencies_s`）、`resources`（`HardwareResourceReport`；T0 路徑由 PIR 計算）、`tomography(kind)` 與 `noise_budget(method)`（後端在結果上記錄 `RunOrigin`，分析層以 `register_analysis` 登錄實作，results 不反向匯入上層）；`Result.save`／`load` 保存重要性抽樣權重 · Result timing, resources, tomography, noise budget; weights persisted
- SPEC-ENG-008：`FockEngine(max_photons=8, max_modes=64, w_min=1e-7)`（擴展模式數 m × K_eff 超限拋 SIM-E001；w_min 預設依 §8.1 改為 1e-7）；新增 `PhotonInput`（空間模式、K 維內部態、發射時間）、`MixedInput.from_photons` 與明確內部態 `internal`（光子內部態以 SVD 正交化為 K_eff 個內部模式）；`LinearOpticalNetwork.internal_phase`（輸入端每模式光譜相位，例如延遲 e^{iωτ}；輸出端相位與計數對易所以放在輸入端）；`conditional_state`（預示 POVM 後輸出模式 × 內部模式的 `DensityMatrixFock`，與截斷 Fock 狀態向量法一致）；`sample`（Binomial(n, η) 偵測、暗計數、抖動 → `EventBatch`；不同發射時間的光子拒絕抽樣而不猜點擊時間）；manifest 鍵改為 `t0_truncated_weight` · full §8.1 T0 engine interface
- SPEC-ENG-009（部分）：內插後違反 CP-TNI／TP 的 `InstrumentFamily.at` 改拋 SIM-E004（原為 ValueError）；T1 遇到非破壞性 instrument 不再誤用 SIM-E004（那不是 CP／TP 違規），改為 ValueError · SIM-E004 only for CP/TNI/TP violations
- SPEC-ENG-009：`extract_instrument(..., engine=, tomography="exact"|"sampled", shots=)`：`engine` 的 `max_photons`／`max_modes` 超限拋 SIM-E001，`w_min` 截斷雜質分支；`"sampled"` 模擬有限次數的 instrument 層析（輸入 {|0⟩,|1⟩,|+⟩,|+i⟩}^⊗n、輸出 X/Y/Z 量測、每設定 `shots` 次，次數由 T0 Born 機率抽出），以整體 instrument 最大概似重建（線性反演起點 + 稀釋 RρR，每個 outcome CP、TNI，總和 TP，不把單一 outcome 投影成 CPTP）；ApproximationStep 的 `error_bound` 加上重建與精確機率的最大總變差距離；快取鍵含層析設定 · sampled instrument tomography
- SPEC-ENG-007：`frame_inject` 的亂數改為每個 (shot, qubit, 通道) 一個 64 位元 key（`u64[n, w, 4]`），以計數器式 SplitMix64 在 kernel 內展開成每個 shot 的均勻數；NumPy 與 C++ 位元一致，conformance 向量重新產生 · counter-based u64 keys for `frame_inject`
- SPEC-ENG-002：新增 kernel `sellmeier_n`、`dilate_lossy`（SVD 酉擴張）、`fock_amplitudes`（以 `permanent_glynn` 計算 Fock 振幅）、`tableau_h`／`tableau_s`／`tableau_cz`，各附 conformance 向量；T2 `Tableau` 與 `physics.linear.dilate` 改呼叫 kernel（相位位元改為 uint64）· new §8.6 kernels with conformance vectors
- SPEC-PROV-003：T0（單 qubit、postselected CZ）、T1（MBQC）、實驗室與 plugin 的結果都帶每個邏輯操作的 provenance trace（元件、參數來源層、效應、instrument、physics → T0 → T1 近似鏈）；編譯後程式提供 `program.trace(op_index)`；`Result.load` 讀回 `provenance.jsonl` · per-op traces on every route, `program.trace`, traces survive save/load
- SPEC-PROV-004：`extract_measurement` 的 instrument 帶 `effects_included`、`params` 與 T0 → T1 `ApproximationStep`（快取也保存）· measurement instrument provenance
- SPEC-PROV-005：T1 `independence_assumption=True` 記錄在 `T1Result`、manifest（`independence_assumptions`）與 trace；plugin 架構宣告其名義靜態環境假設 · declared independence assumptions
- spec 0.2.2 §7.14 規則 1–4：`correlation_time` 於 QHDL 解析期驗證（維度不符 QHDL-E010、非正或非有限 QHDL-E006，取代先前的 PHYS-E001）；使用的預設值寫入 RunManifest 新欄位 `environment_assumptions`（所有後端）；σ = 0 時不建立 OU 也不記錄預設；桌上型晶片沿用室溫軌跡 · parse-time `correlation_time` validation, `environment_assumptions` manifest field
- SPEC-ENV-002：每次 T0／T1 執行以實際參數（runtime、注入）、名義環境與工作波長檢查每個元件的 `ValidityDomain`（`model_validity_warnings`），QHDL-W004 寫入 manifest 的 `model_validity` · run-time validity domains
- SPEC-ENV-004：空氣折射率改為完整 Ciddor 1996（水氣、CO₂、BIPM 壓縮因子），讀取 QHDL `environment.air.humidity`；633 nm、20 °C 乾空氣 1.000271800 與 NIST 計算器一致 · Ciddor with humidity
- SPEC-ENV-006：`sample_processes` 以 `Generator.spawn`（SeedSequence）衍生每個過程的串流 · SeedSequence streams

- DEF-SPEC-001（程式部分）：移除 PR #13 未經核准加入受控詞彙的 `failure_basis_choice`、`inter_edge_correlations`、`resource_state_assembly_detail`、`boundary_conditions`；失敗基底隨機化是精確建模的協定選擇（`discarded: none` 附理由）；i.i.d. 對照模型改以 `independence_assumptions` 宣告（§7.16 規則 5），`QECResult.independence_assumptions` 與 JSON 一併輸出；6-ring 組裝誤差折入製備 Pauli 記為 `inter_primitive_mode_entanglement`（更正：組裝用的 fusion 的誤差其實沒有計入，見 R2-F-05 / correction: the errors of the assembly fusions were in fact not included, see R2-F-05） · removed unapproved vocabulary terms
- DEF-ENG-012（部分）：`channels.primitives` 與 `logical.model` 不再以 `if e in PHYSICAL_EFFECTS` 靜默丟棄未定義詞彙，改為 `check_effects` 報錯；自旋 cluster 源的 `photon_loss` 改為 §27.H 的 `source_inefficiency` · no silent vocabulary filtering
- DEF-PHYS-001：解碼延遲自洽 —— 緩衝時間 Δt → 延遲損耗 → 錯誤模型 → 解碼統計 → Δt 以 pilot shot 定點迭代（`decoder_latency_fixed_point` 近似步驟），回報的 Δt 與 η 就是模擬所用的值；MWPM 成本 k(E+V)⌈log₂V⌉ + k³ 與 union-find／查表分開；佇列以 Lindley 遞迴；feed-forward 鏈（讀出 → 時間標記 → 控制器 → DAC → EO）改由 QHDL 元件讀取（`qcsope.physics.electronics`：`time_tagger`、`fpga_controller`、`realtime_decoder` 模型，`device_feedforward`），L0 電子學為瞬時；排程每個 feed-forward 跳躍至少一個時槽（因果下限）· self-consistent decoder latency and device-derived feed-forward chain
- DEF-PHYS-002：Shor `FactorReport` 分列 `p_success_given_accepted`、`accepted_fraction`（含 log10）與 `p_success_per_shot` = 接受率 × P(成功 | 接受)；條件化抽樣只記 `conditional_success`，`success` 只代表實際抽到的 shot；`iterative` 改為 5 qubit（1 個控制 qubit 每輪量測後 `reset` 重用）；MBQC 路線支援量測後的 `reset`（新光子 = 新 wire）；T3 的 `compile()` 回傳 LogicalIR，compile → run 不再拋 BACK-E003；底數選擇改用 `qcsope.rng` · honest Shor reporting, 5-qubit iterative, T3 path
- DEF-PHYS-003：bench 全部工作負載改用 `literature_2026`（不再用 ideal）；quick 模式的外推只標為 `unverified_extrapolation`（`within_budget = None`），不算達標；只有完整量測能判定預算 · bench without ideal preset or extrapolated passes
- DEF-PHYS-010.4：重要性抽樣結果的 `probabilities(include_rejected=True)` 依權重與接受率計算 · weighted probabilities
- DEF-PHYS-010.5：`sv_measure_project`（NumPy 與 C++）改為秩 1 投影語意，可處理 |1⟩⟨1| 等任意秩 1 投影，秩 ≥ 2 報錯；conformance 向量重產 · rank-1 projector semantics
- DEF-PHYS-010.6：探測器 afterpulse 也會重啟 paralyzable dead time、afterpulse 裁切到紀錄長度；SNSPD 效率溫度模型 η(ε)（`efficiency_half_temperature`、`efficiency_temperature_width`）· detector event logic and η(ε)
- SPEC-PROV-001 / SPEC-PROV-002（spec v0.2.1 §5.5、§27.H）：plugin 效應詞彙改為命名空間 `<namespace>:<term>`（`register_effects`、`ComponentPlugin.namespace`），核心詞彙不再被 plugin 擴充；自旋 cluster 源使用 §27.H 的 `spin_dephasing`、`spin_rotation_jitter`、`selection_rule_error`；未登錄的詞彙一律報錯 · namespaced plug-in vocabulary
- SPEC-EXP-002 / SPEC-EXP-003 / EDR §010.7：§18 注入依元件精度層級作用在模型真正使用的參數（`Target.levels`）；模型不含該效果的層級拋出 EXP-E001，`"*"` 也不靜默略過。`source_g2`：L1 → 再激發係數，L2 → 反解主方程式 g2(t_p) 得到脈寬（`QuantumDotSource.intrinsic_g2`）；`phase_drift` 改以相位 Δφ（rad）表示、以 ΔT = Δφ/(dφ/dT) 注入，只作用於 L2/L3；`absorption` 是波導／光纖的獨立參數 `absorption`（α = loss + absorption，效應 `material_absorption`）；`timing_offset` 也可作用於晶片波導（依群延遲 ∝ 長度）；`decoder_latency` 作用於 `realtime_decoder` 的時脈 f_clk（參考層 1 成長步、1 cluster，週期係數取自 QHDL），FPGA 解碼時為 I/O 延遲 · fidelity-aware fault injection
- 完整 bench 改在 GitHub 上每個工作負載一個 job（`bench-full.yml`）；QEC 記憶實驗分批抽樣與解碼（每批 20 000 shot），d = 5、10⁶ shot 的記憶體不再隨 shot 數成長（原本約需 46 GB）· full bench on GitHub, batched QEC sampling
- 編譯效能：feed-forward 鏈每條路線只讀一次（排程原本每個跳躍都重讀 QHDL，iterative Shor 呼叫 9 千次）、stabilizer 交換判斷改用單次 popcount；iterative Shor 編譯 53 s → 26 s，CI 的 coverage 執行不再超過 600 s 時限 · compiler speed-ups
- 單位：角度不再是無因次（`rad` 偽維度），新增 `angular_rate` 維度（旋轉台速度）· angles carry a dimension
- CI：測試 job 時限 60 分鐘（Windows py3.11 約 29 分鐘）· CI timeout

### 儀表板開箱即用 · Dashboard works out of the box

- `qcsope dashboard --demo`：先寫入 6 個示範 run（P1 H 閘 + noise budget、P2 Bell T1 + fusion 失敗率、d = 3 QEC、B1 MockLab 校正、預設實驗 E3／E5／E7、P2 裝置），每一頁都有內容 · demo runs
- 裝置資料夾預設為 `./devices`（有 QHDL 時），否則為套件旁的 `devices/`；啟動時印出 runs 與 devices 的路徑、數量與載入錯誤 · device-folder resolution and startup report
- `GET /api/status` 與頁面頂端的提示：沒有 run 或裝置時顯示搜尋的路徑與要執行的指令；`DeviceStore.status()` 記錄載入失敗的檔案 · setup banner

### CP16 — 效能、C++ kernel、Mojo 準備度與文件 · Performance, C++ kernels, Mojo readiness and docs

- Kernel 契約（spec §8.6、§23.5）：新增 `sv_apply_1q`、`sv_apply_2q`、`sv_measure_project`、`frame_cz_layer`、`frame_inject`、`uf_decode`（確定性 Delfosse–Nickerson，erasure 優先）、`lindblad_rhs`；`NUMPY_KERNELS` 明確登錄；`qcsope/kernels/SPEC.md` 列出 dtype、容差、邊界情況與後端；`engines/lindblad` 改用 `lindblad_rhs` kernel；`frame_inject` 的亂數改為 f64[n, 64w, 4] 均勻數（已記於 SPEC）· kernel contracts
- `tools/gen_conformance.py` 與 `tests/conformance/*.npz`（固定種子、語言中立的 NPZ）；AC-16.1 測試對每個（kernel、後端）比對向量 · conformance vectors
- `cpp/`（AC-16.1）：pybind11 套件 `qcsope-cpp`，實作 permanent_glynn、sv_*、frame_*、uf_decode、lindblad_rhs 共 8 個；`register_cpp_backend` 在可匯入時登錄，`QCSOPE_DISABLE_CPP=1` 停用；CI 在 Windows 與 Linux 建置並以 `QCSOPE_REQUIRE_CPP=1` 強制測試 · C++ kernels
- `tools/mojo_audit.py`（AC-16.3）：§23.5 規則 1–7 的 AST 稽核（kernel 匯入白名單、frozen/slots dataclass、繼承深度、無動態屬性、明確登錄、conformance 與 SPEC 覆蓋），CI lint job 執行；核心修正：124 個 dataclass 加上 `slots=True`、7 個可變狀態類別標註 `# mojo: mutable-state`、波片與閾值探測器改為組合（移除 `_WavePlate`、`ThresholdDetector` 基底類別 → `threshold_response`）、`cached_property` 與 `getattr` 改為明確欄位 · Mojo readiness audit
- `qcsope.bench` 與 `qcsope bench`（AC-16.2）：spec §24.6 的 10 個工作負載，quick 模式線性外推，JSON 報告 `qcsope.bench/0.1`（機器資訊、kernel 後端）；CI bench job 上傳報告 · bench
- 文件（AC-16.4）：`examples/01–12`（雙語 docstring、`QCSOPE_SMOKE=1`）、`tools/run_examples.py`（e2e job 執行）、`tools/gen_api_docs.py` → `docs/api.md`（雙語 API 參考，lint job 檢查是否最新）、README · docs
- 已知限制：C++ 版本尚未實作 `permanent_ryser`、`permanent_glynn_batch`；bench 的 quick 模式是外推值，完整模式需一整晚；尚無 Mojo 實作（只有準備度稽核）· known limitations

### CP15 — 多架構 plugin · Cross-architecture plug-ins

- 核心（不含任何架構）：`qcsope.hardware.registry.plugins`（五個 entry-point 群組、`ComponentPlugin`、`register_plugin_object`，只在邊界探索並填入明確字典）；`qcsope.physics.base.Hamiltonian` 動作（dims、h0、controls、Lindblad 算符、frame；`hermiticity_error`）；`qcsope.engines.lindblad`（么正特徵分解、d ≤ 12 的 Liouvillian 指數、較大系統的 RK4）；`qcsope.compiler.dialects`（`PIRDialect`、`DialectPIR`、`ArchitectureProgram`，內建 photonic）；`qcsope.channels.extractors`（`ProgramOutcome`）；`qcsope.backends.base.QuantumBackend` ABC（spec §12.1）、`qcsope.backends.architecture`；`VirtualBackend` 對非光子裝置委派給 plugin（T0）；`register_effects` 擴充效應詞彙 · core extension points
- `plugins/qcsope-superconducting`（AC-15.1）：transmon（Duffing、可調頻 f(Φ)、T1／Tφ）、可調耦合器、色散讀出（SNR → 指派錯誤 + 讀出期間弛豫）、控制線、磁通線；PIR 方言 `qcsope.pir.superconducting/0.1`（drag_pulse、flux_pulse、coupler_pulse、measure）；已知模型的 DRAG 校正與 CZ 校正（COMP-E072、COMP-W070）；裝置 `devices/superconducting/sc_minimal.qhdl.yaml` · superconducting plug-in
- `plugins/qcsope-trapped-ion`（AC-15.2）：離子（σz 去相位）、Paul 阱（質心模、熱態、加熱）、Raman 雷射（Lamb–Dicke η、自發散射）、螢光偵測（泊松閾值）；PIR 方言 `qcsope.pir.trapped_ion/0.1`（raman_pulse、ms_gate（每離子相位）、detect）；MS 閘由 ηΩ = δ/2、τ = 1/δ 起始並以已知模型校正 (δ, τ)，CZ 的局部基底變換併入前後旋轉段；裝置 `devices/trapped_ion/ion_minimal.qhdl.yaml` · trapped-ion plug-in
- `qcsope.testing.plugin_suite`（AC-15.5）：registered、specs、dynamics、pir（schema + 確定性）、probabilities、ideal（L0 Bell）、imperfect · conformance suite
- `tools/lint_shared_interfaces.py`（AC-15.4）：AST 檢查共用介面的公開名稱，CI lint job 執行 · lint rule
- 測試 AC-15.1–AC-15.5（`tests/architectures`）與 Lindblad 引擎（`tests/engines/test_cp15_lindblad.py`）；CI 安裝兩個 plugin，並對其執行 mypy --strict · tests and CI
- 已知限制：數值為文獻量級 [verify]；只支援 T0（精確 Lindblad），尚無 T1／QEC；超導只有 2 qubit 最近鄰耦合，離子只有質心模；載波脈衝不含運動耦合 · known limitations

### CP14 — 光源與糾纏路線比較 · Source and entangling-route comparisons

- 閘模型線性光學路線（spec §10.1 `entangling_route = postselected_cz`）：QHDL 頂層 `gate_model` 區塊（qubits：光源、預告、兩軌探測器；layers：旋轉層 `{mzi, ps}` 與 CZ 層 `{control, target, coupler, attenuator_c, attenuator_t}`）；`qcsope.compiler.linear_optics.compile_postselected` → `PostselectedProgram`（只用已知模型：旋轉 = MZI · 輸入相移器，Nelder–Mead 合成；Ralph CZ 的 bar 透射 1/3，未使用的 CZ 直通；各 CZ 的符合對角相位併入下一層；COMP-E060／E061、COMP-W060／W061／W062）；`VirtualBackend` 在有 `gate_model`、無 `fbqc` 的裝置上自動選此路線，manifest 加入 `route`、`n_cz`、`resources`、`conditioned_on` · post-selected CZ route
- 裝置 `devices/photonic/p1_postselected_cz.qhdl.yaml`（量子點）與 `p1_postselected_cz_spdc.qhdl.yaml`（兩個預告 SPDC），由 `tools/gen_p1_cz.py` 產生 · devices
- `qcsope.analysis.compare_sources`（AC-14.1）：量子點 vs SPDC 的 P(success | 接受)、每個光源埠至多一個光子時的對照（`ExecutionSettings.max_source_occupation`）、多光子差異、TVD、P(n ≥ 2)、泵浦功率掃描；`compare_routes`（AC-14.2）：postselected CZ（精確 T0）vs FBQC（`fbqc_report`，預設 M = 64）的接受率、成功率、是否預告、資源 · comparisons
- 發現：兩個串接的 postselected CZ 會洩漏（前一個 CZ 的聚束事件在下一個 CZ 回到符合子空間）；理想晶片上 Grover-2 的 P(11 | 接受) = 0.64，以 COMP-W062 與報告註記呈現 · finding
- `qcsope.physics.sources.spin_cluster`（AC-14.3，選配）：Lindner–Rudolph 自旋–光子線性 cluster（Larmor 進動 exp(−iHt)、選擇定則錯誤、角度抖動、T2* 去相位、收集效率）；`qcsope.channels.generators`：產生器插件註冊（`register_generator`、`resource_state`），內建 `qd_spin_cluster`；`fbqc.generators` 項目可用 `plugin` + `config` 取代 `primitive`，`ModuleInstruments.preparation` 呼叫插件 · spin-cluster plugin
- 引擎：`FockEngine` 把互不相連的子光路分開計算再相乘（SPDC idler → 預告探測器不再計入整體光子上限）；超過光子上限或光源佔據上限的組態計入截斷權重 · engine
- 修正：FD 模態求解器以固定起始向量呼叫 ARPACK，結果與呼叫順序、`PYTHONHASHSEED` 無關（先前最後幾位數會變）；RealBackend 對 postselected 程式回報 BACK-E003 · fixes
- 測試 AC-14.1–AC-14.3（`tests/comparison`）：理想 Bell 精確 = 1、接受率 1/9；串接 CZ 的洩漏與警告；文獻預設的資源與接受率；SPDC 的多光子差異大於量子點並隨泵浦功率增加（nightly）；路線比較（nightly）；自旋 cluster L0 保真度 = 1（n = 2–4）、各效應降低保真度、插件註冊與 `ModuleInstruments`；編譯與雜湊種子無關；區塊分解與弱耦合整體計算一致 · acceptance tests
- 已知限制：postselected 路線最多 2 qubit、2 個 CZ（裝置佈局決定）；成功不被預告，無法串接成更大的電路；FBQC 的 fusion 規劃器尚未使用插件產生的線性 cluster（插件只提供 instrument）· known limitations

### CP13 — 實驗模式與儀表板 v2 · Experiment mode and dashboard v2

- `qcsope.experiment`：`Experiment(backend)`（`VirtualBackend.experiment()`）的 `inject(component, effect, value, unit, mode)`（元件 id、型別、`"*"` 或 `"environment"`；`add`／`scale`／`set`）、`set_temperature(K, "room" | "chip" | "cryo_epsilon")`、`sweep` → `SweepResult`、`reset`、`changes()`（每個參數的前後值與來源層）、`run` → manifest `experiment` 欄位（注入、參數變更、基準裝置雜湊）· experiment API
- 19 種效應（`qcsope.experiment.EFFECTS`）對應到元件參數：角度偏差、相位漂移、耦合器分光誤差、波導損耗／吸收、光源效率、去相干、光譜失配、光子頻寬（τ = 1/(2πΔν)）、時間偏移（自由空間長度 + cΔt）、g²（→ 再激發係數）、探測器效率、暗計數、死時間、時間抖動、開關消光比、延遲線損耗、解碼延遲、振動 · effects
- 硬體：新的 `experiment` 來源層（runtime ≻ experiment ≻ calibration ≻ instance ≻ design）、`RealizedDevice.with_injections`／`without_injections`／`injections`；`known()` 丟棄注入（控制器看不到）；雜湊與 manifest 只在有注入時加入欄位 · injection layer
- 物理：環境模型加入 `vibration_amplitude`（自由空間／光纖的 `vibration_displacement` → L2 相位 2πn·d/λ）與環境注入；`ModuleInstruments` 的製備與 fusion 萃取改用裝置的名目環境（先前用空環境，低溫 ε 因而不影響 FBQC／T1）· physics fixes
- 預設實驗 E1–E8（`qcsope.experiment.presets.run_preset`）：晶片溫度 → 過程保真度、半波片角度、波導吸收、SPDC 頻寬 → 偏振純度、暗計數 → 讀出錯誤、時間偏移 → HOM（SimulatedLab）、低溫 ε → M／HOM（可選 Grover-2）、解碼延遲 → p_L；`PresetResult.trend_ok` · presets
- 儀表板 v2（spec §20.2）：Device 頁（Three.js r160 instanced 3D，自動佈局：深度 × 列 × 溫區，射線點選顯示參數與來源）、QEC（syndrome 圖、erasure／錯誤／syndrome／修正動畫、p_L vs p、解碼延遲）、Experiments（ε 與晶片溫度旋鈕 → `POST /api/experiments` 背景 job → 重算）、Calibration（MockLab 前後誤差與 z）、Provenance（各層丟棄的資訊）、Twin（twin_level、BOM、零件綁定、校正歷史、過期警告）；新 API `/api/devices…`、`/api/jobs/{id}`；`write_document_bundle`；`qcsope dashboard --devices` · dashboard v2
- 測試 AC-13.1–AC-13.5：每個效應改變目標參數且結果改變、溫度旋鈕、sweep／reset、錯誤碼；E1–E8 趨勢；Playwright（3D 點選、QEC 階段、旋鈕觸發重算、校正、provenance、twin、無文件的 run）；headless 3D frame-time 量測（2000 元件 + 50000 事件，CI 記錄數值）· acceptance tests
- 已知限制：3D 佈局由光路拓樸自動產生（QHDL 尚無幾何，CP17 加入版圖）；swiftshader 的 frame time 不代表 GPU 效能；一次只跑一個背景 job · known limitations

### CP12 — 邏輯層與有 QEC 的演算法 · Logical layer and algorithms with QEC

- `qcsope.engines.t3`：`PauliChannel`（n qubit 機率向量；組合、張量積、邊際、以 Pauli 特徵值 λ^t 做非整數時間縮放、抽樣）與批次軌跡態向量引擎 `T3Engine`（`qcsope.engines.t3.engine`；psi[S, 2, …, 2]，中途量測、`reset`、`rz_if` 逐 shot 處理；理想邏輯動作 ∘ 邏輯錯誤通道）· T3 engine
- `qcsope.logical.lowering`：降階到 {Pauli, H, S, T, CNOT, 量測}；`rz(kπ/4)` → Clifford／T，其他角度以 Ross–Selinger 合成計 T ≈ 3 log₂(1/ε)；rx／ry／u／cz／swap／ccx（7 T）／ccz／cswap 分解；`op_cost` · Clifford + T lowering
- `qcsope.logical.model`：`LogicalErrorModel`（`per_op` 的 idle／h／s／cnot／t／measure Pauli 通道、`time_per_op_s`、`derived_from`、`verdict`、`traces`、`total_resources`、`warnings`、`LogicalErrorModel.ideal()`）與 `build_logical_error_model(device, d, decoder, shots, …)`：d × d × d 與 (d+2) 記憶實驗（含解碼延遲回饋）→ primal／dual 空間切面 → X／Z／Y，時間切面 → lattice surgery（2 週期）的 ZZ／XX parity 錯誤；量測取每層失敗率；T = π/4 基底量測 instrument（排除 erasure 後重試）+ GHZ-3 qubit Pauli 錯誤 → Z 錯誤；`distill_15to1`（35 p³，接受率 1 − 15p）；每個記憶實驗寫成 run bundle（`manifest.json`、`qec/memory.json`、`provenance.jsonl`，id 由內容雜湊）· logical error model
- 資源報告 `LogicalResourceReport`：邏輯 qubit、峰值 patch（含 lattice surgery 輔助與 15-to-1 工廠）、週期、機器時間、光子（含多工）、光源（GHZ-3 產生器 × M）、fusion、資源態、T 數、magic state 數；spec 寫的是 `HardwareResourceReport`，但 QEC 層的用量是 patch·週期的統計量，因此用新的型別 · resource reports
- 後端：`VirtualBackend(tier="T3", qec=QECOptions(d=3))`（`qcsope.compiler.QECOptions`，`CompileOptions.qec`），可傳 `logical_error_model=` 直接使用；`Result.manifest`：`tier = "T3"`、`abstraction_level = "logical"`、`warnings`（高於閾值 → `QEC-W001`；d 與 d+2 不顯著 → `QEC-W002`）、`derived_from`、`resources`、`logical_error_model`；`Result.trace(i)`、`Result.trace_summary()`，run bundle 寫入 `provenance.jsonl` · T3 backend
- `qcsope.qec.experiment`：`logical_failure_samples`（保留 primal／dual 與時間切面）、共用的 `threshold_verdict` 與 `RING6_ERASURE_THRESHOLD`；泵浦漂移近似步驟改標為 T2 → T2，使 T3 的近似鏈連續 · QEC helpers
- 理想閘隔離：`qcsope.gatedefs` 的堆疊檢查遇到 `qcsope.engines.t3` 即允許（T3 是唯一允許理想閘 + 錯誤通道的層）；import 合約只忽略 `qcsope.backends.t3 -> qcsope.engines.t3.engine` 這一條邊；`qcsope.logical` 加入不得匯入理想閘的模組 · ideal isolation
- 測試 AC-12.1–AC-12.6（`tests/logical`）：每個通道追溯到存在的 run bundle、bundle 可重現；邏輯錯誤為 0 時 Shor（iterative、textbook）與 Grover-2／3 = 理想（5σ）；低於閾值（SNSPD 99.5 %）時有 QEC 的 P(r 正確) 下界高於無 QEC 每次嘗試成功率的上界（相同多工；nightly 版以 T1 實際量測）；高於閾值（97 %）時 QEC-W001，`literature_2026`（nightly）亦然；蒸餾開／關的資源報告；T3 trace 經 T0 → T1 → T2 → T3，含 fusion／GHZ-3 元件、參數來源層與 instrument 雜湊；`QCSOPE_FORBID_IDEAL=1` 下的 T3 執行 · acceptance tests
- 已知限制：H、S 的錯誤率取同一記憶實驗（未模擬晶格變形的圖樣）；lattice surgery 以時間切面失敗近似合併的 parity 錯誤；各操作與 patch 的邏輯錯誤彼此獨立；排程為依序執行（無平行）；15-to-1 工廠大小（16 patch、6 週期）是建模假設 · known limitations

### CP11 — FBQC 表面碼 · FBQC surface code

- `qcsope.engines.t2`：Aaronson–Gottesman stabilizer tableau（uint64 位元封裝，一般 Pauli 量測）與向量化 Pauli-frame 模擬器（X／Z／erasure 遮罩為 uint64[n, ⌈shots/64⌉]，Pauli 與 erasure 注入，量測回傳相對無雜訊參考的翻轉）· T2 tableau and frame simulator
- `qcsope.qec.graph`：syndrome 圖（邊界節點 = `n_nodes`、多個邏輯切面、平行邊的多重圖）；2D 未旋轉平面碼、週期 RHG 立方晶格、6-ring 網路（以 Z³ 上 ±e_i、±(e_i − e_j) 的 FCC 晶格實作，鍵滲流閾值 0.1202 對應論文的 11.98 %；這是記錄在 trace 中的模型選擇）· syndrome graphs
- `qcsope.qec.decoders`：union-find（erasure 先長滿、奇 cluster 半邊同步成長、向量化 peeling）、MWPM（Dijkstra + 每個 defect 一個邊界複本 + 自寫 blossom `qcsope.qec.blossom`，erasure 權重 0）、窮舉查表（E ≤ 16）；成長步數與 cluster 數供 FPGA 延遲模型使用 · decoders
- `qcsope.qec.errors`：fusion instrument → 每個 fusion 兩個結果的聯合分佈（OK／FLIP／ERASE）²（Pauli–erasure twirl、失敗基底隨機化、光子遺失、GHZ 製備的 Pauli 錯誤）；(2,2) Shor 編碼 fusion 對 4 個物理 fusion 精確列舉，p0 = 1/8 時重現論文的 p_enc = 0.043；`CorrelatedErrorGroup`（新增 `p_conditional` 與 `units` 延伸欄位）、`EdgeErrorModel`、`LatticeErrorModel`（按群組抽樣、宣告的 i.i.d. 對照模型）、spec 介面 `syndrome_error_model` · physics → syndrome-graph error model
- `qcsope.qec.lattice.build_fbqc_lattice(d, rounds, "ring6" | "ring6_encoded22" | "rhg")`：週期時空晶格，primal 軸向邊 ↔ dual 對角邊配對成同一個 fusion · lattices
- `qcsope.qec.experiment`：`device_qec_model`（fusion、GHZ-3 製備、多工開關樹、延遲線損耗、feed-forward 鏈、泵浦漂移的 Gauss–Hermite 節點）、`memory_experiment` → `QECResult`（p_L、每層 p_L、同層數的未編碼錯誤率、延遲統計、`backlog_ok`、sweep 與 d=3/d=5 閾值交點）、`crossing_threshold`（參數 bootstrap）、`erasure_only_threshold`、`direct_fusion_erasures` · memory experiments
- `qcsope.qec.latency`：`DecoderLatencyModel`（t_fixed + (c0 + c1·成長 + c2·cluster)/f_clk）、`FeedForwardChain`、依賴光子的緩衝 Δt → η_buffer 回饋到錯誤模型（一次固定點迭代）、backlog 檢查 · decoder latency coupling
- `qcsope.qec.circuit`：週期 RHG 叢集態的電路層模擬（tableau 完整 shot 與 frame 模擬），X 錯誤經 CZ 傳成 4 個鄰居翻轉的相關群組 · circuit-level cross-check
- `ModuleInstruments.fusion(kind, env)`：裝置有泵浦漂移（所有量子點共用的 OU 過程）時以泵浦功率網格內插；`pump_drift_std`、`pump_env`、`fusion_family` · pump-dependent fusion instruments
- `qcsope.analysis.qec_report.qec_threshold_report`：如實判定 below／above／inconclusive，對每個 noise-budget 群組（以及全部一起）做「往理想值改善比例 x」的一維掃描，回報交點 x* 或「單獨改善不足以達到閾值」，並比較相關與 i.i.d. 模型 · honest threshold report
- 文獻資料：`data/literature/bartolucci2023.yaml`（C14 11.98 %、Pauli 1.07 %、4-star、B2 p_enc）、`stace2009.yaml`（C15 0.5）、`liyanage2023.yaml`（Helios 11.5 ns／輪，延遲量級參考）· literature data
- Provenance 詞彙（spec §27.H）新增 `failure_basis_choice`、`inter_edge_correlations`、`resource_state_assembly_detail`、`boundary_conditions` · vocabulary
- import-linter 分層改為 `logical` > `qec` > `compiler`（qec 使用編譯器的模組 instrument）；`qcsope.engines.t2`、`qcsope.qec` 加入「不得匯入理想閘」合約 · layer order
- 測試 AC-11.1–AC-11.9（`tests/qec`、`tests/analysis/test_ac_11_8_qec_report.py`）：tableau 對狀態向量（n ≤ 8）與 frame 對 tableau；peeling 在 < d 個 erasure 時永不失敗、UF／MWPM 比值、blossom 對暴力 DP、MWPM 對窮舉的最小權重、單一錯誤；閾值：平面碼 0.493（C15 0.5 ± 0.02）、6-ring 12.05 %（C14 11.98 % ± 1.5 %）、RHG 24.5 %；RHG 電路層 vs syndrome 模型 < 1.5σ；同一裝置（SNSPD 99.5 %）未編碼高於閾值、(2,2) 編碼低於閾值的兩種順序；f_clk／10 使緩衝損耗與 p_L 上升且 backlog 失敗；泵浦漂移的邊 erasure 共變異數與直接抽樣一致、相關 vs i.i.d. 差異 > 3σ；`literature_2026` 報告（nightly）· acceptance tests
- 已知限制：電路層交叉驗證使用 RHG 叢集而非 6-ring 網路（6-ring 的 syndrome 圖以 FCC 抽象）；邊界為週期（環面），不是開放的平面碼邊界；6-ring 由預告、多工的 GHZ-3 組成，組裝 fusion 的錯誤併入製備 Pauli 率；泵浦漂移群組只保留「兩個結果都抹除」部分的變異；延遲係數 c0–c2 未對 Liyanage 2023 擬合 · known limitations

### CP10 — Shor-15（無 QEC）· Shor-15 without QEC

- `qcsope.algorithms.revsynth`：transformation-based synthesis（Miller, Maslov & Dueck 2003）把排列 y ↦ a·y mod N 合成為 MCT 網路；`append_mct`／`append_mcz`（≥ 3 個控制的多控制 Z 以相位多項式 cx 鏈 + rz 分解，Clifford + T 等級）· reversible synthesis
- `qcsope.algorithms.shor`：`shor_circuit` 三種變體 —— `textbook`（3 計數 + 4 工作 qubit，相干逆 QFT）、`iterative`（Kitaev 迭代相位估計，1 個控制 qubit 每輪換新光子，半古典 QFT 的相位修正以 `rz_if` 古典控制）、`compiled`（利用已知週期，`compiled_with_known_answer = True`）；`shor_postprocess`（連分數、驗證 a^r ≡ 1、gcd）；`shor_factor` 與 `FactorReport`（含 `p_success_per_shot` 與是否為條件化抽樣）；`shor_success_keys`；`grover_circuit(n, marked: int)`（spec §16.1 介面）· Shor-15 circuits and post-processing
- 中途量測與古典控制：`QuantumCircuit.rz_if(θ, q, clbit)` = Rz(θ·b)；MBQC 路線降為帶古典項的 J（`NativeOp.cond` → `PatternNode.c_terms`），feed-forward 規則在 PIR 中帶 `classical_terms`（AC-10.7）；T1 以已量得的位元調整量測角；`LogicalIR.metadata` 與 `LogicalIR.from_json`；validation 的理想分布支援分支模擬 · mid-circuit measurement and classical control
- 編譯器擴充到約 580 個邏輯閘：gflow 先以 O(E) 的 causal-flow 憑證判定（`find_causal_flow`），stabilizer tableau 快取 GF(2) 基底，編譯時間由 > 10 分鐘降到數秒；模組在時槽間重複使用，資源檢查改為每個時槽的同時使用峰值（`Schedule.peak_modules`，成本資源 `peak.*`）；fusion 等待超過最長延遲線時串接多條（光纖迴圈記憶，損耗相乘）；最短的合適延遲線已滿時改用較長的 · compiler scaling
- 節點度上限：`decompose(max_node_degree=…)` 在 CZ 過多的節點插入 J(0)·J(0)（= H·H = I）；`CompileOptions.max_node_degree="auto"` 從 4 往下試，直到 fusion 網路的串流寬度（`FusionNetwork.stream_width`）≤ `max_stream_width`（24），使完整的 iterative／textbook Shor 能在 T1 上以約 21 個同時存活的光子 qubit 模擬（約 10 秒／軌跡）· node-degree cap
- 可中斷續跑（AC-10.6）：`qcsope.backends.run_resumable`／`resume`、`qcsope resume <bundle>`；shots 分成固定區塊，區塊 c 使用 `SeedSequence(seed, spawn_key=(8, 1, c))`，進度以原子寫入 `progress.json`，`job.json` 保存重建工作所需的裝置文件、preset、電路與編譯選項，續跑時以 PIR sha256 確認程式相同；續跑結果與一次跑完位元相同；`VirtualBackend(checkpoint_every_s=600)` · resumable runs
- P2 裝置：新增 `projected_10x` 預設（**假設的**改善：波導損耗 0.05 dB/cm、QD 光纖耦合 0.98、純去相位率 /10，不是文獻值）；200 m／500 m 延遲線增為 16／32 條 · projected preset and longer memory
- T1 重要性權重改在對數域累積（`T1Result.log_weight_scale`、`log_presurvival`、`log_accepted_fraction()`，manifest `log10_accepted_fraction`）：約 2000 個 fusion 的權重乘積原本會浮點下溢為 0 · log-domain importance weights
- 儀表板：`compiled_with_known_answer` 的結果在 Results 頁顯示警示（AC-10.4）· known-answer warning
- 測試 AC-10.1–AC-10.7：六個底數 × 三個 k 的 TBS 排列與 validation 電路驗證；理想分布（r = 4 → x ∈ {0,2,4,6}，r = 2 → x ∈ {0,4}）；L0 textbook／iterative 只出現理想的四個鍵、P(r 正確) = 0.5（nightly，5σ）；postprocess 對所有 a；`literature_2026`／`projected_10x` 報告與 noise budget；續跑位元相同與 CLI；PIR 的 classical_terms；causal flow、節點度上限保持么正、rz_if 降階、tableau 快取 · acceptance tests
- 已知限制：沒有 QEC 時每個 fusion 都必須成功，即使 L0 的 shot 成功率也約 10⁻²⁸⁶，所以 Shor 的計數是「所有 fusion 成功」條件下的重要性抽樣（`FactorReport.conditioned`）；在實際機器上直接執行需要 CP11–CP12 的容錯 · known limitations: without QEC every fusion must succeed

### CP9 — Grover（無 QEC）、noise budget 與儀表板 v1 · Grover, noise budget and dashboard v1

- `qcsope.algorithms.grover`：2／3 qubit Grover（cz／ccz oracle 與 diffusion）、`theoretical_success`（sin²((2k+1)θ)，純數學）· Grover circuits
- 排程（P6）改為串流（just-in-time）：資源態在第一次使用前才產生，fusion 等待夥伴的光子也佔用延遲線（`wait_line`、`wait_transmission`），COMP-E040 依每個時槽的同時使用數判定；P2 裝置加大產生器／模組數量並新增 200 m、500 m 延遲線，使 Grover-3 可編譯 · streaming schedule
- 成本模型以 `log_success` 保存極小的成功率（文獻 Grover-3 約 10⁻²⁶⁶）；延遲線不夠長改以旗標判定 COMP-E041，不再因損耗四捨五入成 1 而誤判 · log-domain success
- T1：`condition_on_fusions=True` 的重要性抽樣只走 fusion 成功、未 erasure 的分支，每條軌跡帶權重 w = Π P(允許結果)，對任何輸入態不偏（加權 accepted_fraction、delta 方法的條件機率與有效樣本數）；Kraus 列堆疊成單次 matmul（約 2 倍快）；SIM-E005 · importance sampling and faster instruments
- `VirtualBackend(sampling="auto")`：預期接受 shot < 50 時自動改用重要性抽樣，`Result.weights` 帶權重，manifest 記錄 `sampling`、`presurvival`、`effective_samples`、`predicted_log_success`；`Result.rerun` 在其他製程實例上重跑 · automatic importance sampling
- `Result.model_uncertainty()` → `ModelUncertainty`：在 n 個製程實例上重跑得到模型不確定度區間，與 bootstrap 統計誤差分開回報（§7.17）· model-uncertainty bands
- `qcsope.analysis.fbqc`：`fbqc_report`（accepted_fraction、P(success | accepted)、TVD、資源、成本與中止預算）、`fbqc_noise_budget`（ablation；只改被模擬裝置的參數或固定環境，所有群組理想時回到理想值）、`fbqc_failure_rates`；`NoiseBudget.accepted` 與 `to_json()`；noise budget 群組補上光源多光子、可區分性、延遲線損耗、MZI 內耦合器損耗與 EO 調變器插入損耗 · FBQC report and budget
- 修正：`mx_static` 的相移器目標相位現在扣除已知模型預測的靜態相位（L2 晶片溫度造成約 0.17 rad 的系統性量測角誤差）；T1 的延遲線損耗改由被模擬的裝置計算，不再沿用編譯器模型的值 · fixes
- `qcsope.dashboard` v1：run bundle（`manifest`／`results`／`noise_budget`／`failure_rates` JSON，含 schema）、`RunStore`、FastAPI 伺服器（只綁定 127.0.0.1）、`qcsope dashboard` 指令；前端為原生 ES module + 隨附的 Plotly.js 2.35.2（basic，MIT），三頁 Results（計數 vs 理想、shot 分類、統計誤差與模型不確定度分開顯示）、Noise budget（瀑布圖與不可相加附註）、Failure rates（各基元成功率、中止原因）· dashboard v1
- 測試 AC-09.1–AC-09.6：L0 Grover-2 四個標記值成功率 1.0、Grover-3 0.9453（CI 一個、nightly 全部八個）；文獻預設報告；ablation 全理想 = 1.0 且各群組貢獻 ≥ −3σ；Playwright 煙霧測試（每頁無 console error、圖表數正確）與 API 合約測試；效能預算（Grover-2 文獻 10⁴ shots 約 70 s；Grover-3 10⁴ shots 約 40 min，nightly）；模型不確定度 · acceptance tests
- CI：test job 安裝 `[dashboard]`，新增 e2e job 執行 Playwright 煙霧測試；import-linter 分層把 `qcsope.cli` 放在 `qcsope.dashboard` 之上（`qcsope dashboard` 指令需要匯入儀表板）· CI e2e job and layer order
- 已知限制：模型不確定度目前只來自製程分布（QHDL 設計值的 `uncertainty` 欄位尚未抽樣）；Grover-3 每條軌跡約 0.2 s（最多 21 個同時存活 qubit）· known limitations

### CP8 — MBQC 編譯器與 T1 引擎 · MBQC compiler and the T1 engine

- P2 `qcsope.compiler.native`：電路 → J(α)/CZ/MZ 原生指令（ZXZ Euler，多 qubit 巨集含 ccx/ccz/cswap），`rules.yaml` 角度化簡規則 · native decomposition with YAML rewrite rules
- P3 `qcsope.compiler.pattern`：DKP 量測圖樣（適應角度 (−1)^{⊕x}θ + (⊕z)π）、Mhalla–Perdrix gflow、feed-forward 判定 · measurement patterns and gflow
- P4 `qcsope.compiler.fusion` 與 `stabilizer`：GHZ-3 資源態 + type-II fusion 網路、邊方向指派、符號 GF(2) 穩定子 tableau 推得 byproduct · fusion networks with symbolic byproducts
- `qcsope.compiler.modules`：QHDL `fbqc` 區塊（產生器、fusion、mx_static／mx_eo／mz 量測模組、開關、延遲線、feed-forward 鏈）；instrument 由 CP6 基元萃取並跨實例快取；L2 MZI 以晶片溫度網格內插 · module inventory and instruments
- `qcsope.compiler.plan`：`CostVector`、`InstrumentCostModel`、`FBQCPathGenerator`、`PathSelector`（硬限制過濾、束搜尋、Pareto front、`explain`）· cost model and path search (spec §10.6)
- `qcsope.compiler.schedule`（P6）：延遲線指派、feed-forward 規則、COMP-E021／E040／E041；`compile_mbqc`、`multiplexing="auto"` 求解 · scheduling and the multiplexing solver
- `qcsope.engines.t1`：qubit 軌跡引擎（Kraus 抽樣、純化抽樣混合態、erasure 標記、SIM-E003／E004、與態無關事件的向量化預抽樣、`condition_on_heralds` 變異數縮減、每條軌跡一個 EnvironmentSample）· the T1 trajectory engine
- `qcsope.backends.fbqc` 與 `VirtualBackend`：多 qubit 電路在 FBQC 裝置上自動走 T1；manifest 記錄多工度、預估與實際成功率、abort budget · backend integration
- `devices/photonic/p2_fbqc_small.qhdl.yaml`（由 `tools/gen_p2_fbqc.py` 產生）；QHDL schema 新增 `fbqc` 區塊；`QuantumCircuit.ccz`／`cswap` · FBQC device and schema
- 測試 AC-08.1–AC-08.9：隨機電路的 P2/P3 么正驗證與 golden 節點數（Bell 3、GHZ-3 5、Grover-2 10）；每個 COMP 錯誤碼在 MBQC 路線上的觸發；軌跡平均 = 密度矩陣；L0 Bell/GHZ 計數與理論多工成功率；文獻預設下的 accepted_fraction、保真度下界與 noise budget；feed-forward 鏈加長的單調代價；自動 M；成本模型 (a)–(f)；晶片溫度使兩個 MZI 相位誤差相關（independence_assumption 時消失）· acceptance tests
- 已知限制：成本模型的不保真度為各基元相加的保守值（文獻 Bell 預估 0.96，T1 量得 ≥ 0.99）；文獻預設的 shot 成功率約 2 × 10⁻⁵，需條件化抽樣；MBQC 路線尚不支援 reset 與中途量測 · known limitations

### CP7 — 後端、MockLab 與校正 · Backends, MockLab and calibration

- `qcsope.backends.drivers`：驅動抽象介面（加熱器、開關、波片、EO、光源調諧、延遲台、探測器、時序控制器）、`DriverSet`、`apply_control`、`apply_pir`（BACK-E004）· driver interfaces and PIR hand-off
- `SimulatedLab`：以 T0 執行器實作驅動；實驗室只執行 PIR 的時序指令，靜態控制只來自驅動呼叫；加熱器 5τ 穩定、旋轉台速度、自由計數暗計數、實驗室時鐘 · a simulated lab behind the drivers
- `MockLab`：隱藏真值（MZI 相位 offset、P_π、V_π、探測器效率與暗計數、波片偏移、Stark 係數、熱串擾、量子點耦合，另以不同 seed 抽樣製程誤差）＋相位漂移；`twin_level = "V3-mock"`；`reveal(lab)` 只給測試 · MockLab with hidden truth and drift
- `RealBackend`：只透過驅動與控制系統模型運作（load → start → trigger → stop → get_timestamps → decode）、`calibrate()`、`twin()`；import-linter 合約 `real-backend-isolation` 禁止 real 與 calibration 匯入 mocklab · the real (abstract) backend
- `VirtualBackend`：`fabrication="known"` 數位分身、`calibration=` overlay、`model` 屬性、`calibrate()`（結果只進入編譯器的模型）、可直接執行 PIR · digital twin and calibration
- `qcsope.calibration`：最小 Pearson χ² 計數擬合（協方差依 χ²/ν 放大）、`LabSession`（以模型產生量測 PIR、量測後還原控制量）、七個 §12.5 流程：`mzi_fringe`、`thermal_crosstalk`、`eo_vpi`、`source_tuning`、`hom_dip`（不對稱指數 dip）、`waveplate_offset`（Jones 模型 + 模型 PBS）、`detector_efficiency`（廣義 Klyshko，兩種波片設定 + 自由計數暗計數）；`CalibrationSet.to_overlay()`／`to_yaml()` · count fitting and the seven routines
- 物理補充：QHDL `thermal.crosstalk` 區塊（R_th，L2 起生效，可由 calibration 覆蓋）、量子點 Stark 調諧與中心頻率、自由空間延遲台與長度製程誤差、各光源到達時間進入波包、MZI 校正耦合角取代 CMT · thermal crosstalk, Stark tuning, delay stages, arrival-time wavepackets
- `devices/photonic/p1_calibration_bench.qhdl.yaml`：兩個相鄰 MZI（熱串擾）、EO 干涉儀、遠端量子點 HOM（延遲台 + Stark）· calibration bench device
- 測試 AC-07.1–AC-07.5：同一 PIR 兩後端位元相同；測試 C 在 p1_single_qubit 的 10 個 ry 電路、1e5 shots 下校正前平均 TVD 0.18／0.42、校正後最大 < 0.004；每個流程在 3σ 內回收隱藏參數（與其他未知量簡併者比較有效組合）；隱藏參數無法經 API 取得；manifest 為 V3-mock · acceptance tests
- 已知限制：MZI 兩個耦合角只能由 X = cos2a cos2b、Y = sin2a sin2b 決定到 a ↔ b 對調，且在 X + Y ≈ 1 附近條件不佳；單軌輸入的強度不受影響 · known limitation: coupler angles are fixed only up to a ↔ b and are ill-conditioned near X + Y = 1

### CP6 — 糾纏基元與通道萃取 · Entangling primitives and channel extraction

- `qcsope.engines.t0.amplitudes`：每個正交輸出項的振幅（等距擴張 [S; E]、正交雜質分支分組列舉、環境列合併）；批次 Glynn 永久式 kernel `permanent_glynn_batch` · amplitude layer and batched permanent
- `qcsope.channels.primitives`：type-II fusion、boosted fusion（Ewert–van Loock，無糾纏輔助，取代 spec 表列的 Bell 對輔助，成功率同為 3/4）、heralded Bell 對與 GHZ-3（2n 單光子，1/8、1/32）、postselected CZ（1/9）；精確 Choi／Kraus 萃取（損耗、光源效率、可區分性、門檻／PNR 讀數與暗計數），解碼表由 L0 名義裝置產生 · multi-photon primitives with exact Choi extraction
- `PreparationInstrument`、`PauliErasureModel`、`twirl_to_pauli_erasure`（回報 twirl_infidelity）、`InstrumentFamily`／`extract_instrument_family`（環境網格、Choi 多線性內插、內插誤差）· preparations, twirling, environment-conditioned families
- `qcsope.provenance.trace`：`ApproximationStep`、`ProvenanceTrace`（受控詞彙、連續近似鏈、render／to_json）；`Instrument.trace()`、`instrument_hash()`、`choi()` · provenance traces
- `devices/photonic/p1_primitives.qhdl.yaml`（由 `tools/gen_p1_primitives.py` 產生）· primitive device
- 文獻 C8、C9、C11、C12、C13 已核對原文；C12（Chen 2024 GHZ-3 保真度 0.573）模型預測 ≈ 0.90，以 `xfail(strict=True)` 標示模型限制（只含可區分性，不含晶片么正誤差與多光子雜訊）· literature checked; C12 marked as a model limitation
- L0 探測器保留 PNR 設定；`NetworkBuilder.network(open_outputs=…)` 支援不接探測器的輸出埠 · L0 detectors keep their PNR setting; open output ports
- 測試 AC-06.1–AC-06.9 · acceptance tests

### CP5 — 多光子引擎 · Multi-photon engine

- Fock 引擎支援部分可區分光子：內部態 Gram 矩陣 G = A†A（`internal_coordinates`）擴展光子向量，無損時直接用 S、有損時才擴張 · partial distinguishability via the internal Gram matrix
- `distinguishability_branches`：正交雜質模型（x = √M）把不純光子拆成私有模式分支 · orthogonal-impurity branches
- `qcsope.engines.t0.wavepacket`：指數（量子點）與高斯（SPDC）波包、偏振的解析重疊與 Gram 矩陣 · analytic wavepacket overlaps
- `VirtualBackend`：不同光源的光子自動以波包（τ_rad、頻率偏移）與不可區分性標記；同一發射共享內部態 · executor marks photons from different sources
- 測試 AC-05.1–AC-05.5：HOM、Glynn 與 Ryser 對照、獨立多項式狀態向量比對（含損耗）、延遲掃描 dip 寬度、Menssen 2017 三光子相位、Zhai 2022 遠端量子點 HOM（C5）預測、6 光子 12 模式效能 · acceptance tests incl. Menssen triad and Zhai remote-QD HOM

### CP4 — 光源與探測器 · Sources and detectors

- 量子點 L1：γ*(T)、B²(T)（super-ohmic 聲子）、頻譜擴散等效速率、M_ZPL、聲子邊帶濾波、雷射漏光；`properties()`、`hom_visibility()` · QD L1 with temperature, phonons and spectral diffusion
- 量子點 L2：脈衝激發二能階 Lindblad 主方程式，以量子迴歸定理計算 g2(0) 與不可區分性（`qd_master`）；L1 預設再激發係數 c_re = 0.42 由 L2 推得 · QD L2 master equation; the L1 re-excitation default now comes from L2
- SPDC L2：一階色散的 JSA、Schmidt 分解、純度、多模式熱分布摺積、heralded g2 · SPDC JSA, Schmidt decomposition, multimode statistics, heralded g2
- 探測器 L2：PNR POVM、SNSPD reset 恢復、SPAD 非癱瘓／癱瘓 dead time、afterpulse、抖動指數尾、SNSPD 低溫暗計數旋鈕；解析飽和曲線；記憶效應在 `VirtualBackend` 事件抽樣中跨 shot 生效 · detector memory, afterpulsing and saturation curves, active in event sampling
- 共享隨機過程：`OUProcess`、`TelegraphProcess`、`CryostatStage`；頻譜擴散、閃爍、泵浦漂移由 QHDL 建立並在 batch 之間相關 · shared OU / telegraph processes from QHDL
- `SourceEmission.internal`：光子內部態摘要（不可區分性、線寬、純度…）供 CP5 使用 · photon internal-state summary for CP5
- `data/literature/` 與 `qcsope.calibration.literature`：C1–C4、C6、C7 已核對 DOI 與原文數值 · verified literature data
- 測試 AC-04.1–AC-04.7；L2 無法重現論文激發方式的 g2，以 `xfail(strict=True)` 標示為模型限制 · acceptance tests; L2 g2 limitations marked strict xfail
- 測試與 CI 每個 xdist worker 只用一條 BLAS 執行緒（小矩陣運算原本慢 10 倍）· one BLAS thread per test worker

### CP3 — 單 qubit MVP · Single-qubit MVP

- `qcsope.compiler`：layout、MZI／波片控制合成（prepare 與 measure 模式、最低功率解、COMP-W050 近似診斷）、`compile_measurement`、Physical IR v0.1（JSON schema、PIR-E001–E005）· layout, control synthesis, measurement compilation and the PIR
- `qcsope.physics.env_model`：晶片／室溫、氣壓、旋轉台重複性的環境抽樣 · environment sampling
- `qcsope.engines.t0`：光路組裝、Fock 引擎（SIM-E001 光子上限）、探測器佔據數與點擊樣式；向量化 Glynn 永久式（約 15 倍）· network assembly, Fock engine, detection, vectorized permanent
- `qcsope.backends`：`VirtualBackend`（compile / exact / run / extract_measurement）、事件層抽樣（暗計數、jitter、多光子）、完整 run manifest · virtual backend, event sampling and manifests
- `qcsope.results`：shot 分類（accepted／aborted_herald／erased／invalid）、Wilson 區間、`Result` 存檔 bundle · shot classes, intervals and result bundles
- `qcsope.channels.extraction`：由物理模擬萃取量測 instrument（含 SHA-256 快取）· instrument extraction with cache
- `qcsope.analysis`：狀態／過程斷層掃描（線性反演 + MLE）、noise budget（ablation／inclusion）· tomography and noise budget
- 測試 AC-03.1–AC-03.8：PIR、理想比較（測試 B）、文獻預設、敏感度（測試 A）、斷層掃描、隨機 U3、事件、平台標記 · acceptance tests AC-03.1–AC-03.8
- 修正：demux 切換時間不再當作光學延遲；dn/dT = 0 時回報 COMP-E050 · fixes: demux switching time is not an optical delay; dn/dT = 0 gives COMP-E050

### CP2 — 線性光學物理 · Linear-optics physics

- `qcsope.physics.materials`：Sellmeier／極點色散資料（SiO₂、Si₃N₄、α-石英、方解石、LiNbO₃、KTP）、dn/dT、群折射率、Ciddor 空氣折射率 · dispersion data, thermo-optic coefficients, group index and Ciddor air index
- `qcsope.physics.em`：解析平板模式、1D/2D 有限差分模式求解器（TM 以調和平均達二階）、有效折射率法、耦合器超模、L0–L3 波導與定向耦合器 · analytic slab, 1D/2D FD mode solver, EIM, coupler supermodes, L0–L3 waveguide and coupler models
- `qcsope.physics.components`：熱光相移器與 R_th 串擾網路、MZI、EO 相位調變器與開關、光纖延遲與耦合、自由空間、半波片／四分之一波片（含寬頻偏振密度矩陣）、PBS · thermo-optic shifter with R_th crosstalk, MZI, EO modulator / switch, fiber, free space, wave plates (incl. broadband polarization density), PBS
- `qcsope.physics.linear`：以 SVD 建構的 Sz.-Nagy 么正擴張與存活機率 · SVD-based Sz.-Nagy dilation and survival probabilities
- 每個模型每個精度層級的 `ValidityDomain`、`effects_included()`（§27.H 受控詞彙）、QHDL-W004 · validity domains, effect lists and W004 per model and level
- `MODEL_REGISTRY`、`build_component`、`component_params`：由 `RealizedDevice` 直接建立物理模型 · build models straight from a realized device
- `PhysicsError`（PHYS-E001–E004）· physics error codes
- 範例裝置：925 nm 50:50 耦合長度 27.78 µm；810 nm 零階石英波片厚度 · example devices updated with physically derived coupler length and wave-plate thickness

### CP1 — QHDL v0.1

- `qcsope.hardware.registry`：22 種光子元件型別的 `ComponentSpec`（五層欄位、物理範圍、文獻典型範圍、模型適用範圍、中英原理、文獻、限制）· `ComponentSpec` for 22 photonic types (per-layer fields, physical / literature / validity ranges, bilingual principles, references, limitations)
- `qcsope/hardware/schema/qhdl-0.2.json`：JSON Schema（draft 2020-12）結構檢查 · structural JSON Schema
- QHDL 解析器：include（偵測循環）、templates 與 `{ref: …}`、presets 與點路徑 overrides（含萬用字元）、overlay 檔（`*.fab.yaml`、`*.instance.yaml`、`*.cal.yaml`）、§6.6 全部 18 個診斷碼 · parser with includes, templates, presets / overrides, overlay files and all 18 §6.6 diagnostic codes
- `Device` / `RealizedDevice` / `RuntimeState` / `ResolvedParam`：runtime ≻ calibration ≻ instance ≻ design 解析、`realize(seed)` 以逆 CDF 抽樣（支援相關群組）、design hash 與 device hash、`twin_level`（V1/V2/V3/V3-mock）· five-layer resolution, seeded sampling with correlation groups, hashes and twin level
- QHDL 以 YAML 1.2 數字規則讀取（`1.2e4` 為浮點數）· YAML 1.2 number rules
- 範例裝置 `devices/photonic/`：`p1_small`（含 overlay 檔，V3）、`p1_single_qubit`、`b1_polarization`（V1）· example devices
- CLI：`qcsope validate <file>` · CLI subcommand

### CP0 — 基礎建設 · Foundations

- 套件骨架 `qcsope/`（spec §23.1 的所有層級，含雙語 docstring）· package skeleton for every layer in spec §23.1, with bilingual docstrings
- `qcsope.units`：§6.2 單位文法、`parse_quantity` / `format_quantity`、QHDL-E010 · unit grammar, `parse_quantity` / `format_quantity`, QHDL-E010
- `qcsope.rng`：由單一 `SeedSequence` 衍生的可序列化亂數串流 · serializable random streams derived from one `SeedSequence`
- `qcsope.kernels.registry`：numpy / cpp / mojo 明確字典註冊表與 `SPEC.md` · explicit-dict kernel registry and `SPEC.md`
- `qcsope.errors`：附錯誤碼與修正建議的雙語例外 · bilingual exceptions with codes and hints
- `pyproject.toml [tool.importlinter]`：§23.4 三個架構合約（放在 TOML 以確保 Windows 以 UTF-8 讀取）· the three §23.4 architecture contracts (in TOML so Windows reads them as UTF-8)
- GitHub Actions：`ci.yml`（Windows + Linux × Python 3.11 / 3.12）與 `nightly.yml` · CI and nightly workflows
