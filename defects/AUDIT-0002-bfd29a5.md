# Spec 與工程缺失書合規監督報告：`AUDIT-0002-bfd29a5`

- **稽核對象**：`main` @ `bfd29a55908ec93998b03d3b624bcdc7289299cc`（PR #42 合併後，涵蓋 PR #22–#42 共 22 個 PR）
- **最高準則**：`spec.md` `v0.2.3`（經逐筆核對 `git log 55e9895..HEAD -- spec.md`：PR #13 私改已於 PR #21 還原，其餘變更皆屬經專案擁有者獨立合併之版本化 Spec PR #22 `v0.2.1`、#26 `v0.2.2`、#31 `v0.2.3`，無未授權私改）
- **對照基線**：
  1. 工程缺失書 `QCSOPE-EDR-2026-001`（33 項 `DEF-*` + Ch.4.1 15 處死碼 + Ch.4.2 4 附帶條件 + Ch.6 7 道總驗收閘門）
  2. 前次監督報告 [`AUDIT-0001-523e156.md`](AUDIT-0001-523e156.md)（41 項 `SPEC-*`）
- **Checkpoint 範圍**：CP0–CP16（CP17–CP19 `qcsope/integration` 依 §25 排除）
- **稽核日期**：2026-12-06 (UTC)

---

## 一、總覽與核心判定

PR #22–#42 進行了大規模重構與補齊（227 檔變更、+14,885 行），在 **`AUDIT-0001` 的 41 項缺失上收斂明顯（21 項完全解決、20 項部分解決、0 項完全未動）**；**然而，對照工程缺失書 `QCSOPE-EDR-2026-001` 逐行核實後，多項核心物理真實性與架構紅線仍未達標，且新實作同時引入了 12 項新的規格牴觸或退化 Bug**。

| 評估構面 | 完全解決 (RESOLVED) | 部分解決 (PARTIAL) | 完全未解決 (UNRESOLVED) | 總計 |
|---|---:|---:|---:|---:|
| **工程缺失書 `QCSOPE-EDR-2026-001`（33 項 `DEF-*`）** | 4 | 25 | 4 | **33** |
| **EDR Ch.4.1 非合法死碼（14 處，不含合法 CP17 `integration`）** | 3 | 3 | 8 | **14** |
| **EDR Ch.4.2 `"experiment"` 狀態層 4 項強制條件** | 1 | 0 | 3 | **4** |
| **EDR Ch.6 總驗收閘門（Definition of Done）** | 2 | 0 | 5 | **7** |
| **前次報告 `AUDIT-0001-523e156.md`（41 項 `SPEC-*`）** | 21 | 20 | 0 | **41** |

### 當前版本（`bfd29a5`）未結規格缺失嚴重度統計

| 嚴重度 | 前次殘留 / EDR 未解 | PR #22–#42 新引入違規 | 合計 |
|---|---:|---:|---:|
| **Critical** | 3 | 2 | **5** |
| **High** | 16 | 5 | **21** |
| **Medium** | 12 | 4 | **16** |
| **Low** | 3 | 1 | **4** |
| **總計** | **34** | **12** | **46** |

> **總體結論**：目前版本**尚未通過** `QCSOPE-EDR-2026-001` 第 6 章總驗收閘門（7 道中僅 2 道通過），存在 **5 項 Critical** 規格違規（含 C++ 後端 100% 死碼、QEC pump-drift 破壞跨層延遲自洽、FBQC `Result.noise_budget()` 靜默歸零、T0 無光譜相位且 E4/E7 繞過引擎、AC-11.9 未呼叫 `T1Engine`）。

---

## 二、PR #22–#42 新引入之規格牴觸與退化缺失（12 項）

以下皆為近期合併程式碼新產生的規格衝突或功能退化，經逐行驗證屬實：

### `SPEC-QEC-007` [Critical] `lattice_model()` 啟用 pump drift 時僅取 `p.joint[0]` 廣播全層，抹除跨層 backlog 並破壞模擬／回報自洽
- **違反規格**：`spec.md` §14.6（緩衝損耗回饋至 syndrome 錯誤模型）、§7.16（跨層 backlog 相關損耗）。
- **程式碼證據**：
  - `qcsope/qec/experiment.py:340–341, 371`：當 `model.drift_nodes is not None` 時，程式碼以 `j_mean = sum(w * p.joint[0] for w, p in parts)` 及 `r = np.array([p.joint[0, ERASE, ERASE] for _, p in parts])` **只讀取第 0 條 fusion（layer 0，Lindley 佇列等待時間為 0）**，接著在 L371 用 `np.broadcast_to(b, base.joint.shape).copy()` 廣播至全部層與 fusion。
  - 然而 `memory_experiment()`（L872–883）仍以 `lat.buffer_time_per_layer_s` 全部層平均計算並回報 `eta_dependent_photon`。只要 pump drift 與解碼器過載同時存在，layer `1..rounds-1` 的額外佇列緩衝損耗全被靜默清零，使回報 `eta_dependent_photon` 與實際模擬物理直接矛盾。

### `SPEC-EXP-004` [Critical] `VirtualBackend._run_impl()` 對 `MBQCProgram` 靜默丟棄 `ExecutionSettings`，致 FBQC `Result.noise_budget()` 全組歸零
- **違反規格**：`spec.md` §13.3 (`Result.noise_budget()`)、§17 (Noise Budget)、§19.1 (`res.noise_budget()`).
- **程式碼證據**：
  - `qcsope/backends/virtual.py:645–646`：
    ```python
    if isinstance(program, MBQCProgram):
        return self._run_mbqc(program, int(shots), seed, t0)
    ```
    `_run_mbqc()`（L375–379）根本未接收 `settings`（`ExecutionSettings` 的 `overrides` 與固定 `environment`）。
  - 凡透過 `Result.noise_budget()`（`qcsope/results/result.py:305–337`）、`noise_budget()`（`qcsope/analysis/noise_budget.py:319`）或 `qcsope budget`（`qcsope/cli.py:298–300`）評估任何 FBQC/MBQC 電路時，每組消融/納入執行到的都是完全未改參數的同一份模擬，靜默回傳所有群組貢獻 `Δ_g = 0.0`、`ideal == total`。

### `SPEC-API-008` [High] `Result.save()` 產出之 `results.json` 缺少 `estimates`，導致儀表板 Results 頁瀏覽器 JS `TypeError` 崩潰
- **違反規格**：`spec.md` §20.2、§21.1（Run Bundle 與儀表板無縫整合）。
- **程式碼證據**：
  - `qcsope/results/bundle.py:220–233`（`save_result()`）寫出的 `results.json` 未包含 `"estimates"`（僅 `dashboard/bundle.py:131, 204` 的 `write_run_bundle()` 額外透過 `results_extra` 填入）。
  - `web/app.js:16` 的 `renderResults()` 無條件執行 `const keys = Object.keys(res.estimates).sort();`，直接開啟任何 `res.save(...)` 產出的 bundle 即於前端拋出 `TypeError` 崩潰（`tests/results/test_spec_api_004_bundle.py:148` 只測了 `write_run_bundle`，未測 `res.save()` 進 UI）。

