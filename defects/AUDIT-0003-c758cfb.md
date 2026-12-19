# Spec 與工程缺失書全量複檢報告：`AUDIT-0003-c758cfb`

- **稽核對象**：`main` @ `c758cfbee7315b95fb158f7ff31a9576351da60c`（PR #60 合併後，涵蓋 PR #43–#60 共 18 個 PR，222 檔變更、+13,523 / -1,331 行）
- **最高準則**：`spec.md` `v0.2.6`（經逐筆核對 `git log 55e9895..HEAD -- spec.md`：PR #13 私改已於 #21 還原，其餘變更皆屬經專案擁有者獨立合併之版本化 Spec PR #22 `v0.2.1`、#26 `v0.2.2`、#31 `v0.2.3`、#46 `v0.2.4`、#57 `v0.2.5`、#59 `v0.2.6`，**零未授權私改**）
- **對照基線**：
  1. 工程缺失書 `QCSOPE-EDR-2026-001`（33 項 `DEF-*` + Ch.4.1 15 處死碼 + Ch.4.2 4 附帶條件 + Ch.6 7 道總驗收閘門）
  2. 前次監督報告 [`AUDIT-0002-bfd29a5.md`](AUDIT-0002-bfd29a5.md)（46 項未結規格缺失）與 [`AUDIT-0001-523e156.md`](AUDIT-0001-523e156.md)（41 項初始缺失）
- **Checkpoint 範圍**：CP0–CP16（CP17–CP19 `qcsope/integration` 依 §25 排除）
- **稽核日期**：2026-12-19 (UTC)

---

## 一、總覽與「變好了多少」量化評估

### 1.1 跨三版演進對照（`523e156` → `bfd29a5` → `c758cfb`）

| 關鍵指標 | `AUDIT-0001` (`523e156`) | `AUDIT-0002` (`bfd29a5`) | `AUDIT-0003` (`c758cfb`) | 變化趨勢 |
|---|---:|---:|---:|---|
| **Critical 缺失數** | 1（未含 EDR 深化） | **5** | **1** | **-80%**（原 5 項 Critical 全數攻破，僅餘 1 項新接縫 Bug） |
| **High 缺失數** | 21 | **21** | **16** | **-24%**（原 21 項 High 關閉 5 項、降級 9 項） |
| **Medium / Low 缺失數** | 14 / 5 | 16 / 4 | 22 / 5 | 多數由 High/Critical 大幅改善後降級而來 |
| **總未結規格缺失數** | 41 | 46 | **44**（31 殘留 + 13 新引入） | 結構性紅線大幅收斂 |
| **EDR 33 項 `DEF-*`（完全解 / 部分解 / 未動）** | — | 4 / 25 / **4** | **5 / 28 / 0** | **首度達成 0 項未動**（4 大硬骨頭全數打穿） |
| **EDR Ch.4.1 非合法死碼（14 處：解 / 部分 / 未解）** | — | 3 / 3 / **8** | **7 / 5 / 2** | 純死碼從 8 處驟降至僅剩 2 處 |
| **EDR Ch.4.2 `"experiment"` 層 4 條件通過數** | 0 / 4 | 1 / 4 | **4 / 4（100%）** | **全部達標** |
| **EDR Ch.6 總驗收閘門通過數（7 道）** | 0 / 7 | 2 / 7 | **3 / 7**（其餘 4 道皆僅差收尾項） | 推進 Gate 3；剩 Gate 2/4/6/7 尾項 |
| **`AUDIT-0001` 41 項結案數** | 0 / 41 | 21 / 41 | **26 / 41（63%）** | 其餘 15 項皆部分改善、0 項未動 |
| **`AUDIT-0002` 46 項結案數** | — | 0 / 46 | **15 / 46（33%）** | 另有 20 項大幅收斂、11 項未動 |

### 1.2 實質改善亮點（從「補介面」躍升到「真物理與真引擎」）

