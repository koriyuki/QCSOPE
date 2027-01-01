# Bug 清單（第三輪）· Bug List, Round 3

**[中]** 2027-01-01 專查**模組之間的接線**。做法是把每個參數分別由裝置設計、單次執行的覆寫與故障注入三條路徑給入，比較每個模組看到的物理是否一致，再檢查存檔、續跑與重跑類分析是否保留原本的條件。編號前綴 R3 在測試與 commit 中使用。
**[EN]** Compiled on 2027-01-01, on the **wiring between modules**. Every parameter was given in three ways (device design, per-run override, injected fault) and the physics seen by each module was compared; saving, resuming and the analyses that run again were checked for the conditions of the run. Tests and commits use the prefix R3.

## 共同根因 · Root causes

1. **覆寫以參數傳遞 · overrides passed by hand.** 覆寫與精度層級原本逐層傳給每個函式，任何直接讀裝置的模組都會漏掉。現在 `RealizedDevice.with_run_overrides` 在執行入口把它們寫入實體，之後的模組只讀實體 / overrides and fidelity levels were handed from function to function, so any module that read the device directly missed them. They now go into the instance at the entry of a run, and the modules read the instance only. (R3-01, 02, 09–13, 19)
2. **模組各自萃取 · modules extracted in isolation.** fusion 與產生器模組沒有使用量測模組已有的熱串擾、補償與固定環境 / fusion and generator modules lacked the crosstalk, trims and fixed environment that measurement modules had. (R3-03, 04, 06–08)
3. **重跑時只剩裝置與 seed · re-runs knew only the device and the seed.** 存檔與 `Result` 沒有記下執行條件 / neither bundles nor `Result` kept the conditions of the run. (R3-14–18, 20)

## 統計 · Summary

| High | Medium | Low | 合計 Total |
|---:|---:|---:|---:|
| 7 | 10 | 4 | 21 |

狀態 Status: fixed 21

## 索引 · Index

| 編號 ID | 嚴重度 | 問題 | 狀態 Status |
|---|---|---|---|
| R3-01 | High | 單次執行的參數覆寫沒有進入隨機環境過程（光譜擴散、Stark 殘差、閃爍、低溫台、旋轉台） | fixed |
| R3-02 | High | FBQC 模組的延遲線、開關、時序與 QEC 輸入漏掉部分覆寫，並永遠用名目環境 | fixed |
| R3-03 | High | 熱串擾沒有傳到 fusion 與產生器模組 | fixed |
| R3-04 | High | fusion 模組相移器已校正的偏移沒有被補償 | fixed |
| R3-16 | High | 由 bundle 重跑的 what-if 與 `qcsope budget` 分析的是另一個裝置 | fixed |
| R3-17 | High | `Result.noise_budget()` 與 `tomography()` 不使用該次執行的設定 | fixed |
| R3-18 | High | `model_uncertainty` 的每個取樣裝置都沒有注入的故障，也沒有 `with_realized` 給的校正 | fixed |
| R3-05 | Medium | 時間標記器的 `jitter_rms` 與 `resolution` 沒有任何程式讀取 | fixed |
| R3-06 | Medium | 以相位指令驅動的加熱器不產生熱串擾 | fixed |
| R3-07 | Medium | 固定環境沒有傳到 T1 的模組 instrument | fixed |
| R3-08 | Medium | 光學桌零件的溫度別名沒有傳到模組的環境過程 | fixed |
| R3-09 | Medium | T0 的 `exact()`、`physics()` 忽略 `settings.environment` | fixed |
| R3-10 | Medium | `extract_measurement` 沒有熱串擾，覆寫也不檢查 | fixed |
| R3-12 | Medium | 實驗室模擬的暗計數不含隱藏漂移 | fixed |
| R3-13 | Medium | noise budget 的群組漏掉部分成因，理想環境取自未理想化的裝置 | fixed |
| R3-14 | Medium | FBQC 的 noise budget 與報告不使用 `calibrate()` 後的控制模型 | fixed |
| R3-19 | Medium | T0 的光路以編譯時的波長計算，不是光源實際的波長 | fixed |
| R3-11 | Low | manifest 的適用範圍檢查與 provenance trace 用的是覆寫前的參數 | fixed |
| R3-15 | Low | `resume()` 忽略 worker 數與快取目錄 | fixed |
| R3-20 | Low | 以 `with_realized` 換成另一個裝置後存檔，bundle 的裝置文件與 manifest 不符 | fixed |
| R3-21 | Low | `qd_spin_cluster` 產生器與實驗室暗計數固定用 925 nm | fixed |