### `SPEC-EXP-005` [High] `experiment` 拆包後 AST 防線仍用 `.glob("*.py")`，完全漏掃 `qcsope/experiment/core/`
- **違反規格**：`spec.md` §18 L2147（強制靜態稽核確保實驗模組絕不修改 `Result` 計數／機率欄位）。
- **程式碼證據**：`tests/experiment/test_ac_13_1_injection.py:160` 寫成 `(ROOT / "qcsope" / "experiment").glob("*.py")`（非 `rglob("*.py")`），在 `qcsope/experiment/core/experiment.py` 與 `effects.py` 搬入子目錄後完全未被掃描，防線形同虛設。

### `SPEC-QEC-008` [High] `shor_factor()` 對 0 接受 shot 執行塞入 `0.0` 至 `p_cond`，重複懲罰拒絕率且誤報 `0.0`
- **違反規格**：`spec.md` §16.2、§3 P8（如實回報條件成功機率與單 shot 成功率）。
- **程式碼證據**：`qcsope/algorithms/shor.py:431, 453` 在 `res.counts == {}`（0 接受 shot）時仍執行 `p_cond.append(0.0)`，導致 `ps = sum(p_cond) / len(p_cond)` 將被拒絕的 run 混入條件機率分母，乘回 `accepted_fraction` 後對拒絕率雙重懲罰；且當全部 run 皆 0 接受 shot 時回報 `p_success_given_accepted = 0.0` 而非 `None`（與 L412–413 `p_correct_r_given_accepted = None` 自相矛盾）。

### `SPEC-ENG-011` [High] `FockEngine.output_distribution()` 分塊處理前未檢核總上限，繞過 `SIM-E001`
- **違反規格**：`spec.md` §8.1 (`max_photons=8`, `max_modes=64`)、§27.B (`SIM-E001`)。
- **程式碼證據**：`qcsope/engines/t0/fock.py:276–278` 在檢查 `max_photons`（L307）與 `max_modes`（L317）之前即先以 `_blocks()` 拆解非連通子網並交給 `_product()`（L347–380），導致總光子數或總模式數超標的非連通網路完全繞過 `SIM-E001`。

### `SPEC-ENG-012` [High] `Result.origin` 僅於未編譯 `QuantumCircuit` 填入，致預編譯程式與 `RealBackend` 的 `tomography()`/`noise_budget()` 崩潰且 `save()` 漏檔
- **違反規格**：`spec.md` §13.3、§21.1。
- **程式碼證據**：`qcsope/backends/virtual.py:568–570` 僅在 `isinstance(program, QuantumCircuit) and settings is None` 時設定 `origin`，而 `qcsope/backends/real.py:261` 永不設定 `origin`。結果造成 `backend.run(prog, ...)` 與 `real_backend.run(...)` 所得 `Result` 呼叫 `.tomography()` / `.noise_budget()` 拋出 `ValueError`（`result.py:339–343`），且呼叫 `.save()` 時靜默漏寫 `device.qhdl.yaml`、`realized_device.json`、`circuit.json`（`results/bundle.py:190–207`）。

### `SPEC-QEC-009` [Medium] `qcsope/qec/blocks.py` 忽略跨 domain wall 的 `Outcome.long = True`，未計入額外延遲線損耗
- **違反規格**：`spec.md` §15、§14.2（延遲線損耗依光子實際排程延遲計算）。
- **程式碼證據**：`qcsope/qec/blocks.py:128, 203–209` 在 `hadamard_block` 與 `phase_block` 將跨 domain wall 的次近鄰 fusion 標記為 `Outcome.long = True`（註解標明多 1 層延遲），但 `_sample_outcomes()`（L738–753）完全不讀取 `o.long`，以無額外延遲之相同 `model.joint` 抽樣。

### `SPEC-ENV-007` [Medium] `waveplate.py` 僅於 L2 讀取 `<plate>.angle_error`，與 spec v0.2.3 §6.5 規則 3 衝突
- **違反規格**：`spec.md` v0.2.3 §6.5 規則 3（馬達旋轉台自 L1 起輸出 `values["<plate>.angle_error"]` 與 `spreads["<plate>.angle_error"]`）。
- **程式碼證據**：`qcsope/physics/stages.py:90–123` 自 L1 起產生 `<plate>.angle_error`，但 `qcsope/physics/components/waveplate.py:134–135` 僅在 `c.fidelity == "L2"` 讀取 `env.scalar(f"{c.id}.angle_error", 0.0)`，造成 L1 波片搭配 L1 旋轉台時定位誤差被靜默丟棄。

### `SPEC-API-009` [Medium] `RunManifest` 多項欄位與 §18/§21.1 規格不符
- **違反規格**：`spec.md` §18 L2149–2154、§21.1 L2325–2336。
- **程式碼證據**：
  1. `qcsope/dashboard/bundle.py:264–299`（`write_document_bundle`，供 `qcsope qec` / `qcsope calibrate` 使用）未呼叫 `run_manifest()`，遺漏 `git_commit`、`python`、`numpy`、`platform`、`compile_options`、`environment_assumptions`、`shots_requested`、`shots_completed`。
  2. `qcsope/provenance/manifest.py:53` 預設 `"compile_options": {}`，全系統所有後端均未填入實際編譯選項。
  3. `qcsope/hardware/device.py:655–662` 將 `injections` 寫於 manifest 頂層而非 §18 L2150 之 `manifest["device"]["injections"]`，且 `ParamChange.to_json()`（`experiment/core/experiment.py:115–122`）省略 §18 L2152 之 `"unit"` 欄位。

### `SPEC-API-010` [Medium] `README.md` 虛稱 `KernelRegistry` 自動優先使用 C++ 後端
- **違反規格**：`spec.md` §3 P8（如實回報）、§8.6。
- **程式碼證據**：`README.md:193–194` 宣稱 *"once installed the `KernelRegistry` prefers them"*，但 `qcsope/kernels/registry.py:58, 95` 預設 `backend="numpy"` 且生產碼 `get_kernel()` 呼叫數為 0，屬於與實況相反的誤導文件。

### `SPEC-API-011` [Low] `qcsope bench --mode quick` 外推超標仍回傳 exit 0，且 `bench.yml` 缺每週排程
- **違反規格**：`spec.md` §24.1 L2551（weekly / manual）、§24.6。
- **程式碼證據**：`qcsope/cli.py:145–150` 僅在 `r.within_budget is False` 失敗，因外推皆為 `None`，超標亦回傳 `0`；`.github/workflows/bench.yml:7–16` 只有手動與 commit 訊息觸發，缺 `schedule` cron。