與 PR #22–#42 偏重表層清單修補不同，PR #43–#60 真正啃下了工程缺失書裡最硬的架構與物理難關：
1. **C++ 後端脫離死碼**：16/16 kernel 全數實作於 `cpp/src/kernels.cpp`，`kernel(name)` + `QCSOPE_REQUIRE_CPP=1` 進入 CI，**11/16 kernel（含 T0 permanent/fock_amplitudes、Sellmeier、Sz.-Nagy、Tableau、Lindblad）已實質接入生產路徑**（從 0% 躍升至 69%）。
2. **T1 引擎核心重寫**：支援 1→1 / 2→2 非破壞性 instrument（含 `dr_rotate`、`cz_postselected`）、改為 1D `psi` + `PauliFrame`、修復 `_purif` GC 位址汙染、移除未登錄 `SIM-E005`、實作環境感知 herald 抽樣與熱串擾接線。
3. **物理真實性大幅躍升**：Grice 2011 四光子 + Bell 對輔助 `fusion_II_boosted`、真實中點交叉驗證 `interpolation_error`、預設磁碟快取 `~/.qcsope/cache/channels/`、T0 多頻譜傳播與 E1/E4/E7/E8 全面走模擬引擎、2D FD 耦合器 L3、QD 三能階雙激子 + 遠端 `σ_tune`、SPDC BBO + `GaussianWavepacket`、誠實 `twin_level`（檔案覆寫封頂 `V2`）、`first_order_response()` 接線、AC-11.9 真跑 `T1Engine`、pump-drift 跨層延遲自洽、0 處 `default_rng`（P7 100% 達標）。
4. **跨架構 Plug-in 與編譯器全面升級**：超導與離子阱兩套 plugin 7/7 項目**100% 過關**；補齊頂層 `compile()`、多重 fusion 重試、`COMP-E030` 偵測器上限、`if_bit`/`ClassicalCondition`、P2 `MX` + Solovay–Kitaev `{Clifford+T}`、DKP `signal_shift`、P5 `ControlProgram`、`TimingController` ABC 還原、`SimulatedLab.load_feedforward`、§19.1 旗艦範例（v0.2.6）可原樣執行、`QCSOPE_FORBID_IDEAL=1` 覆蓋全套測試。

### 1.3 為何仍尚未「全部處理完」？三大殘留類型

1. **11 項 `AUDIT-0002` 缺失完全未動**：最醒目者包含 `tools/mojo_audit.py`（0 行修改）、`SPEC-PROV-003`（`ProvenanceSummary` / `effects_excluded` / `render()` / T2 bundle）、`SPEC-ENV-002`（`ParameterUncertainty` 0 實例化、5/23 空 `ValidityDomain.ranges`、Real/T3/QEC 漏接）、`SPEC-QEC-001/003/004/005`（`d=3` 含噪 Tableau、`LatticeErrorModel.sample()` 走 `FrameSimulator`、隨機 Lindley 佇列、邏輯 `measure`/`idle`/`t`/`HardwareResourceReport`）、`SPEC-API-003/004/005`（T1 what-if、QEC 成長動畫、Provenance shot 選擇、`run_resumable` 與 `logical._save_bundle` 統一）。
2. **13 項 PR #43–#60 新引入的接縫 Bug／退化**：最嚴重者包含 `MockLab` 隱藏校正真值洩漏至未校正 `RealBackend` FBQC（Critical）、`_ghz3` 基準測試誤命中新預設磁碟快取卻自稱未快取、`LogicalProgram.clifford_t` 在執行期被丟棄、T3 `Result.resources` 欄位錯配靜默歸零 8/9 欄位、`VirtualBackend.compile()` 繞過新頂層 `compile()`。
3. **極少數最後一哩收尾項**：全測試套件只剩唯一 1 個 `xfail`（`C12` `Chen2024` 仍跑在 `_rd("ideal")`）、只剩 1 個未登錄碼（`COMP-I080`）、`git tag` 仍為 0 個（`tools/tag_checkpoints.sh` 未執行且指向舊預審 commit）。

---

## 二、PR #43–#60 新引入之規格牴觸與退化缺失（13 項）

### `SPEC-ENG-019` [Critical] `SimulatedLab._fbqc_events()` 將 MockLab 隱藏校正真值洩漏至未校正 `RealBackend` FBQC 執行
- **違反規格**：`spec.md` §12.4（MockLab 隱藏偏差不得洩漏至未校正控制系統）、AC-07.4（RealBackend 隔離）。
- **程式碼證據**：
  - `qcsope/backends/lab.py:251`：`_fbqc_events()` 呼叫 `mi = ModuleInstruments(self._rd, known=self._rd.known(), overrides=overrides)`，且忽略驅動層寫入的控制設定。
  - `qcsope/backends/mocklab.py:117` 將 MockLab 隱藏的儀器校正偏移存入 `self._rd._calibration`，而 `qcsope/hardware/device.py:551–573` 的 `RealizedDevice.known()` 會保留 `_calibration`。
  - 導致未經校正的 `RealBackend(dev, MockLab(dev).drivers).run(mbqc_prog)` 暗中讀取並套用 MockLab 的隱藏真值合成 MZI/EO 控制參數。