## 已知限制 · Known limits

- 編譯器不會事先補償已知的熱串擾，只補償靜態相位 / the compiler compensates static phases, not known thermal crosstalk in advance.
- QEC 模型沒有資源態製備的環境漂移，以平均值計算 / the QEC model uses the average of the preparation under environmental drift.
- FBQC 不使用探測器的 `reset_time`、時間抖動與開關的 `extinction_ratio`；目前的時序中兩次偵測的間隔遠大於重置時間 / FBQC does not use the detectors' `reset_time` and jitter or the switches' `extinction_ratio`.

## 詳細內容 · Details

### R3-01  單次執行的參數覆寫沒有進入隨機環境過程（光譜擴散、Stark 殘差、閃爍、低溫台、旋轉台）

**[EN]** Per-run overrides never reached the random environment processes

- Status: fixed
- Severity: High
- Location: hardware/device.py, engines/t0/network.py, backends/executor.py
- 重現 Reproduce: `ExecutionSettings(overrides={"qd0": {"stark_tuning_residual": 2e8}})` 抽出的環境樣本與沒有覆寫時相同；同一個值寫在裝置設計裡則會改變 / the drawn environment samples equal those without the override, while the same value in the device design changes them
- 修正 Fix: 覆寫改由 `RealizedDevice.with_run_overrides` 寫入實體，每個執行入口只做一次 / the overrides are written into the instance once, at every entry of a run

### R3-02  FBQC 模組的延遲線、開關、時序與 QEC 輸入漏掉部分覆寫，並永遠用名目環境

**[EN]** FBQC delay lines, switches, timing and QEC inputs missed part of the overrides and always used the nominal environment

- Status: fixed
- Severity: High
- Location: compiler/modules.py, qec/experiment.py
- 重現 Reproduce: 覆寫 `dl_1m.absorption` 或 `dl_1m.length`，透射率與庫存長度都不變 / overriding `dl_1m.absorption` or `dl_1m.length` changes neither transmission nor inventory
- 修正 Fix: `ModuleInstruments` 全部讀同一個含覆寫的實體 / `ModuleInstruments` reads one instance that includes the overrides

### R3-03  熱串擾沒有傳到 fusion 與產生器模組

**[EN]** Thermal crosstalk never reached fusion and generator modules

- Status: fixed
- Severity: High
- Location: compiler/modules.py
- 重現 Reproduce: 宣告 `mxt0_mzi.internal_phase` 加熱 `bf_ps2`（800 K/W）：boosted fusion 的品質仍是 0.980，應為 0.962 / the boosted fusion quality stays 0.980 where 0.962 is expected
- 修正 Fix: 萃取前加入其他模組加熱器的溫升 / the heat of the other modules' heaters is added before the extraction

### R3-04  fusion 模組相移器已校正的偏移沒有被補償

**[EN]** Calibrated offsets of fusion-module shifters were never compensated

- Status: fixed
- Severity: High
- Location: compiler/modules.py, channels/primitives.py
- 重現 Reproduce: `bf_ps*` 有已知偏移時，boosted fusion 品質由 0.980 降到 0.850，雖然控制系統知道該偏移 / the quality drops from 0.980 to 0.850 although the control system knows the offsets
- 修正 Fix: 以控制模型的靜態相位修正設定值 / the set-points are corrected by the static phase of the control model

### R3-05  時間標記器的 `jitter_rms` 與 `resolution` 沒有任何程式讀取

**[EN]** Nothing read the time tagger's `jitter_rms` and `resolution`

- Status: fixed
- Severity: Medium
- Location: physics/electronics.py, backends/executor.py, compiler, calibration
- 重現 Reproduce: 把 `tagger0.jitter_rms` 設為 1 ns，時間戳與偵測視窗都不變 / with `tagger0.jitter_rms` = 1 ns neither time stamps nor windows change
- 修正 Fix: 時間戳加上標記器的抖動與時間格，偵測視窗涵蓋 ±5σ 的合計抖動 / time stamps get the tagger's jitter and bins, and the windows cover ±5σ of the combined jitter

### R3-06  以相位指令驅動的加熱器不產生熱串擾