---

## 三、工程缺失書 `QCSOPE-EDR-2026-001` 逐項驗收追蹤表

### 3.1 第 1–3 章：33 項 `DEF-*` 逐項稽核結果

| 編號 | 項目摘要 | 判定 | 對應缺失碼 | 逐行稽核實證（`bfd29a5`） |
|---|---|---|---|---|
| `DEF-SPEC-001` | 還原 PR #13 私改 §27.H | **RESOLVED** | — | `6a0a6fa` 已還原；`55e9895..HEAD` 所有 `spec.md` 變更皆屬獨立 Spec PR（v0.2.1/0.2.2/0.2.3）。 |
| `DEF-PHYS-001` | QEC 延遲自洽、MWPM 速度、硬體元件、backlog 佇列 | **PARTIAL** | `SPEC-QEC-007`, `SPEC-QEC-004` | §5.4 預設 `(5,10,10,1) ns`、QHDL 讀取、`hardware_latency_model()`、MWPM 複雜度均已修正；**但** `experiment.py:340,371` 在 pump drift 下切片 `p.joint[0]` 破壞自洽與跨層 backlog，且 `queue_waits()` 為跨 shot 平均常數斜坡而非隨機 Lindley 佇列。 |
| `DEF-PHYS-002` | Shor 如實回報、SeedSequence、T3 路徑、5q iterative | **PARTIAL** | `SPEC-QEC-008` | 條件化誠實回報、`SeedSequence`、T3 `compile→run`、5-qubit iterative 均已修復；**但** `shor.py:431,453` 空 run 塞 `0.0` 重複懲罰拒絕率且誤報 `p_success_given_accepted=0.0`。 |
| `DEF-PHYS-003` | AC-16.2 bench 移除 `ideal` 與縮水外推 | **PARTIAL** | `SPEC-API-005`, `SPEC-API-011` | `bench.py` 已全面改用 `literature_2026` 且外推標 `within_budget=None`；**但** `shor15_t1` `quick` 仍僅 4 條件 shot，`test_ac_16_2_bench.py:62–75` 仍只跑 3/10 工作負載。 |
| `DEF-PHYS-004` | AC-11.9 直接 T1 抽樣須呼叫 `T1Engine` | **UNRESOLVED** | `SPEC-QEC-010` | `qec/experiment.py:461–494`（`direct_fusion_erasures`）完全未動，全 `qcsope/qec/` 與 `tests/qec/` 對 `T1Engine` 引用數仍為 **0**，持續伯努利循環自證。 |
| `DEF-PHYS-005` | T0 光譜相位 $\phi(\omega)$ 傳播與 E4/E1/E7 走引擎 | **PARTIAL**（主體未解） | `SPEC-ENV-008` | 僅 `fock.py:82` 加了 `internal_phase`（0 生產呼叫）；`ModeTransfer`、`NetworkBuilder`、波導 GVD、波片仍全單色；`presets.py` E4（L260–305）、E7（L384–439，仍預設 `grover_shots=0`）仍繞過 `VirtualBackend`/T0；E1（L189）仍 `2 arccos(√F)`。 |
| `DEF-PHYS-006` | OU 溫漂、共享 1/f 振動、T1 環境與熱串擾、SeedSequence | **PARTIAL** | `SPEC-ENV-009`, `SPEC-ENG-017` | OU 溫漂（含 spec v0.2.2）與共享 1/f 振動及 `env_model.py` `spawn()` 已實作並接線 `fbqc.py`；**但** `fbqc.py` 仍從不呼叫 `with_crosstalk`、`t1/engine.py:545–567` 仍以 `env=None` 預抽 herald、`modules.py:233` `preparation()` 仍 `del env`、`fbqc.py:140` 仍用 `default_rng`。 |
| `DEF-PHYS-007` | QEC 相關錯誤群組、`FrameSimulator`、§14.3 `d=2,3` 6-ring | **PARTIAL** | `SPEC-QEC-001`, `SPEC-QEC-003` | 每光子延遲、多邊光子遺失與區域翻轉群組、6-ring `circuit.py` 已實作；**但** `LatticeErrorModel.sample()`（`errors.py:490–530`）仍不呼叫 `FrameSimulator`，且 `test_spec_qec_001_ring6_circuit.py:80–86` 含噪 `Tableau` 僅測 `d=2`（`d=3` 僅測 `FrameSimulator`）。 |
| `DEF-PHYS-008` | §15 邏輯層 H/S/CNOT/Measure T2 模擬與 `ideal()` 零錯 | **PARTIAL** | `SPEC-QEC-005`, `SPEC-QEC-009` | `ideal()` 已嚴格零錯，`h`/`s`/`cnot` 已改由 `qec/blocks.py` 開邊界 T2 模擬；**但** `measure` 仍為週期環面解析式（`model.py:736–737`）、`idle` 仍用週期環面、`t` 不用 `dr_rotate` 且與 docstring 矛盾（L742）、`blocks.py` 忽略 `Outcome.long`。 |
| `DEF-PHYS-009` | `fusion_II_boosted`、`encoded_fusion_22`、`dr_rotate`、內插誤差 | **PARTIAL** | `SPEC-ENG-015` | 僅 `dr_rotate`（`extraction.py:321–440`）實作完成；`fusion_II_boosted`（`primitives.py:9–11`）仍為 6 光子 Ewert–van Loock、`encoded_fusion_22`（`qec/errors.py:248–294`）仍為古典機率列舉、`modules.py:347,469` 仍硬寫 `interpolation_error = 0.0`、`preparation()` 仍 `del env`。 |
| `DEF-PHYS-010` | 8 類硬編碼／失效物理 Bug | **PARTIAL** | `SPEC-ENV-011` | **已修（4/8）**：`probabilities(include_rejected=True)`、`sv_measure_project`、探測器死時間/afterpulse/SNSPD $\eta(\varepsilon)$、EO L2 `edge_fraction`、實驗注入 5 效應、Ciddor `RH`/`Z`；**未修（4/8）**：`plan.py` analytic 仍回傳 L0 與 `uncertainty=0.0`、`twin_level` 仍虛報 `V3`/`"real"`、耦合器 L3 仍 1D EIM、光纖連線漏損耗且延遲非排程導出、QD L2 缺 3 能階與遠端 `σ_tune`、SPDC 缺 `bbo`/溫度/`GaussianWavepacket`。 |
| `DEF-PHYS-011` | 文獻預設檔、`p2_fbqc_small`、`[verify]`、`C10/16/17`、`xfail` | **UNRESOLVED** | `SPEC-ENV-010` | 全數未改：無 `presets/literature_2026.yaml`、`p2_fbqc_small` 參數與缺 `phonon` 未改、`materials.yaml` 6/6 與 `references.py` 19/27 未查證且無警告、缺 `C10/C16/C17`、`C12`（跑 `ideal`）與 `C2`/`C4` 仍掛 `xfail(strict=True)`。 |
| `DEF-PHYS-012` | B1 驗證平台警示與 marker 全套稽核 | **UNRESOLVED** | `SPEC-ENV-012` | `qcsope/dashboard/` 與 `qcsope/analysis/` 對 `platform_label` / `B1_LABEL` 呼叫數仍為 **0**；`test_ac_03_8_platform_markers.py:38` 仍僅查 `-k ac_03`。 |
| `DEF-ENG-001` | 全模擬引擎接入 `KernelRegistry` 與 C++ 後端 | **UNRESOLVED** | `SPEC-ENG-013`, `SPEC-API-010` | `qcsope/` 生產碼呼叫 `get_kernel()` / `default_registry` 次數仍為 **0**；`cpp/` 仍僅 8 個舊 kernel（無 `permanent_glynn_batch` 及 4 列新 kernel）；`QCSOPE_REQUIRE_CPP=1` 未接線至 `registry.py`；100% C++ 後端為死碼。 |
| `DEF-ENG-002` | 補齊 4 列 §8.6 kernel、還原 `frame_inject` ABI、`.npz` schema | **PARTIAL** | `SPEC-ENG-002` | 4 列 NumPy kernel、16 份 `.npz` 與 `u64` `frame_inject` ABI 已補齊；**但**無 C++ 實作、`sellmeier_n`/`fock_amplitudes` 生產碼 0 呼叫、全數 16 份 `.npz` 均無 §27.D schema/version 標頭。 |
| `DEF-ENG-003` | T0 `FockEngine` §8.1 完整介面與上限 | **PARTIAL** | `SPEC-ENG-008`, `SPEC-ENG-011` | `PhotonInput`、`max_modes`、`w_min=1e-7`、`conditional_state`、`sample`、`DensityMatrixFock`、`t0_truncated_weight` 已補；**但** `output_distribution` 仍不接受 `Sequence[MixedInput]`，且 `_blocks()` 繞過 `SIM-E001`。 |
| `DEF-ENG-004` | `mesolve`、`correlation_2op`、RK45、`SIM-E002`、`qd_master` | **PARTIAL** | `SPEC-ENG-001` | `mesolve`（RK45 + expm）、`correlation_2op`、`SIM-E002`（步長/NaN）已實作；**但**未驗證輸出密度矩陣 trace/正定性、`qd_master.py` 仍未改呼叫 `mesolve`、無 `tests/reference/` QuTiP 驗證。 |
| `DEF-ENG-005` | T1 非破壞性 instrument、`SIM-E004`、1D `psi`、`_purif` 快取 | **PARTIAL**（主體未解） | `SPEC-ENG-014` | 僅移除 `t1/engine.py` 對 `SIM-E004` 的挪用並於 `primitives.py:1160` 改拋 `SIM-E004`；**但** T1 仍拒絕 1→1 / 2→2 非破壞性 instrument（L404–410）、仍拋未登錄 `SIM-E005`（L539）、`psi` 仍為 N-D 張量且缺 `PauliFrame`、`_purif[id(prep)]`（L338–349）GC 位址重用漏洞未修。 |
| `DEF-ENG-006` | 移除 `mojo_audit.py` 後門並達成嚴格 §23.5 合規 | **PARTIAL** | `SPEC-API-006` | 已移除 `# mojo: mutable-state` 並全改 frozen+slots；**但** `mojo_audit.py` 仍未檢核欄位型別（核心 49 處 `Any`/`Callable`/`dict`/`list`）、漏檢 `object.__setattr__`（`pauli.py:82`）與 `hasattr`（`model.py:645`, `bundle.py:206`）、豁免常數 `getattr`（8 處）、未檢核心 `default_rng`、未驗 §8.6 12 列與 `.npz` 標頭，且保留 `BOUNDARY` 豁免。 |
| `DEF-ENG-007` | 修復 `units.py` 角度無單位漏檢 | **RESOLVED** | — | `qcsope/units.py:44–46, 78–80, 265–272` 已增設獨立 `rad` 維度，無單位角度與量綱錯配一律拋 `QHDL-E010`。 |
| `DEF-ENG-008` | 補齊 `PhysicalComponent` ABC、6 元件與 `electronics.py` | **RESOLVED** | （附註 `SPEC-ENV-007`） | `base.py` ABC 與 6 種 `ComponentAction`（含 v0.2.3 `EnvironmentAction`）、`laser.py`、`electronics.py`、`stages.py`、23/23 `MODEL_REGISTRY` 與 §18 `failure_modes()` 均已完成。 |
| `DEF-ENG-009` | 接線 `validity_warnings()` 與 `ParameterUncertainty` | **PARTIAL** | `SPEC-ENV-002` | `model_validity_warnings()` 已接線 T0/T1；**但**漏接 `RealBackend`/T3/QEC、5/23 元件 `ValidityDomain.ranges` 仍空（`active_demux`, `eo_phase_modulator`, `fiber_coupler`, `snspd`, `spad`）、`ParameterUncertainty` 仍 0 實例化、`model_uncertainty()` 未傳播設計/校正不確定度。 |
| `DEF-ENG-010` | 啟用 `~/.qcsope/cache/channels/` 預設磁碟快取與萃取簽名 | **PARTIAL** | `SPEC-ENG-015` | `extract_instrument` 已補 `engine`/`tomography="sampled"`/MLE；**但** `~/.qcsope/cache/channels/` 全線未設為預設（皆 `cache_dir=None`），`extract_preparation` 仍缺 `cache_dir` 與 `engine`。 |
| `DEF-ENG-011` | 端到端修復 Physical Provenance Trace | **PARTIAL** | `SPEC-PROV-003` | `program.trace()`、T0/T1/T3/Real/Plugin `op_traces`、`Result.load()` 還原 `provenance.jsonl`、`extract_measurement` provenance 均已修復；**但** `trace_summary()` 仍回傳 `dict`（無 `ProvenanceSummary`）、`effects_excluded` 永為 `()`、`render()` 缺 `tier`/`feed-forward`/`Error contribution`、T2 `QECResult`/bundle 缺完整 `ProvenanceTrace`。 |
| `DEF-ENG-012` | 嚴格強制 §27.H 受控詞彙驗證 | **RESOLVED** | — | `vocabulary.py` 與 §27.H v0.2.3 完全對齊（28 效應 + 11 丟棄 + `<namespace>:<term>`）、`spin_cluster.py` 與 `qd_spin_cluster` 已修正、無靜默過濾。 |
| `DEF-ENG-013` | 修復 `pir-0.1.json`、`LogicalBit.frame`、裝置驗證 | **PARTIAL** | `SPEC-ENG-004` | `LogicalBit.frame` 往返已修復；**但** `pir-0.1.json:60` 仍拒絕 `classical_terms` 與 §11 範例，`validate_pir_against_device()`（`pir.py:301–348`）仍只驗熱光功率、漏驗 EO/波片/Stark/heralds。 |
| `DEF-ENG-014` | 補齊編譯器架構與 P1–P6 缺失 | **PARTIAL** | `SPEC-ENG-016`, `SPEC-ENG-018` | `CompilerPass` ABC、`CompileContext` 去光量子化、`MeasurementPattern.draw()`、`synthesize_eo_pm` + `COMP-E050` 已補；**但**缺頂層 `compile()`、`FusionSlot.retries` 仍 `1`、缺 `COMP-E030` 偵測器檢核、`CompileOptions.qec` 與 `entangling_route="auto"` 未實作、缺 `if_bit`/`ClassicalCondition`/P2 `MX`/Clifford+T/signal shifting/P4.5 1q/`ControlProgram`、仍硬寫 `"qd_gen"` 且 `COMP-E060` 衝突未解。 |
| `DEF-ENG-015` | 修復 `RealBackend`、`VirtualBackend`、驅動與校正 | **PARTIAL** | `SPEC-ENG-016`, `SPEC-ENG-010` | `RealBackend(QuantumBackend)` + `configure()`/`experiment()` 與 T0 `multiprocessing` (`workers`/`cache_dir`) 已補；**但** `RealBackend` 仍拒跑 MBQC/CZ、T1/longrun 無多進程、`.run()` 仍忽略 `checkpoint_every_s`、`run_resumable` 仍拒帶 calibration overlay、`TimingController` ABC 未還原、`SimulatedLab.load_feedforward` 仍拋 `BACK-E004`、AC-07 Test C 仍僅測 `mzi_fringe` 比對 `twin.exact()`。 |
| `DEF-ENG-016` | 修復 `decode_events`、`Result` 與跨架構 Plugin | **PARTIAL** | `SPEC-ENG-004`, `SPEC-ENG-012`, `SPEC-API-012` | `Result` (`tomography`, `resources`, `timing`, 加權 `probabilities`, `weights` 存取) 已補（惟有 `SPEC-EXP-004`/`SPEC-ENG-012`）；**但** `decode_events` 仍無 Pauli frame XOR、`plugin_suite.py:79–83` 仍跳過 `qcsope.physics_models`、兩 plugin 全 5 項（L2、`del env`、`PathGenerator` ABC、匯入光量子 `lower_gate_model`、離子阱 `assumptions_zh`）均未解。 |
| `DEF-ENG-017` | 補齊 §17 Noise Budget 完整規格 | **PARTIAL** | `SPEC-EXP-004`, `SPEC-EXP-001` | `sensitivity`、`metric(Result)`、`jitter_and_deadtime` 死時間已補；**但** `VirtualBackend._run_impl` 對 `MBQCProgram` 丟棄 `settings`（FBQC 歸零）、`noise_budget()` 恆排除 `fusion_failure`、`fbqc_noise_budget` 缺 `inclusion`、缺 `shapley`/SPDC/聲子/中心頻率規則、`show()` 僅回傳文字、`AC-10.5`/`AC-12.3` 未補。 |
| `DEF-ENG-018` | §19.1 15 行範例跑通與 9/9 CLI | **PARTIAL** | `SPEC-API-002`, `SPEC-API-015` | 9/9 CLI 子命令、`qs.algorithms`、`draw()`、`to_json(path)`、`from_qasm3` 已實作；**但** `p1_small.qhdl.yaml` 仍單 qubit 無 `fbqc:` 致 §19.1 範例報 `COMP-E020` 崩潰、`qcsope validate` 缺未安裝 plugin 提示。 |
| `DEF-ENG-019` | §20 儀表板與 §21.1 統一 Run Bundle | **PARTIAL** | `SPEC-API-003`, `SPEC-API-004`, `SPEC-API-008`, `SPEC-API-009` | 10 頁（含 `Run`）、`/events`、T0 what-if、`Result.save()`/`write_run_bundle()` 統一均已完成；**但**缺 T1 what-if/QEC 成長動畫/Provenance shot 選擇、`run_resumable` 與 `logical._save_bundle` 未統一、`LogicalResourceReport` 未改名、且 `Result.save()` 在 UI 觸發 JS 崩潰。 |
| `DEF-ENG-020` | CI、依賴、錯誤碼、版本、Tags、文件 | **PARTIAL** | `SPEC-API-013`, `SPEC-API-014` | `web/`、`cpp/CMakeLists.txt`、`bench.yml`、`nightly.yml` 裝 plugins+cpp、`[dev]` 依賴均已完成；**但** `version="0.0.1"`、0 tags、`README.md:11` 仍寫 CP0–CP2、無 `tests/reference/`、`QCSOPE_FORBID_IDEAL=1` 漏 7 目錄、`FORBIDDEN_CALLERS` 漏 4 模組、`ci.yml` 未上傳 `bench-dashboard-3d.json`、殘留 25 個未登錄錯誤碼。 |