### `SPEC-ENG-020` [High] `RealBackend` FBQC 解碼將所有 `aborted_herald` 誤歸類為 `erased`
- **違反規格**：`spec.md` §13.2（shot 分類必須如實區分 `aborted_herald` 與 `erased`）。
- **程式碼證據**：`qcsope/compiler/mbqc.py:415` 產生之 `MBQCProgram` PIR 具有 `heralds=()`，且 `qcsope/backends/lab.py:283–295` 對中止 shot 不發送點擊事件；`qcsope/results/decode.py:217–225`（`decode_frame()`）因此維持 `herald_ok=True`，把所有資源態／fusion 多工失敗的 `aborted_herald` 全數錯算為 `erased`（`aborted_herald == 0` 恆成立），與 `VirtualBackend` 矛盾。

### `SPEC-API-016` [High] `_ghz3` 效能基準靜默命中新預設磁碟快取卻虛報 `"not disk-cached"`
- **違反規格**：`spec.md` §24.6（GHZ-3 通道萃取冷啟動預算）、§3 P8（如實回報）。
- **程式碼證據**：PR #49 將 `extract_preparation(..., cache_dir=None)` 改為預設啟用 `~/.qcsope/cache/channels/`（需傳 `cache_dir=False` 才關閉），但 `qcsope/bench.py:171–172` 仍呼叫 `extract_preparation(rd, "ghz3_heralded")` 未傳 `cache_dir=False`，導致重複執行實測的只是毫秒級磁碟載入，卻仍標記 `"p1_primitives literature_2026; not disk-cached"`。

### `SPEC-QEC-011` [High] `LogicalProgram.clifford_t` 在 T3 執行期被丟棄，且 `LogicalProgram` 缺 `.trace()` 與 `rerun`
- **違反規格**：`spec.md` §9.5 L1327 (`program.trace(op_index)`)、§10.1、§10.3、§15、§3 P8。
- **程式碼證據**：
  - `qcsope/compiler/logical_route.py:82` 以 Solovay–Kitaev 合成 `program.clifford_t`，但 `qcsope/backends/virtual.py:674` 執行 `self._run_t3(program.ir, shots, seed, program.qec)` 直接丟棄 `program.clifford_t`，改由 `qcsope/backends/t3.py:89` → `qcsope/logical/lowering.py:140` 以解析公式 `3 log2(1/ε)` 重算 T 數，導致 `prog.summary()["t_count"]` 與 `res.manifest["resources"]["t_count"]` 互相矛盾。
  - `LogicalProgram`（`logical_route.py:28–57`）未實作 `.trace(op_index)`，且 `virtual.py:664–674` 未附加 `rerun` 使 `Result.model_uncertainty()` 報錯。

### `SPEC-ENG-021` [High] T3 `Result.resources` 因 `LogicalResourceReport` / `HardwareResourceReport` 欄位錯配靜默歸零 8/9 欄位
- **違反規格**：`spec.md` §13.3 L1917、§15 L2050。
- **程式碼證據**：`qcsope/backends/t3.py:92, 109` 將 `LogicalResourceReport.to_json()`（`photons`, `fusions`, `resource_states`, `machine_time_s`, `t_count` 等）寫入 `manifest["resources"]`，但 `qcsope/results/result.py:268–288, 645–664` 盲目拆包至 `qcsope.compiler.fusion.HardwareResourceReport`，靜默丟失除 `sources` 外所有邏輯資源欄位並回傳 8/9 欄位全 0。

### `SPEC-EXP-006` [High] T3/Plugin 仍丟棄 `ExecutionSettings`、重要性抽樣 bootstrap 失真、`qcsope budget` 忽略 `compile_options` 崩潰
- **違反規格**：`spec.md` §13.3、§17、§19.1、§19.3、§3 P8。
- **程式碼證據**：
  1. `qcsope/backends/virtual.py:662–682, 693` 對 `self.architecture != "photonic"`、`LogicalProgram`、`self.tier == "T3"` 皆未傳遞 `settings`（與原 `SPEC-EXP-004` 同類靜默失效）。
  2. `qcsope/analysis/noise_budget.py:333–343`（`_evaluate()`）對 `sampling="fusions"` 低接受率結果（如 §19.1 `1.07e-5`）直接對 `probabilities(include_rejected=True)` 做 `rng.multinomial(shots, p)`，導致 bootstrap 標準誤嚴重失真。
  3. `qcsope/analysis/what_if.py:87–118`（`load_bundle_run`）忽略 `manifest["compile_options"]`，導致對 §19.1 存出的 `runs/bell_001` 執行 `qcsope budget`（`qcsope/cli.py:286–307`）時以預設 `min_success_probability=0.5` 重編譯並崩潰 `COMP-E060`。