**[EN]** Heaters driven by a phase command produced no crosstalk

- Status: fixed
- Severity: Medium
- Location: physics/env_model.py, physics/components/phase_shifter.py
- 重現 Reproduce: 設定 `mzi_q0.internal_phase.target`：鄰居溫升為 0 / the neighbour's temperature rise is 0
- 修正 Fix: 相位與串擾共用同一個 `drive_power` / the phase and the crosstalk share one `drive_power`

### R3-07  固定環境沒有傳到 T1 的模組 instrument

**[EN]** A fixed environment never reached the module instruments of T1

- Status: fixed
- Severity: Medium
- Location: backends/longrun.py, compiler/modules.py
- 重現 Reproduce: `ExecutionSettings(environment=…)` 下模組仍在名目溫度萃取 / the modules were still extracted at the nominal temperature
- 修正 Fix: `ModuleInstruments(environment=…)`；每個工作行程也一樣 / the same in every worker process

### R3-08  光學桌零件的溫度別名沒有傳到模組的環境過程

**[EN]** The temperature alias of tabletop parts was lost in the modules' environment processes

- Status: fixed
- Severity: Medium
- Location: compiler/modules.py
- 重現 Reproduce: 桌上型零件的溫度漂移不改變量測模組 / the drift of a tabletop part does not change the measurement module
- 修正 Fix: 依別名更新樣本 / samples follow the aliases

### R3-09  T0 的 `exact()`、`physics()` 忽略 `settings.environment`

**[EN]** `exact()` and `physics()` at T0 ignored `settings.environment`

- Status: fixed
- Severity: Medium
- Location: backends/virtual.py
- 重現 Reproduce: 給定 45 °C 的環境，結果與 25 °C 相同 / an environment at 45 °C gives the result of 25 °C
- 修正 Fix: 依序取 `env`、`settings.environment`、設定點 / `env`, then `settings.environment`, then the set-points

### R3-10  `extract_measurement` 沒有熱串擾，覆寫也不檢查

**[EN]** `extract_measurement` left out the crosstalk and did not check its overrides

- Status: fixed
- Severity: Medium
- Location: backends/virtual.py
- 重現 Reproduce: 相移器互熱 800 K/W 時 P(1) = 0.118，`exact()` 為 0.030 / P(1) = 0.118 against 0.030 from `exact()`
- 修正 Fix: 與 `run()` 使用相同條件 / the conditions of `run()`

### R3-11  manifest 的適用範圍檢查與 provenance trace 用的是覆寫前的參數

**[EN]** The validity check and the provenance traces used the parameters before the overrides

- Status: fixed
- Severity: Low
- Location: backends/virtual.py, backends/t3.py, backends/architecture.py
- 重現 Reproduce: 覆寫成超出範圍的值時沒有 QHDL-W004 / no QHDL-W004 for an override outside the model's range
- 修正 Fix: 改用執行時的實體 / they use the instance of the run

### R3-12  實驗室模擬的暗計數不含隱藏漂移

**[EN]** Dark counts of the simulated lab left out the hidden drift

- Status: fixed
- Severity: Medium
- Location: backends/lab.py
- 重現 Reproduce: 漂移改變 `dark_count_rate` 時，觸發的 shot 會變而自由計數不變 / triggered shots follow the drift, free-running counts do not
- 修正 Fix: 兩者在同一個實驗室時間使用同一個實體 / both use one instance at lab time

### R3-13  noise budget 的群組漏掉部分成因，理想環境取自未理想化的裝置

**[EN]** Noise-budget groups missed causes, and the ideal environment was that of the device before idealization

- Status: fixed
- Severity: Medium
- Location: analysis/noise_budget.py
- 重現 Reproduce: `distinguishability` 理想化後仍保留 `stark_tuning_residual`；吸收損耗、標記器抖動與閃爍不屬於任何群組 / idealizing `distinguishability` keeps `stark_tuning_residual`; absorption, tagger jitter and blinking belong to no group
- 修正 Fix: 補上規則，固定環境由理想化後的裝置取得 / rules added; the set-points come from the idealized device

### R3-14  FBQC 的 noise budget 與報告不使用 `calibrate()` 後的控制模型

**[EN]** The FBQC noise budget and reports ignored the control model after `calibrate()`

