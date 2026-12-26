# Bug 清單（第二輪）· Bug List, Round 2

**[中]** 2026-12-25 由 9 個代理逐條對照 `spec.md`、複查[第一輪](bug.md)的修復並重新找 bug；修復後再由 2 個代理獨立複核（R2-V-*）。每一筆都附重現方式；修復者先重現、再試著推翻，才動手修改。編號前綴 R2 在測試與 commit 中使用（例如 R2-D-01）。內文的行號是審查時的版本（3afa3d8）。
**[EN]** Compiled on 2026-12-25 by nine agents who checked `spec.md` clause by clause, re-checked the fixes of [round 1](bug.md) and looked for new bugs; two more agents then reviewed the fixes (R2-V-*). Every entry was reproduced; the fixer reproduced and tried to refute each one again before changing code. Tests and commits use the prefix R2. Line numbers refer to 3afa3d8; `/home/user/audit2/…` and bare script names are scratch files outside the repository.

## 統計 · Summary

| 區域 Area | High | Medium | Low | 合計 |
|---|---:|---:|---:|---:|
| 硬體描述、單位、前端 QHDL, units, front end | 2 | 5 | 12 | 19 |
| 物理模型 Physics models | 1 | 4 | 5 | 10 |
| 引擎、kernel、通道萃取 Engines, kernels, channels | 0 | 5 | 7 | 12 |
| 編譯器 Compiler | 2 | 5 | 5 | 12 |
| 後端、結果、實驗 Backends, results, experiments | 2 | 7 | 10 | 19 |
| 糾錯、演算法、分析 QEC, algorithms, analysis | 0 | 4 | 7 | 11 |
| 真實硬體整合 Real-hardware integration | 2 | 5 | 3 | 10 |
| 指令列、儀表板、文件 CLI, dashboard, docs | 2 | 5 | 10 | 17 |
| 外掛、測試、CI Plug-ins, tests, CI | 1 | 5 | 5 | 11 |
| 複核修復時找到 Found when the fixes were reviewed | 1 | 2 | 2 | 5 |
| **合計 Total** | 13 | 47 | 66 | 126 |

狀態 Status: fixed 126

A-18 與 C-04、G-09 與 H-17 是兩位審查者各自發現的同一個問題 / were found twice.

## 索引 · Index

| 編號 ID | 嚴重度 | 問題 | 狀態 Status |
|---|---|---|---|
| R2-A-01 | High | 加熱器 `range` 沒檢查單位：漏寫或寫錯單位會下達 47.5 W，並變成實驗室安全上限 | fixed |
| R2-A-02 | High | 製程偏差加在「來自模板」的欄位時，以 0 為標稱值（波導寬變成 6.9 nm） | fixed |
| R2-B-01 | High | 量子點不可區分度 M 在 L1 與 L2 定義不同，HOM 可見度差約 g2 | fixed |
| R2-D-01 | High | `multiplexing="auto"` 在排程前就決定 M，之後誤報 COMP-E060 | fixed |
| R2-D-03 | High | 沒有使用 §10.3 的 Rx 分解規則，`rx` 多花 3 個節點，預設編譯甚至失敗 | fixed |
| R2-E-01 | High | 故障注入在模型不含該效應的精度層級默默無效 | fixed |
| R2-E-02 | High | FBQC 路線的 `model_uncertainty` 把校正不確定度抵銷掉 | fixed |
| R2-G-01 | High | 儀器查詢途中按 Ctrl-C，之後的讀值都錯位成別的通道 | fixed |
| R2-G-04 | High | 電光驅動值的單位不是 "V" 時，跳過安全限制直接送到 FPGA | fixed |
| R2-H-01 | High | 重複使用 `--out` 時，頁面顯示上一次電路的結果 | fixed |
| R2-H-02 | High | 切換資料包後，已存的 bundle 變成另一個裝置並誤報雜湊不符 | fixed |
| R2-I-01 | High | 超導裝置用 `ideal` 預設時，結果仍明顯錯誤且沒有警告 | fixed |
| R2-V-03 | High | 把執行存進已有別的執行的資料夾時，會刪掉使用者自己的檔案（H-01 的修復引起） | fixed |
| R2-A-03 | Medium | 列出的校正檔屬於另一顆晶片時被默默丟掉，沒有 QHDL-E014 | fixed |
| R2-A-04 | Medium | `from_qasm3` 不接受 11 個 stdgates 閘與大多數 `if` 寫法 | fixed |
| R2-A-05 | Medium | `fbqc`、`gate_model` 參照不存在的元件也能通過 validate，之後噴 KeyError | fixed |
| R2-A-06 | Medium | 連線的 `medium` 拼錯字時，光纖損耗默默消失 | fixed |
| R2-A-07 | Medium | 重複套用 override 時，較舊的萬用字元值仍可能生效 | fixed |
| R2-B-02 | Medium | SPDC 的 idler 套用了與 signal 同號的頻率偏移，失諧時仍顯示完美干涉 | fixed |
| R2-B-03 | Medium | `phonon_assisted`、`above_band` 激發方式被默默當成共振激發計算 | fixed |
| R2-B-04 | Medium | SPDC 波長超出晶體 Sellmeier 適用範圍時沒有 QHDL-W004 | fixed |
| R2-B-05 | Medium | 簡併 type-0/I SPDC 的純度取決於任意的數值框大小 | fixed |
| R2-C-01 | Medium | T1 條件化組裝的權重有偏差，文件卻稱無偏 | fixed |
| R2-C-02 | Medium | 純化分量不可能成功時，條件化組裝噴 IndexError | fixed |
| R2-C-03 | Medium | 損壞的萃取快取檔讓之後每次執行都當掉，而不是重算 | fixed |
| R2-C-04 | Medium | C++ kernel 遇到不一致的形狀會越界讀寫或讓程序當掉 | fixed |
| R2-C-05 | Medium | 接受不可能存在的 Gram 矩陣；boosted fusion 自己還會造出一個 | fixed |
| R2-D-02 | Medium | 自動 M 只看目標函數最佳的方案，誤報 COMP-E030 | fixed |
| R2-D-04 | Medium | 排程忽略重試時間：節點還沒完成就先量測，產生器峰值也低估 | fixed |
| R2-D-05 | Medium | 前饋光子找不到最短延遲線時，不會改用較長的空閒延遲線 | fixed |
| R2-D-06 | Medium | 排程之後沒有重新檢查 `max_photon_loss` | fixed |
| R2-D-07 | Medium | 直接路線的預估成功率忽略 SPDC 的預告機率（高估近一倍） | fixed |
| R2-E-03 | Medium | 加權結果用 Wald 而非 Wilson 區間，涵蓋率只有 64% | fixed |
| R2-E-04 | Medium | 兩個 overlay 同名時，bundle 默默遺失一個 | fixed |
| R2-E-05 | Medium | 覆寫 bundle 後殘留上一次的 noise_budget.json 與 qec/ | fixed |
| R2-E-06 | Medium | 可續跑的執行沒把 compile_options 寫進 manifest | fixed |
| R2-E-07 | Medium | 先注入相位漂移再設定晶片溫度，該元件的溫度變化會遺失 | fixed |
| R2-E-09 | Medium | 加權結果的 `class_fraction` 與 `accepted_fraction` 互相矛盾 | fixed |
| R2-E-12 | Medium | `load_result` 接受任何 schema 版本 | fixed |
| R2-F-01 | Medium | `state_tomography(settings=…, shots=N)` 默默忽略 settings | fixed |
| R2-F-05 | Medium | QEC 資源報告漏算 6-ring 組裝，trace 卻稱已計入 | fixed |
| R2-F-06 | Medium | `qcsope qec` 沒有告知裝置高於閾值 | fixed |
| R2-F-07 | Medium | 預設實驗 E4 沒有量到 H 閘輸出的相干性 | fixed |
| R2-G-02 | Medium | 電極離波導 500 µm、加熱器放錯位置，LVS 仍回報 0 個問題 | fixed |
| R2-G-03 | Medium | 閉環校正結束後加熱器仍開著（回答「否」或 Ctrl-C 也一樣） | fixed |
| R2-G-05 | Medium | 嚴格模式仍默默使用替代的 PDK 與 3D 外形 | fixed |
| R2-G-06 | Medium | 載板比封裝還大，組裝檢查仍說可以組裝 | fixed |
| R2-G-07 | Medium | 機櫃放得下 UPS 但放不下下一台時，`assemble` 永不結束 | fixed |
| R2-H-03 | Medium | 選到損壞的執行時，頁面仍留著上一個執行的圖表 | fixed |
| R2-H-04 | Medium | QEC 動畫沒取消，把舊執行的錯誤畫到新執行上 | fixed |
| R2-H-05 | Medium | Device 頁的參數面板仍是上一個裝置的元件 | fixed |
| R2-H-06 | Medium | 什麼都沒量到的校正仍把 twin 等級升到 V3 | fixed |
| R2-H-07 | Medium | 「高於閾值」等結果警告在命令列與儀表板都看不到 | fixed |
| R2-I-02 | Medium | 外掛的 noise budget 漏掉主要的誤差來源 | fixed |
| R2-I-03 | Medium | 殘餘 ZZ 耦合沒有補償，註解卻說有 | fixed |
| R2-I-04 | Medium | 外掛的 provenance 漏列實際模擬的元件與效應 | fixed |
| R2-I-05 | Medium | 多光子基元缺少規格要求的 1% 擾動測試 | fixed |
| R2-I-06 | Medium | 理想閘防護可以被繞過，部分理想矩陣不在 `gatedefs` | fixed |
| R2-V-01 | Medium | 裝置的 fusion 模組很少時，自動 M 仍會漏掉可行的 M 並誤報 COMP-E030（D-01 殘留） | fixed |
| R2-V-04 | Medium | 修改載入結果的 manifest 再存檔，會刪掉該執行自己的文件（E-13 殘留） | fixed |
| R2-A-08 | Low | 校正檔的未知欄位回報 E013，而不是規格的 E012 | fixed |
| R2-A-09 | Low | 校正條件（如晶片溫度）既沒檢查也沒保存 | fixed |
| R2-A-10 | Low | `psd_model: table` 能通過驗證，但沒有實作 | fixed |
| R2-A-11 | Low | 兩個隨附裝置與 §5.2 預設值不同，文獻參數表也不完整 | fixed |
| R2-A-12 | Low | 程式裡 327 個帶錯誤碼的錯誤有 231 個沒有修正提示 | fixed |
| R2-A-13 | Low | YAML 1.1 的 yes/no/on/off 仍被當成布林值 | fixed |
| R2-A-14 | Low | 無因次值的等價寫法得到不同雜湊 | fixed |
| R2-A-15 | Low | 負的或無限大的有效期、無限大的重複率、非十六進位的雜湊被接受 | fixed |
| R2-A-16 | Low | override 不接受 NumPy 整數與 float32 | fixed |
| R2-A-17 | Low | 單位文法允許的 `mdeg`、`mdB` 被拒絕 | fixed |
| R2-A-18 | Low | C++ `lindblad_rhs` 遇到空的密度矩陣會讓整個程序當掉（與 C-04 相同） | fixed |
| R2-A-19 | Low | 五種元件型別只引用教科書或理論，沒有實驗文獻 | fixed |
| R2-B-06 | Low | `free_space_path` 忽略自己的 runtime 溫度 | fixed |
| R2-B-07 | Low | 缺少參考波長時，`n_eff_slope`、`wavelength_exponent` 默默失效 | fixed |
| R2-B-08 | Low | 光纖 `dn_dT: 0` 被當成沒填 | fixed |
| R2-B-09 | Low | `blinking.on_rate` = 0 變成永不閃爍，而不是永遠暗態 | fixed |
| R2-B-10 | Low | 三個參數被接受但沒有任何模型使用，也沒說明 | fixed |
| R2-C-06 | Low | T1 的 erasure 記錄會漏掉另一個 qubit，並留下過期旗標 | fixed |
| R2-C-07 | Low | C++ `dilate_lossy` 在損耗接近 0 時不滿足么正，超出容差 | fixed |
| R2-C-08 | Low | 萃取函式的 `overrides` 拼錯字被忽略 | fixed |
| R2-C-09 | Low | 萃取函式的參數順序與 §9.3、§9.6 不同 | fixed |
| R2-C-10 | Low | T3 上限是 12 個邏輯 qubit，規格是 16 | fixed |
| R2-C-11 | Low | 內插格點沒寫進 trace；超出格點的環境被默默夾住 | fixed |
| R2-C-12 | Low | 一致性測試向量缺少 §27.D 要求的邊界情況 | fixed |
| R2-D-08 | Low | `fusion_boosting=0` 被當成 "auto" | fixed |
| R2-D-09 | Low | 直接與後選擇路線的 `duration_s` 是 0 | fixed |
| R2-D-10 | Low | `entangling_route="auto"` 忽略目標函數，且比較不同性質的數字 | fixed |
| R2-D-11 | Low | 後選擇 PIR 的時槽內偏移是負的 | fixed |
| R2-D-12 | Low | 熱光模組在穩定時間內被重複用於不同角度 | fixed |
| R2-E-08 | Low | `model_uncertainty` 對接受率類指標回報統計誤差 0 | fixed |
| R2-E-10 | Low | `Job.id` 會重複 | fixed |
| R2-E-11 | Low | 規格 §12.4 寫的 `RealBackend(drivers=MockLab(...))` 不能用 | fixed |
| R2-E-13 | Low | 載入再存檔時，默默遺失 bundle 內的檔案 | fixed |
| R2-E-14 | Low | 有效樣本數很小時，加權 `fidelity_to`、`tvd` 的數值錯誤 | fixed |
| R2-E-15 | Low | MockLab 的時間標記洩漏模擬真相 `true_cause` | fixed |
| R2-E-16 | Low | `VirtualBackend` 參數順序與規格不同，且不檢查錯誤值 | fixed |
| R2-E-17 | Low | 非整數的 shots 與 seed 被截斷 | fixed |
| R2-E-18 | Low | 存入別的結果後殘留 job.json，`resume` 會蓋掉新結果 | fixed |
| R2-E-19 | Low | 腳本沒有 `__main__` 保護且 `workers=2` 時永不結束 | fixed |
| R2-F-02 | Low | `qec_doc(resource=X)` 標示 X，卻計算另一種晶格 | fixed |
| R2-F-03 | Low | `threshold_verdict` 對 rhg 使用 6-ring 的閾值 | fixed |
| R2-F-04 | Low | 預告機率為 0 時 `device_qec_model` 除以零 | fixed |
| R2-F-08 | Low | 多參數掃描只保留最後一個參數的閾值估計 | fixed |
| R2-F-09 | Low | 相鄰 seed 的 `shor_factor` 重複使用相同的 shots | fixed |
| R2-F-10 | Low | `qec_threshold_report` 無法判定時寫成「否」與「接近閾值」 | fixed |
| R2-F-11 | Low | 掃描該精度層級忽略的參數時，默默沒有效果 | fixed |
| R2-G-08 | Low | CSV 匯入忽略後面幾列不同的生命週期，停產零件仍顯示供應中 | fixed |
| R2-G-09 | Low | `qcsope parts <不存在的型別>` 回報 0 個零件且視為成功 | fixed |
| R2-G-10 | Low | `data check` 把沒改過的安全範本算成真實資料 | fixed |
| R2-H-08 | Low | `qec --shots inf` 噴原始 Python 錯誤 | fixed |
| R2-H-09 | Low | Run 頁對 QEC、校正等執行顯示錯誤的理由 | fixed |
| R2-H-10 | Low | 沒有資料的圖表仍畫出虛構的座標軸 | fixed |
| R2-H-11 | Low | 已校正的執行，Twin 頁的校正歷史是空的 | fixed |
| R2-H-12 | Low | Provenance 頁把 `true_cause` 顯示成數字 | fixed |
| R2-H-13 | Low | README 的 fusion 抹除率是舊數字 | fixed |
| R2-H-14 | Low | AC-17.8、AC-17.9 的測試命名不符規格 | fixed |
| R2-H-15 | Low | `qcsope qec` 的輸出沒有規格要求的 p_L 對 p 曲線 | fixed |
| R2-H-16 | Low | Machine 頁不會跟著選取的執行切換 | fixed |
| R2-H-17 | Low | 與 G-09 相同（`parts` 的未知型別） | fixed |
| R2-I-07 | Low | E6–E8 繞過 VirtualBackend，且缺少規格要求的測試 | fixed |
| R2-I-08 | Low | E2 的保真度損失係數不準（與 F-07 同因） | fixed |
| R2-I-09 | Low | bench 的 hom_scan 量的是理想分光器，卻標成 literature_2026 | fixed |
| R2-I-10 | Low | 外掛元件型別名稱重複時被默默忽略 | fixed |
| R2-I-11 | Low | CI 與發布流程未達 §24.4、§24.5、§25.1 | fixed |
| R2-V-02 | Low | 重試的組裝與 edge fusion 撞在同一時槽時，可行的程式被拒絕（D-04 的修復引起） | fixed |
| R2-V-05 | Low | 設定 `max_resources` 時，束搜尋可能拒絕其實可行的計畫 | fixed |