### 3.2 EDR 第 4.1 章：15 處死碼清查追蹤

| # | 項目 | 狀態 | 證據 |
|---:|---|---|---|
| 1 | `qcsope/integration/__init__.py` | 合法未啟動（CP17–19） | 維持骨架，合規。 |
| 2 | `qcsope/kernels/*` 與整個 `cpp/` | **UNRESOLVED** | 生產碼 `get_kernel()` 呼叫數仍為 **0**；100% C++ 死碼。 |
| 3 | `PhysicalComponent.validity_warnings()` | **PARTIAL** | 已接線 T0/T1；未接 `RealBackend`/T3/QEC，5/23 元件 `ranges` 仍空。 |
| 4 | `phase_shifter.py` `first_order_response()` | **UNRESOLVED** | 生產碼呼叫數仍為 **0**。 |
| 5 | `eo.py` `edge_fraction()` | **RESOLVED** | 已透過 `effective_voltage()` 接線至 EO L2 與 `pir_runtime`。 |
| 6 | `waveplate.py` `polarization_density()` | **UNRESOLVED** | 仍孤立於 T0 外，由 E4 繞過引擎呼叫。 |
| 7 | `VirtualBackend.checkpoint_every_s` | **UNRESOLVED** | `.run()` 仍完全不讀，僅 `run_resumable()` 讀取。 |
| 8 | `pair_hamiltonian` / `chain_hamiltonian` | **UNRESOLVED** | `plugin_suite.py:80` 仍 `continue` 跳過，生產碼 0 呼叫。 |
| 9 | `noise_budget._RULES["fusion_failure"]` | **PARTIAL** | 僅 `fbqc_noise_budget` 支援；`noise_budget()` 恆以 `fusions=False` 排除且對 `MBQCProgram` 歸零。 |
| 10 | `ParameterUncertainty` | **UNRESOLVED** | 全專案仍 **0 實例化**。 |
| 11 | 6/23 元件模型與 `laser.py` / `electronics.py` | **RESOLVED** | 23/23 全部實作並註冊於 `MODEL_REGISTRY`。 |
| 12 | §8.6 缺失的 4 列 kernel（6 函式） | **PARTIAL** | NumPy + `.npz` 已補；缺 C++ 版、缺 `.npz` schema 標頭、`sellmeier_n`/`fock_amplitudes` 0 生產呼叫。 |
| 13 | `VirtualBackend` `multiprocessing` | **PARTIAL** | T0 已實作 spawn-safe `Pool`；T1 與 `longrun` 仍為 0 行。 |
| 14 | `FusionSlot.retries` | **UNRESOLVED** | `qcsope/compiler/fusion.py:315` 仍寫死 `1`。 |
| 15 | `mesolve` / `dr_rotate` / `sensitivity` / 5 CLI / `Run` 頁 | **RESOLVED** | 五大功能皆已實作（細節缺口分列於各對應編號）。 |