### `SPEC-ENG-022` [High] `VirtualBackend.compile()` 繞過頂層 `compile()`；`direct` 路徑漏檢約束；`compile_circuit()` 忽略 `op.condition`
- **違反規格**：`spec.md` §10.1、§10.2、§10.6 L1543–1545。
- **程式碼證據**：
  1. `qcsope/backends/virtual.py:333–352` 未呼叫 `qcsope.compiler.compile()`，導致 `entangling_route="auto"` 路線比較與 P4.5 單 qubit 搜尋在 `VirtualBackend` 中完全未生效。
  2. `qcsope/compiler/entry.py:97–108`（`select_single_qubit_route`）未對 `"direct"` 路徑呼叫 `constraint_violations(cost, opts)`，違反硬約束（如 `max_photon_loss`、`min_fidelity`）的 `"direct"` 路徑不會拋出 `COMP-E060`。
  3. `qcsope/compiler/compile.py:194–236`（`compile_circuit`）從未檢查 `op.condition`，將帶古典條件的單 qubit 閘靜默編譯為無條件閘。

### `SPEC-ENG-023` [Medium] `EventBatch.concatenate()` 偵測器索引錯位、`T1Engine` `NaN` 權重與 `ModuleInstruments` 快取漏傳
- **違反規格**：`spec.md` §8.3、§9.3 步驟 5、§13.1。
- **程式碼證據**：
  1. `qcsope/results/events.py:47–67` 串接多個 `EventBatch` 時直接沿用 `batches[0].detector_table` 不重映射索引，當 `SimulatedLab._fbqc_events()`（`lab.py:273–304, 346`）多次觸發產生不同動態 `detector_table` 時即錯位或越界。
  2. `qcsope/engines/t1/engine.py:674–689` 當 `env_dependent=True` 且所有軌跡存活機率皆 0 時，`top = -inf` 使 `ls - top = NaN` 滲入 `log_weight` 與輸出權重。
  3. `qcsope/compiler/modules.py:338–344, 369–375` 呼叫 `extract_preparation()` 漏傳 `cache_dir=self.cache_dir`（無視 `cache_dir=False`），且 L350–351、476–477 在 `env_points == 1` 時會 `IndexError`。

### `SPEC-ENG-024` [Medium] `longrun` 丟失 `Overlay.origin`、T1 忽略 `VirtualBackend.calibrate()`、`schedule.py` 忽略 `FusionSlot.retries`
- **違反規格**：`spec.md` §4.5、§10.5、§10.8、§12.5。
- **程式碼證據**：
  1. `qcsope/backends/longrun.py:323–337`（`_overlay_json`）未序列化 `Overlay.origin`，續跑後 `"V3-mock"`/`"V3"` 被靜默降級為 `"V2"`。
  2. `qcsope/backends/virtual.py:396, 440` 傳入 `known=rd.known()` 而非 `self.model`，忽略 `VirtualBackend.calibrate()` 載入的 `_model_calibration`（且 `_run_mbqc` 傳未覆寫 `module_instruments()` 至 `op_traces` L512）。
  3. `qcsope/compiler/schedule.py:152–160, 281–317` 完全不讀取 `f.retries`，使重試時間 `(R-1)*slot_s` 與重試緩衝延遲線漏計於 `duration_s`、`delay_length_m` 與 `COMP-E040`；且 `fusion.py:327` 對 `purpose == "edge"` 仍寫死 `retries=1`。

### `SPEC-QEC-012` [Medium] `LookupDecoder._tables` `id(graph)` GC 汙染漏洞與 `blocks.py` 權重/漂移缺口
- **違反規格**：`spec.md` §14.4、§15。
- **程式碼證據**：
  1. `qcsope/qec/decoders.py:318–332` 以裸 `id(graph)` 作為快取鍵卻未保留強參考，存在 GC 位址重用汙染風險。
  2. `qcsope/qec/blocks.py:823` 呼叫 `decode_batch(..., weights=None)` 使 `MWPMDecoder` 無法使用 log-likelihood 權重，且 `block_error_model()`（L728–741）忽略 `long_lem.groups`。

### `SPEC-API-017` [Medium] `cal-b1` 遺漏 B1 橫幅、`sensitivity` 誤繪瀑布圖、`nightly.yml` 未開理想閘／C++ 強制檢查
- **違反規格**：`spec.md` §5.3.1、§17、§20.2、§24.3、§24.4。
- **程式碼證據**：
  1. `qcsope/hardware/device.py:638–673`（`manifest_fields()`）與 `qcsope/dashboard/reports.py:175–215` 皆省略 `device_platform`/`platform_label`，導致 `cal-b1`（`demo.py:106–113`）與所有 `qcsope calibrate` B1 bundle 在儀表板完全不顯示 B1 驗證平台警示橫幅。
  2. `web/app.js:61–75` 將 `method="sensitivity"` 偏導數 $\partial\text{metric}/\partial\ln(\text{param})$ 錯誤畫成從 `total` 到 `ideal` 的累積瀑布圖。
  3. `.github/workflows/nightly.yml:45–52` 跑 slow 測試時未設定 `QCSOPE_FORBID_IDEAL=1` 與 `QCSOPE_REQUIRE_CPP=1`。