## 硬體描述、單位、前端 QHDL, units, front end

### R2-A-01  加熱器 `range` 沒檢查單位：漏寫或寫錯單位會下達 47.5 W，並變成實驗室安全上限

**[EN]** Heater `range` unit is never checked; a missing or wrong unit commands 47.5 W and becomes the lab safety limit

- Status: fixed
- Kind: spec-violation / leftover of HW-02, HW-12 (same mistake in the control declaration)
- Severity: High
- Spec: §6.2 "A dimension mismatch MUST raise QHDL-E010" (spec.md:603), §6.6 E010; §6.1 example `range: {min: 0, max: 60, unit: mW}`
- Location: qcsope/hardware/fieldparse.py `_parse_scalar` kind `control` -> `_parse_range(ctx, raw["range"], None, None)` (dim None = accept anything)
- Reproduce: p10.py, p11.py: in p1_single_qubit set both `mzi_q0.design.control.*.range` to `{min: 0, max: 60}` (no unit), or `unit: V`; run H, 20000 shots, preset literature_2026.
- Actual: `validate` has no error. PIR: `external_phase.power = 47.50 W`, `internal_phase.power = 3.00 W` (mW case: 7.4 / 11.4 mW). P(0) for seeds 1,2,3 = 0.704 / 0.298 / 0.496 against 0.562 / 0.485 / 0.477 with mW (about 11000 counts each, sigma 0.005). `safety._design_limits` gives `mzi_q0.internal_phase.power` a limit of [0, 60] W, so the HW-E001 guard would allow it too (limit table observed, no instrument run made). `unit: nm` is also accepted and fails later with COMP-E050 "did not converge".
- Expected: QHDL-E010 at load.
- Suggested fix: check the range against the dimension of the actuator's runtime field (`power` -> W).

### R2-A-02  製程偏差加在「來自模板」的欄位時，以 0 為標稱值（波導寬變成 6.9 nm）

**[EN]** A fabrication deviation on a field that comes from a template is applied to nominal 0

- Status: fixed
- Kind: new bug
- Severity: High
- Spec: §6.3 rules 1-2 (deviation from the design nominal; spec.md:630-631)
- Location: qcsope/hardware/device.py `_realize`: `nominal = ... if nom_fv is not None ... else 0.0`
- Reproduce: p6.py `neff`, p1.py `template nominal + deviation`: p1_single_qubit `rail0` has `cross_section: {ref: wg_sin_925}` (width 700 nm) and no own `width`; add `fabrication: {width_deviation: {distribution: normal, sigma: 10, unit: nm}}`.
- Actual: no diagnostic; `rail0.width` = 6.89 nm (`fabrication_sampled`) and it hides the template's 700 nm; n_eff 1.4516 instead of 1.7402, group delay 24.4 ps instead of 35.2 ps. With sigma 1e-6 nm the run stops with PHYS-E003 (mode below cutoff).
- Expected: 700 nm + deviation. No shipped device has this combination (p2.py scan), but it is the natural way to use a template.
- Suggested fix: take the nominal through the template ref; if there is none, raise E011 instead of using 0.

### R2-A-03  列出的校正檔屬於另一顆晶片時被默默丟掉，沒有 QHDL-E014

**[EN]** A listed calibration overlay for another instance is dropped without a word

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §6.6 QHDL-E014 "overlay does not match device design hash / instance id"
- Location: device.py `Device.realize` and `validate_qhdl` (`if cal.applies_to_instance in (None, rd.instance_id)`)
- Reproduce: p8.py `cal-only`: list a calibration with `applies_to.instance_id: chip_B`, (a) with no instance overlay, (b) with an instance overlay `chip_A`.
- Actual: `qcsope validate` prints OK, 0 warnings, rc 0; `det_r0.system_efficiency` stays 0.95 (design), not the calibrated 0.1; twin_level V1. The same overlay given to `with_calibration` raises E014.
- Expected: E014 (at least a warning) when a listed calibration matches no listed instance. The docstring describes the filtering, which is sensible for choosing among several listed chips, but not for a calibration that matches none.

### R2-A-04  `from_qasm3` 不接受 11 個 stdgates 閘與大多數 `if` 寫法

**[EN]** `from_qasm3` rejects 11 stdgates.inc gates and most `if` statements

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §19.2 (spec.md:2287-2289): the subset is `qubit`, `bit`, stdgates.inc, `measure`, `reset`, `if`
- Location: qcsope/frontend/qasm3.py `_GATES`, `_apply` (`_Z_ANGLE`), `_statements` (braces)
- Reproduce: p3.py
- Actual: QASMUnsupported for `id sx u2 cy ch cp cphase crx cry crz cu`; for `if (c[0]) x q[1];`, `if (c[0]) h q[1];`, `if (c[0]==0) z q[1];`, and for every braced `if (c[0]) { ... }`. `QuantumCircuit.if_bit` already supports conditioned x/h and value 0, so the reader is behind the API. `bit d = measure q[0];` is refused as well. The module docstring states the z-rotation limit, the spec and README do not.
- Suggested fix: map `if` to `if_bit`; add the missing gates by decomposition; accept a braced body.

### R2-A-05  `fbqc`、`gate_model` 參照不存在的元件也能通過 validate，之後噴 KeyError

**[EN]** `fbqc` and `gate_model` references are not checked by `validate`; two of them end in a raw KeyError

- Status: fixed
- Kind: new bug (sibling of HW-06, HW-13)
- Severity: Medium
- Spec: §6.6 E009 / E003 (dangling references), §19.1 (2) every error has a code
- Location: qcsope/hardware/qhdl_parser.py `parse_document` (blocks only pass the JSON schema); qcsope/compiler/modules.py:639
- Reproduce: p2.py `fbqc dangling`, p1.py `gate_model dangling`; `qcsope validate w/fu2.qhdl.yaml; qcsope compile c.py --device w/fu2.qhdl.yaml --out o.json`
- Actual: validate reports OK for a missing module, switch, delay line, tagger, source and for an unknown primitive. Compiling then gives: primitive `fusoin` -> traceback `KeyError: 'fusoin'` (also from the CLI); tagger `ghost` -> `KeyError: 'ghost'` (Python API, `min_success_probability=1e-9`); switch component `nope` -> compiles without a message.
- Expected: E009 at load, naming the entry.

### R2-A-06  連線的 `medium` 拼錯字時，光纖損耗默默消失

**[EN]** Connection `medium` typos silently remove the fibre loss

- Status: fixed
- Kind: leftover of HW-02 (unvalidated block)
- Severity: Medium
- Spec: §6.1 connection example; §6.2 / §6.6 E006
- Location: qhdl_parser.py `_parse_connections` (type and keys not checked, length only checked for < 0); qcsope/engines/t0/network.py `_medium_factor` (anything but `fiber` is vacuum)
- Reproduce: p6.py `medium`: 20 km before the detectors, 4000 shots
- Actual: accepted fraction 0.0045 with `type: fiber`; 0.54525 (same as no medium) with `type: fibre`, with `lenght:`, and with `type: waveguide`, a type that model.py documents. An unknown `loss:` key is ignored. `length: .inf` passes too. No diagnostic in any case.
- Expected: E013 for unknown keys, an error for an unknown type, E006 for a non-finite length.

### R2-A-07  重複套用 override 時，較舊的萬用字元值仍可能生效

**[EN]** Re-applying an override can leave the older value in force

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §6.6 `with_overrides`
- Location: device.py `Device.with_overrides` (`dict.update` keeps the old key position)
- Reproduce: p1.py `override order`: `.with_overrides({'det_r0.system_efficiency': .1}).with_overrides({'det_*.system_efficiency': .2}).with_overrides({'det_r0.system_efficiency': .3})`
- Actual 0.2, expected 0.3 (the last call).
- Suggested fix: delete existing keys before inserting the new ones.

### R2-A-08  校正檔的未知欄位回報 E013，而不是規格的 E012

**[EN]** An unknown component field in a calibration gives E013, not E012

- Status: fixed
- Kind: spec-violation (settles an Unconfirmed item)
- Severity: Low
- Spec: §6.6 "QHDL-E012 calibration targets unknown component/field"; E013 is for a field in the wrong layer
- Location: fieldparse.py `parse_layer_into` (last else branch)
- Reproduce: p1.py `cal unknown field` (`rail0.lss`)
- Actual: `QHDL-E013 type 'waveguide' has no 'calibration' field 'lss'`. Code that handles E012 misses it.

### R2-A-09  校正條件（如晶片溫度）既沒檢查也沒保存

**[EN]** Calibration conditions are neither checked nor kept

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §6.3 rule 3: calibration values MUST carry the runtime conditions, if any
- Location: fieldparse.py `_parse_numeric` (meta keeps strings only), CALIBRATION_META_KEYS
- Reproduce: p9.py `cal conditions`
- Actual: `chip_temperature: {value: 298.15, unit: K}` on a calibration is dropped (meta holds only routine and calibrated_at; `to_json()` has none). `chip_temperature: {value: 3, unit: mm}` and `conditions: [1, 2]` pass without a diagnostic. The shipped cal/chip_0042 file is affected.

### R2-A-10  `psd_model: table` 能通過驗證，但沒有實作

**[EN]** `psd_model: table` validates but no table can be given and the run fails

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §6.1 `psd_model: one_over_f | white | table`
- Location: hardware/environment.py `_PSD_MODELS`, `_NODE_KEYS`; physics/env_model.py `_vibration`
- Reproduce: p7.py `b1`: B1 with `table` -> validate clean, run raises PHYS-E001 "not supported". On p1_single_qubit (no fibre or free-space part) it is ignored.
- Suggested fix: implement it, or reject it at load and remove it from the spec.

### R2-A-11  兩個隨附裝置與 §5.2 預設值不同，文獻參數表也不完整

**[EN]** `literature_2026` differs from the §5.2 defaults on two shipped devices, and the table is not complete

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §5.2 table; §27.E "the full list is presets/literature_2026.yaml"
- Location: devices/photonic/p1_small.qhdl.yaml, b1_polarization.qhdl.yaml; presets/literature_2026.yaml; tests/hardware/test_spec_env_010 (checks p2 only)
- Reproduce: p2.py `devices vs literature table`
- Actual: time tagger jitter 8 ps and latency 100 ns (spec 5 ps; §5.4 10 ns) in both; p1_small FPGA I/O 40 ns (spec 8 ns). The table has no row for P_pi = 30 mW, sigma_gap = 5 nm, or the §5.3 rotation-stage values.

### R2-A-12  程式裡 327 個帶錯誤碼的錯誤有 231 個沒有修正提示

**[EN]** Two thirds of the coded errors have no fix hint

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §19.1 requirement (2): every error message has an error code and a fix hint (spec.md:2281-2283)
- Location: 231 of 327 literal `raise XError("CODE", ...)` sites (static count, p4.py; diagnostics added with `diags.add` are not counted); e.g. frontend/circuit.py:94, 108
- Also: `QuantumCircuit(1).rx('pi', 0)`, `rx(1j, 0)`, `append('h', 0)` raise raw TypeError and `rx(10**400, 0)` raw OverflowError, with no code (p3.py).

### R2-A-13  YAML 1.1 的 yes/no/on/off 仍被當成布林值

**[EN]** YAML 1.1 booleans are still read

- Status: fixed
- Kind: leftover of HW-20
- Severity: Low
- Spec: §6.1 "QHDL files are YAML 1.2"
- Location: hardware/yamlio.py (only the number rules were replaced)
- Reproduce: p1.py `yaml 1.1 bools`: `pnr: yes` is accepted as true; in the YAML 1.2 core schema `yes/no/on/off` are strings, so this should be E011.

### R2-A-14  無因次值的等價寫法得到不同雜湊

**[EN]** Hash differs for equal spellings of a dimensionless value

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: AC-01.3 (hash invariant to equivalent units)
- Location: hardware/canonical.py `canonicalize`
- Reproduce: p1.py `dimensionless spellings hash`: `{value: 0.9}` hashes differently from `0.9` and `{value: 0.9, unit: "1"}`, though all three parse to the same value. An overlay's design_hash (E014) then no longer matches.

### R2-A-15  負的或無限大的有效期、無限大的重複率、非十六進位的雜湊被接受

**[EN]** Non-physical or malformed values that still pass

- Status: fixed
- Kind: leftover of HW-02 / HW-04 / HW-07
- Severity: Low
- Spec: §6.6 E006, §6.3 rule 8
- Location: qhdl_parser.py `parse_document`; overlays.py `_attested_origin`; fieldparse.py `_parse_numeric`; canonical.py
- Reproduce: p1.py (`validity / f_rep`, `inf uncertainty`, `attestation not hex`), p9.py `binary`, fuzz.py
- Actual: `calibration_validity` of -5 s, 0 s or inf, `f_rep: .inf Hz` and `uncertainty: .inf` give no diagnostic. `dataset_sha256` made of 64 letters "z" is accepted and raises twin_level to V3 (spec: 64 hex digits). `validate_qhdl` ("never raises") raises TypeError for a `!!binary` value and OverflowError for a 400-digit integer.

### R2-A-16  override 不接受 NumPy 整數與 float32

**[EN]** `with_overrides` / `load_device(overrides=)` refuse NumPy integers and float32

- Status: fixed
- Kind: leftover of HW-05
- Severity: Low
- Location: units.py `_as_float`
- Reproduce: p1.py `numpy overrides`: np.float64 works; np.float32(.5) and np.int64(1) give QHDL-E010 "not a number".

### R2-A-17  單位文法允許的 `mdeg`、`mdB` 被拒絕

**[EN]** The unit grammar refuses `mdeg`

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §6.2 grammar `term := prefix? symbol`, where symbol includes deg, degree, dB, 1
- Location: units.py `_NO_PREFIX`; tests/unit/test_units.py asserts that `kdeg`, `mdB`, `k1` are malformed
- Actual: `{value: 20, unit: mdeg}` -> E010 unknown unit. Either the grammar or the code should change; a prefix on `deg` is useful for rotation stages.

### R2-A-18  C++ `lindblad_rhs` 遇到空的密度矩陣會讓整個程序當掉（與 C-04 相同）

**[EN]** C++ `lindblad_rhs` kills the process for an empty rho

- Status: fixed
- Kind: new bug (settles an Unconfirmed item)
- Severity: Low
- Location: cpp kernel `lindblad_rhs` (`size % 0`)
- Reproduce: `python k.py cpp 0` -> SIGFPE, exit 136; `python k.py numpy 1` -> ValueError. No caller in qcsope passes this shape as far as I saw.

### R2-A-19  五種元件型別只引用教科書或理論，沒有實驗文獻

**[EN]** Five component types cite only textbooks or theory

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §3 P2 (b): at least one published experimental or fabrication reference per type
- Location: hardware/registry/photonic.py: directional_coupler (Yariv 1973, theory), polarizing_beam_splitter and rotation_stage (Born & Wolf), fiber_coupler (Snyder & Love), free_space_path (Ciddor 1996, an index formula). AC-01.6 tests only that the list is not empty.
- By reading the registry and bibliography entries; the works themselves were not opened.

## 物理模型 Physics models

### R2-B-01  量子點不可區分度 M 在 L1 與 L2 定義不同，HOM 可見度差約 g2

**[EN]** Indistinguishability M means two different things at L1 and L2, so HOM visibility is wrong by about g2