### 3.3 EDR 第 4.2 章：`"experiment"` 狀態層 4 項強制條件追蹤

| 條件 | 要求 | 判定 | 證據 |
|---|---|---|---|
| 條件 1 | 修復 `coupler.py:194`、`waveplate.py:119` 及全專案 `source_layer` 優先序 | **UNRESOLVED** | `qcsope/physics/em/coupler.py:194` 仍寫 `in ("calibration", "runtime")`；`qcsope/physics/components/waveplate.py:119` 仍寫 `== "calibration"`。 |
| 條件 2 | E1–E8 全經 `VirtualBackend` 物理引擎，修復 `source_g2`/`phase_drift` | **UNRESOLVED** | `effects.py` 已修；但 E4（`presets.py:260`）與 E7（L384，`grover_shots=0`）仍繞過 `VirtualBackend`/T0，E1（L189）仍反推相位。 |
| 條件 3 | 消除 `pyproject.toml` `ignore_imports` 循環後門 | **RESOLVED** | `pyproject.toml:124–191` 已達成零 `ignore_imports` 且拆出 `experiment.core` / `experiment.presets`。 |
| 條件 4 | CI 靜態禁止 `tests/experiment/` 與 `tests/dashboard/` 外呼叫 `with_injections()`；禁止持久化 | **UNRESOLVED** | 禁止持久化已成立；**但** CI/tests 無禁止 `with_injections()` 靜態規則，且既有 AST 防線 `test_ac_13_1_injection.py:160` 因 `.glob("*.py")` 漏掃 `experiment/core/*.py`（`SPEC-EXP-005`）。 |