### `SPEC-ENG-025` [Low] `AnalyticCostModel` plugin `KeyError`、C++ `fock_amplitudes` 邊界與 `kernels/SPEC.md` 過時
- **違反規格**：`spec.md` §5.1、§8.6、§23.5 R7。
- **程式碼證據**：`qcsope/compiler/analytic_cost.py:217` 索引 `P1_PRIMITIVES[...]` 遇 `"plugin:..."` 產生器拋 `KeyError`；`cpp/src/kernels.cpp:545–546` 未檢 `ndim==2` 且 `M==0, r>0` 長度回傳 0；`qcsope/kernels/SPEC.md:32–47` 仍將 8 個已實作 C++ 之 kernel 誤標為 `numpy`-only。

### `SPEC-API-018` [Low] `bench.py` JSON/逾時矛盾、CLI document bundle 漏 `seed`、Trapped-ion L2 選填參數缺預設值
- **違反規格**：`spec.md` §21.1、§24.6、§5.5。
- **程式碼證據**：`qcsope/bench.py:356` `any_over_budget` 忽略 `predicted_over_budget` 且 `.github/workflows/bench.yml:22–24` 逾時 6 小時低於 `shor15_t1` 的 10 小時預算；`qcsope/cli.py:266–279, 335–342` 漏傳 `seed`；`plugins/qcsope-trapped-ion/.../models.py:147, 205` 在 `specs.py` 宣告 `req=False` 卻無預設值（`virtual.py:652–656` 跑 T3 原始電路亦丟失 `self.qec` 至 `compile_options`）。

---

## 三、`AUDIT-0002-bfd29a5` 全部 46 項缺失複檢狀態總表

### 3.1 已完全結案（15 / 46 RESOLVED）

| 編號 | 原嚴重度 | 複檢實證（`c758cfb`） |
|---|---|---|
| `SPEC-QEC-007` | Critical | `qcsope/qec/experiment.py:342–371` 修正為逐 fusion/逐層計算並自洽回報 `eta_dependent_photon`。 |
| `SPEC-QEC-010` | Critical | `qcsope/qec/experiment.py:486–551` 實質以 `T1Engine.run_pattern()` 執行 AC-11.9 驗證。 |
| `SPEC-EXP-004` | Critical | `qcsope/backends/virtual.py:405–455, 745` `_run_mbqc()` 已接收並套用 `ExecutionSettings`（T3/plugin 同類缺口另列 `SPEC-EXP-006`）。 |
| `SPEC-ENG-011` | High | `qcsope/engines/t0/fock.py:295` 已於 `_blocks()` 前呼叫 `_check_limits()` 強制 `SIM-E001`。 |
| `SPEC-EXP-005` | High | `tests/experiment/test_ac_13_1_injection.py:165` 已修正為 `.rglob("*.py")`。 |
| `SPEC-QHDL-005` | High | `base.py:342–348` `overrides_model()` 已接線 `coupler.py:209` 與 `waveplate.py:119`；`test_spec_exp_005_injection_audits.py` 建立全專案 `with_injections()` 防線。 |
| `SPEC-API-008` | High | `qcsope/results/bundle.py:232–235` 已輸出 `estimates`，`web/app.js:12–27` 亦含向下相容保護。 |
| `SPEC-ENV-007` | Medium | `qcsope/physics/components/waveplate.py:134–136` 自 L1 起讀取 `<plate>.angle_error`。 |
| `SPEC-QEC-009` | Medium | `qcsope/qec/blocks.py:692–777` 與 `logical/model.py:726–729` 已為 `Outcome.long` 套用額外延遲線損耗。 |
| `SPEC-API-009` | Medium | `write_document_bundle()` 已走 `run_manifest()`、後端填入 `compile_options`、`manifest["device"]["injections"]` 與 `ParamChange.unit` 對齊 §18。 |
| `SPEC-API-012` | Medium | 兩跨架構 plugin 7/7 要求全部完成（`physics_models`、L2、`env`、`PathGenerator`、移除光量子匯入、中文 `assumptions_zh`、§18 `failure_modes`）。 |
| `SPEC-ENG-017` | Medium | 全 `qcsope/` 0 處 `default_rng(`、0 處 stdlib `random`（P7 100% 達標）。 |
| `SPEC-API-011` | Low | `qcsope bench --mode quick` 外推超標回傳 exit 1；`bench.yml` 補上每週排程。 |
| `SPEC-API-015` | Low | `qcsope/hardware/qhdl_parser.py:272–302` 補上雙語未安裝 plugin 提示。 |
| `SPEC-ENG-018` | Low | `mbqc.py:360` 改用 `mods.photon_sources()`、`COMP-E060` 衝突消除、`real.py:66–78` 精確區分 `mocklab`/`simulation`/`hardware`。 |