- Status: fixed
- Kind: new bug / spec-violation
- Severity: High
- Spec: §7.10 (spec.md:934), MUST test (1) M = 1 with γ* = 0, and (3) L2 = L1 within 1 % for weak γ*
- Location: physics/sources/qd_master.py:173 and `_correlate` (~:228); physics/sources/qd.py:575 (`hom_visibility`); backends/executor.py:547-600 (`_distinguishable`, `ki == kj → 1.0`)
- Reproduce: `hom_exec.py`, `qd3.py` (two identical dots, τ = 100 ps, γ* = 0, no phonons; loss-independent ⟨n_c n_d⟩ on a 50:50 splitter)
- Actual (5 ps pulse, the code's default pulse width):

  | level | M | g2 | V from the T0 executor | V from `hom_visibility` |
  |---|---|---|---|---|
  | L1 | 1.0000 | 0.0210 | 0.9794 | 0.9580 |
  | L2 | 0.9798 | 0.0207 | 0.9596 | 0.9389 |

  L2 M is 0.9798 at γ* = 0. It is 2.0 % below L1 at γ* = 1e8 /s (0.9606 against 0.9804), and 3.8 % below at 10 ps.
- Expected: one physical answer, V ≈ 0.959 (V = M_tot − g2 from the L2 master equation; Ollivier's formula with M = 1 gives the same).
- Cause: L2 returns M_tot = 2∬|g1|²/N², which already contains the g2 loss. L1 returns the single-photon M_s. My own master-equation integration confirms M_tot/(1−g2) = 1.000 at γ* = 0 and 0.981 at γ* = 1e8 (L1: 0.980) for 1–10 ps pulses.
  - The executor treats both photons of a two-photon emission as identical, which is right only for M_tot. It is therefore correct at L2 and too optimistic by g2 at L1, the level the shipped QD devices use.
  - `hom_visibility` treats the extra photon as distinguishable, which is right only for M_s. It is therefore correct at L1 and too low by g2 at L2. `channels/primitives.py` makes the same assumption when `photon_g2` is passed.
- Test gap: AC-04.1 (1) and (3) use pulses of 0.05 and 0.1 ps, where g2 ≈ 0. The first is outside the model's own validity domain (≥ 0.1 ps), so the tests cannot see this.
- Suggested fix: return M_s = M_tot/(1−g2) at L2, and make the re-excitation photon distinguishable in `_distinguishable`/`_spectral_input`. Add an L1/L2 HOM test at 5 ps.

### R2-B-02  SPDC 的 idler 套用了與 signal 同號的頻率偏移，失諧時仍顯示完美干涉

**[EN]** SPDC idler gets the signal's frequency shift, so detuned signal–idler interference looks perfect

- Status: fixed
- Kind: new bug (neighbour of PHYS-11)
- Severity: Medium
- Spec: §7.11 (spec.md:940); energy conservation ω_s + ω_i = ω_p
- Location: physics/sources/spdc.py:545-561, 653; consumers backends/executor.py:299-304, 398-402, 575
- Reproduce: `spdc1.py` (one source), `last.py` and `e2e.py` (two sources from p1_postselected_cz_spdc, unfiltered)
- Actual:
  - Same source, crystal 20 K off its matched temperature (offset 270 GHz): signal–idler P(1,1) = 0, so V = 1, at L1 and L2.
  - Signal of A with idler of B, both sources 10 K off (offset 202 GHz): overlap 1.
- Expected:
  - Same source: P(1,1) = 0.598, from the model's own JSA exchange overlap.
  - Two sources: |overlap|² = 0.009, because the idler sits at −202 GHz.
- Cause: the docstring says "the idler moves the other way", but one scalar per emission is applied to both ports, and same-emission photons always get Gram overlap 1. Devices with `filter_bandwidth` (all signal/idler CZ use as shipped) are unaffected, since the filter pins the centre.
- Suggested fix: carry an offset per output port (+δ signal, −δ idler). For photons of one pair, use the JSA exchange overlap.

### R2-B-03  `phonon_assisted`、`above_band` 激發方式被默默當成共振激發計算

**[EN]** `excitation.scheme` = `phonon_assisted` or `above_band` is accepted but computed as resonant excitation

- Status: fixed
- Kind: new bug (sibling of PHYS-20)
- Severity: Medium
- Spec: §7.10 L2 defines only the resonant pulse; §7.17 rule 2 (spec.md:1067)
- Location: hardware/registry/photonic.py:263-270; physics/sources/qd.py:361-423 (final fall-through)
- Reproduce: `qd1.py` (p1_single_qubit)
- Actual: p_exc, g2 and M are identical to `resonant_pi_pulse` for both values: 1.00000/0.01400/0.84403 at L1 and 1.00000/0.01399/0.83241 at L2. No diagnostic; the manifest warnings are empty.
- Expected: a model, or a warning/error that the scheme is not modelled. Above-band pumping has a very different g2 and time jitter.
- Suggested fix: raise PHYS-E002 (or a warning recorded in the manifest) for schemes without a model.

### R2-B-04  SPDC 波長超出晶體 Sellmeier 適用範圍時沒有 QHDL-W004

**[EN]** SPDC never warns when the wavelengths are outside the crystal's Sellmeier fit

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §7.17 rules 1–2 (spec.md:1067)
- Location: physics/sources/spdc.py validity domains (only `pump_power`); physics/materials/sellmeier.py:165 (`in_range` has no caller outside tests)
- Reproduce: `e2e2.py` (p1_postselected_cz_spdc at L2)
- Actual: BBO 775→1550 nm (fit ends at 1.06 µm) and PPKTP 375→750 nm (fit starts at 0.43 µm) both run. Neither gives QHDL-W004, and the manifest warnings are empty. The extrapolated purities are 0.987 and 0.468.
- Expected: QHDL-W004 in the diagnostics and manifest, as the fibre and waveguide do.
- Suggested fix: check pump, signal and idler against `Material.in_range` in `validity_warnings`.

### R2-B-05  簡併 type-0/I SPDC 的純度取決於任意的數值框大小

**[EN]** Degenerate type-0/type-I SPDC purity is set by an arbitrary numerical box

- Status: fixed
- Kind: leftover of the round-1 "Unconfirmed" list, now confirmed
- Severity: Medium
- Spec: §7.11 (spec.md:939-942); §7.17 rule 2
- Location: physics/sources/spdc.py, `joint_spectral_amplitude` (`_degenerate` branch)
- Reproduce: `spdc1.py`
- Actual: PPLN type-0 775→1550 nm, 10 mm, 220 GHz pump: K = 20.7, purity 0.048, |f| at the box corner / max = 1.0, no warning. PPKTP type-0 at 405 nm: K = 21.75.
- Expected: a converged value or a warning. With full Sellmeier dispersion, K = 20.6, 41.1, 77.6 for boxes ×1, ×2, ×4 (corner 0.997, 0.949, 0.355), so the true K is at least about four times larger.
- Suggested fix: add the second-order dispersion term, or require a filter. At least warn when the JSA does not vanish at the edge.

### R2-B-06  `free_space_path` 忽略自己的 runtime 溫度

**[EN]** `free_space_path` ignores its own runtime `temperature`

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: – (declared runtime field in the registry; the other models let the component value win)
- Location: physics/components/free_space.py:62
- Reproduce: `e2e.py` (b1_polarization, L2)
- Actual: (n−1)·1e8 = 26934.03 for `runtime.temperature` unset, 293.15 K and 313.15 K.
- Expected: about 7 % lower n−1 at 313.15 K (3 % per 10 K in `num1.py`), or rejection of the field.
- Suggested fix: prefer `<id>.temperature` and runtime `temperature` over `air_temperature`.

### R2-B-07  缺少參考波長時，`n_eff_slope`、`wavelength_exponent` 默默失效

**[EN]** Dispersion fits given without their reference wavelength are silently dropped

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: –
- Location: physics/em/waveguide.py:66-67; physics/em/coupler.py:151-152
- Reproduce: `e2e2.py`, `num1.py` (fields set on the p1_single_qubit templates)
- Actual: `n_eff_slope` = −4e5 /m without `reference_wavelength` gives n_g = 1.740 (2.110 with it). `wavelength_exponent` = 3 without `kappa_wavelength0` changes nothing: κL is 0.785 at both 900 and 950 nm (0.723 and 0.851 with it). No diagnostic in either case.
- Expected: a diagnostic that the reference wavelength is missing.
- Suggested fix: require the reference field when the slope, curvature or exponent is non-zero.

### R2-B-08  光纖 `dn_dT: 0` 被當成沒填

**[EN]** Fibre `dn_dT: 0` is treated as missing

- Status: fixed
- Kind: new bug (sibling of PHYS-18)
- Severity: Low
- Spec: –
- Location: physics/components/fiber.py:75 (`self._opt(params, "dn_dT") or silica.dn_dT()`)
- Reproduce: `e2e2.py` (1 m fibre of p2_fbqc_small at L2)
- Actual: phase −2.2827 rad for both unset and 0.0, but 1.7930 rad for 1e-12.
- Expected: 0.0 is continuous with 1e-12.
- Suggested fix: test `is None`.

### R2-B-09  `blinking.on_rate` = 0 變成永不閃爍，而不是永遠暗態

**[EN]** A quantum dot with `blinking.on_rate` = 0 never blinks

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: §7.16 blinking row (telegraph process)
- Location: physics/env_model.py:313-316 (`if k_off and k_on`)
- Reproduce: `qd1.py`
- Actual: with off_rate = 1e4 /s, the mean blink state is 0.0 for on_rate = 1 /s, but 1.0 (always bright) for on_rate = 0 and for on_rate not given. No diagnostic.
- Expected: always dark at on_rate = 0 (a legal value); a diagnostic when only one rate is given.
- Suggested fix: test `is None`, and handle zero rates. `telegraph_correlation(0, 0, t)` also raises ZeroDivisionError (`num1.py`).

### R2-B-10  三個參數被接受但沒有任何模型使用，也沒說明

**[EN]** Accepted parameters that no model uses

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: §5.2 (pump laser "power fluctuation 0.5 % rms")
- Location: hardware/registry/photonic.py:177 (`power_rms_fraction`), :494 (MZI `visibility`), :692 (`bias_fraction`); physics/sources/laser.py:28-34
- Reproduce: `e2e.py` for the last two. `power_rms_fraction` by grep only: no reader outside the registry and preset.
- Actual: SNSPD efficiency stays 0.95 for `bias_fraction` 0.1 and 1.0. The MZI matrix is unchanged for calibrated `visibility` 0.2 and 1.0. The preset's 0.5 % laser power noise has no effect, and `neglected_effects` lists only timing jitter.
- Expected: the effect, or a declaration that it is neglected.
- Suggested fix: feed `power_rms_fraction` into `pump_power_factor`; list the other two as informative.

## 引擎、kernel、通道萃取 Engines, kernels, channels

### R2-C-01  T1 條件化組裝的權重有偏差，文件卻稱無偏

**[EN]** The conditioned assembly weight is biased although documented as unbiased

- Status: fixed
- Kind: leftover of round 1 (settles the "Unconfirmed" AssemblyStep item)
- Severity: Medium
- Spec: §8.3 (l.1129), T1 engine; the claim itself is in the docstring
- Location: qcsope/engines/t1/engine.py:960 (`assembly_probability(q_pre * w_f, a.retries)`), docstring l.713-718 "Unbiased for any input state"
- Reproduce: `python t1b.py` (5000 trajectories; synthetic pattern, two noisy pairs, one fusion, R=4)
- Actual / Expected: accepted fraction, conditioned / plain sampling / exact. eps=0.3: 0.8724±0.0005 / 0.8786±0.0046 / 0.8784 (12σ off). eps=0.8: 0.2390±0.0046 / 0.5014±0.0071 / 0.5069 (more than 50σ off). R=1 is right (0.4096 vs 0.4095).
- Cause: 1−(1−q·w)^R is concave in w, and w varies between purification components. Averaging it over trajectories gives E[f(w)] < f(E[w]). The purification component is also drawn once instead of once per attempt. The per-component conditional distribution can be skewed by the same mechanism; no skew was seen in this example.
- Reach: used by longrun `mode="fusions"`, the noise budget and `run_t1(condition_on_fusions=True)`. On the shipped p2 device (grover2, `python asm.py ideal 60 200` and `none 100 200`, R=22/24) w is constant to 3e-16, so there is **no visible effect there**. Only one circuit and two presets were checked.
- Suggested fix: weight each trajectory by f(E[w])·w/E[w] with E[w] computed from all purification components, or simulate the attempts explicitly. At minimum correct the docstring and raise when w is not constant.

### R2-C-02  純化分量不可能成功時，條件化組裝噴 IndexError

**[EN]** Conditioned assembly crashes with IndexError when a component cannot succeed

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §8.3 (l.1129-1152)
- Location: qcsope/engines/t1/engine.py:954-958 (`out.bits[0]` without checking `out.erased`; the plain path at l.969 and FuseStep at l.998 do check)
- Reproduce: `python t1c.py` (t1b.py with eps=1.0)
- Actual / Expected: `IndexError: tuple index out of range`; expected weight 0 / an aborted trajectory.
- Suggested fix: if `out.erased`, return −inf log weight or raise `_Abort("fusion_failed")` as FuseStep does.

### R2-C-03  損壞的萃取快取檔讓之後每次執行都當掉，而不是重算

**[EN]** A corrupt extraction-cache file crashes instead of being recomputed

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §9.2/§9.4 cache; the code comment promises "corrupt cache file: recompute"
- Location: qcsope/channels/primitives.py:1133, 1356; same handler in channels/extraction.py:345, 456 (those two read only, not run)
- Reproduce: `python ex.py` (last six lines)
- Actual / Expected: a truncated `.npz` gives `zipfile.BadZipFile`, an empty one `EOFError`, for both `extract_instrument` and `extract_preparation`. Expected: recompute (garbage bytes do work). These are what an interrupted write or a full disk leaves, and every later run fails until the file is deleted.
- Suggested fix: also catch `zipfile.BadZipFile` and `EOFError`.

### R2-C-04  C++ kernel 遇到不一致的形狀會越界讀寫或讓程序當掉

**[EN]** C++ kernels read and write out of bounds on inconsistent shapes

- Status: fixed
- Kind: new bug (settles the round-1 "Unconfirmed" lindblad item)
- Severity: Medium (production callers pass consistent shapes; this concerns the ABI)
- Spec: §8.6 (l.1179) both backends implement the same ABI; §23.5; §27.D
- Location: cpp/src/kernels.cpp: `frame_cz_layer`, `frame_inject`, `lindblad_rhs`
- Reproduce: `k2.py <case> <backend>` (see the cases in the file)
- Actual / Expected: `frame_inject` with Z/E smaller than X aborts with "double free or corruption" (rc 134). `frame_cz_layer` with smaller Z writes out of bounds and returns normally. `lindblad_rhs` with d=0 dies with SIGFPE (rc 136). An odd-length flat pair list is accepted. NumPy raises IndexError/ValueError.
- Suggested fix: check shapes, index ranges and d=0 at each kernel entry and raise ValueError.

### R2-C-05  接受不可能存在的 Gram 矩陣；boosted fusion 自己還會造出一個

**[EN]** An unphysical `input_gram` is accepted; boosted primitives build one themselves

- Status: fixed
- Kind: new bug (neighbour of PHYS-17)
- Severity: Medium
- Spec: §9.2 (l.1210)
- Location: qcsope/channels/primitives.py:623-625 (ancilla overlaps filled with 1); FockEngine Gram input; FrameSimulator probabilities
- Reproduce: `python ex.py`
- Actual / Expected: for `fusion_II_boosted_evl` with [[1,.5],[.5,1]] the filled 6×6 matrix has eigenvalue −0.342. No photons can have these overlaps; the negative part is dropped and success 0.6633 and Bell-label correctness 0.7292 are returned. For `fusion_II`, [[1,2],[2,1]], [[2,0],[0,1]] and the non-Hermitian [[1,i],[i,1]] are accepted. `window_s=-1` is accepted. From separate inline runs, not saved as a script: FockEngine also accepts these Grams and negative or >1 mixture weights; FrameSimulator accepts probabilities that are negative, NaN or sum to 2.1.
- Suggested fix: require a Hermitian, unit-diagonal, PSD matrix, and either take the full Gram for boosted primitives or reject a partial one that is not completable. Validate weights and probabilities.

### R2-C-06  T1 的 erasure 記錄會漏掉另一個 qubit，並留下過期旗標

**[EN]** T1 erasure bookkeeping loses a partner qubit and keeps stale flags

- Status: fixed
- Kind: spec-violation
- Severity: Low (direct engine API; compiled patterns abort on erasure first)
- Spec: §8.3 (l.1152) "erasures propagate correctly"
- Location: qcsope/engines/t1/engine.py:588-591 (`apply_instrument`), `prepare` l.497-515
- Reproduce: `python t1.py`
- Actual / Expected: (a) an instrument on (0,1) with 0 erased removes both qubits but flags only 0; measuring 1 raises `ValueError: tuple.index(x)`; expected outcome "erased". (b) A falsely heralded qubit 0 is measured, then id 0 is prepared afresh: it still reads "erased". (c) Preparing a live id gives labels (0,0) with no error.
- Suggested fix: flag all operand/output qubits as erased, clear the flag on measurement or preparation, reject duplicate ids.

### R2-C-07  C++ `dilate_lossy` 在損耗接近 0 時不滿足么正，超出容差

**[EN]** C++ `dilate_lossy` loses unitarity near zero loss and misses its tolerance

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §8.6; qcsope/kernels/SPEC.md (1e-12)
- Location: cpp/src/kernels.cpp `dilate_lossy`
- Reproduce: `python k3.py` (unitarity), `python k1.py` (backend difference)
- Actual / Expected: max|UU†−1| for loss 1e-13 / 1e-12 / 1e-10 / 1e-8 is 5.9e-8 / 4.9e-10 / 2.5e-11 / 3e-12; NumPy stays ≤1.7e-14. The backends differ by up to 7.9e-8. NaN input: NumPy raises, C++ returns NaN.
- Suggested fix: use an SVD-based complement as NumPy does, or re-orthogonalise; add near-unitary conformance vectors.

### R2-C-08  萃取函式的 `overrides` 拼錯字被忽略

**[EN]** Unknown names in extraction `overrides` are ignored

- Status: fixed
- Kind: new bug (neighbour of ENG-08 / PHYS-17)
- Severity: Low
- Spec: §3 P8, §9.2
- Location: qcsope/channels/primitives.py (`overrides` of `extract_instrument`)
- Reproduce: `python ex.py` ("override typo comp / param")
- Actual / Expected: component `fz_bsX` or parameter `losss` returns the unmodified instrument. Expected an error, as for unknown control keys.
- Suggested fix: use the validation added for ExecutionSettings in ENG-08.

### R2-C-09  萃取函式的參數順序與 §9.3、§9.6 不同

**[EN]** Extraction signatures differ from §9.3/§9.6

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §9.3 (l.1247), §9.6 (l.1345)
- Location: channels/primitives.py `extract_instrument`, `extract_preparation`, `extract_instrument_family`
- Reproduce: `python ex.py` ("spec positional …")
- Actual / Expected: `extract_preparation(rd, gen, engine)` gives AttributeError (third argument is `control`); `extract_instrument(rd, p, control, engine)` and the family call give TypeError; `extract_instrument(rd, "dr_measure", {})` gives a bare KeyError (single-photon primitives are separate functions).
- Suggested fix: align the signatures, or update the spec and raise a coded error for unknown primitives.

### R2-C-10  T3 上限是 12 個邏輯 qubit，規格是 16

**[EN]** T3 stops at 12 logical qubits; the spec says 16

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §4.3 tier table (l.264) "≤ 16 logical qubits"
- Location: qcsope/engines/t3/engine.py:66, 247-248, 251; engines/t3/entry.py uses the default
- Reproduce: `T3Engine(rng).run(ir, 10)` with a 13-qubit circuit
- Actual / Expected: ValueError without an error code; expected to run up to 16. The state is allocated as shots×2^n complex128 without batching (l.251): by arithmetic 6.5 GB for 12 qubits and 1e5 shots, so raising the limit needs batching. That memory figure was not measured.
- Suggested fix: process shots in memory-bounded batches, raise the limit to 16, use a coded error.

### R2-C-11  內插格點沒寫進 trace；超出格點的環境被默默夾住

**[EN]** The interpolation grid is not in the trace, and out-of-grid environments are clamped silently

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §9.6 (l.1349) "grid and interpolation error recorded in the trace"
- Location: channels/primitives.py `InstrumentFamily.at`, `PreparationFamily.at` (~l.1538, 1627)
- Reproduce: `python fam.py` (the first four printed results; the rest of that script exceeds two minutes)
- Actual / Expected: the interpolation `ApproximationStep` has only `error_bound` and an empty `justification`. With a 295-301 K grid, 400 K returns the 301 K instrument without a warning.
- Suggested fix: record axes and points in `justification`; warn or raise outside the grid.

### R2-C-12  一致性測試向量缺少 §27.D 要求的邊界情況

**[EN]** Conformance vectors miss required edge cases

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §27.D (l.3078) "conformance vectors cover edge cases (n=0, n=1, largest size)"
- Location: tools/gen_conformance.py, tests/conformance/*.npz
- Reproduce: list the cases in tools/gen_conformance.py
- Actual / Expected: no M=0/1 or vacuum case for `fock_amplitudes`, no n=0 for the frame kernels or `dilate_lossy`, no near-unitary `dilate_lossy` (would have caught C-07), no largest size; tools/mojo_audit.py does not check this. The missing small cases do pass when run by hand (`k4.py`).
- Suggested fix: add them.

## 編譯器 Compiler

### R2-D-01  `multiplexing="auto"` 在排程前就決定 M，之後誤報 COMP-E060

**[EN]** `multiplexing="auto"` solves M before scheduling, then fails with COMP-E060 although a larger M works

- Status: fixed
- Kind: leftover of COMP-02 (neighbour)
- Severity: High
- Spec: §10.5 "solves for the minimal M with predicted shot success ≥ min_success_probability" (spec.md:1463–1475); AC-08.7
- Location: qcsope/compiler/mbqc.py:133–203 (`solve_multiplexing` uses the plan cost before P6), 331–340 (the check after P6 only raises)
- Reproduce: `h2f.py` (unmodified `p2_fbqc_small`, random 1–2 qubit circuits, target = half of the success that M=1024 reaches); `h2b.py`, `h2d.py` (ideal preset + real electronics + lossy fibre).
- Actual: `literature_2026`: 4 of 17 circuits fail, `projected_10x`: 1 of 16, e.g. `COMP-E060 after scheduling the predicted success 3.207e-21 < 3.274e-21` while M=1024 gives 6.548e-21. Ideal + real electronics + lossy fibre: 29 of 29 random feed-forward circuits; `h2b.py` c3, target 0.1 → `0.09935 < 0.1`, manual M=1024 → 0.2308.
- Expected: the smallest M whose *scheduled* success reaches the target.
- Note: by reading only, with the target unset (default 0.5) the check at 331 is skipped, so an M with scheduled success < 0.5 could be returned without a message.
- Suggested fix: after P6, if the scheduled success is below the target, continue the search with larger M (or solve on the scheduled success); apply the check to the default target too.

### R2-D-02  自動 M 只看目標函數最佳的方案，誤報 COMP-E030

**[EN]** Auto M only looks at the objective-best plan: false COMP-E030 for `maximize_fidelity` / `minimize_resources`

- Status: fixed
- Kind: leftover of COMP-02 (neighbour)
- Severity: Medium (needs a non-default objective)
- Spec: §10.5 (spec.md:1463–1475), §10.6 selection steps 1–2 and 4 (spec.md:1549–1551)
- Location: qcsope/compiler/mbqc.py:158–167 (`_select(..., check_success=False)`, then only that plan's success)
- Reproduce: `h3.py`: Bell, ideal `p2_fbqc_small`, `O(min_success_probability=.6, optimization_objective="maximize_fidelity")`
- Actual: `COMP-E030 multiplexing cannot reach the target success 0.6 … (best M = 2048, predicted success 0.5)`. The same options with `multiplexing=512` compile with 0.75 (boosted fusion). `minimize_total_failure` finds M=71. Same for `minimize_resources`.
- Expected: compiles; the target is a hard limit, the objective only ranks plans that meet it.
- Suggested fix: inside the M search test the highest success among the feasible plans, then select with the target active.

### R2-D-03  沒有使用 §10.3 的 Rx 分解規則，`rx` 多花 3 個節點，預設編譯甚至失敗

**[EN]** P2 does not use the rule Rx(β)=J(β)J(0): every X-type rotation costs 3 J's, 3 more photonic nodes and feed-forward

- Status: fixed
- Kind: spec-violation
- Severity: High (counts are right, but the success is lower by 3.6× to >10^7×, and default compiles fail)
- Spec: §10.3 "Rz(α)=J(0)J(α), Rx(β)=J(β)J(0)" and the angle simplification in `rules.yaml` (spec.md:1420–1436)
- Location: qcsope/compiler/native.py:280–293 (`rotation_to_j`: always the generic ZXZ of H·W, only β=0 is special)
- Reproduce: `h12b.py` compares the shipped function with the §10.3 rule (monkeypatched in the script only)
- Actual / Expected, M=64:

| circuit | J form | nodes | FF rules | success ideal | success literature_2026 |
|---|---|---|---|---|---|
| `rx(.4)` | shipped | 5 | 3 | 0.157 | 1.9e-12 |
| `rx(.4)` | §10.3 rule | 2 | 0 | 0.566 | 3.3e-05 |
| 2 qubits, 4 `rx`, 1 `cz` | shipped | 16 | 12 | 1.9e-3 | 7.5e-42 |
| 2 qubits, 4 `rx`, 1 `cz` | §10.3 rule | 8 | 2 | 5.7e-2 | 2.1e-22 |

  `rx(.4)` counts (400 shots, both forms) agree with the exact 0.9605/0.0395. With default options `compile(QuantumCircuit(1).rx(.4,0).measure_all(), p2 ideal)` raises `COMP-E030 … best M = 2048, predicted success 0.316`; the §10.3 form exceeds the 0.5 target at M=64. `h rz h` is hit the same way.
- Suggested fix: return `[0, β]` when W is an X rotation, and use the shortest J form for the other special cases (each with a unitary test).

### R2-D-04  排程忽略重試時間：節點還沒完成就先量測，產生器峰值也低估

**[EN]** The schedule ignores the retry time: photons are measured before their node can be finished

- Status: fixed
- Kind: leftover of COMP-15 (neighbour)
- Severity: Medium
- Spec: §10.8 item 1 (spec.md:1591); §10.5 "retries need extra delay buffering, whose loss is counted"; §5.4
- Location: qcsope/compiler/schedule.py:317–326 (fusion outcome moved R−1 slots later) vs 288–292 and 332–340 (partner photons, edge fusions and plain measurements use the birth slot); `_peak_modules`
- Reproduce: `h1.py` (`literature_2026`, M=64)
- Actual: first circuit: `m0` is measured in slot 0 (PIR detect window in slot 0) although the assembly of its node may end only in slot 35 (R=36). Second circuit: `m8` in slot 134 vs 169. The reported peak of `generators.ghz3h` is 128 (192 in the second), but 256 when the pieces for retries are counted, and the PIR does trigger the sources in those slots. So the photon's extra delay loss is not counted and COMP-E030 can be missed.
- Expected: measurement no earlier than the possible end of the assembly, with the waiting loss counted; peaks include retried pieces.
- Suggested fix: make the owner's ready time the last merge-fusion time and use it in `born()`/measurements; count retry births in the peak.

### R2-D-05  前饋光子找不到最短延遲線時，不會改用較長的空閒延遲線

**[EN]** A feed-forward photon does not fall back to a longer free delay line: false COMP-E040

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §10.8 item 2 "the shortest **available** delay length", item 3 (spec.md:1592–1593)
- Location: qcsope/compiler/schedule.py:355–358 (the fusion path at 304–312 does fall back)
- Reproduce: `h16c.py`: delay lines `dl_20m:1, dl_50m:50, dl_100m:50, dl_500m:50`
- Actual: `COMP-E040 insufficient delay lines: m2 needs dl_20m but all 1 are in use in that slot`. Removing `dl_20m` from the device makes the same circuit compile (3× `dl_50m`, 2× `dl_100m`). 26 of 145 random circuits (`h16b.py`).
- Expected: compiles with a `dl_50m`; removing hardware must not help.
- Suggested fix: use the same `free()` fallback as the fusion branch.

### R2-D-06  排程之後沒有重新檢查 `max_photon_loss`

**[EN]** `max_photon_loss` is not checked again after scheduling

- Status: fixed
- Kind: leftover of COMP-13 (neighbour)
- Severity: Medium
- Spec: §10.6 selection step 1, hard constraint (spec.md:1549–1551)
- Location: qcsope/compiler/mbqc.py:306–351 (after P6 only success and resources are checked)
- Reproduce: `h4.py`, `hloss.py` (ideal + real electronics + lossy fibre)
- Actual: limit 0.01372 → compiles with an operation loss of 0.02276; limit 0.0366 → 0.0498.
- Expected: COMP-E060 or another path.
- Suggested fix: run `constraint_violations` on the final per-operation costs.

### R2-D-07  直接路線的預估成功率忽略 SPDC 的預告機率（高估近一倍）

**[EN]** The direct route's predicted success ignores the SPDC herald

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §10.6 `photon_loss`/`failure_prob` and the `min_success_probability` hard limit (spec.md:1497–1551)
- Location: qcsope/compiler/compile.py:566–594 (docstring: "no heralds … failure_prob = 0")
- Reproduce: `h17b.py`: `b1_polarization`, `literature_2026`, `fabrication="known"`, 2 × 100000 shots
- Actual: predicted 0.005339, accepted 0.00292 (z = −14.8, ratio 0.55). `min_success_probability=0.00442` is accepted although the shot success is 0.00292. The other direct and post-selected devices agree with the simulation (|z| ≤ 1.4).
- Expected: the prediction equals the accepted fraction.
- Suggested fix: use the joint probability of signal and herald detection for heralded sources and put the missing herald in `failure_prob`.

### R2-D-08  `fusion_boosting=0` 被當成 "auto"

**[EN]** `fusion_boosting=0` (or `np.False_`) is accepted and then treated as "auto"

- Status: fixed
- Kind: leftover of COMP-11
- Severity: Low
- Spec: §10.6 test (d) for the ancilla option; §10.1 options
- Location: qcsope/compiler/compile.py:151 (`in (True, False, "auto")`, true for 0) vs plan.py:486–489 (`is True` / `is False`)
- Reproduce: `low.py`
- Actual: `False` → `fusion_II`; `0` and `np.False_` → `fusion_II_boosted`. Expected: the same as `False`, or a ValueError.
- Suggested fix: normalise to `bool` in `__post_init__`.

### R2-D-09  直接與後選擇路線的 `duration_s` 是 0

**[EN]** `duration_s` is 0 on the direct and post-selected routes

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §10.6 cost table, "slots × t_slot" (spec.md:1521)
- Location: qcsope/compiler/compile.py:586–594; linear_optics.py:604–607
- Reproduce: `low.py`
- Actual: 0.0 and 0.0; FBQC Bell reports 1.25e-8. Expected ≥ one slot (1.25e-8).
- Suggested fix: `n_slots * slot_s`.

### R2-D-10  `entangling_route="auto"` 忽略目標函數，且比較不同性質的數字

**[EN]** `entangling_route="auto"` ignores the objective and compares unlike quantities

- Status: fixed
- Kind: new bug
- Severity: Low (no shipped device has both blocks)
- Spec: §10.6 (the objective decides; spec.md:1497–1551); the `auto` route itself is not in the spec
- Location: qcsope/compiler/entry.py:85–100, 265
- Reproduce: `h5.py` (merged test device)
- Actual: the post-selected route is ranked by its coincidence probability without source, detector and optical loss (0.1056; its own cost says 0.0370) against the FBQC success with loss. With `minimize_resources` FBQC is still taken (780 vs 6).
- Expected: both routes are compared by `CostVector` with the chosen objective.
- Suggested fix: use `prog.cost` and the objective's score for both.

### R2-D-11  後選擇 PIR 的時槽內偏移是負的

**[EN]** Post-selected PIR has negative in-slot offsets

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §5.4 "slot index + in-slot offset" (spec.md:409–411)
- Location: qcsope/compiler/linear_optics.py:684–687
- Reproduce: `neg.py`, `pirchk.py`
- Actual: every `detect_window` of `p1_postselected_cz` is `slot 0, offset_s −5e-10` (it opens before the slot; both presets, 12 of 12 programs); `b1_polarization` ideal: 2 of 6. Neither the JSON schema nor `validate_pir_against_device` objects.
- Expected: 0 ≤ offset < slot_s.
- Suggested fix: shift the whole sequence by half a window, and put the range in the validator.

### R2-D-12  熱光模組在穩定時間內被重複用於不同角度

**[EN]** A thermo-optic measurement module is reused at a different angle within its settling time

- Status: fixed
- Kind: new bug
- Severity: Low (the default device has 128 modules, so no effect there)
- Spec: §7.4 "static settings only (τ_th ~ 10 µs ≫ t_slot)" (spec.md:847–849); §10.8 item 3
- Location: qcsope/compiler/schedule.py (`_check_peak` counts `mx_static` per slot, whatever the angle)
- Reproduce: `h8c.py`
- Actual: a program that needs 6 fixed settings (4 at 0, 2 at π) compiles on a device with 4 modules; one module has to alternate 0/π within about 8 slots (100 ns). Only 0 and π were seen, and π could also be done as a classical flip.
- Expected: COMP-E030, or π handled as an outcome flip.
- Suggested fix: count distinct (module, angle) pairs over τ_th.

## 後端、結果、實驗 Backends, results, experiments

### R2-E-01  故障注入在模型不含該效應的精度層級默默無效

**[EN]** Fault injection silently does nothing at fidelity levels whose model lacks the effect

- Status: fixed
- Kind: leftover of SPEC-EXP-003 / spec-violation
- Severity: High
- Spec: §18; code's own contract `Target.levels` ("Injecting at another level raises EXP-E001 instead of silently doing nothing")
- Location: qcsope/experiment/core/effects.py:419-556 (targets without `levels`)
- Reproduce: t4.py, t3.py. `VirtualBackend(p1_single_qubit, preset="ideal").experiment().inject("*","detector_efficiency",0.1,mode="set").inject("*","dark_count",1e8,mode="set")`; b1 / p1_calibration_bench with literature_2026: `inject("*","dead_time",1.0,"s",mode="set")`
- Actual / Expected: ideal: exact probabilities bit-identical to no fault ({'0':0.77015,'1':0.22985}); b1 with a 1 s dead time: counts identical to none; manifest lists the injections as applied. Expected EXP-E001, as `absorption`, `source_g2`, `phase_drift` at L0 do. t3.py compares the component action per (effect, type, level): no effect at L0 for angular_misalignment (HWP, QWP), detector_efficiency/dark_count/dead_time/jitter (SNSPD, SPAD), coupler_split_error (MZI, DC), waveguide_loss (MZI, WG), source_efficiency/source_dephasing/spectral_mismatch/photon_bandwidth (QD), switch_extinction, delay_line_loss; dead_time also at L1 (only L2 has detector memory).
- Suggested fix: fill `levels` for every target; add a test looping over effect × type × level.

### R2-E-02  FBQC 路線的 `model_uncertainty` 把校正不確定度抵銷掉

**[EN]** model_uncertainty on the FBQC (T1) route cancels calibration uncertainty

- Status: fixed
- Kind: new bug
- Severity: High
- Spec: §7.17 rule 3 (1065-1067), AC-09.6
- Location: qcsope/backends/virtual.py:622-642 (`_instance`), :375-383 (`model`), hardware/device.py:611 (`with_parameter_sample`)
- Reproduce: t5.py (p2, calibration overlay: internal_phase.offset 0 ± 0.4 rad on the four measurement MZIs; ry(0); rerun(5), rerun(6))
- Actual / Expected: P(0) = 0.984, 0.984, 0.984 for sampled true offsets 0, 0.28, 0.35 rad, i.e. band of width 0. With the control model held at the nominal calibration: 0.922 and 0.896. `_instance` promises "the same control model", but `model` = realized.known(), and `known()` keeps sampled calibration/instance values, so controls are re-inverted with the sampled truth.
- Suggested fix: keep the original control model in the copied backend and pass it as `known` (T1 ModuleInstruments and T3 `logical_model_for`).

### R2-E-03  加權結果用 Wald 而非 Wilson 區間，涵蓋率只有 64%

**[EN]** Weighted results get a Wald interval, not Wilson; coverage 64 % and zero width at p = 0 or 1

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §13.3 (1954) "with Wilson 95 % CI"
- Location: qcsope/results/result.py:561-569
- Reproduce: t7.py: 20 equal-weight samples, p = 0.95, 2000 trials
- Actual / Expected: weighted interval covers 64 % of the time, Wilson with the same counts 92 %. When all n_eff samples agree the interval is [1, 1]. This is the default path for FBQC (`sampling="auto"` → "fusions").
- Suggested fix: Wilson with n_eff.

### R2-E-04  兩個 overlay 同名時，bundle 默默遺失一個

**[EN]** Bundle silently loses an overlay when two overlays share a file name

- Status: fixed
- Kind: new bug (settles an Unconfirmed item of bug.md)
- Severity: Medium
- Spec: §21.1 "exact device copy"
- Location: qcsope/results/bundle.py:119-126
- Reproduce: t8.py: `overlays: {calibration: [a/chip.cal.yaml, b/chip.cal.yaml]}`
- Actual / Expected: reloaded device has det_r0 efficiency 0.95 instead of 0.5 (det_r1 0.6 right); no message, and `device_hash` still matches. `qcsope budget` and other users of the bundle device then simulate another device.
- Suggested fix: make names unique (index or content hash).

### R2-E-05  覆寫 bundle 後殘留上一次的 noise_budget.json 與 qec/

**[EN]** Overwriting a bundle leaves the previous run's noise_budget.json and qec/

- Status: fixed
- Kind: leftover of ENG-10
- Severity: Medium
- Location: qcsope/results/bundle.py:145-154 (`_remove_stale`)
- Reproduce: t4.py: save run A, add noise_budget.json and qec/memory.json, save run B in the same folder
- Actual / Expected: both files survive and are shown as run B's; expected removed.

### R2-E-06  可續跑的執行沒把 compile_options 寫進 manifest

**[EN]** Resumable runs write no compile_options into the manifest

- Status: fixed
- Kind: spec-violation (sibling of SPEC-API-009)
- Severity: Medium
- Spec: §21.1 manifest `compile_options`
- Location: qcsope/backends/longrun.py:420-447 (only `VirtualBackend.run` adds it, after the checkpoint bundle is saved)
- Reproduce: t6.py
- Actual / Expected: `run_resumable`, `resume` and the automatic checkpoint bundle of `run()` have `compile_options: {}` although multiplexing=64 was used; `run()` returns the full options.

### R2-E-07  先注入相位漂移再設定晶片溫度，該元件的溫度變化會遺失

**[EN]** phase_drift then set_temperature("chip") drops the temperature change on that component

- Status: fixed
- Kind: new bug
- Severity: Medium
- Location: qcsope/experiment/core/experiment.py:409-420, effects.py `phase_to_temperature`
- Reproduce: t2.py (p1_small, drift 0.05 rad on mzi_q0, T +2 K, H)
- Actual / Expected: P(0): none 0.25375, drift only 0.26645, drift→T 0.26645 (T ignored on the MZI), T→drift 0.28332. The manifest lists both injections. Expected: order-independent, 0.28332.
- Suggested fix: resolve temperature steps first, or store the drift as an offset.

### R2-E-08  `model_uncertainty` 對接受率類指標回報統計誤差 0

**[EN]** model_uncertainty reports statistical_std = 0 for metrics on acceptance or erasure

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: §7.17 rule 3
- Location: qcsope/results/result.py:633-664 (`_stat_error` resamples accepted keys only)
- Reproduce: t7.py: p1_single_qubit, 1000 shots
- Actual / Expected: accepted_fraction 0.541 → 1.5e-16 (binomial 0.0158); P(0) over all shots 0.445 → 0.0117 (0.0157).

### R2-E-09  加權結果的 `class_fraction` 與 `accepted_fraction` 互相矛盾

**[EN]** `class_fraction` contradicts `accepted_fraction` on weighted results

- Status: fixed
Kind: bug (sibling of ENG-04) · Severity: Medium · Spec: §13.1, §13.3 · Location: qcsope/results/result.py `class_fraction` (~571-577)
Reproduce: /home/user/audit2/E/t10.py (saved §19.1 Bell result, importance sampled)
Actual: accepted_fraction = 1.07e-5, but class_fraction("accepted") = 1.0 [0.9998, 1] and class_fraction("aborted_herald") = 0, while probabilities(include_rejected=True)["aborted_herald"] = 0.99999.
Expected: the three agree.
Suggested fix: on weighted results use accepted_fraction / the rejected probabilities instead of raw record counts.

### R2-E-10  `Job.id` 會重複

**[EN]** `Job.id` is not unique

- Status: fixed
Kind: bug · Severity: Low · Spec: §12.1 · Location: qcsope/backends/base.py:59
Reproduce: t1.py. Actual: 200 jobs in one process -> 4 distinct ids (constant RNG XOR id(result), reused addresses). Expected: distinct ids.
Suggested fix: uuid4().

### R2-E-11  規格 §12.4 寫的 `RealBackend(drivers=MockLab(...))` 不能用

**[EN]** `RealBackend(device, drivers=MockLab(...))`, as written in §12.4, fails

- Status: fixed
Kind: spec violation (or spec issue) · Severity: Low · Spec: lines 1718/1720 · Location: qcsope/backends/real.py
Actual: AttributeError 'MockLab' object has no attribute 'mark'; only `MockLab(...).drivers` works. Expected: the documented call works, or the spec says `.drivers`.
Suggested fix: accept a MockLab in RealBackend, or change the spec.

### R2-E-12  `load_result` 接受任何 schema 版本

**[EN]** `load_result` accepts any schema version

- Status: fixed
Kind: spec violation · Severity: Medium · Spec: §21.1 versioning · Location: qcsope/results/bundle.py ~484-486
Actual: a manifest whose schema is edited to `qcsope.run_manifest/9.9` loads normally (only the prefix is compared). Expected: a clear refusal of an unknown version.
Suggested fix: compare the major version.

### R2-E-13  載入再存檔時，默默遺失 bundle 內的檔案

**[EN]** load -> save silently drops bundle files

- Status: fixed
Kind: bug · Severity: Low · Spec: §21.1 · Location: qcsope/results/bundle.py
Reproduce: t1.py. Actual: `Result.load(a).save(b)`: b lacks device.qhdl.yaml, realized_device.json and circuit.json, with no message. Expected: a complete copy or a warning.
Suggested fix: carry the source bundle path and copy these files.

### R2-E-14  有效樣本數很小時，加權 `fidelity_to`、`tvd` 的數值錯誤

**[EN]** Weighted `fidelity_to` / `tvd` point values are wrong at small effective sample size

- Status: fixed
Kind: bug · Severity: Low · Spec: §13.3 · Location: qcsope/results/result.py `_bootstrap`
Actual: weights 0.6/0.4 -> fidelity_to({"0": 1}).value = 0.5, TVD 0.5. Expected: 0.6 and 0.4. Negligible at large n_eff.
Suggested fix: compute the point estimate from the unrounded probabilities; round only in resampling.

### R2-E-15  MockLab 的時間標記洩漏模擬真相 `true_cause`

**[EN]** MockLab's tag stream exposes simulation ground truth

- Status: fixed
Kind: spec violation · Severity: Low · Spec: §12.4, §13.1 · Location: qcsope/backends/mocklab.py
Actual: time tags read through the driver API carry `true_cause` (sample [9283,0,0,30] photon/multi). By reading, decode does not use it. Expected: not available through the drivers.
Suggested fix: strip the column in the driver.

### R2-E-16  `VirtualBackend` 參數順序與規格不同，且不檢查錯誤值

**[EN]** `VirtualBackend` constructor: argument order differs from §12.2 and bad values are accepted

- Status: fixed
Kind: spec violation · Severity: Low · Spec: §12.2 · Location: qcsope/backends/virtual.py
Actual: the 5th positional argument is env_batches (spec: workers): VirtualBackend(p,"literature_2026","auto",0,2) -> env_batches=2, workers="auto". sampling="bogus", fabrication="bogus", env_batches=0 and checkpoint_every_s=nan raise nothing. Expected: spec order (or keyword-only) and validation.
Suggested fix: make the options keyword-only and validate them.

### R2-E-17  非整數的 shots 與 seed 被截斷

**[EN]** Non-integer shots and seeds are truncated

- Status: fixed
Kind: bug (sibling of ENG-13) · Severity: Low · Spec: §12.1 · Location: qcsope/backends/longrun.py, real.py
Actual: run_resumable(shots=4.9) -> 4 shots, "8" -> 8; RealBackend.run(True) -> 1 shot; seed=1.7 -> 1. Expected: an error, as for VirtualBackend.run.
Suggested fix: share the validator used by VirtualBackend.run.

### R2-E-18  存入別的結果後殘留 job.json，`resume` 會蓋掉新結果

**[EN]** Saving another result into a resumable bundle leaves job.json, and `resume` overwrites the new result

- Status: fixed
Kind: bug (neighbour of ENG-10) · Severity: Low · Spec: §21.1 · Location: qcsope/results/bundle.py `_remove_stale`
Actual: after the save, `resume` replaces {'0':7} by the old job's {'00':7,'11':5}, with no message. Expected: save clears job.json/progress.json.
Suggested fix: treat them as stale files.

### R2-E-19  腳本沒有 `__main__` 保護且 `workers=2` 時永不結束

**[EN]** `workers=2` in a script without a `__main__` guard never ends

- Status: fixed
Kind: bug · Severity: Low · Spec: §12.2 (workers), §19.1 (error messages) · Location: qcsope/backends/longrun.py:386
Reproduce: t14.py (unguarded script, workers=2, FBQC Bell, 3000 shots)
Actual: every spawned worker re-runs the script and dies, the Pool replaces it, and so on; still running at 80 s (killed) with 58 bootstrapping tracebacks. `workers="auto"` is handled by `spawn_safe()`; the docstring says an explicit count is still honoured.
Expected: one bilingual error, as for a stdin script.
Suggested fix: raise in resolve_workers when workers > 1 and not spawn_safe(), or raise inside a worker without respawning.

## 糾錯、演算法、分析 QEC, algorithms, analysis

### R2-F-01  `state_tomography(settings=…, shots=N)` 默默忽略 settings

**[EN]** `state_tomography(..., settings=…, shots=N)` silently ignores `settings`

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: – (the `settings` argument of the public API; the backend itself rejects settings it cannot apply)
- Location: qcsope/analysis/tomography.py `_p0` (`backend.run(qc, shots=shots, seed=seed)`)
- Reproduce: F/misc.py – SNSPD `system_efficiency` overridden to 0.01, once exact, once with shots.
- Actual / Expected: exact acceptance 0.0058, sampled acceptance 0.547 (= nominal device). Expected about 0.006 in both.
- Suggested fix: `backend.run(..., settings=settings)`.

### R2-F-02  `qec_doc(resource=X)` 標示 X，卻計算另一種晶格

**[EN]** `qec_doc(resource=X)` reports p_L of a different lattice than the one it shows

- Status: fixed
- Kind: new bug
- Severity: Low (the CLI never passes `resource`; the Python API does)
- Location: qcsope/dashboard/reports.py:88 and :118 (`memory_experiment` called without `resource=`)
- Reproduce: F/qd.py, ideal preset, d=3, 400 shots: `qec_doc(r,3,3,400,0,resource="ring6")`
- Actual / Expected: doc says resource "ring6", its `result.resource` says "ring6_encoded22", p_L 0.005. Direct `memory_experiment(resource="ring6")` gives 0.5.
- Suggested fix: forward `resource` to both calls.

### R2-F-03  `threshold_verdict` 對 rhg 使用 6-ring 的閾值

**[EN]** `threshold_verdict` applies the 6-ring threshold to `resource="rhg"`

- Status: fixed
- Kind: new bug (settles the round-1 Unconfirmed item)
- Severity: Low
- Spec: §15 (QEC-W001/W002)
- Location: qcsope/qec/experiment.py:844
- Reproduce: F/p2.py, ideal preset, rhg: mean p_erase 0.125.
- Actual / Expected: at 200 shots p_L(3)=0.02, p_L(5)=0.005 -> "above", and `build_logical_error_model(r,3,shots=200,resource="rhg")` emits QEC-W001; at 1000 shots (0.051 vs 0.001) -> "below". Expected "inconclusive"/W002 or "below" (RHG erasure threshold is about 0.249).
- Suggested fix: pass the resource (or its threshold) to `threshold_verdict`.

### R2-F-04  預告機率為 0 時 `device_qec_model` 除以零

**[EN]** `device_qec_model` divides by zero when a herald probability is 0

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: qcsope/qec/experiment.py:200 (`math.log(1 - p_h)`)
- Reproduce: F/p3.py, override `beta_factor: 0.0` of a source, or a sweep starting at SNSPD `system_efficiency` 0.
- Actual / Expected: `ZeroDivisionError`. Expected full erasure or a clear error; 0 is inside the declared range.

### R2-F-05  QEC 資源報告漏算 6-ring 組裝，trace 卻稱已計入

**[EN]** QEC resource report and error model leave out the 6-ring assembly; the counts are too low

- Status: fixed
- Kind: spec-violation (new)
- Severity: Medium
- Spec: §16.2 and AC-12.5 (photons, sources, fusions), §3 P8 (honest reporting), §14.1
- Location: qcsope/logical/model.py:149-156 (`PatchCost.of`), :378 (`photons_generated`); qcsope/qec/errors.py:920-926 (trace text); qcsope/qec/experiment.py `device_qec_model` (`rates = ghz_qubit_pauli_rates(prep)`)
- Reproduce: F/r3.py – `PatchCost.of(build_fbqc_lattice(3,3,"ring6"),146)` -> 324 photons, 54 rings, `ghz_per_cycle = 324//3 = 108`.
- Actual: 2 GHZ-3 per 6-ring. Joining k GHZ-3 into a 6-ring needs at least k joins; type-II (2 photons each) needs k = 6, type-I (1 photon each) k = 3, so 2 is impossible. `photons_generated = photons*M`, although each generator attempt takes 6 photons to give 3 (spec.md:330: "6 photons → 3-photon GHZ"). The assembly fusions and boosted-fusion ancillas are not in `fusions`/`photons`. The trace says "assembly errors folded into prep_pauli", but prep_pauli is the bare GHZ-3 rate; no assembly fusion failure, loss or flip enters. CHANGELOG:301 repeats the claim.
- Expected: counts that include assembly (or an explicit "assembly not counted" in the report/warnings), and a trace that says the assembly is assumed ideal.
- Suggested fix: count GHZ-3 per ring and 6 photons per attempt, or state the omission in `LogicalResourceReport` and correct the trace text.

### R2-F-06  `qcsope qec` 沒有告知裝置高於閾值

**[EN]** `qcsope qec` and its dashboard document never say that the device is above threshold

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §14.1 "If literature parameters are still above threshold, the system MUST report so"
- Location: qcsope/cli.py `_cmd_qec` (~325-352), qcsope/dashboard/reports.py `qec_doc`, web/pages2.js (no threshold text)
- Reproduce: `qcsope qec --device <repo>/devices/photonic/p2_fbqc_small.qhdl.yaml --preset literature_2026 ...` -> F/runs/q2
- Actual / Expected: prints only `p_L = 0.88 [...]`. qec.json has only `"threshold_estimate": null`; the manifest has no QEC-W001. The mean edge erasure is 0.9995 (threshold 0.12). Expected a verdict or W001. Only `qec_threshold_report`, `build_logical_error_model` and T3 results give one.
- Suggested fix: when mean p_erase is above the resource's threshold, add QEC-W001 to manifest and CLI output.

### R2-F-07  預設實驗 E4 沒有量到 H 閘輸出的相干性

**[EN]** Preset E4 does not measure the coherence of the H output; its trend passes on 1e-7 changes

- Status: fixed
- Kind: spec-violation (settles the round-1 Unconfirmed item E4)
- Severity: Medium
- Spec: §18 table, E4 (spec.md:2237) "polarization coherence |rho_HV| decreases"
- Location: qcsope/experiment/presets.py:314 (`e4_photon_bandwidth`), qcsope/compiler/compile.py:346 (merge), tests/experiment/test_ac_13_2_presets.py:57
- Reproduce: F/e4.py, F/e4b.py
- Actual: |rho_HV| = 0.4901323, 0.4901323, 0.4901323, 0.4901321 from 0.1 to 10 THz. The compiler merges H with the X-basis rotation H into the identity: P(0) of circuits `[]` and `[h,h]` is identical in all digits at every bandwidth (0.9900847545805783 at 0.1 THz). So the real part of rho_HV is never exposed to the H plate's dispersion. A single X gate does show it (P(0) 1.06e-3 -> 1.42e-3).
- Expected: coherence of the light after the H setting. The test only checks the sign of a change of 2.5e-7.
- Suggested fix: keep the gate setting and analyse with separate optics (or compute rho before the PBS from the T0 output state), and require a minimum effect size in the test. State-tomography results in general describe merged settings; the docstring should say so.

### R2-F-08  多參數掃描只保留最後一個參數的閾值估計

**[EN]** `memory_experiment(sweep={a:…, b:…})` keeps only the last parameter's `threshold_estimate`

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: qcsope/qec/experiment.py (loop over `sweep.items()`, `thr = crossing_threshold(...)`)
- Reproduce: F/r6.py
- Actual / Expected: clock sweep alone -> 0.084; the same sweep plus a second parameter without a crossing -> `None`, with identical points for the first. Nothing says which parameter an estimate belongs to.
- Suggested fix: one estimate per parameter, or refuse more than one.

### R2-F-09  相鄰 seed 的 `shor_factor` 重複使用相同的 shots

**[EN]** `shor_factor` with neighbouring seeds reuses the same shots

- Status: fixed
- Kind: new bug
- Severity: Low (biases averages over seeds 0,1,2,…)
- Location: qcsope/algorithms/shor.py:566 (`backend.run(prog, shots_per_run, seed + run)`)
- Reproduce: F/r5.py ("shor seeds"), ideal logical model, a=7
- Actual / Expected: seed 2 measures (4, 2), seed 3 measures (2,): seed 2's run 2 is seed 3's run 1. Same for seeds 4 (0, 6) and 5 (6,). Expected independent streams per seed.
- Suggested fix: derive run seeds from `(seed, run)` with `SeedSequence`/`make_generator`.

### R2-F-10  `qec_threshold_report` 無法判定時寫成「否」與「接近閾值」

**[EN]** `qec_threshold_report` prints "no" and "near threshold" when it could not decide

- Status: fixed
- Kind: new bug (settles the round-1 Unconfirmed item)
- Severity: Low
- Spec: AC-11.8 (honest threshold report)
- Location: qcsope/analysis/qec_report.py (`to_markdown` yes/no column, notes)
- Reproduce: F/r5.py, ideal device, 100 shots
- Actual: erasure 0.039 against threshold 0.12, d=3 0.01, d=5 0. The report says "near threshold", "below at x = 1: no" for every group including all_groups, and "no single group reaches threshold on its own".
- Expected: "undecided, use more shots". `reachable=False` mixes "above" with "inconclusive".
- Suggested fix: three-valued column, and word the note by the verdict.

### R2-F-11  掃描該精度層級忽略的參數時，默默沒有效果

**[EN]** A sweep or override of a parameter that the part's fidelity level ignores is silently a no-op

- Status: fixed
- Kind: leftover of QEC-05 (sibling; also QEC-11)
- Severity: Low
- Location: qcsope/qec/experiment.py:1104 (`_check_sweep`), `device_qec_model(overrides=…)`
- Reproduce: F/r10.py (last lines), F/r9.py; ideal preset (parts at L0)
- Actual: `sweep={"bf_d40.system_efficiency":[.5,1.]}` gives mean p_erase 0.0393 at both points, with no error or warning. `overrides` of all `bf_d*` detectors to 0.9 changes nothing either.
- Expected: `_check_sweep` says a swept parameter "must ... act on the experiment"; an L0 part ignores it, so raise or warn.
- Suggested fix: check the fidelity level (L0 ignores loss/noise parameters) in `override_error`, or attach a warning.

## 真實硬體整合 Real-hardware integration

### R2-G-01  儀器查詢途中按 Ctrl-C，之後的讀值都錯位成別的通道

**[EN]** Ctrl-C during an instrument query leaves the TCP/VISA connection one answer behind: every later read-back is another channel's value

- Status: fixed
- Kind: new bug (neighbour of INT-01, whose fix covers timeouts only)
- Severity: High
- Spec: §12.6.4 rules 3-4 (spec.md:1840); docs/hardware.md §3
- Location: qcsope/integration/drivers/transport.py `TcpTransport.query/write` (only TimeoutError/OSError drop the link), `_LibraryTransport._io` (same for VISA)
- Reproduce: `s/ctrlc1.py` (real TCP servers, real SIGINT during `heater.get_power`, then go on with the same lab, as in a notebook); `s/ctrlc2.py "POW?"` / `"ERR?"` (SIGINT during `run_calibration`)
- Actual: after the interrupt `get_power(mzi_a.internal)` returns 0.005 (instrument: 0.012), `mzi_b.external` 0.012 (instrument: 0), `mzi_a.external` 0 (instrument: 0.005); no error, and it never recovers. During a calibration the clean-up reports "controls NOT restored, the instruments may still be energised" although all heaters are at 0, because the answers to the restore commands are shifted.
  VISA confirmed with a fake pyvisa behind the real `VisaTransport` (`s/visa.py`: after Ctrl-C, `SOUR2:POW?` returns the answer to `SOUR1:POW?`). Serial is not affected (it clears its input before each query).
- Expected: the connection is dropped on any interruption, as after a timeout, so the next command starts on a clean line. The laser's check of the set power before emission (`_Laser.set_emission`) relies on the same reads.
- Suggested fix: `except BaseException: self._drop(); raise` around the write+read of a query (TCP and VISA; for VISA also clear or reopen the session).

### R2-G-02  電極離波導 500 µm、加熱器放錯位置，LVS 仍回報 0 個問題

**[EN]** LVS accepts EO electrodes that are nowhere near the waveguide and an MZI whose external heater sits on the internal arm

- Status: fixed
- Kind: leftover of INT-05 (the fix checks that each heater covers *some* waveguide; electrodes and the heater's place are not checked)
- Severity: Medium
- Spec: §12.6.3 (spec.md:1820-1822, geometry checked against the QHDL topology, LVS-like); AC-17.6
- Location: qcsope/integration/layout_io.py `_check_drawing` (heater test only `any(_covers(...))`; no electrode test), `_measure` (`control.*.length` silently absent), `_EXPECTED["mzi"].measured` lacks `control.internal_phase.length` / `control.external_phase.length`
- Reproduce: `s/lvs.py` (exports p1_lab_bench, edits the GDS with gdstk, re-imports)
- Actual: `LVS 0 DRC 0` for: electrodes of eo_e moved 500 µm away; electrodes moved 8 µm so that one lies on the guide; external heater of mzi_a moved on top of the internal one (importer sees two heaters at x 677.8–877.8, none after coupler b). Chip would have no EO modulator / no external phase.
- Expected: HW-E007 for each.
- Suggested fix: require exactly one heater between the couplers and one after coupler b (make both heater lengths `measured` when drawn), and require electrodes to flank the guide over its length.

### R2-G-03  閉環校正結束後加熱器仍開著（回答「否」或 Ctrl-C 也一樣）

**[EN]** The closed loop ends with the last benchmark's heater powers on, also after "no", Ctrl-C at the prompt or an unapplied alert; `RealBackend.run` does the same when it fails

- Status: fixed
- Kind: leftover of INT-34 (only exceptions inside the measuring/verifying blocks restore)
- Severity: Medium
- Spec: §12.6.6 rule 1 (spec.md:1883); docs/hardware.md §3 ("touched controls go back to their initial values if anything fails"), docstring of `step()`
- Location: qcsope/integration/closed_loop.py `run`/`step`/`_approved` (approver called outside `_restored_on_failure`), qcsope/cli_hardware.py `_cmd_loop` (never restores), qcsope/backends/real.py `run` (no clean-up)
- Reproduce: `s/loopprompt.py`, `s/loopstate.py` (TCP instruments)
- Actual: Ctrl-C at the approval prompt of loop 2 → KeyboardInterrupt without any note, lab closed, `mzi_a` heaters still at 7.4 mW + 14 mW. Answering "no" there: same, nothing reported. After an accepted or alert loop: same. `RealBackend.run` whose tagger times out: heaters 7.4 + 11.4 mW stay on, no note. `run_calibration` does restore when interrupted or when an instrument fails (tested: Ctrl-C, dead tagger, two dead instruments).
- Expected: outputs return to their initial values (or the user is at least told which stay on) when the loop ends; a failed `run` restores or names them.
- Suggested fix: call `backend.restore()` when `ClosedLoopCalibrator.run`/`_cmd_loop` ends, wrap the approver; in `RealBackend.run` attach the touched controls to the error or restore them.

### R2-G-04  電光驅動值的單位不是 "V" 時，跳過安全限制直接送到 FPGA

**[EN]** EO drive values in the timed sequence bypass the safety limits unless their unit is exactly "V"

- Status: fixed
- Kind: new bug / spec-violation
- Severity: High
- Spec: §12.6.4 rule 3 (spec.md:1840, "every write passes SafetyLimits (… voltage …)"); AC-18.3
- Location: qcsope/integration/drivers/guard.py:357 (`ins.unit == "V"`), same condition in qcsope/backends/real.py:317 (`controls()`, so the closed loop's approval omits them too)
- Reproduce: `s/eo_unit.py` (PIR with `set_eo_phase` on eo_e, limit ±3 V)
- Actual: value 50 with unit "V" → HW-E001; value 50 with unit omitted, "", "rad", 0.05 "kV" and 50000 "mV" are all sent to the FPGA. `unit` is optional in the PIR and the simulator reads `value` as volts whatever the unit (executor.py `pir_runtime`), so an omitted unit is a legal spelling of 50 V. The refused case also comes only after the heaters were already written.
- Expected: refused (HW-E001) before anything is sent.
- Suggested fix: treat a missing unit as V, convert known voltage units, refuse every other unit on real hardware; check the whole PIR before the first static write.

### R2-G-05  嚴格模式仍默默使用替代的 PDK 與 3D 外形

**[EN]** Strict mode (`fallback: error` / `QCSOPE_DATAPACK_STRICT=1`) still falls back silently to the stand-in PDK and stand-in shapes

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §12.6.7 rule 3 (spec.md:1908-1910, "any missing data is an error")
- Location: qcsope/integration/datapack.py `device_pdk` (→ `demo_pdk()`), qcsope/integration/assembly.py `_find_shape`, `_settings`
- Reproduce: `s/strict.py` (pack with real parts for every type, no `pdk`, no `mechanical`, `fallback: error`)
- Actual: device loads; `device_pdk` returns `pdk:qcsope-demo-sin@0.1 [stand-in]`, so `layout export/check` draws and design-rule-checks against the demo process; `assemble` is "valid" with 29 of 29 stand-in shapes.
- Expected: HW-E010 naming the missing PDK / mechanical data (only the component parts are checked now).
- Suggested fix: raise in both places when `pack.strict`.

### R2-G-06  載板比封裝還大，組裝檢查仍說可以組裝

**[EN]** Assembly calls a chip package "valid" although the carrier is larger than the package: a cavity may exceed its container

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §12.6.8 (spec.md:1915-1917: parts that do not fit their container MUST be HW-E007, an assembly is never forced); AC-17.9
- Location: qcsope/integration/assembly.py `_check_settings` area, line 368 and `_cavity` (440): `chip_package`/`shelf` cavity never compared with `size` (it is for `rack.usable`, 364, and for parts, mechanical.py:149). mechanical.py:147-150 does not compare `base` + height with the part's height.
- Reproduce: `s/asm4.sh`, `s/asm3.sh` (device p2_fbqc_small, pack with only an assembly file)
- Actual: a file that states only the real module size, `chip_package: {size: {value: [60, 60, 20], unit: mm}}` ("only the keys it changes", as the stand-in file advises), keeps the default 410 × 440 × 100 mm cavity: 82 × 77 mm carrier in a 60 × 60 mm drawer → "✓ can be assembled", rc 0. Same with a 5 mm package and a 900 mm cavity, and with cavity base 100 m. `parse_mechanical` accepts a cavity floor at 5 m in a 1 m part.
- Expected: HW-E007 (cavity larger than, or reaching outside, its container).
- Suggested fix: check size and base + height in `_cavity` and `parse_mechanical`.

### R2-G-07  機櫃放得下 UPS 但放不下下一台時，`assemble` 永不結束

**[EN]** `qcsope assemble` never ends when the rack has room for the UPS but not for the next unit

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §12.6.8 (parts that do not fit MUST be HW-E007)
- Location: qcsope/integration/assembly.py `_place_racks`: `new_rack` reserves the per-rack units (3U UPS); the loops at 1015 and 1026-1035 then add racks for ever because only `k > n_u` is refused
- Reproduce: `s/asm2.sh`, `s/asm3.sh` (p1_lab_bench, `rack: {units: 3}`, 4, 5)
- Actual: endless loop (stack dump in `_place_racks`; one run was stopped after 230 s); racks are added without bound. 2, 6 and 8 units finish with HW-E007 conflicts. The same condition holds in a normal rack for any instrument whose height is above `units` − 3 and not above `units` (by reading).
- Expected: HW-E007 "taller than the free space of a rack".
- Suggested fix: compare `k` with the free height of an empty rack after the per-rack units.

### R2-G-08  CSV 匯入忽略後面幾列不同的生命週期，停產零件仍顯示供應中

**[EN]** CSV part import silently ignores a lifecycle, profile or date that differs in later rows of the same part

- Status: fixed
- Kind: neighbour of INT-26 (duplicate specs are errors now, contradicting part fields are not)
- Severity: Low
- Spec: §12.6.2 (importers; lifecycle warnings, AC-17.4)
- Location: qcsope/integration/importers.py `import_csv` (`parts.setdefault`)
- Reproduce: `s/packs3.sh`: first row without lifecycle, the others `obsolete`, one with profile `mzi/1.0`
- Actual: part is `active`, `data check` gives no warning, so neither would the BOM.
- Expected: HW-E006 naming the row, or the non-empty value used.

### R2-G-09  `qcsope parts <不存在的型別>` 回報 0 個零件且視為成功

**[EN]** `qcsope parts <unknown type>` answers "0 parts", rc 0

- Status: fixed
- Kind: leftover of INT-17 (unknown specs are refused, unknown types are not)
- Severity: Low
- Spec: §12.6.2 part search; §19.3
- Location: qcsope/cli_hardware.py parts command / `PartCatalog.find`
- Reproduce: `qcsope parts nosuch`
- Actual / Expected: "0 個零件 / part(s)" / an error listing the known types.

### R2-G-10  `data check` 把沒改過的安全範本算成真實資料

**[EN]** `data check` counts the unedited safety template as real data

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: §12.6.7 rules 1 and 6 (spec.md:1908-1910: stand-in data labelled; list what still waits for real data)
- Location: qcsope/integration/readiness.py `readiness` (safety: `real` whenever the pack is) and `init_pack` (copies the stand-in `safety.yaml` as template)
- Reproduce: `s/packs.sh`, `s/packs2.sh`: `data init tpl`, copy `templates/safety.yaml.txt` and `lab.yaml.txt` unchanged as README step 5 says → "2/30 items use real data"
- Actual: `✓ real safety`, although the ranges (±3 V Stark, 100 mW heaters) are placeholders, "not the ratings of any instrument" by their own comment. The PDK template keeps `origin: stand_in` and is labelled correctly.
- Expected: stand-in until edited (for example an `origin: stand_in` key in the template, or a comparison with the shipped file).

## 指令列、儀表板、文件 CLI, dashboard, docs

### R2-H-01  重複使用 `--out` 時，頁面顯示上一次電路的結果

**[EN]** Re-using `--out` keeps documents of the previous run: another circuit's noise budget, results or failure rates are shown as this run's

- Status: fixed
- Kind: new bug (gap in the round-1 fix "overwriting a run bundle leaves nothing stale", CHANGELOG ENG-*)
- Severity: High
- Spec: §21.1 (a bundle is one run), §20.2
- Location: qcsope/results/bundle.py:140 `_remove_stale` (only device, realized_device, circuit, program, events, channels); qcsope/dashboard/bundle.py `write_run_bundle`, `write_document_bundle` (removes nothing)
- Reproduce: `x1.py` = X gate + measure
  `qcsope run h.qasm --device $P/p1_single_qubit.qhdl.yaml --shots 2000 --out runs/ow; qcsope budget runs/ow --exact; qcsope run x1.py --device $P/p1_single_qubit.qhdl.yaml --preset ideal --shots 2000 --out runs/ow`; then `node d2.js ow:noise`
  Also: `qcsope run bell.py … --out runs/ow2` then `run h.qasm … --out runs/ow2`; and `qcsope qec … --out runs/ov` over a `run` bundle.
- Actual: (a) the bundle is now circuit `identity`, preset `ideal`, P(1) = 1, yet `noise_budget.json` still says P(0) = 0.3507 with the H run's contributions; the Noise page draws it without a hint. (b) the one-qubit T0 run shows a pattern, 1 fusion and Failure rates M = 64, predicted success 3.34e-5 from the Bell run. (c) the T2 `qec` run's Results page shows the old H-gate counts, and its Provenance page the old op traces.
- Expected: only documents of the current run. Fix: remove every known optional file (noise_budget, failure_rates, ir, qec, calibration, experiments, `qec/`, …) when the target holds another run, also in `write_document_bundle`; or refuse a non-empty `--out`.

### R2-H-02  切換資料包後，已存的 bundle 變成另一個裝置並誤報雜湊不符

**[EN]** A saved bundle changes when another data pack is selected: what-if and `budget` stop with a false "hash does not match"

- Status: fixed
- Kind: spec-violation
- Severity: High
- Spec: §12.6.7 rule (5) (spec.md:1908/1910): saved run bundles keep their values "whatever pack is active later"
- Location: qcsope/hardware/binding.py:84-103 (`bind_document` skips only documents that have a `data_pack` block; none is written when the active pack bound nothing); qcsope/analysis/what_if.py:155
- Reproduce: `qcsope run h.qasm --device $P/p1_single_qubit.qhdl.yaml --shots 2000 --out runs/h` with the default `standin`; then `QCSOPE_DATAPACK=public qcsope budget runs/h --exact`; browser: `node drv.js whatifpack`
- Actual: exit 1, "device.qhdl.yaml 的雜湊與 manifest 不符 / does not match device_hash"; the Noise page loses its sliders with the same text. `load_device("runs/h/device.qhdl.yaml")` silently returns another device under `public` (hash ad020e2a… instead of a4362f0b…). Back on `standin` all works, so the file is fine. manifest `data_pack` is null and the QHDL copy has no block. `qcsope resume` is not affected (checked: same accepted_fraction).
- Expected: the copy reloads as the same device. Fix: always write a `data_pack` block (also when empty) into the bundle's `device.qhdl.yaml`, or load bundle devices with `use_pack=False`.

### R2-H-03  選到損壞的執行時，頁面仍留著上一個執行的圖表

**[EN]** Choosing a damaged run leaves the previous run's charts and numbers on the page

- Status: fixed
- Kind: leftover of UI-02/UI-14 (the API is fixed, the page is not)
- Severity: Medium
- Spec: §20.2
- Location: web/app.js:140 `show()` / `queueShow` (an exception only sets `#status`)
- Reproduce: `node d4.js` (bad1: results.json is a JSON array; bad5: noise_budget.json without schema; bad4: qec.json without schema)
- Actual: with `bad1` selected the Results page still shows accepted_fraction 0.5300, 2000 shots and the bars of `h-p1`; likewise Noise and QEC (p_L 0.0100). The only sign is the status line at the very bottom, outside the window on Noise (y = 915 of 900) and QEC (y = 1391 of 900).
- Expected: the page is cleared and the error stands where the data would be. Fix: on failure empty the section and show the message in it.

### R2-H-04  QEC 動畫沒取消，把舊執行的錯誤畫到新執行上

**[EN]** The QEC animation is not cancelled: it paints the old run's errors on the newly selected run, or throws

- Status: fixed
- Kind: new bug (same class as UI-11)
- Severity: Medium
- Spec: §20.2 QEC; "no console error"
- Location: web/pages2.js:218 `drawSyndrome` (`stage`, `grow` and the play loop use the global `qecScene`)
- Reproduce: `node drv.js qecother qecswitch qecdouble`
- Actual: (a) play on `qec-p2` (d = 3), switch to `q2` (d = 2): the scene of `q2` ends with 162 edges, extent 3.2×3.2×3.2, instead of its own 72 edges, extent 1.6×1.6×3.2, i.e. another run's lattice and errors under `q2`'s summary, and it stays. (b) switch to a run without QEC data: uncaught `Cannot read properties of null (reading 'setLines')`. (c) pressing "lattice" during the animation has no lasting effect; the stage goes on to 1.
- Fix: a turn counter / captured scene checked after every `await`, as in the what-if sliders.

### R2-H-05  Device 頁的參數面板仍是上一個裝置的元件

**[EN]** Device page: the parameter panel keeps a component of the previously selected device

- Status: fixed
- Kind: new bug (neighbour of UI-10/UI-11)
- Severity: Medium
- Spec: §20.2 Device
- Location: web/pages2.js:69 `showDevice` (never clears `#device-params`)
- Reproduce: `node drv.js device`; `node d3.js` (step "device pick+run change")
- Actual: click `cryo0` on p1_single_qubit, choose sc_minimal: the panel still shows "cryo0 cryostat_stage", which sc_minimal does not have. Changing the run to `bell-p2` shows p2_fbqc_small with the panel of P1's `demux0`; that reads as a value of the new device.
- Fix: reset the panel in `showDevice` (the Machine page does this).

### R2-H-06  什麼都沒量到的校正仍把 twin 等級升到 V3

**[EN]** A calibration that measured nothing raises the twin level to V3-mock (V3 on hardware)

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §4.5 (spec.md:305: V3 = measurement data of the manufactured parts)
- Location: qcsope/hardware/device.py:487, 986 (level depends on the origin only); qcsope/cli.py:420 and qcsope/cli_hardware.py `calibrate_with_lab` (empty `--routines` accepted)
- Reproduce: `qcsope calibrate --device $P/p1_lab_bench.qhdl.yaml --routines "" --out runs/z4b`; `… --routines detector_efficiency --save-data data/run0` (an applicable-looking name the device has no part for); `qcsope calibrate --device $P/p2_fbqc_small.qhdl.yaml --out runs/z5`
- Actual: "✓ 0 routine(s), 0 parameter(s), mocklab, V3-mock", exit 0. Same call with an overlay of origin `hardware` and 0 entries: level V1 → V3 (inline check with `with_calibration`; not run on real hardware). `--save-data` writes a dataset of 0 scans that `twin fit` then refuses (HW-E008). `--routines ""` or `,` is silently "none", also for `loop run`, which then asks to approve moving 12 controls for nothing.
- Fix: no entries → level unchanged; reject an empty routine list; say "nothing calibrated" with exit code 1.

### R2-H-07  「高於閾值」等結果警告在命令列與儀表板都看不到

**[EN]** Result warnings such as QEC-W001 "above threshold" are shown neither by the CLI nor on any dashboard page

- Status: fixed
- Kind: new bug
- Severity: Medium
- Spec: §15 (spec.md:2099) requires it in the manifest only, which holds; P11 (spec.md:203) asks for warnings on out-of-domain use; no clause says where they are displayed (see Spec issues)
- Location: qcsope/cli.py `_cmd_run`, `_cmd_qec`, `_cmd_resume`; web/*.js (no use of `manifest.warnings`)
- Reproduce: `qcsope run bell.py --device $P/p2_fbqc_small.qhdl.yaml --tier T3 --shots 200 --out runs/t3`; `node d5.js`
- Actual: "✓ runs/t3 … P(01) = 0.335, P(10) = 0.265, P(11) = 0.22, P(00) = 0.18" for a Bell circuit; manifest warnings[0] is QEC-W001, the user sees no hint in the terminal or on the Results page. `run` also prints conditional probabilities without the accepted fraction (3.3e-5 for the README Bell example), and only an empty line when no shot was accepted (`run h.qasm` on b1_polarization, 100 shots).
- Fix: print coded warnings and `accepted_fraction` in `run`/`resume`/`qec`; list warnings on the Results page (not all `[verify]` lines).

### R2-H-08  `qec --shots inf` 噴原始 Python 錯誤

**[EN]** `qcsope qec --shots inf` ends in a traceback; `nan`/`abc` give raw English messages

- Status: fixed
- Kind: leftover of the UI-14/UI-17 class
- Severity: Low
- Spec: §19.1 (2) bilingual errors with code and hint; §19.3
- Location: qcsope/cli.py:334
- Reproduce: `qcsope qec --device $P/p2_fbqc_small.qhdl.yaml --shots inf --out runs/z1` (also nan, abc)
- Actual: `OverflowError: cannot convert float infinity to integer` with traceback; "✗ cannot convert float NaN to integer"; "✗ could not convert string to float: 'abc'". Expected: the bilingual usage error of the next line, exit 2.

### R2-H-09  Run 頁對 QEC、校正等執行顯示錯誤的理由

**[EN]** Run page gives a false reason for runs that are not circuits

- Status: fixed
- Kind: leftover of UI-08
- Severity: Low
- Location: web/run.js:41-58, 63
- Reproduce: `node drv.js pages` (qec-p2, cal-b1, experiments, device-p2)
- Actual: a T2 QEC, a calibration, a preset and a device bundle all say "no MBQC pattern for this route (single-qubit or postselected)", "no PIR (T3 runs the logical circuit)", "no events (T1/T3 …)"; none is T3 or a route. Fix: choose the text by `manifest.kind`/tier.

### R2-H-10  沒有資料的圖表仍畫出虛構的座標軸

**[EN]** Empty charts with invented axes on Noise (T0 budget) and other pages

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: web/app.js:105 (`what_if` empty); same for `chart-aborts` and both calibration charts with no entries
- Reproduce: README's `qcsope budget runs/h --method ablation`, Noise page (`node d2.js ow:noise`)
- Actual: "What-if 情境 · scenarios" with axes −1…4 and no data for every T0 budget from the CLI. Expected: the "—"/reason used elsewhere (`empty()`).

### R2-H-11  已校正的執行，Twin 頁的校正歷史是空的

**[EN]** Twin page: calibration history is empty for a run that carries a calibration

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §20.2 Twin (spec.md:2335: calibration history and staleness)
- Location: web/pages2.js `renderTwin`; dashboard/devices.py `device_twin` (reads only the device file's overlays)
- Reproduce: `python calh.py`; `node d3.js` (cal1)
- Actual: manifest `calibration_sources` has 1 entry and level V3-mock, the page shows "calibration sources 1" above an empty history table; the API returns `twin_level: V1, calibration_history: []`. The bundle's own `calibration.qhdl-cal.yaml` is never read, so its expiry is never reported either.

### R2-H-12  Provenance 頁把 `true_cause` 顯示成數字

**[EN]** Provenance shot panel shows `true_cause` as a bare number

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: qcsope/dashboard/api.py `shot()` (`str(ev.true_cause[i])`), web/pages2.js:453
- Reproduce: `curl localhost:8931/api/runs/h-p1/shots/0` → `"true_cause":"0"`; the page shows "det_r0 5.080 0". The Run page has the names (photon, dark, afterpulse, multi).

### R2-H-13  README 的 fusion 抹除率是舊數字

**[EN]** README states an old number: fusion erasure "about 89 %"

- Status: fixed
- Kind: new bug (docs)
- Severity: Low
- Spec: AC-16.4
- Location: README.md:131-132
- Reproduce: README block with `memory_experiment(rd, d=3, rounds=3, …, resource="ring6_encoded22")`, also `er.py` (seeds 0–4)
- Actual: the snippet prints `mean_p_erase` = 0.9995 (all five seeds); one physical fusion outcome is erased 90.2 % (`fusion_p_erase_xx/zz` = 0.9022). README: "erased about 89 % of the time … and the report says so"; the report says 0.9995.

### R2-H-14  AC-17.8、AC-17.9 的測試命名不符規格

**[EN]** AC-17.8 and AC-17.9 have no `test_ac_17_8_*` / `test_ac_17_9_*`

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §25.1 (spec.md, "AC-NN.k map to test functions test_ac_NN_k_*, runnable with pytest -k ac_NN"); ACs at spec.md:2937-2938
- Reproduce: compare all 129 AC ids of §25.2 with `def test_ac_NN_k_` in tests/ and plugins/: missing 00.2 (a CI criterion by nature), 17.8, 17.9. `pytest -k ac_17` therefore never covers the pack switch and the assembly. (Overlaps auditor I.)

### R2-H-15  `qcsope qec` 的輸出沒有規格要求的 p_L 對 p 曲線

**[EN]** `qcsope qec` bundles never contain the p_L vs p curve that the QEC page is specified to show

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §20.2 QEC (spec.md, "p_L vs p 曲線（d=3、5）")
- Location: qcsope/cli.py `_cmd_qec` (calls `qec_doc` without `curve_devices`; no option)
- Reproduce: `node d2.js ov:qec`; `grep curve qcsope/cli.py` → nothing
- Actual: "this run has no p_L against p curve" for every CLI run; the `--demo` bundle has one p only (two points, both p = 0.0255), so no curve either. Only Python code with `qec_doc(curve_devices=…)` makes one (this is what AC-13.3's test uses).

### R2-H-16  Machine 頁不會跟著選取的執行切換

**[EN]** Machine page does not follow the selected run (the Device page does)

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: web/machine.js:339-342 (`!kept && …`)
- Reproduce: `node d3.js` ("machine run change")
- Actual: on Machine with `h-p1`, choosing run `bell-p2` keeps p1_single_qubit; the Device page switches to p2_fbqc_small.

### R2-H-17  與 G-09 相同（`parts` 的未知型別）

**[EN]** `qcsope parts <unknown type>` reports "0 part(s)" with exit code 0

- Status: fixed
- Kind: new bug
- Severity: Low
- Location: qcsope/cli_hardware.py `_cmd_parts`
- Reproduce: `qcsope parts nosuch`. An unknown *field* is refused (HW-E005, with the valid names); an unknown type looks like an empty catalogue.

## 外掛、測試、CI Plug-ins, tests, CI

### R2-I-01  超導裝置用 `ideal` 預設時，結果仍明顯錯誤且沒有警告

**[EN]** Superconducting device with `preset="ideal"` (all L0) does not give ideal results by default, with no warning and no calibration routine to fix it

- Status: fixed
- Kind: spec-violation
- Severity: High
- Spec: §4.4, L0 = "ideal spec" (spec.md:285), sampled fabrication variation belongs to L2 (spec.md:287); AC-15.3 "L0 results are the ideal Bell" (spec.md:2909)
- Location: devices/superconducting/sc_minimal.qhdl.yaml:31-32 (max_frequency sigma 20 MHz) sampled also at L0; tests/architectures/test_ac_15_3_three_pirs.py:38 (only `fabrication="known"`)
- Reproduce: `VirtualBackend(SC, preset="ideal", seed=s).run(bell, 1000)`, s=0..3; exact X gate on q0 with seed 5; nb3.py
- Actual / Expected: counts s=0 {00:596,10:136,11:268}, s=3 {00:672,10:191,11:137}; exact seed 5: P00=0.841, P11=0.035; X gate gives P(1)=0.375. `manifest["warnings"]` is empty. Expected 0.5/0.5 and 1. The photonic p1_postselected_cz with the same call gives {00:111, 11:106}. `literature_2026` also gives P11=0.035 at seed 5 (0.487 with fabrication="known"). `calibrate()` skips all seven routines, so the advice in the plug-in README ("measure max_frequency") has no tool behind it.
- Refutation tried: the plug-in README and the main README example do say to use fabrication="known". That documents it, but the default ideal run is still silently wrong and all AC-15 tests set "known".
- Suggested fix: ignore fabrication deviations for L0 transmons (as photonic L0 does); emit a warning when the known and actual frequencies differ by more than about 1/gate time; add a frequency (Ramsey) routine or say in the output that none exists; test AC-15.3 with default arguments.

### R2-I-02  外掛的 noise budget 漏掉主要的誤差來源

**[EN]** Plug-in noise budgets leave the dominant errors out: "all groups ideal" is not the ideal value

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §17 MUST "with all groups ideal, metric = ideal value" (spec.md:2176-2178)
- Location: plugins/qcsope-superconducting/src/qcsope_superconducting/specs.py:204-210 (NOISE_GROUPS, comment says readout and residual coupling get no group); plugins/qcsope-trapped-ion (4 groups); tests/analysis/test_spec_exp_006_plugin_noise_budget.py (last asserts)
- Reproduce: nb.py, nb2.py, nb3.py (Bell, exact)
- Actual / Expected: SC literature, metric P11: total 0.0351, "ideal" 0.0353, contributions ≤3e-4 while the true ideal is 0.5. SC with fabrication="known", P00+P11: total 0.97837, "ideal" 0.98274 (should be 1), so 1.7e-2 of the 2.2e-2 error has no group. Ion: ideal 0.999865 (should be 1), i.e. 1.3e-4 of 4.4e-4 unexplained. `excluded` lists only photonic groups; readout, residual coupling and fabrication are never named. The mandated test exists in name only: its docstring says "all ideal → ideal value" but it asserts `ideal >= total` and `ideal <= 1`.
- Suggested fix: add readout, residual_coupling and fabrication groups (and thermal motion for the ion), or list them under `excluded` with a reason; make the test assert the ideal value.

### R2-I-03  殘餘 ZZ 耦合沒有補償，註解卻說有

**[EN]** Residual ZZ coupling is not compensated, although the code says it is

- Status: fixed
- Kind: new bug (settles the round-1 "Unconfirmed" residual_coupling item)
- Severity: Medium
- Spec: §5.5, §17
- Location: plugins/qcsope-superconducting/src/qcsope_superconducting/specs.py:206 (comment); compiler.py `calibrate_pulse`, `calibrate_cz`
- Reproduce: resid.py with sc_res{0,0.2,1,5}.qhdl.yaml (`ideal` preset, fabrication="known", Bell)
- Actual / Expected: P(01) = 0 / 1.98e-4 / 3.77e-3 / 6.78e-2 for 0 / 0.2 / 1 / 5 MHz (0-1 MHz is the declared typical range). COMP-W070 reports only 1.3e-4 and 9.6e-4. The comment promises compensation by the known model. By reading: 1-qubit pulses are calibrated on isolated qubits, idle ZZ is ignored, CZ is calibrated from t=0.
- Suggested fix: calibrate with the coupled known model or track idle ZZ phase; otherwise correct the comment, add a noise group, and make the warning use the whole circuit.

### R2-I-04  外掛的 provenance 漏列實際模擬的元件與效應

**[EN]** Plug-in provenance traces omit components and effects that were simulated

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §9.5 trace content (spec.md:1289ff), §3 P9
- Location: qcsope/compiler/provenance.py:273-284 (`_plugin`, `_targets`: only target/component keys)
- Reproduce: tr.py; plugapi.py
- Actual / Expected: ion: every op, including cx (Mølmer-Sørensen) and measure, lists only ion0, ion1 and `spin_dephasing`. Trap, laser and PMTs, and motional heating, Debye-Waller, Raman scattering and detection error are missing, although the manifest's `effects` lists them. SC: only c01, q0, q1; resonators and readout/drive lines and readout_assignment_error / readout_relaxation are missing. All ops get the same whole-program list.
- Suggested fix: collect `laser`, `detector`, `resonator`, mode/trap references too, or let the dialect return the components and effects per op.

### R2-I-05  多光子基元缺少規格要求的 1% 擾動測試

**[EN]** The mandated 1 % perturbation test (Test A) does not exist for the multi-photon primitives

- Status: fixed
- Kind: spec-violation (missing test)
- Severity: Medium
- Spec: §24.3 rule 3 (spec.md:2619ff)
- Location: tests/sensitivity (single-qubit components only); no such test for fusion II / boosted, GHZ-3, postselected CZ
- Reproduce: grep of tests/; pert.py does the check for fusion_II and cz_postselected
- Actual / Expected: my run finds parameters whose 1 % change gives ‖ΔChoi‖ ≤ 1e-6: fusion_II dark_count_rate (1.7e-11), reset_time, timing_jitter, coupler waveguide loss/length; CZ template waveguide loss/length, actuator length / thermal resistance / time constant. Expected by the rule: > 1e-6 for any parameter, with the finite-difference direction checked. Some are physically negligible (see Spec issues); the coupler/template waveguide loss and length having no effect at all deserve a look.
- Suggested fix: add the test with an explicit, reasoned exemption list.

### R2-I-06  理想閘防護可以被繞過，部分理想矩陣不在 `gatedefs`

**[EN]** The ideal-gate proof can be bypassed; ideal CZ/CX matrices live outside `gatedefs`

- Status: fixed
- Kind: spec-violation
- Severity: Medium
- Spec: §3 P1 "Ideal gate matrices live only in `qcsope.gatedefs`" (spec.md:135-143); §24.3 rule 2
- Location: qcsope/validation/ideal.py `_TWO_QUBIT`; qcsope/engines/t3/engine.py `_TWO_QUBIT` (~43); qcsope/gatedefs/__init__.py:50 `_guard`
- Reproduce: leak.py (QCSOPE_FORBID_IDEAL=1, fake physical-tier caller), lint.sh
- Actual / Expected: caught: direct call, map, partial, circuit_unitary with h. Not caught: `ThreadPoolExecutor.submit(gate_matrix, "h")` (new stack), `ideal_cz`, `bell_state`, `ghz_state`, `ideal_bell_measurement_effects`, `ideal_type_ii_fusion_effects`, and `circuit_unitary` of a CX circuit. import-linter stops ordinary imports from the listed packages, but `engines/lindblad.py` is in neither list, and the plug-in packages are outside import-linter entirely. No real leak was found in the current code.
- Suggested fix: move the two-qubit matrices into gatedefs, guard the public functions of `validation.ideal`, add `engines.lindblad` and the plug-ins to both checks.

### R2-I-07  E6–E8 繞過 VirtualBackend，且缺少規格要求的測試

**[EN]** E7's M bypasses the engine and the other lab/T2 presets bypass VirtualBackend; the required tests do not exist

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §18 MUST "every preset E1–E8 ... through Experiment → VirtualBackend → engines ... (AST and runtime tests)" (spec.md:2228-2230)
- Location: qcsope/experiment/presets.py:212 `_qd_properties` (used at ~472), :184 `_hom_bench_visibility` (private calibration helpers + SimulatedLab), :546 `memory_experiment(exp.realized(), …)`
- Reproduce: read; grep of tests/ (test_ac_13_1_injection.py checks result-field writes only; test_spec_env_008_spectral.py checks E7's default grover_shots and engine spectra only)
- Actual / Expected: E7 `indistinguishability_M` is the component model's closed-form property. HOM and E8 do use T0/T2 engines, but not through VirtualBackend. No AST or runtime test enforces the route.
- Suggested fix: derive M from the engine's HOM result or label it a model property; reword the spec for lab and memory experiments; add the test.

### R2-I-08  E2 的保真度損失係數不準（與 F-07 同因）

**[EN]** E2 fidelity loss does not match the wave-plate error it is meant to show

- Status: fixed
- Kind: spec-violation (same cause as F-07: merged tomography settings)
- Severity: Low
- Spec: §18 table, E2
- Location: qcsope/experiment/presets.py `e2_waveplate_angle`; qcsope/analysis/tomography.py
- Reproduce: e2.py
- Actual / Expected: an HWP offset δ gives a process-fidelity drop sin²(2δ) = 4.87e-3 at 2°. Measured 6.25e-3 with literature_2026 (+28 %), 4.31e-3 on an otherwise ideal device (−11 %). The trend and the quadratic ratio (the only thing AC-13.2 checks) are right; the coefficient is not.
- Suggested fix: with F-07: compile state preparation, gate and basis change separately.

### R2-I-09  bench 的 hom_scan 量的是理想分光器，卻標成 literature_2026

**[EN]** Bench `hom_scan` times an ideal beam splitter but is stamped `literature_2026`

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §24.6; AC-16.2; bench.py's own rule (EDR DEF-PHYS-003, "never an ideal device")
- Location: qcsope/bench.py:148-167; the EDR test only greps source text
- Reproduce: homb.py
- Actual / Expected: 50 points take 0.024 s because the workload uses a fixed ideal 50:50 matrix, no source model, loss or detectors. The real route takes 0.60 s for 5 points (about 6 s for 50), still inside the 60 s budget, so no budget is missed; the reported number is.
- Suggested fix: run the calibration bench through SimulatedLab.

### R2-I-10  外掛元件型別名稱重複時被默默忽略

**[EN]** A plug-in component whose type name already exists is silently ignored

- Status: fixed
- Kind: new bug
- Severity: Low
- Spec: §5.5
- Location: qcsope/hardware/registry/plugins.py:162 (`if spec.type_name not in registry`)
- Reproduce: ns.py
- Actual / Expected: a second plug-in that registers `transmon` is dropped without a message; `register_spec` itself would raise "already registered". Models use `setdefault` in the same way (physics/models.py:288-290), so core models cannot be overwritten. A plug-in without `effects` also skips the namespace == architecture check.
- Suggested fix: raise or warn, naming both plug-ins.

### R2-I-11  CI 與發布流程未達 §24.4、§24.5、§25.1

**[EN]** CI and release process fall short of §24.4, §24.5 and §25.1

- Status: fixed
- Kind: spec-violation
- Severity: Low
- Spec: §24.4 (≤ 15 min per job, target), §24.5 (4) coverage −1 %, §25.1 tags and `test_ac_*` names
- Location: .github/workflows/ci.yml; tools/tag_checkpoints.sh; tests/integration/test_data_pack_switch.py, test_machine_assembly.py; tests/dashboard_helpers.py:54
- Reproduce: read; `git ls-remote --tags origin` (empty)
- Actual / Expected: (a) the test job allows 80 min and its comments record 29–56 min on Windows; (b) coverage is uploaded, nothing compares it or sets `fail-under`; (c) no cpNN tags on origin and the script stops at cp16; (d) AC-17.8 and AC-17.9 tests are not named `test_ac_*`, so `pytest -k ac_17` misses them; (e) dashboard tests skip, and the job stays green, if Chromium cannot start; there is no "require" flag like QCSOPE_REQUIRE_CPP.
- Suggested fix: coverage comparison step, a QCSOPE_REQUIRE_CHROMIUM flag, rename the tests, extend the script to cp19; (a) needs sharding or a spec change.

## 複核修復時找到 Found when the fixes were reviewed

### R2-V-01  裝置的 fusion 模組很少時，自動 M 仍會漏掉可行的 M 並誤報 COMP-E030（D-01 殘留）

**[EN]** `multiplexing="auto"` reports COMP-E030 although a feasible M exists

- Status: fixed
- Kind: leftover of D-01
- Severity: Medium
- Spec: §10.5 (spec.md:1475: the compiler solves for the minimal M with predicted success ≥ target)
- Location: qcsope/compiler/mbqc.py:405-422 (`solve_multiplexing`, loop over stages)
- Reproduce: `s/false30.py`, `s/edge.py`. `p2_device` with 100 generators and 3 fusion modules of each kind, 8 of each delay
  line, real electronics, L1 delay lines; `rz(.9,0) cx(0,1) rz(.42,0) cx(0,1) measure_all`.
- Actual: M = 34…50 compile when given explicitly (best success 0.0310); M ≤ 33 fail ("fusion.II_boosted: need 4 per slot,
  have 3") and M ≥ 51 fail on generators. auto with target 0.0031 or 0.0248 raises COMP-E030 with the message of M = 1.
  Also with `fusion_boosting=False`. (Before the batch, the same case failed with COMP-E060, the original D-01.)
- Expected: M = 34 and M = 46.
- Cause: a stage (32, 64] is judged by its ends only, `success(hi)` and `success(lo+1)`. The code assumes that limits only
  tighten with M; here a small M is infeasible too (see V-02), so both ends fail and the whole stage is skipped.
- Extent: 3 of 42 auto targets on constrained random devices (`s/tight.py`), all from this circuit; the other 39 equal the
  brute-force minimum. Not seen on the shipped device (256 fusion modules) or with ≥ 4 fusion modules.
- Suggested fix: if both ends of a stage are infeasible, scan the stage for a feasible M before moving on, then bisect
  from it. Fixing V-02 removes this trigger but not the assumption.

### R2-V-02  重試的組裝與 edge fusion 撞在同一時槽時，可行的程式被拒絕（D-04 的修復引起）

**[EN]** Retried node assemblies are placed without regard to edge fusions; formerly valid programs are refused

- Status: fixed
- Kind: new bug (from the D-04 fix)
- Severity: Low (only with very few fusion modules)
- Spec: §10.5 / P6 resource scheduling
- Location: qcsope/compiler/schedule.py:339-349 (`demand` holds generators, switches and `purpose == "merge"` fusions only),
  350-411 (`busy`); `_check_peak` (219) counts all fusions
- Reproduce: `s/edge.py`, same device and circuit, explicit M = 20.
- Actual: node 4's merge attempts occupy slots 0–19 while edge fusions fall into slots 16 and 19; peak 4 > 3 → COMP-E030.
  The old version accepted M = 1…33 on this device.
- Expected: an assembly conflicting with an edge fusion is put off, as one conflicting with another assembly is.
- Suggested fix: enter edge fusions in `busy` as well (or defer them). That a deferral would then fit is inferred from
  the code, not demonstrated.

### R2-V-03  把執行存進已有別的執行的資料夾時，會刪掉使用者自己的檔案（H-01 的修復引起）

**[EN]** Saving a run into a folder that holds another run deletes the user's own files

- Status: fixed
- Kind: new bug (introduced by the H-01 / E-18 fix)
- Severity: High (data loss, no warning)
- Spec: §21.1; contradicts notes-fixef.md ("Files not on the list (the user's own) are never touched")
- Location: qcsope/results/bundle.py:94 `RUN_FILES` (globs `overlays/*/*`, `qec/*.json`, `channels/*.npz`, `events/*.npz`, and plain names such as `experiments.json`, `calibration.json`), :167 `_is_same_run`, :214 `clear_other_run`. Also reached from `write_document_bundle` (dashboard/bundle.py:361) and `save_document_run` (results/bundle.py:513).
- Reproduce: `python h01.py`
  (a) `proj/` holds the user's `overlays/calibration/chipB.qhdl-cal.yaml` and `qec/mynotes.json`; `r1.save(proj)`, then `r2.save(proj)` with a different run.
  (b) `web/` holds an unrelated `manifest.json` (`{"name":"app"}`), `experiments.json` and `calibration.json`; `r1.save(web)` once.
- Actual: (a) the first save keeps both files, the second deletes both. (b) the first save already deletes `experiments.json` and `calibration.json`: any manifest.json that is unreadable or not QCSOPE's counts as "another run". (Overwriting manifest.json and log.jsonl there is not new.)
- Expected: only files that the previous run wrote are removed.
- Suggested fix: write the bundle's file list into the manifest and delete exactly that. For older bundles, delete only fixed document names, overlays referenced by the old `device.qhdl.yaml` and npz files named in the old indexes. If manifest.json is not a `qcsope.run_manifest/*` document (or a recognisable legacy one), delete nothing and raise BACK-E003.

### R2-V-04  修改載入結果的 manifest 再存檔，會刪掉該執行自己的文件（E-13 殘留）

**[EN]** Adding a field to a loaded result's manifest makes `save` delete or omit that run's own documents

- Status: fixed
- Kind: leftover of E-13, widened by the H-01 fix (`noise_budget.json` is now deleted too)
- Severity: Medium (data loss, but only after editing `Result.manifest`)
- Spec: §21.1
- Location: qcsope/results/bundle.py:167 `_is_same_run` (every field of the new manifest must be in the old one with an equal value), :471 `_is_same_run_at`
- Reproduce: `python ov2.py`: `r = Result.load(z); r.manifest["note"] = "cooldown 7"; r.save(z)`. `python e13.py`: the same, saved to a new folder.
- Actual: in place, `circuit.json`, `device.qhdl.yaml`, `realized_device.json` and `noise_budget.json` are deleted (the code before the fix deleted the first three and kept noise_budget.json). Into a new folder, the copy lacks circuit.json, device.qhdl.yaml and realized_device.json. No message in either case.
- Expected: as for an unedited load and save, which keeps everything (checked).
- Suggested fix: compare a stable run identity (device/program hashes, seed, shots, wall time, plus counts as `_is_same_run_at` already does), not inclusion of the whole manifest.

### R2-V-05  設定 `max_resources` 時，束搜尋可能拒絕其實可行的計畫

**[EN]** The beam search refuses a feasible plan under `max_resources`

- Status: fixed
- Kind: older bug, found while V-01 was fixed
- Severity: Low
- Spec: §10.6
- Location: qcsope/compiler/plan.py, `PathSelector.select`
- Reproduce: one qubit, `rx(1.9) rx(.62) ry(1.25) ry(2.84) ry(1.15)`, ideal P2 device, `multiplexing=10`, `max_resources={"detectors": 264}`.
- Actual: COMP-E060, although a plan with plain fusions fits. The beam keeps the plans with boosted fusions only, and all of them exceed the limit at the last op.
- Expected: the plan that fits.
- Fix: partial plans that exceed the limit even with the leanest paths for the remaining ops are dropped at once, as was already done for the target success.