### 3.4 EDR 第 6 章：總驗收閘門（Definition of Done）核查

| 閘門 | 驗收要求 | 狀態 | 失敗原因 |
|---:|---|---|---|
| **1** | `spec.md` 僅含專案擁有者核准之獨立 Spec PR | **PASS** | v0.2.0 還原（#21）+ 核准之 v0.2.1（#22）/ v0.2.2（#26）/ v0.2.3（#31）。 |
| **2** | `QCSOPE_REQUIRE_CPP=1 pytest` 全綠且引擎實際走 C++ 加速 | **FAIL** | 生產碼 0 呼叫 `get_kernel()`、`QCSOPE_REQUIRE_CPP` 未接入 `registry.py`、C++ 缺 5 個以上 kernel。 |
| **3** | `QCSOPE_FORBID_IDEAL=1` 覆蓋全 9 個測試目錄 | **FAIL** | `ci.yml:100` 漏 7 個測試目錄；`FORBIDDEN_CALLERS` 漏 4 個模組。 |
| **4** | `tools/mojo_audit.py` 無豁免、含型別/屬性檢核零錯通過 | **FAIL** | 未檢 49 處動態型別欄位、`object.__setattr__`、`hasattr`、`getattr`、12 列 kernel、`.npz` 標頭，保留 `BOUNDARY` 豁免。 |
| **5** | `import-linter` 在零 `ignore_imports` 條件下通過 | **PASS** | `pyproject.toml:124–191` 零 `ignore_imports`。 |
| **6** | §19.1 15 行範例、9/9 CLI、10/10 Dashboard、`Result.save()` → Dashboard 正常 | **FAIL** | §19.1 範例在 `p1_small` 報 `COMP-E020`；`Result.save()` 進 Dashboard Results 頁觸發 `web/app.js:16` JS 崩潰。 |
| **7** | 零 `verified: true` 掛 `xfail`、零自相矛盾報告、零繞過引擎 preset、零未接線死碼 | **FAIL** | `C12`/`C2`/`C4` 仍掛 `xfail`；pump-drift 延遲自相矛盾；FBQC `noise_budget` 歸零；E4/E7 繞過引擎；11 處死碼仍未接線。 |

---

## 四、前次稽核報告 `AUDIT-0001-523e156.md`（41 項）狀態總表