### 3.2 仍未完全結案之殘留缺失（31 / 46，含 20 項大幅收斂與 11 項未動）

| 編號 | 現行嚴重度 | 進展 | 具體殘留缺口（`c758cfb`） |
|---|---|---|---|
| `SPEC-ENG-013` | **High** *(↓自 Critical)* | 大幅收斂 | 16/16 C++ kernel 完成且 11/16 已上線，**但** `sv_apply_1q/2q`、`sv_measure_project`、`frame_inject` 仍 0 生產呼叫（`t1/engine.py`, `t3/engine.py`, `t2/frame.py`），`UnionFindDecoder` 成長迴圈仍在 Python/SciPy 且 NumPy 跳過 `uf_decode`。 |
| `SPEC-ENV-008` | **High** *(↓自 Critical)* | 大幅收斂 | `spectral_network` 與 E1/E4/E7/E8 走引擎已完成，**但**預設 `spectral_bins=0`（`executor.py:90`）使預設 `VirtualBackend("b1_polarization")` 仍 0 寬頻退相干、`ModeTransfer` 缺 `φ(ω)`、`internal_phase` 0 生產呼叫、多源不支援 `spectral_bins>0`、`polarization_density()` 仍為死碼。 |
| `SPEC-PROV-003` | **High** | **未動** | `trace_summary()` 仍回傳 `dict`（無 `ProvenanceSummary`）、`effects_excluded` 永為 `()`、`render()` 缺 3 欄、T2 `QECResult`/bundle 缺完整 `ProvenanceTrace`。 |
| `SPEC-ENV-002` | **High** | **未動** | `model_validity_warnings()` 漏接 Real/T3/QEC/plugins；5/23 元件 `ValidityDomain.ranges` 仍全空；`ParameterUncertainty` 仍 0 實例化；`model_uncertainty()` 僅重抽製程且預設 `n_ensemble=8`。 |
| `SPEC-ENG-004` | **High** | 部分收斂 | `decode_frame()` 已補 Pauli frame XOR，**但** `pir-0.1.json:60` 仍拒 `classical_terms` 與 §11 範例、`validate_pir_against_device()` 仍漏驗 EO/波片/Stark/heralds、`rail_bits()` 仍拒 X-frame。 |
| `SPEC-ENG-016` | **High** | 大幅收斂 | 大多數編譯器與後端項目已實作，**但** `CompiledProgram` 仍缺 `.plan`、`checkpoint_every_s` 僅涵蓋 T1 無 settings、AC-07 Test C 仍僅測 1/7 流程比對 `twin.exact()`、`RealBackend.capabilities` 硬寫 `n_qubits=1`、`entry.py` 拒非光量子。 |
| `SPEC-QEC-001` | **High** | **未動** | `test_spec_qec_001_ring6_circuit.py:80–86` 含噪 `Tableau` 交叉驗證仍僅跑 `d=2`，`d=3` 仍只跑 `FrameSimulator` 與無噪 Tableau。 |
| `SPEC-QEC-003` | **High** | **未動** | `LatticeErrorModel.sample()`（`qec/errors.py:674–714`）仍未使用 `FrameSimulator`。 |
| `SPEC-QEC-005` | **High** | **未動** | 邏輯 `measure` 仍為週期環面解析式（且 provenance 註解自稱 transversal）、`idle` 仍用週期環面（`identity_block` 死碼）、`t` 仍不用 `dr_rotate`（死碼）與 `block_ch["s"]`、回傳型別仍為 `LogicalResourceReport`。 |
| `SPEC-EXP-001` | **High** | 部分收斂 | `noise_budget()` 仍恆傳 `fusions=False` 排除 `fusion_failure`（並印出誤導訊息）、`fbqc_noise_budget` 仍無 `inclusion`/`sensitivity`、缺 SPDC 與 `phonon.alpha`/頻率差規則、`show()` 仍僅回傳純文字、`AC-10.5`/`AC-12.3` 測試未補。 |
| `SPEC-ENV-009` | **Medium** *(↓自 High)* | 大幅收斂 | T1 `preparation()`/`fusion()` 僅對 1D `pump_power_factor` 條件化，靜默丟棄 blinking、頻譜擴散、`σ_tune`、溫漂、振動與 `plugin:` 產生器；T1 熱串擾僅模組內。 |
| `SPEC-ENV-010` | **Medium** *(↓自 High)* | 大幅收斂 | `literature_2026.yaml`、`p2_fbqc_small`、`[verify]` 執行期警告、`C10/16/17`、`C2/C4` 去 `xfail` 均完成；**惟 `C12`（`test_ac_06_primitives.py:235, 249`）仍以 `_rd("ideal")` 掛 `@pytest.mark.xfail(strict=True)`**。 |
| `SPEC-ENV-011` | **Medium** | 大幅收斂 | 僅餘 `spdc.py` 仍從未讀取 `poling_period`（`Λ`），及預設 `T0_extracted` `CostVector.uncertainty` 仍硬寫 `{"total_failure": 0.0}`（`plan.py:314, 432`）。 |
| `SPEC-ENV-012` | **Medium** | 大幅收斂 | 儀表板橫幅、NoiseBudget 與全套 AST marker 檢查已補；惟 `StateTomographyResult`/`ProcessTomographyResult`、T1/T3 `Result.platform_label` 與 `#device`/`#experiments` 頁仍缺警示（`cal-b1` 另見 `SPEC-API-017`）。 |
| `SPEC-ENG-001` | **Medium** *(↓自 High)* | 部分收斂 | QuTiP 交叉驗證已補；`mesolve` 仍無輸出 trace/正定性 `SIM-E002` 檢核、`qd_master.py` 仍獨立求解不呼叫 `mesolve`。 |
| `SPEC-ENG-002` | **Medium** *(↓自 High)* | 大幅收斂 | 4 列 C++/NumPy 與生產呼叫均已到位；全數 16 份 `tests/conformance/*.npz` 仍缺 §27.D schema/version 標頭。 |
| `SPEC-ENG-008` | **Medium** | **未動** | `FockEngine.output_distribution()`（`t0/fock.py:272`）仍不接受 `Sequence[MixedInput]`。 |
| `SPEC-ENG-010` | **Medium** | **未動** | `VirtualBackend` `multiprocessing` 仍僅涵蓋 T0（T1 與 `longrun` 0 行多進程）。 |
| `SPEC-ENG-012` | **Medium** *(↓自 High)* | 大幅收斂 | `RealBackend.save()` 仍漏寫 `realized_device.json`（`bundle.py:199` 查 `.realized`）；`run_resumable()`/`resume()` 仍不設 `origin`/`rerun`；`RealBackend` `res.tomography(shots=None)` 報 `AttributeError`。 |
| `SPEC-ENG-014` | **Medium** *(↓自 High)* | 大幅收斂 | T1 重寫幾乎全數到位；僅餘 `T1Engine.apply_instrument()` 仍無 CP-TNI/TP（`SIM-E004`）驗證。 |
| `SPEC-ENG-015` | **Medium** *(↓自 High)* | 大幅收斂 | Grice 2011、內插誤差、預設快取均完成；僅餘 `encoded_fusion_22()` 回傳古典表 `EncodedFusion22` 非 `Instrument(2→0)`。 |
| `SPEC-QEC-004` | **Medium** | **未動** | `queue_waits()`（`qec/latency.py:248–258`）仍為跨 shot 平均之確定性線性斜坡，非隨機每層 Lindley 佇列。 |
| `SPEC-QEC-008` | **Medium** *(↓自 High)* | 大幅收斂 | 空 run 錯誤已修；多 run 合併仍採等權平均，未依各 run 接受 shot 數或重要性權重加權（`shor.py:409–413, 433`）。 |
| `SPEC-API-002` | **Medium** *(↓自 High)* | 大幅收斂 | §19.1 v0.2.6 範例已可原樣跑通；僅餘 `NoiseBudget.show()` 未開儀表板，且 per-push smoke 跳過 `noise_budget` 與 `shor`。 |
| `SPEC-API-003` | **Medium** | **未動** | 儀表板 what-if 仍拒 T1/FBQC、缺 QEC cluster 成長動畫、Provenance 頁缺 shot 選擇器。 |
| `SPEC-API-004` | **Medium** | **未動** | `run_resumable()` 與 `logical/model._save_bundle()` 仍未統一至 §21.1 Run Bundle。 |
| `SPEC-API-005` | **Medium** | **未動** | `shor15_t1` `quick` 仍僅 4 條件 shot、`test_ac_16_2_bench.py` 仍僅跑 3/10 工作負載。 |
| `SPEC-API-006` | **Medium** | **未動** | `tools/mojo_audit.py` 0 行修改（漏檢 64 處動態欄位型別、`object.__setattr__`、`hasattr`、常數 `getattr`、12 列 kernel、`.npz` 標頭，保留 `BOUNDARY` 豁免）。 |
| `SPEC-API-010` | **Low** *(↓自 Medium)* | 大幅收斂 | `README.md:193` 仍有過時理由且 L220 仍稱 `p1_small` 為 `V3`。 |
| `SPEC-API-013` | **Low** *(↓自 Medium)* | 大幅收斂 | 剩 1 個未登錄碼 `COMP-I080`（`mbqc.py:307`，regex 漏 `[I]`），且 `tests/reference/` 尚缺 Stim / NetworkX。 |
| `SPEC-API-014` | **Low** | 大幅收斂 | 仍 0 個 git tag（`tools/tag_checkpoints.sh` 未執行且指向舊 commit），`qcsope/__init__.py:5` 仍寫 `v0.2.0`。 |