- Status: fixed
- Severity: Medium
- Location: analysis/fbqc.py, analysis/qec_report.py
- 重現 Reproduce: 校正後 budget 的完整值仍是未校正的結果 / after a calibration the budget's full value is still the uncalibrated one
- 修正 Fix: 傳入 `backend.model`；報告函式可給 `known` / `backend.model` is passed; the report functions take `known`

### R3-15  `resume()` 忽略 worker 數與快取目錄

**[EN]** `resume()` ignored the number of workers and the cache directory

- Status: fixed
- Severity: Low
- Location: backends/longrun.py
- 重現 Reproduce: `resume(bundle)` 無法指定，只能用預設值 / only the defaults were possible
- 修正 Fix: 新增 `workers` 與 `cache_dir` 參數 / new arguments `workers` and `cache_dir`

### R3-16  由 bundle 重跑的 what-if 與 `qcsope budget` 分析的是另一個裝置

**[EN]** What-if and `qcsope budget` on a bundle analysed another device

- Status: fixed
- Severity: High
- Location: analysis/what_if.py, backends/virtual.py
- 重現 Reproduce: 以 `system_efficiency` 覆寫 0.5 執行並存檔：what-if 的基準為 0.449，實際是 0.242；`fabrication="known"`、注入、校正與固定環境也都遺失 / a saved run with `system_efficiency` overridden to 0.5: the what-if baseline is 0.449, the run had 0.242; `fabrication="known"`, faults, calibration and a fixed environment were lost too
- 修正 Fix: manifest 記下換過的實體、控制模型與執行選項；沒有記錄的舊 bundle 會被拒絕，不再默默算錯 / the manifest records a replaced instance, the control model and the options; an old bundle without them is refused instead of analysed wrongly

### R3-17  `Result.noise_budget()` 與 `tomography()` 不使用該次執行的設定

**[EN]** `Result.noise_budget()` and `tomography()` dropped the settings of the run

- Status: fixed
- Severity: High
- Location: results/result.py, backends/virtual.py
- 重現 Reproduce: 同上，`noise_budget().total` 是沒有覆寫的值 / `noise_budget().total` is the value without the overrides
- 修正 Fix: `RunOrigin.rerun_backend` 帶有該次執行的設定 / `RunOrigin.rerun_backend` has the settings of the run built in

### R3-18  `model_uncertainty` 的每個取樣裝置都沒有注入的故障，也沒有 `with_realized` 給的校正

**[EN]** The instances of `model_uncertainty` lost injected faults and the calibration given through `with_realized`

- Status: fixed
- Severity: High
- Location: backends/virtual.py, hardware/device.py
- 重現 Reproduce: 注入 `system_efficiency` = 0.4 後，取樣實體的值是 0.95 / after injecting 0.4 the sampled instances have 0.95
- 修正 Fix: 只重抽製程變異，其餘保留 / only the fabrication is drawn again

### R3-19  T0 的光路以編譯時的波長計算，不是光源實際的波長

**[EN]** The optics of T0 worked at the wavelength known at compile time, not at the source's

- Status: fixed
- Severity: Medium
- Location: backends/executor.py
- 重現 Reproduce: 單次執行把波長改為 935 nm，單色模式的分束比不變；T1 會變 / overriding the wavelength to 935 nm leaves the splitting unchanged, while T1 follows
- 修正 Fix: 以觸發的光源實際波長計算，控制量仍由編譯器所知的波長決定 / the optics use the actual wavelength; the controls still follow the one the compiler knew

### R3-20  以 `with_realized` 換成另一個裝置後存檔，bundle 的裝置文件與 manifest 不符

**[EN]** After `with_realized` with another device, the saved device document did not match the manifest

- Status: fixed
- Severity: Low
- Location: results/bundle.py
- 重現 Reproduce: `load_bundle_run` 回報雜湊不符 / `load_bundle_run` reports a hash mismatch
- 修正 Fix: 存入實際模擬的裝置 / the simulated device is saved

### R3-21  `qd_spin_cluster` 產生器與實驗室暗計數固定用 925 nm

**[EN]** The `qd_spin_cluster` generator and the lab's dark counts were fixed to 925 nm

- Status: fixed
- Severity: Low
- Location: channels/generators.py, backends/lab.py
- 重現 Reproduce: 光源不是 925 nm 時元件仍以 925 nm 求值 / parts were evaluated at 925 nm for any source
- 修正 Fix: 改用光源波長 / the wavelength of the source