| 原編號 | 原嚴重度 | 狀態 (`bfd29a5`) | 說明 |
|---|---|---|---|
| `SPEC-PROV-001` | High | **RESOLVED** | `spin_cluster.py` 改用 §27.H v0.2.1 詞彙；`qd_spin_cluster` 補上 `ApproximationStep`。 |
| `SPEC-PROV-002` | High | **RESOLVED** | 兩 plugin 全面改用 spec v0.2.1 `<namespace>:<term>` 命名空間詞彙。 |
| `SPEC-PROV-003` | High | **PARTIAL** | `program.trace()`、T0/T1/Real/Plugin `op_traces`、`Result.load()` 還原已修；剩 `ProvenanceSummary`、`effects_excluded`、`render()` 缺欄與 T2 bundle。 |
| `SPEC-PROV-004` | Medium | **RESOLVED** | `extract_measurement()` 已填 `effects_included`/`params`/`approximations` 並持久化快取。 |
| `SPEC-PROV-005` | Medium | **RESOLVED** | T1 `mbqc_result()` 與跨架構 plugin 均正確宣告 `independence_assumptions`。 |
| `SPEC-ENV-001` | Critical | **RESOLVED** | 已實作 `OUProcess` 溫漂（符合 v0.2.2）與共享 `OneOverFProcess` 1/f 振動。 |
| `SPEC-ENV-002` | High | **PARTIAL** | 已接線 T0/T1；漏接 `RealBackend`/T3/QEC，5/23 元件 `ranges` 仍空，缺 `ParameterUncertainty`。 |
| `SPEC-ENV-003` | Medium | **RESOLVED** | `electronics.py` 實作 `LatencyModel` / `total_feedforward_latency` 與 §5.4 預設 `(5,10,10,1) ns`。 |
| `SPEC-ENV-004` | Low | **RESOLVED** | `sellmeier.py` 補齊完整 Ciddor `RH` 與壓縮因子 `Z` 並自環境讀取。 |
| `SPEC-ENV-005` | Low | **RESOLVED** | `eo.py` `edge_fraction()` 已接線至 EO L2 `derive_dynamics()` 與 `pir_runtime`。 |
| `SPEC-ENV-006` | Low | **RESOLVED** | `env_model.py` 改用 `rng.spawn()`（其他模組 `default_rng` 另列 `SPEC-ENG-017`）。 |
| `SPEC-QHDL-001` | High | **RESOLVED** | 已於 spec v0.2.1 正式合法化（惟附帶條件 1/2/4 未達標，另列 `SPEC-QHDL-005` / `SPEC-EXP-005`）。 |
| `SPEC-QHDL-002` | High | **RESOLVED** | `PhysicalComponent` ABC 與 6 種 `ComponentAction` 已對齊 §6.5 v0.2.3。 |
| `SPEC-QHDL-003` | High | **RESOLVED** | 光量子 23/23 元件 `failure_modes()` 已全面對齊 §18（plugin 殘留列 `SPEC-API-012`）。 |
| `SPEC-QHDL-004` | Medium | **RESOLVED** | 6 元件全部實作並註冊，`qd_single_photon_source` 已對齊 `L0–L2`。 |
| `SPEC-ENG-001` | High | **PARTIAL** | `mesolve` / `correlation_2op` 已補；缺非物理態 `SIM-E002` 檢核、`qd_master.py` 未接、無 QuTiP 驗證。 |
| `SPEC-ENG-002` | High | **PARTIAL** | NumPy + `.npz` 已補；無 C++ 版、`sellmeier_n`/`fock_amplitudes` 0 呼叫、`.npz` 無 schema 標頭。 |
| `SPEC-ENG-003` | High | **RESOLVED** | `extract_rotation` (`dr_rotate`) 已實作於 `channels/extraction.py:321–440`。 |
| `SPEC-ENG-004` | High | **PARTIAL** | `LogicalBit.frame` 往返已修；`pir-0.1.json` 仍拒 `classical_terms`、缺 `decode_events` Pauli frame XOR。 |
| `SPEC-ENG-005` | High | **RESOLVED** | `RealBackend(QuantumBackend)` 與 `configure()`/`experiment()` 已實作。 |
| `SPEC-ENG-006` | High | **PARTIAL** | 4 成員與加權機率/存讀已補；但 FBQC `noise_budget()` 歸零（`SPEC-EXP-004`）且 `origin` 遺漏（`SPEC-ENG-012`）。 |
| `SPEC-ENG-007` | Medium | **RESOLVED** | Python 與 C++ `frame_inject` 皆已還原為 `u64[n,w,4]`。 |
| `SPEC-ENG-008` | Medium | **PARTIAL** | 多數已補；`output_distribution` 仍不接受 `Sequence[MixedInput]` 且 `_blocks()` 繞過 `SIM-E001`。 |
| `SPEC-ENG-009` | Medium | **PARTIAL** | 抽樣層析與 `SIM-E004` 已修；T1 仍拒非破壞性 instrument 並拋 `SIM-E005`（`SPEC-ENG-014`）。 |
| `SPEC-ENG-010` | Medium | **PARTIAL** | `CompilerPass`、`synthesize_eo_pm`、T0 `workers`/`cache_dir` 已補；T1/longrun 無多進程。 |
| `SPEC-QEC-001` | High | **PARTIAL** | 6-ring 電路層已實作；但含噪 `Tableau` 交叉驗證僅測 `d=2`、未測 `d=3`。 |
| `SPEC-QEC-002` | High | **PARTIAL** | `hardware_latency_model()` 與定點疊代已補；但在 pump drift 下遭 `p.joint[0]` 破壞（`SPEC-QEC-007`）。 |
| `SPEC-QEC-003` | High | **PARTIAL** | 每光子延遲與區域翻轉群組已補；`LatticeErrorModel.sample()` 仍不用 `FrameSimulator`。 |
| `SPEC-QEC-004` | Medium | **PARTIAL** | `queue_waits()` 仍為跨 shot 平均常數斜坡，非隨機每層佇列。 |
| `SPEC-QEC-005` | Medium | **PARTIAL** | `h`/`s`/`cnot` 已改開邊界 T2 模擬；`measure`/`idle`/`t`/`LogicalResourceReport` 未修。 |
| `SPEC-QEC-006` | Medium | **PARTIAL** | 誠實指標與 `SeedSequence` 已補；新引入空 run `p_cond` 誤差（`SPEC-QEC-008`）。 |
| `SPEC-EXP-001` | High | **PARTIAL** | `sensitivity`、`metric(Result)`、死時間已補；`MBQCProgram` 歸零、缺 SPDC/聲子、`fusion_failure` 與 `show()` 未完。 |
| `SPEC-EXP-002` | Medium | **RESOLVED** | `source_g2` 已依 L1/L2 分流（L2 反推 `excitation.pulse_fwhm`）。 |
| `SPEC-EXP-003` | Low | **RESOLVED** | `decoder_latency` 已映射至 `realtime_decoder.clock_frequency`。 |
| `SPEC-API-001` | High | **RESOLVED** | 9/9 CLI 子命令全數實作完成。 |
| `SPEC-API-002` | High | **PARTIAL** | API 補齊，但 §19.1 範例在 1-qubit `p1_small.qhdl.yaml` 仍報 `COMP-E020`。 |
| `SPEC-API-003` | High | **PARTIAL** | 10 頁（含 `Run`）、`/events`、T0 滑桿已補；缺 T1 what-if、QEC 成長動畫、Provenance shot 選擇。 |
| `SPEC-API-004` | High | **PARTIAL** | `Result.save()` 與 `write_run_bundle()` 統一；`run_resumable` / `logical._save_bundle` 未統一且有 `SPEC-API-008/009`。 |
| `SPEC-API-005` | Medium | **PARTIAL** | 已移除 `preset="ideal"`；`shor15_t1` `quick` 仍 4 條件 shot、`test_ac_16_2_bench.py` 只跑 3/10。 |
| `SPEC-API-006` | Medium | **PARTIAL** | 移除 `# mojo: mutable-state` 與補 `[dev]`；`mojo_audit.py` 稽核仍多處漏網。 |
| `SPEC-API-007` | Low | **RESOLVED** | `web/`、`cpp/CMakeLists.txt`、`bench.yml`、`nightly.yml` 均已對齊 §23.1 / §24.4。 |

---

## 五、所有其餘未解決之現行缺失摘要（接續編號）

以下列出上表已標記、屬 EDR 深化盤點（未在 `AUDIT-0001` 獨立編號）之未結規格缺失，與第二節 12 項新違規及第四節 20 項 `PARTIAL` 合計共 **46 項**：