---

## 四、工程缺失書 `QCSOPE-EDR-2026-001` 第 6 章總驗收閘門現況

| 閘門 | 驗收要求 | `AUDIT-0002` | `AUDIT-0003` (`c758cfb`) | 剩餘卡點 |
|---:|---|---|---|---|
| **1** | `spec.md` 僅含專案擁有者核准之獨立 Spec PR | PASS | **PASS** | v0.2.0 還原 + v0.2.1–v0.2.6 全部獨立核准。 |
| **2** | `QCSOPE_REQUIRE_CPP=1 pytest` 全綠且引擎實際走 C++ | FAIL | **FAIL**（接近） | 11/16 kernel 已上線且 CI 已加 `QCSOPE_REQUIRE_CPP=1`；剩 `sv_apply_1q/2q`, `sv_measure_project`, `frame_inject` 接線與 UF 成長迴圈。 |
| **3** | `QCSOPE_FORBID_IDEAL=1` 覆蓋全 9 個測試目錄 | FAIL | **PASS** | `ci.yml:93–97` 全套套用且 `FORBIDDEN_CALLERS` 補齊全部 11 模組（建議 `nightly.yml` 亦補上）。 |
| **4** | `tools/mojo_audit.py` 無豁免、含型別/屬性檢核零錯 | FAIL | **FAIL** | `tools/mojo_audit.py` 本輪完全未修改。 |
| **5** | `import-linter` 在零 `ignore_imports` 條件下通過 | PASS | **PASS** | 維持零 `ignore_imports`。 |
| **6** | §19.1 範例、9/9 CLI、10/10 Dashboard、`Result.save()` → UI | FAIL | **FAIL**（接近） | §19.1 與 `Result.save()` → UI 已修；剩 `NoiseBudget.show()`、`qcsope budget` 讀取 `compile_options`、T1 what-if/動畫/shot 選擇。 |
| **7** | 零 `verified: true` 掛 `xfail`、零自相矛盾、零繞過引擎、零死碼 | FAIL | **FAIL**（接近） | 剩唯一 1 個 `C12` `xfail`、`SPEC-ENG-019` MockLab FBQC 洩漏、`SPEC-API-016` `_ghz3` 快取、2 處純死碼（`ParameterUncertainty`, `polarization_density`）。 |

---

## 五、下一輪最終收斂優先序

1. **優先清零 Critical 與高危接縫 Bug（約 1–2 個 PR）**：`SPEC-ENG-019`（`lab.py:251` 隔離 MockLab 隱藏校正）、`SPEC-ENG-020`（`RealBackend` FBQC `aborted_herald`）、`SPEC-API-016`（`bench.py:171` `cache_dir=False`）、`SPEC-QEC-011`（T3 跑 `LogicalProgram.clifford_t` + `.trace()`）、`SPEC-ENG-021`（統一 T3 `Result.resources`）、`SPEC-EXP-006`（T3/plugin `settings`、bootstrap、`qcsope budget` `compile_options`）、`SPEC-ENG-022`（`VirtualBackend.compile()` 改呼叫 `entry.compile()` + 修復 `op.condition` / `direct` 約束）。
2. **打通剩餘 4 道 DoD 閘門**：接線最後 4 個 C++ kernel（Gate 2）、補強 `tools/mojo_audit.py`（Gate 4）、處理唯一殘留的 `C12` `xfail`（Gate 7）、補齊 `cal-b1` B1 橫幅與 `COMP-I080` 登錄、補齊 `SPEC-PROV-003` / `SPEC-ENV-002` / `SPEC-QEC-001/003/005`。