- **`SPEC-ENG-013` [Critical]** (`DEF-ENG-001`)：全模擬引擎 `get_kernel()` 呼叫為 0，`cpp/` C++ 後端 100% 死碼，`QCSOPE_REQUIRE_CPP=1` 未接入 `registry.py`（§8.6、AC-16.1）。
- **`SPEC-ENV-008` [Critical]** (`DEF-PHYS-005`)：T0 無光譜相位 $\phi(\omega)$ 與波導 GVD 傳播；E4/E7 仍繞過 `VirtualBackend` 與 T0（§7.2、§7.8、§8.1、§18）。
- **`SPEC-QEC-010` [Critical]** (`DEF-PHYS-004`)：`direct_fusion_erasures()` 未呼叫 `T1Engine`（§14.2、AC-11.9）。
- **`SPEC-ENV-009` [High]** (`DEF-PHYS-006`)：T1 `fbqc.py` 無 `with_crosstalk`；`t1/engine.py` `env=None` 預抽 herald 且 `modules.py` `preparation()` `del env`（P10、§7.16、§9.6）。
- **`SPEC-ENV-010` [High]** (`DEF-PHYS-011`)：缺 `presets/literature_2026.yaml`、`p2_fbqc_small` 參數失準缺 `phonon`、缺 `C10/16/17`、未查證常數無警告、`C12/C2/C4` 掛 `xfail`（§5.2、§22、§27.E/F）。
- **`SPEC-QHDL-005` [High]** (EDR Ch.4.2 條件 1 & 4)：`coupler.py:194`、`waveplate.py:119` 忽略 `"experiment"` 層；CI 缺禁止外部測試呼叫 `with_injections()` 防線（§6.3、§18）。
- **`SPEC-ENG-014` [High]** (`DEF-ENG-005`)：T1 拒跑 1→1 / 2→2 非破壞性 instrument、拋未登錄 `SIM-E005`、N-D `psi` 缺 `PauliFrame`、`_purif[id(prep)]` GC 位址汙染（§8.3、§27.B）。
- **`SPEC-ENG-015` [High]** (`DEF-PHYS-009`, `DEF-ENG-010`)：`fusion_II_boosted` / `encoded_fusion_22` 規格不符、`interpolation_error=0.0` 硬編碼、缺 `~/.qcsope/cache/channels/` 預設快取與 `extract_preparation(engine, cache_dir)`（§9.3、§9.4、§9.6）。
- **`SPEC-ENG-016` [High]** (`DEF-ENG-014`, `DEF-ENG-015`)：編譯器多項缺失（頂層 `compile()`、`FusionSlot.retries=1`、偵測器 `COMP-E030`、`if_bit`/P2 `MX`/Clifford+T/P4.5 1q）；`RealBackend` 拒跑 MBQC/CZ、`TimingController` ABC 破壞、`SimulatedLab.load_feedforward` 拋 `BACK-E004`、`.run()` 忽略 `checkpoint_every_s`（§10、§12）。
- **`SPEC-ENV-011` [Medium]** (`DEF-PHYS-010.1/.2/.8`)：`plan.py` analytic 回傳 L0 與 `uncertainty=0.0`、`twin_level` 虛報 `V3`/`"real"`、耦合器 L3 用 1D EIM、光纖連線漏損耗且延遲非排程導出、QD L2 缺 3 能階與 `σ_tune`、SPDC 缺 `bbo`/溫度/`GaussianWavepacket`、`first_order_response()` 0 呼叫（§4.5、§7、§10.6）。
- **`SPEC-ENV-012` [Medium]** (`DEF-PHYS-012`)：儀表板與分析報告全面缺 B1 驗證平台警示，marker 稽核限 `-k ac_03`（§5.3.1）。
- **`SPEC-API-012` [Medium]** (`DEF-ENG-016`)：`plugin_suite.py` 跳過 `qcsope.physics_models`；兩跨架構 plugin 缺 L2、`del env`/`del options`、非 `PathGenerator`、匯入光量子 `lower_gate_model`、離子阱 `assumptions_zh` 英文且含非 §18 `failure_modes_`（§5.5、§6.5、AC-15）。
- **`SPEC-API-013` [Medium]** (`DEF-ENG-020`)：`QCSOPE_FORBID_IDEAL=1` 漏 7 目錄、`FORBIDDEN_CALLERS` 漏 4 模組、缺 `tests/reference/`、殘留 25 個未登錄錯誤/警告碼（§23.1、§24.3、§27.B）。
- **`SPEC-ENG-017` [Medium]** (P7)：7 處核心模組仍用 `np.random.default_rng(...)` 而非 `SeedSequence`（§3 P7）。
- **`SPEC-API-014` [Low]** (`DEF-ENG-020`)：`version="0.0.1"`、0 個 git tag、`README.md:11` 過時、`ci.yml` 未上傳 `bench-dashboard-3d.json`（§21.1、§24.4、§25.1）。
- **`SPEC-API-015` [Low]** (`DEF-ENG-018`)：`qcsope validate` 缺未安裝 plugin 錯誤提示（§19.3）。
- **`SPEC-ENG-018` [Low]** (`DEF-ENG-014`, `DEF-ENG-019`)：`mbqc.py:332` 硬寫 `"qd_gen"`、`COMP-E060` 語意衝突、`real.py` `"source": "lab"` 未區分 `"hardware"`/`"mocklab"`（§10.9、§11、§21.1）。

---

## 六、優先修復建議順序

1. **立即止血（新引入 Critical/High 退化）**：`SPEC-QEC-007`（pump drift 切片 `p.joint[0]`）、`SPEC-EXP-004`（FBQC `MBQCProgram` 丟棄 `ExecutionSettings`）、`SPEC-API-008`（`Result.save()` 在 UI 崩潰）、`SPEC-EXP-005`（AST 防線 `.glob` → `rglob`）、`SPEC-QEC-008`（Shor 空 run `0.0`）、`SPEC-ENG-011`（`FockEngine` `_blocks()` 繞過 `SIM-E001`）、`SPEC-ENG-012`（`Result.origin`）。
2. **紅線物理與死碼清零**：`SPEC-ENG-013`（全引擎接線 `KernelRegistry` 啟用 C++）、`SPEC-ENV-008`（T0 光譜相位與 E4/E7 走引擎）、`SPEC-QEC-010`（AC-11.9 呼叫 `T1Engine`）、`SPEC-QHDL-005`（`coupler.py`/`waveplate.py` 修復 `source_layer` + CI 防線）、`SPEC-ENV-010`（移除 `xfail` 並補 `literature_2026.yaml` 與 `C10/16/17`）。
3. **收斂剩餘合規與 DoD 閘門**：`SPEC-API-002`（§19.1 旗艦範例在 `p1_small` 原封不動跑通）、`SPEC-API-013`（CI `QCSOPE_FORBID_IDEAL=1` 全覆蓋與錯誤碼清理）、`SPEC-API-006`（嚴格 Mojo 稽核）、`SPEC-ENG-014/015/016`。
