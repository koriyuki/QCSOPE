# Bug 清單 · Bug List

**[中]** 2026-12-24 由 8 個代理分區通讀 `main`（771d039；指令列與儀表板為 a502c08）的程式碼並實際執行後整理。每一筆都有實際跑出的重現結果（PLUG-14 依據 nightly 紀錄）；只憑閱讀懷疑的項目另列在最後「未確認」。狀態欄由修復者更新。
**[EN]** Compiled on 2026-12-24 from eight agents who read and ran the code of `main`. Every entry was reproduced (PLUG-14 from the nightly log); suspicions are listed separately at the end. `/home/user/audit/…` paths are the testers' scratch folders and are not part of the repository.

## 統計 · Summary

| 區域 Area | Critical | High | Medium | Low | 合計 | 已修 fixed | 待決定 needs decision |
|---|---:|---:|---:|---:|---:|---:|---:|
| 編譯器 Compiler | 1 | 2 | 7 | 8 | 18 | 18 | 0 |
| 引擎、後端、結果 Engines, backends, results | 0 | 3 | 5 | 7 | 15 | 15 | 0 |
| 物理與通道 Physics and channels | 0 | 4 | 9 | 7 | 20 | 20 | 0 |
| 硬體描述、單位、前端 QHDL, units, front end | 0 | 2 | 8 | 12 | 22 | 22 | 0 |
| 糾錯、演算法、分析 QEC, algorithms, analysis | 0 | 2 | 6 | 9 | 17 | 17 | 0 |
| 外掛與校正 Plug-ins and calibration | 0 | 3 | 5 | 6 | 14 | 13 | 1 |
| 真實硬體整合 Real-hardware integration | 0 | 6 | 15 | 18 | 39 | 38 | 1 |
| 指令列、儀表板、文件 CLI, dashboard, docs | 0 | 5 | 9 | 12 | 26 | 26 | 0 |
| **合計 Total** | 1 | 27 | 64 | 79 | 171 | 169 | 2 |

**[中]** INT-31…INT-39 與 UI-23…UI-26 是修復期間查證或發現的，不在最初的 158 筆內。待決定的是 PLUG-08 與 INT-39，需要決定的事寫在索引的狀態欄。
**[EN]** INT-31…INT-39 and UI-23…UI-26 were confirmed or found while fixing and are not among the original 158. PLUG-08 and INT-39 wait for a decision, which the status column of the index states.

**[中]** 共同根因：QEC-11 ⊂ ENG-08（override 沒驗證，PLUG-10 為外掛版）；QEC-07 與 ENG-14、ENG-02 同屬邏輯模型快取；HW-02 含 PHYS-16；HW-01 與 PHYS-08 都是快取 key 不完整；COMP-04／05／16／17 都缺共用的前端驗證；COMP-02／09／10 都在 M 搜尋；INT-10 含 `cli.main` 只接兩種例外。

## 索引 · Index（依嚴重度 by severity）

| 編號 ID | 嚴重度 | 問題 | 狀態 Status |
|---|---|---|---|
| COMP-01 | Critical | 後選擇 CZ 路線沒對「未量測的 qubit」做後選擇，分布錯誤且無警告 | fixed |
| COMP-02 | High | `multiplexing="auto"` 在 M=1 就定死路徑，誤報 COMP-E030 | fixed |
| COMP-03 | High | 同一個古典位元寫兩次時計數錯誤，或在前饋時 AssertionError | fixed |
| ENG-01 | High | 量子點閃爍或泵浦漂移時，T1 超過 64 shots 就在最後當掉 | fixed |
| ENG-02 | High | `configure()` 換裝置後仍沿用舊裝置的邏輯錯誤模型 | fixed |
| ENG-03 | High | 續跑「故障注入」的執行時，故障默默消失 | fixed |
| PHYS-01 | High | 自然相位失配為負時，填正確的極化週期反而得到約 0 對光子 | fixed |
| PHYS-02 | High | L3 波導／MZI 的群折射率與色散被隨波長改變的網格破壞 | fixed |
| PHYS-03 | High | 量子點光譜擴散被算了兩次，相關時間沒有作用 | fixed |
| PHYS-04 | High | SPDC L2 聯合光譜網格太粗，純度嚴重高估 | fixed |
| HW-01 | High | 通道快取的 key 沒包含 QHDL 的 `runtime:`，改了泵浦脈衝面積仍拿到舊結果 | fixed |
| HW-02 | High | `environment` 區塊沒驗證：單位錯、裸數字、拼錯字都被默默丟掉並改變結果 | fixed |
| QEC-01 | High | T3 後端的 `noise_budget` 用預設群組必定失敗 | fixed |
| QEC-02 | High | 兩個碼距都零失敗時，`crossing_threshold` 把第一個掃描點當成閾值 | fixed |
| PLUG-01 | High | 離子阱 MS 閘校正受捨入誤差影響，不同電腦選到不同失諧（Windows nightly 失敗的原因） | fixed |
| PLUG-02 | High | θ > 45° 的 MZI，`mzi_fringe` 寫出錯誤分支的耦合角 | fixed |
| PLUG-03 | High | 外掛模擬器忽略真實頻率與編譯頻率的差 | fixed |
| INT-01 | High | 校正時儀器一次回答太慢，加熱器會一直開著，使用者也不知道 | fixed |
| INT-02 | High | `restore()` 遇到第一個失敗就停，其他正常儀器仍通電 | fixed |
| INT-03 | High | 安全檔裡對不到任何通道的限制被默默忽略 | fixed |
| INT-04 | High | 匯出的 GDS 把不同波導疊在一起，LVS／DRC 卻說沒問題 | fixed |
| INT-05 | High | 波導或加熱器被切斷、刪除、縮放時，LVS 回報 0 個問題 | fixed |
| INT-06 | High | `calibrate --save-data` 寫進既有資料夾時，量完才失敗並丟掉全部資料 | fixed |
| UI-01 | High | 用 wheel 安裝後什麼都跑不了（沒打包 `devices/`、`data/`） | fixed |
| UI-02 | High | `runs/` 裡一個壞的 `manifest.json` 讓整個儀表板停擺 | fixed |
| UI-03 | High | 切換資料包後，實驗旋鈕與預設實驗仍用第一個資料包 | fixed |
| UI-04 | High | 照 docs/hardware.md 操作會建出錯的 twin（預設 preset 不一致） | fixed |
| UI-05 | High | QEC 頁的解碼延遲顯示錯誤（MWPM 小了 16000 倍） | fixed |
| COMP-04 | Medium | 沒有量測的電路在三條路線上行為不同（Bell 態回傳 100% `00`） | fixed |
| COMP-05 | Medium | 沒寫入的古典位元在計數 key 中變成 `-1` | fixed |
| COMP-06 | Medium | 硬性限制（資源、最低成功率）在直接與後選擇路線被忽略 | fixed |
| COMP-07 | Medium | 條件閘之後，`trace(i)`／`explain(i)` 指到錯的操作 | fixed |
| COMP-08 | Medium | 有未用的 CZ 層時，provenance 指到錯的旋轉單元 | fixed |
| COMP-09 | Medium | 產生器用總量而非每時槽限制，可行的程式被拒且錯誤碼不對 | fixed |
| COMP-11 | Medium | 不合法的 `CompileOptions` 值與拼錯的 key 被默默接受 | fixed |
| ENG-04 | Medium | 精確結果（無 shots）的成功率為 0、保真度為 NaN | fixed |
| ENG-05 | Medium | 預設自動光譜模式對量子點光子沒收斂 | fixed |
| ENG-06 | Medium | 電路名稱未經處理就放進 checkpoint 路徑（路徑穿越、Windows 不合法字元） | fixed |
| ENG-07 | Medium | `run_resumable` 寫進既有資料夾會清掉進度，又留下舊結果 | fixed |
| ENG-08 | Medium | T0/T1 默默忽略部分執行設定，拼錯的 override 也被接受 | fixed |
| PHYS-05 | Medium | JSA 縮窗只看 signal 軸，把 idler 切掉 | fixed |
| PHYS-06 | Medium | `eo_switch` 的切換時間沒算進前饋延遲 | fixed |
| PHYS-07 | Medium | `qd_spin_cluster` 設定忽略單位與未知 key（1 ns 被當成 1 s） | fixed |
| PHYS-08 | Medium | 萃取快取的 key 只有基元名稱，自訂基元拿到內建的結果 | fixed |
| PHYS-09 | Medium | MZI 忽略 `waveguide.absorption` | fixed |
| PHYS-10 | Medium | `photon_g2` 的多光子分支沒有正規化，總機率 > 1 | fixed |
| PHYS-11 | Medium | `spectral_bins` 模式忽略 SPDC 溫度造成的頻率偏移 | fixed |
| PHYS-12 | Medium | 脈衝面積為 0 時，量子點 L2 模型除以零 | fixed |
| PHYS-13 | Medium | 同時給功率與相位目標時，MZI 的 L0 與 L1 相位不同 | fixed |
| HW-03 | Medium | 一個光學輸出接到兩個輸入也會被接受，光子被憑空複製 | fixed |
| HW-04 | Medium | 製程抽樣不管物理範圍：效率 > 1、負損耗、無限長度 | fixed |
| HW-05 | Medium | `qc.measure(i)` 用 NumPy 整數時，任何執行都會當掉 | fixed |
| HW-06 | Medium | `thermal.crosstalk` 載入時沒檢查，格式錯會直接丟 KeyError/TypeError | fixed |
| HW-07 | Medium | 非 UTF-8（cp950、UTF-16）或部分壞檔讓 `validate` 直接噴 traceback | fixed |
| HW-08 | Medium | YAML 重複的 key 被默默接受，後者蓋掉前者 | fixed |
| HW-09 | Medium | `include` 會丟掉整個區塊，而且後面的檔案不只在 preset 上獲勝 | fixed |
| HW-11 | Medium | `QuantumCircuit.compose` 保留不存在的 clbit，並丟掉第二個電路的 metadata | fixed |
| QEC-03 | Medium | 只有一種延遲線長度時，解碼緩衝損耗默默變成 0 | fixed |
| QEC-04 | Medium | 不同邏輯模型共用同一個 bundle id 並互相覆寫 | fixed |
| QEC-05 | Medium | `memory_experiment(sweep=…)` 忽略未知參數與解碼器／控制器參數 | fixed |
| QEC-06 | Medium | `noise_budget(method="inclusion")` 選部分群組時回傳的是 ablation 值 | fixed |
| QEC-07 | Medium | 後端自帶的 `logical_error_model` 在 T3 noise budget 被默默換掉 | fixed |
| QEC-08 | Medium | `shor_factor` 預設參數高估每 shot 成功率（0.689，應為 0.5） | fixed: `p_success_per_shot` 依 spec §19.1 是「到第一次成功為止」的經驗比例，值不變；新增計入停止規則的 95 % 區間並更正文件 · per spec §19.1 the value is the empirical fraction up to the first success and stays; added 95 % intervals that account for the stopping rule and corrected the docs |
| PLUG-04 | Medium | 無法辨識的擬合被當成有效校正（σ = 0 或 68 km） | fixed |
| PLUG-05 | Medium | 離子 L2 光頻移說有補償，其實沒有（每個 MS 閘 3.6 %） | fixed |
| PLUG-06 | Medium | Stark 係數為負時 `source_tuning` 當掉 | fixed |
| PLUG-07 | Medium | CZ 相位錯 1.5 rad 的外掛仍通過一致性測試 | fixed |
| PLUG-08 | Medium | `energy_relaxation` 群組把 T1 衰減變成額外去相位，貢獻可為負 | needs decision: spec §5.5 寫明此群組「sets the transmon T1 to infinity」，現在的實作照做並固定 T2（1/T_φ = 1/T2 − 1/(2·T1)），所以理想化後純去相位變快。要決定的是固定 T2 還是固定 T_φ。literature_2026 的 `energy_relaxation` 貢獻：Bell P00+P11 為 +3.331e-3（固定 T2）或 +3.765e-3（固定 T_φ）；H·CZ⁶·H 的 P(00) 為 −4.773e-5（固定 T2）或 +2.074e-3（固定 T_φ）。未改程式 · spec §5.5 says "sets the transmon T1 to infinity"; the code does so at fixed T2. Decide whether T2 or T_φ is held (numbers above). No code change |
| INT-07 | Medium | 驅動程式把 numpy 數值送成 `np.float64(0.0005)` | fixed |
| INT-08 | Medium | `typ` 是文字時被丟掉改用 min/max，還附錯誤說明 | fixed |
| INT-09 | Medium | `data check` 放行其實載不進來或數值不可能的資料包 | fixed |
| INT-10 | Medium | 資料包檔案的常見錯誤噴 traceback，或不寫檔名 | fixed |
| INT-11 | Medium | 組裝檔「只寫要改的 key」在區塊內不成立 | fixed |
| INT-12 | Medium | 針對特定裝置的綁定蓋不過通用的 `*` | fixed |
| INT-13 | Medium | `data use` 存的選擇與所在資料夾有關，換資料夾就載不進裝置 | fixed |
| INT-14 | Medium | 組裝檔裡的固定位置對某些物件默默無效 | fixed |
| INT-15 | Medium | `twin fit` 接受無法決定參數的資料，還說模型適當 | fixed |
| INT-16 | Medium | `loop run` 把不同晶片的校正歷史混在一起 | fixed |
| INT-17 | Medium | `parts --where` 用一般文字或未知規格時，默默找不到 | fixed |
| INT-18 | Medium | `import_json` 遇到 BOM 或壞 JSON 噴原始錯誤 | fixed |
| INT-19 | Medium | 「採用繪製值」不會採用 MZI 耦合器尺寸 | fixed |
| UI-06 | Medium | 任何網頁都能改變儀表板狀態（CSRF、DNS rebinding） | fixed |
| UI-07 | Medium | run bundle 裡的文字會被當成腳本執行 | fixed |
| UI-08 | Medium | `qcsope run` 的 bundle 缺儀表板需要的檔案，Run 頁因此說錯話 | fixed |
| UI-09 | Medium | 校正頁拿有效參數去比不同定義的「真值」，正確的校正顯示 z = 1500 | fixed |
| UI-10 | Medium | 在 Device 頁切換資料包後頁面壞掉 | fixed |
| UI-11 | Medium | 前一個 run 的 what-if 結果出現在新選的 run 底下 | fixed |
| UI-12 | Medium | 對理想（L0）元件提供沒有作用的 what-if 滑桿 | fixed |
| UI-13 | Medium | 程式庫寫出的 T2 bundle 沒有 QEC 頁，並顯示「shots undefined」 | fixed |
| UI-23 | Medium | 低亮度預告光源的精確機率略過了決定結果的多光子組態，`compare_sources` 的多光子差異變成 0（查證時證實）· exact probabilities of dim heralded sources skip the configurations that decide the result, so the multi-photon effect of `compare_sources` becomes 0 (confirmed while checking) | fixed |
| COMP-10 | Low | M 搜尋超過 64 會跳號，結果不是最小 M | fixed |
| COMP-12 | Low | `detection_window_s` 在後選擇與 FBQC 路線被忽略 | fixed |
| COMP-13 | Low | `max_resources["delay_lines"]` 從未生效 | fixed |
| COMP-14 | Low | MBQC 的 trace 缺量測模組，又一律宣稱有前饋 | fixed |
| COMP-15 | Low | FBQC 排程在時槽之間產生資源態，PIR 只在槽 0 觸發光源 | fixed |
| COMP-16 | Low | 單 qubit 自動路線誤報「未知的閘 reset」，蓋掉真正原因 | fixed |
| COMP-17 | Low | 直接傳入的 `LogicalIR` 沒有驗證 | fixed |
| COMP-18 | Low | 單 qubit 電路在閘模型晶片上預設無法編譯 | fixed |
| ENG-09 | Low | 把結果存回裝置來源的 bundle 時中途當掉 | fixed |
| ENG-10 | Low | 覆寫既有 bundle 時殘留舊事件檔 | fixed |
| ENG-11 | Low | `mesolve` 在次皮秒動態時失敗 | fixed |
| ENG-12 | Low | 損壞的 checkpoint 噴原始 Python 錯誤 | fixed |
| ENG-13 | Low | 外掛架構把 `shots` 強制轉型而不檢查 | fixed |
| ENG-14 | Low | 使用者給的 `logical_error_model` 在 `with_realized`／`experiment()` 後遺失 | fixed |
| ENG-15 | Low | `model_uncertainty(n_ensemble=0)` 噴 IndexError | fixed |
| PHYS-14 | Low | 負的相位目標在 L1/L2 被默默夾成 0 | fixed |
| PHYS-15 | Low | 恢復型偵測器 `count_rate` 在零計數率當掉、高計數率算錯 | fixed |
| PHYS-16 | Low | 空氣濕度沒檢查範圍，帶單位或文字的值被丟掉 | fixed |
| PHYS-17 | Low | 通道萃取接受非物理的穿透率、純度與未知控制 key | fixed |
| PHYS-18 | Low | PBS 消光比 0 dB 被當成無限大 | fixed |
| PHYS-19 | Low | `extract_instrument_family` 網格值重複時除以零 | fixed |
| PHYS-20 | Low | 不支援或拼錯的 SPDC 相位匹配類型默默變成 type II | fixed |
| HW-10 | Low | 被 include 的檔案裡，overlay 路徑以主檔資料夾為準 | fixed |
| HW-12 | Low | `range` 沒寫單位時，不同裝置得到相同 hash | fixed |
| HW-13 | Low | preset 根本載不進來的檔案，`qcsope validate` 仍說 OK | fixed |
| HW-14 | Low | 電路前端接受不合法的 qubit／clbit 編號 | fixed |
| HW-15 | Low | `from_qasm3`：`//` 註解裡的 `/*` 會默默吃掉後面的閘 | fixed |
| HW-16 | Low | `from_qasm3`：壞角度噴原始 Python 錯誤，部分合法寫法被拒 | fixed |
| HW-17 | Low | manifest 的 `git_commit` 可能是使用者自己的無關 repo | fixed |
| HW-18 | Low | `truncated_normal` 可能回傳範圍外的值 | fixed |
| HW-19 | Low | `dB / cm`（有空格）被拒，但 `kW / m^2` 可以 | fixed |
| HW-20 | Low | 八進位與六十進位數字仍照 YAML 1.1 解讀 | fixed |
| HW-21 | Low | 沒有時區的時間戳讓 hash 隨電腦時區改變，或丟 TypeError | fixed |
| HW-22 | Low | 空的 overlay 檔被默默忽略 | fixed |
| QEC-09 | Low | 未知的 Shor variant 被接受，並建出不同的電路 | fixed |
| QEC-10 | Low | 斷層掃描丟掉古典條件，條件閘一律執行 | fixed |
| QEC-11 | Low | what-if 中拼錯的元件或參數被默默忽略 | fixed |
| QEC-12 | Low | `Experiment.inject` 不檢查物理範圍 | fixed |
| QEC-13 | Low | `erase_or_flip` 群組的邊際機率算錯 | fixed |
| QEC-14 | Low | `qcsope qec --decoder lookup` 永遠不可能成功 | fixed |
| QEC-15 | Low | shots ≤ 0 時丟出無關的 numpy 錯誤 | fixed |
| QEC-16 | Low | `compare_sources` 的泵浦掃描缺文件所寫的 `p_multi` | fixed |
| QEC-17 | Low | `fbqc_noise_budget(step=0)` 除以零 | fixed |
| PLUG-09 | Low | T2 > 2·T1 被接受並默默改掉 | fixed |
| PLUG-10 | Low | 外掛 override 接受未知參數、NaN、負時間 | fixed |
| PLUG-11 | Low | `max_coupling: 0` 除以零 | fixed |
| PLUG-12 | Low | `thermal_crosstalk` 校正把加熱器推過宣告的範圍 | fixed |
| PLUG-13 | Low | `LiteratureDatum.deviation()` 對數量級資料除以零 | fixed |
| PLUG-14 | Low | nightly 從未上傳任何 run bundle | fixed |
| INT-20 | Low | `QCSOPE_DATAPACK` 仍優先時，`data use` 照樣回報成功 | fixed |
| INT-21 | Low | `data init standin` 會遮蔽內建資料包 | fixed |
| INT-22 | Low | 一個壞資料包讓 `data list` 全部失敗 | fixed |
| INT-23 | Low | 輸出資料夾不存在時 `assemble --out`、`layout --adopt` 當掉 | fixed |
| INT-24 | Low | `support:` 項目互撞、`per`/`every` 被忽略、`every: 0` 當掉 | fixed |
| INT-25 | Low | 自動放置的低溫恆溫器疊到使用者固定的壓縮機上 | fixed |
| INT-26 | Low | Excel 空白列讓整個 CSV 被拒；重複列默默取最後值 | fixed |
| INT-27 | Low | 資料包 `parts/` 裡的 CSV/JSON 被默默忽略 | fixed |
| INT-28 | Low | 沒有時區的校正時間戳讓漂移排程當掉 | fixed |
| INT-29 | Low | 歷史缺 overlay 檔時丟出錯誤的錯誤碼 | fixed |
| INT-30 | Low | 產生的資料包 README 第 6 步把 twin 寫到資料包外 | fixed |
| INT-31 | Medium | 觸發失敗後時間標記器仍在記錄（由「未確認」證實）· the time tagger keeps recording after a failed trigger (confirmed from “Unconfirmed”) | fixed |
| INT-32 | Low | 儀器錯誤佇列裡的舊錯誤被算到連線後的第一個寫入（由「未確認」證實）· old entries of an instrument error queue are blamed on the first write (confirmed from “Unconfirmed”) | fixed |
| INT-33 | Low | `COUN?` 回應非整數時噴原始 ValueError（由「未確認」證實）· a non-integer `COUN?` answer raises a raw ValueError (confirmed from “Unconfirmed”) | fixed |
| INT-34 | Medium | 閉環校正失敗時，基準電路設定的加熱器仍開著，與 `step()` 的說明不符（修復時發現）· a failed closed loop leaves the heaters set by its benchmarks on, contrary to the documentation of `step()` (found while fixing) | fixed |
| INT-35 | Low | 綁定的零件紀錄缺少操作點（由「未確認」證實）· the part record of a binding omits the operating point (confirmed from “Unconfirmed”) | fixed |
| INT-36 | Low | `parts --where` 的條件用別的單位寫時，因捨入而找不到數值相同的零件（查證「未確認」的容差時發現）· a `parts --where` limit equal to the part's value misses it when written in another unit, by rounding (found while checking the tolerance under “Unconfirmed”) | fixed |
| INT-37 | Low | 手動改過的 overlay 照樣載入，與紀錄的參數不符也不說（由「未確認」證實）· a history overlay edited by hand is loaded although it disagrees with the recorded parameters (confirmed from “Unconfirmed”) | fixed |
| INT-38 | Low | 寫入中斷的最後一行讓整份校正紀錄無法讀取（由「未確認」證實）· one interrupted append makes the whole calibration history unreadable (confirmed from “Unconfirmed”) | fixed |
| INT-39 | Low | 儀器讀回值與要求值不同時（例如要求 10 mW、讀回 2 mW）只記錄、不提醒（由「未確認」證實）· a read-back that differs from the requested value (10 mW asked, 2 mW reported) is recorded but not reported (confirmed from “Unconfirmed”) | needs decision: 允差隨儀器而異，需決定寫在哪個檔（lab.yaml 或 safety.yaml）、預設值，以及超出時是警告或錯誤 · the tolerance depends on the instrument; decide where it is stated (lab.yaml or safety.yaml), its default, and whether exceeding it warns or fails |
| UI-14 | Low | 不合法請求或壞檔讓 API 回 HTTP 500 | fixed |
| UI-15 | Low | 沒有外形的裝置，Machine 頁按鈕無效且不說明原因 | fixed |
| UI-16 | Low | README 硬體段落照順序執行會失敗 | fixed |
| UI-17 | Low | `budget --metric` 接受不可能出現的字串並存下全零結果 | fixed |
| UI-18 | Low | `loop run --max-loops 0` 噴 IndexError | fixed |
| UI-19 | Low | 電路檔無法 import 同資料夾的模組 | fixed |
| UI-20 | Low | 從 stdin 讀腳本且自動多工時可能永不結束 | fixed |
| UI-21 | Low | Windows 上把範例輸出重導到檔案會當掉 | fixed |
| UI-22 | Low | p_L 對 p 圖默默丟掉零失敗的點 | fixed |
| UI-24 | Low | 不存在的 `fusion_kind` 噴原始 KeyError（查證時證實）· an unknown `fusion_kind` raises a bare KeyError (confirmed while checking) | fixed |
| UI-25 | Low | 接受 ≤ 0 的 `synthesis_epsilon`，任意角度變成沒有錯誤也沒有成本（查證時證實）· a `synthesis_epsilon` ≤ 0 is accepted and makes arbitrary angles exact and free (confirmed while checking) | fixed |
| UI-26 | Low | 儀表板的 job 從不刪除（由「未確認」證實）· dashboard jobs are never removed (confirmed from “Unconfirmed”) | fixed |

## 編譯器 Compiler

Every "Reproduce" block starts with this preamble (scripts kept in `/home/user/audit/COMP/`; setup `. /home/user/venv/bin/activate`):

```python
import math
from qcsope.frontend import QuantumCircuit, LogicalIR
from qcsope.frontend.ir import LogicalOp as L
from qcsope.compiler import *
from qcsope.hardware import load_device
from qcsope.backends import VirtualBackend
D='/home/user/QCSOPE/devices/photonic/'
O=CompileOptions
def dev(n,preset='ideal'): return load_device(D+n+'.qhdl.yaml',preset=preset).realize(1)
def run(n,qc,o=None,shots=2000,**kw):
    b=VirtualBackend(D+n+'.qhdl.yaml',preset='ideal',**kw); return dict(b.run(b.compile(qc,o),shots=shots,seed=1).result().counts)
def tr(f):
    try: print(f())
    except Exception as e: print(type(e).__name__,getattr(e,'code',''),getattr(e,'message_en',e))
bell=QuantumCircuit(2).h(0).cx(0,1).measure_all()
```

### COMP-01  後選擇 CZ 路線沒對「未量測的 qubit」做後選擇，分布錯誤且無警告

**[EN]** Post-selected CZ route does not post-select on unmeasured qubits: wrong distribution, no warning
- Severity: Critical (silently wrong results on an ideal device; affects only the comparison route, and only when some qubit is not measured)
- Location: qcsope/compiler/linear_optics.py:627 (`bits = ... for q in range(n) if q in measured`); only those rails are checked at decoding
- Reproduce:
```python
#01
a=QuantumCircuit(2,2).x(0).x(1).h(1).cz(0,1).h(1)     # = CX with control 1 on |11> -> q0=1, q1=0
print('both',run('p1_postselected_cz',a.copy().measure(0,0).measure(1,1),shots=20000))
b=QuantumCircuit(2,1).x(0).x(1).h(1).cz(0,1).h(1).measure(1,0)
print('only q1',run('p1_postselected_cz',b,shots=20000))
```
- Actual: both measured `{'10': 2167}` (right, 1/9 success); only q1 measured `{'0': 4383, '1': 6707}`, i.e. 60 % ones. Expected `{'0': 100 %}`, about 2200 shots (independent statevector; spec §10.1 / module docstring: the CZ works only with exactly one photon *per qubit*).
- A Bell pair with one half measured gives 6693/2232 instead of 50/50.
- Fix: put the detector pairs of all chip qubits touched by a CZ in the PIR as coincidence conditions, or refuse/auto-measure unmeasured qubits.

### COMP-02  `multiplexing="auto"` 在 M=1 就定死路徑，誤報 COMP-E030

**[EN]** `multiplexing="auto"` fixes the path plan at M=1 and then reports COMP-E030 for targets a manual M reaches
- Severity: High
- Location: qcsope/compiler/mbqc.py:225-240 (first `selector.select` with M=1, then `solve_multiplexing(parts, plan.chosen, ...)` raises before the re-selection)
- Reproduce:
```python
#02
f=dev('p2_fbqc_small'); c=QuantumCircuit(3).h(0).h(1).ccx(0,1,2).measure_all()
tr(lambda: compile(c,f,O(min_success_probability=1e-5)).multiplexing)
for M in (64,256): tr(lambda:(M,compile(c,f,O(multiplexing=M)).predicted_shot_success))
tr(lambda: compile(c,f,O(min_success_probability=1e-5,fusion_boosting=True)).multiplexing)
```
- Actual: auto: `COMP-E030 multiplexing cannot reach the target success 1e-05: the device allows at most M = 630 (best M = 615, predicted success 1.49e-08)`; manual M=64 → 5.96e-05, M=256 → 5.62e-04; with `fusion_boosting=True` auto finds M=48.
- Expected: smallest M with predicted success ≥ target (spec §10.5). At M=1 all four ops choose `II`; at M=256 one op (the CCX) switches to `II_boosted`, which carries the success. Even a target of 1e-7 fails.
- Fix: re-select the plan inside the M search (per M, or at a few M values), and only raise when the re-selected plan fails as well.

### COMP-03  同一個古典位元寫兩次時計數錯誤，或在前饋時 AssertionError

**[EN]** Writing the same classical bit twice gives wrong counts, or an AssertionError with feed-forward (MBQC route)
- Severity: High
- Location: qcsope/compiler/fusion.py `_stream_steps` (`out_of_clbit` keeps one node per clbit; outputs are emitted in node-id order, not program order); schedule.py `by_clbit`; pattern.py/fusion.py `c_terms`, `output_x` keyed by clbit only
- Reproduce:
```python
#03
kw=dict(shots=300,sampling='fusions'); o=O(route='mbqc',multiplexing=64)
tr(lambda: run('p2_fbqc_small',QuantumCircuit(2,1).x(0).measure(0,0).measure(1,0),o,**kw))   # last write is q1=0
q=QuantumCircuit(1,1).x(0).measure(0,0).reset(0).h(0)
with q.if_bit(0): q.z(0)
q.h(0); q.measure(0,0)
tr(lambda: run('p2_fbqc_small',q,o,**kw))                                                     # ideal: 1
```
- Actual: `{'1': 300}` (ideal `0`; the post-selected route returns `0` for the same circuit); second: `AssertionError signal m1 not yet available / signal 尚未取得`.
- Expected: last write in program order wins and a condition reads the value at that point (independent branch simulation); re-using one bit for active reset / iterative circuits is ordinary. In 4000 random small circuits with clbit reuse (`f2.py`), of the 1393 that compiled 316 crash and 205 give outcomes of ideal probability 0. With unique clbits 20 215 random circuits had no error.
- Fix: rename each measurement to its own internal bit (SSA) in P1/P2, resolve conditions to that id, map the last writer to the user's clbit; or reject reuse with an error code.

### COMP-04  沒有量測的電路在三條路線上行為不同（Bell 態回傳 100% `00`）

**[EN]** A circuit without measurements: direct route adds one, MBQC returns 100 % '00', post-selected returns '-1-1'
- Severity: Medium
- Location: compile.py `_frontend` (adds the measurement) vs mbqc.py `_frontend` (does not) and linear_optics.py
- Reproduce:
```python
#04
c=QuantumCircuit(2).h(0).cx(0,1)
print(run('p2_fbqc_small',c,O(multiplexing=32),sampling='fusions',shots=300)); print(run('p1_postselected_cz',c)); print(run('p1_single_qubit',QuantumCircuit(1).x(0)))
```
- Actual: `{'00': 300}`, `{'-1-1': 2000}`, `{'1': 2000}`. Expected: one behaviour on all routes: 50/50 `00`/`11` if a measurement is added as in the direct route, or an error. '00' for a Bell pair, without any diagnostic, looks like a valid result.
- Fix: do the "add missing measurements" (or refuse) step in a common P1.

### COMP-05  沒寫入的古典位元在計數 key 中變成 `-1`

**[EN]** A clbit that is never written appears as "-1" inside count keys (direct and post-selected routes)
- Severity: Medium
- Location: qcsope/results/decode.py:91 (`np.full(..., -1)`), reached because the PIR lists only the written bits; the MBQC route gives 0
- Reproduce:
```python
#05
print(run('p1_single_qubit',QuantumCircuit(1,2).x(0).measure(0,0)))
print(run('p2_fbqc_small',QuantumCircuit(2,3).x(0).cz(0,1).measure(0,0).measure(1,1),O(multiplexing=32),sampling='fusions',shots=300))
```
- Actual: `{'1-1': 2000}` vs `{'100': 300}`. Expected `{'10': 2000}`: unwritten bits are 0 (as MBQC does); a 3-character key for 2 bits breaks consumers that index characters.
- Fix: initialise unwritten bits of accepted shots to 0.

### COMP-06  硬性限制（資源、最低成功率）在直接與後選擇路線被忽略

**[EN]** Hard constraints are silently ignored: `max_resources`/`min_success_probability` on the direct route, all of them on the post-selected route
- Severity: Medium
- Location: compile.py `SchedulePass` (`constraint_violations` covers 4 of the 6 limits); linear_optics.py `compile_postselected(options)` only stores the options
- Reproduce:
```python
#06
s=dev('p1_single_qubit','literature_2026'); p=dev('p1_postselected_cz','literature_2026'); h=QuantumCircuit(1).h(0).measure(0)
print(compile(h,s).cost.success_probability)
for o in (dict(max_resources={'detectors':1}),dict(min_success_probability=.99)): tr(lambda: ('direct',o,type(compile(h,s,O(**o))).__name__))
print(predicted_success(compile(bell,p)))
for o in (dict(max_photon_loss=1e-6),dict(min_success_probability=.99),dict(min_fidelity=1.0),dict(max_resources={'detectors':1})): tr(lambda: ('post',o,type(compile(bell,p,O(**o))).__name__))
```
- Actual: every line compiles (direct success 0.55 with a required 0.99; 2 detectors with a limit of 1; post-selected success 0.106 with a required 0.99). Expected COMP-E060 (spec §10.6 steps 1, 2, 4).
- Fix: check all limits on every route, at least with `predicted_success` and `resources()`.

### COMP-07  條件閘之後，`trace(i)`／`explain(i)` 指到錯的操作

**[EN]** `prog.trace(i)` and `prog.plan.explain(i)` use the wrong op after a classically conditioned gate (MBQC)
- Severity: Medium
- Location: provenance.py `_mbqc` enumerates `prog.logical_ir.ops` (original circuit), but plan indices refer to `native.logical_ir` (after `lower_conditions`, which expands one op into several)
- Reproduce:
```python
#07
f=dev('p2_fbqc_small'); q=QuantumCircuit(2,2).h(0).measure(0,0)
with q.if_bit(0): q.y(1)
q.t(1).h(1).measure(1,1); p=compile(q,f,O(multiplexing=8))
print([x.name for x in p.logical_ir.ops]); print([x.name for x in p.native.logical_ir.ops])
print([(c.logical_op_index,c.id) for c in p.plan.chosen]); print(5,p.logical_ir.ops[5].name,p.trace(5).compiled_path_id)
```
- Actual: op 5 is `measure`, but its trace is `fusion_II_boosted+ff_mx_eo_fpga+meas_mx_static`: the path of lowered op 5 (`h`). The real measurement path has index 8 and is not reachable from the 6 user ops. Run-result provenance uses the same function. Expected: spec §9.5/§10.6, trace of the user's logical op.
- Fix: keep an origin index per lowered op and map in `_mbqc`/`explain`.

### COMP-08  有未用的 CZ 層時，provenance 指到錯的旋轉單元

**[EN]** Post-selected route: provenance names the wrong rotation cell when the chip has unused CZ layers
- Severity: Medium
- Location: provenance.py `_gate_model` (`rot[seg]`) vs linear_optics.py `rot_targets = [*pad[:-1], identities, pad[-1]]` (last segment goes to the *last* rotation layer)
- Reproduce:
```python
#08
p=compile(QuantumCircuit(2).h(0).x(1).measure_all(),dev('p1_postselected_cz'))
print([[round(r.w,2) for r in l.rotations] for l in p.layers if l.kind=='rotation'],[c[0]['mzi'] for k,c in p.layout.layers if k=='rotation']); print(p.trace(0).components)
```
- Actual: H is programmed in layer 2 (`r2_q0_mzi`; layers 0 and 1 are identity), but the trace says `('qd_c', 'r0_q0_mzi', 'r0_q0_ps')`. Expected `r2_q0_mzi`, `r2_q0_ps`. Happens for every circuit with fewer CZs than CZ layers (incl. Bell on the 2-CZ chip).
- Fix: after the last CZ use `rot[-1]`.

### COMP-09  產生器用總量而非每時槽限制，可行的程式被拒且錯誤碼不對

**[EN]** Generators are limited by totals, not per time slot, so feasible programs are refused, with the wrong error (COMP-E041 "deadline")
- Severity: Medium
- Location: plan.py `PathSelector._fits(..., modules=True)` (per-op total vs. device count), mbqc.py `solve_multiplexing` (`m_max` = count // program total), plan.py `_device_limit` (E041 wins if any one candidate has it). P6 itself checks per slot because "modules are reused from slot to slot" (mbqc.py comment, schedule.py `_check_peak`).
- Reproduce:
```python
#09
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests')
from fbqc_helpers import p2_device
def ed(n):
    def e(d):
        for k in d['fbqc']['generators']: d['fbqc']['generators'][k]['count']=n
    return e
q=QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).t(0).h(0).measure(0)
print(compile_mbqc(q,p2_device(edit=ed(100000)),O(multiplexing=40)).schedule.peak_modules['generators.ghz3h'])
tr(lambda: compile_mbqc(q,p2_device(edit=ed(120)),O(multiplexing=40)))
```
- Actual: the schedule needs a peak of 120 `ghz3h` per slot, but a device with 120 is refused: `COMP-E041 the feed-forward deadline of op 0 cannot be met (...; COMP-E030: device resources: generators.ghz3h needs 160, device has 120; COMP-E041: no delay line ...)`. Unmodified P2: CCX with M=1024 is refused the same way (needs 25600, has 16384).
- Expected: compiles; and when generators really are short, COMP-E030 (the FPGA path has no deadline problem, so the hint "longer delay lines" is wrong).
- Fix: leave module counts to P6; cap M by per-slot peaks; report E041 only if every non-thermo candidate has it.

### COMP-10  M 搜尋超過 64 會跳號，結果不是最小 M

**[EN]** The M search skips values above 64: M not minimal, and feasible targets reported as COMP-E030
- Severity: Low
- Location: mbqc.py `solve_multiplexing`: `m = m + 1 if m < 64 else math.ceil(m * 1.05)`
- Reproduce (needs `ed`, `p2_device` of COMP-09):
```python
#10
g=QuantumCircuit(3).h(0).cx(0,1).cx(1,2).measure_all(); f=dev('p2_fbqc_small')
print(compile(g,f,O(min_success_probability=.3)).multiplexing, compile(g,f,O(multiplexing=79,min_success_probability=.3)).predicted_shot_success)
d=p2_device(edit=ed(237)); tr(lambda: compile_mbqc(g,d,O(min_success_probability=.3)).multiplexing); tr(lambda: compile_mbqc(g,d,O(multiplexing=79,min_success_probability=.3)).multiplexing)
```
- Actual: auto M=80 though 79 reaches 0.30037; with 237 generators (max M=79) auto raises COMP-E030, manual M=79 compiles. Expected: "the minimal M" (spec §10.5, function docstring).
- Fix: after the coarse step brackets the target, bisect; always test `m_max`.

### COMP-11  不合法的 `CompileOptions` 值與拼錯的 key 被默默接受

**[EN]** Invalid `CompileOptions` values and misspelled keys are accepted silently
- Severity: Medium
- Location: compile.py `CompileOptions` (no validation); paths.py `_score` (unknown objective → total_failure, unknown weight → 0); plan.py `_fits` (unknown `max_resources` key → never exceeded)
- Reproduce:
```python
#11
f=dev('p2_fbqc_small')
for o in (dict(optimization_objective='bogus'),dict(route='bogus'),dict(entangling_route='bogus'),dict(cost_model_tier='bogus'),dict(max_resources={'source':1}),dict(optimization_objective='weighted',weights={'sorces':1.}),dict(multiplexing=2.7),dict(max_node_degree=-1),dict(optimization_level=99)):
    tr(lambda: (o,(p:=compile(bell,f,O(**{'multiplexing':8,**o}))).multiplexing,p.plan.objective))
for o in (dict(detection_window_s=-1.),dict(detection_window_s=math.nan),dict(max_photon_loss=math.nan)): tr(lambda: (o,type(compile(QuantumCircuit(1).h(0),dev('p1_single_qubit'),O(**o))).__name__))
```
- Actual: all compile; `multiplexing=2.7` becomes 2; `max_resources={'source':1}` (typo of `sources`) limits nothing. Expected: an error, as for unknown field names in `from_json`. `multiplexing='bogus'` / `max_node_degree='x'` give raw ValueError/TypeError.
- Fix: `__post_init__` checking literals, ranges, finiteness and known resource/weight keys.

### COMP-12  `detection_window_s` 在後選擇與 FBQC 路線被忽略

**[EN]** `detection_window_s` is ignored on the post-selected and FBQC routes
- Severity: Low
- Location: linear_optics.py `_schedule` (`CompileOptions().detection_window_s`), mbqc.py `_pir` (constant `1e-9`)
- Reproduce:
```python
#12
w=lambda p:[i.width_s for i in p.physical_ir.instructions if i.op=='detect_window'][0]
o=O(detection_window_s=5e-9,multiplexing=4)
print(w(compile(QuantumCircuit(1).h(0),dev('p1_single_qubit'),o)),w(compile(bell,dev('p1_postselected_cz'),o)),w(compile(bell,dev('p2_fbqc_small'),o)))
```
- Actual: `5e-09 1e-09 1e-09`. Expected 5e-9 on all three ("minimum detection-window width").
- Fix: pass the options through.

### COMP-13  `max_resources["delay_lines"]` 從未生效

**[EN]** `max_resources={"delay_lines": …}` is reported in the program cost but never enforced
- Severity: Low
- Location: mbqc.py `compile_mbqc`: `delay_lines`, `peak.*` are added to the resources after selection; limits are not checked again
- Reproduce:
```python
#13
q=QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).measure(0)
p=compile(q,dev('p2_fbqc_small'),O(route='mbqc',multiplexing=8,max_resources={'delay_lines':0})); print(p.cost.resources['delay_lines'])
```
- Actual: compiles, prints 1. Expected COMP-E060 (hard limit, spec §10.6).
- Fix: re-check `max_resources` on the final cost.

### COMP-14  MBQC 的 trace 缺量測模組，又一律宣稱有前饋

**[EN]** MBQC traces omit the measurement module and always claim a feed-forward chain
- Severity: Low
- Location: provenance.py `_mbqc`: `modules = (ch.ff_module, ch.static_module)` are kind names (`mx_eo`), never component ids, so `c in rd.device.components` is always false; `_feedforward_line` is added for every path
- Reproduce:
```python
#14
p=compile(bell,dev('p2_fbqc_small'),O(multiplexing=8)); t=p.trace(2)
print(bell.ops[2].name,p.physical_ir.logical_bits[0].rails,'mz0_d0' in t.components,[c for c in t.components if c.startswith(('mz','mx'))],t.feedforward)
```
- Actual: `measure ('mz0_d0', 'mz0_d1') False [] ('mx_eo via fpga: …',)`. Expected: the readout components (module docstring: "fusion kind, measurement module"; spec §9.5) and no feed-forward line for a plain Z measurement.
- Fix: use `module_prefix` components of the modules used (incl. `mz`); add the line only when `path.feedforward`.

### COMP-15  FBQC 排程在時槽之間產生資源態，PIR 只在槽 0 觸發光源

**[EN]** FBQC schedule generates resource states between clock slots; the PIR triggers sources only in slot 0
- Severity: Low
- Location: schedule.py `born()` (`frontier − d_ff`, not rounded to a slot); mbqc.py `_pir` (`trigger_source` at slot 0 only)
- Reproduce:
```python
#15
q=QuantumCircuit(1).h(0).t(0).h(0).t(0).h(0).t(0).h(0).measure(0)
p=compile(q,dev('p2_fbqc_small','literature_2026'),O(route='mbqc',multiplexing=8)); s=p.schedule
print({k:round(v/s.slot_s,3) for k,v in s.birth_s.items()},{(i.op,i.slot) for i in p.physical_ir.instructions if i.op=='trigger_source'})
```
- Actual: births at slots `0, 0, 0, 2.968, 6.891`; only slot 0 is triggered (17 of 21 random feed-forward circuits have fractional births). Expected: pulsed sources emit on the pump clock (`clock.source = pump_laser`, spec §10.8 works in slots), so births are integer slots and delay lines are chosen accordingly, and later states have a trigger. `_pir` calls itself "minimal", so the missing triggers may be a known simplification; the fractional births are not documented. One random circuit also gave `set_eo_phase` at offset −3.4e-11 s.
- Fix: round births up to the slot grid; emit a trigger per birth slot.

### COMP-16  單 qubit 自動路線誤報「未知的閘 reset」，蓋掉真正原因

**[EN]** Single-qubit `auto`: misleading "unknown gate 'reset'"; the real reason of the MBQC route is hidden
- Severity: Low
- Location: entry.py `select_single_qubit_route` (`raise errors[0][1]`); compile.py `_frontend` (COMP-E001 for `reset`)
- Reproduce:
```python
#16
q=QuantumCircuit(1,2).h(0).measure(0,0).reset(0).x(0).measure(0,1); f=dev('p2_fbqc_small')
tr(lambda: compile(q,f)); tr(lambda: compile(q,f,O(route='mbqc'))); tr(lambda: compile(QuantumCircuit(1).reset(0).x(0).measure(0),dev('p1_single_qubit')))
```
- Actual: `COMP-E001 unknown or unsupported gate 'reset'` (1st, 3rd); the 2nd shows the real cause, `COMP-E030 multiplexing cannot reach the target success 0.5 …`. Expected: `reset` is a spec §10.2 op, so not "unknown logical gate" (E020/E041 with a hint); report both routes' errors. A reset at the start is a no-op and could be accepted as in MBQC.

### COMP-17  直接傳入的 `LogicalIR` 沒有驗證

**[EN]** A `LogicalIR` given directly is not validated (P1 "validate")
- Severity: Low
- Location: compile.py / native.py / gate_model.py `_frontend`; `QuantumCircuit.append` validates, `LogicalIR(...)` and `LogicalIR.from_json` do not
- Reproduce:
```python
#17
M=L('measure',(0,),(),(0,))
print(run('p1_single_qubit',LogicalIR(1,1,(L('x',(3,)),M)))); print(run('p1_single_qubit',LogicalIR(1,1,(L('rx',(0,),(math.nan,)),M))))
tr(lambda: compile(LogicalIR(1,1,(L('h',(0,)),L('measure',(0,)))),dev('p1_single_qubit'))); tr(lambda: compile(LogicalIR(1,1,(L('h',(3,)),M)),dev('p2_fbqc_small'),O(route='mbqc',multiplexing=4)))
```
- Actual: X on qubit 3 of a 1-qubit circuit flips qubit 0 (`{'1': 2000}`); NaN angle gives `{'0': 2000}`; the others raise a bare `IndexError`. Expected CIRC-E001/E002.
- Fix: validate through `QuantumCircuit.from_ir` in P1.

### COMP-18  單 qubit 電路在閘模型晶片上預設無法編譯

**[EN]** 1-qubit circuits do not compile by default on the gate-model chip
- Severity: Low
- Location: entry.py `select_single_qubit_route` (only direct and MBQC are tried)
- Reproduce:
```python
#18
h=QuantumCircuit(1).h(0).measure(0)
tr(lambda: compile(h,dev('p1_postselected_cz'))); tr(lambda: type(compile(h,dev('p1_postselected_cz'),O(entangling_route='postselected_cz'))).__name__)
```
- Actual: `COMP-E020 no dual-rail measurement module (MZI → two detectors) found`; with the explicit route `PostselectedProgram`. Expected: the feasible route is used (E020 = "no feasible physical implementation path").

All 18 blocks above were extracted from this file and re-run (`COMP/check.py`, output `COMP/check.out`).

## 引擎、後端、結果 Engines, backends, results

All reproductions are in one script, `/home/user/audit/ENG/repro.py`, one function `rN()` per finding ENG-N:
```
. /home/user/audit/ENG/env.sh          # venv, PYTHONPATH=<repo>/tests, runs/cache dirs, OUT
python /home/user/audit/ENG/repro.py 1 3   # numbers = findings
```
The core of each is quoted below. Every "Actual" is real output. `p2_backend`, `bell`, `ry_wires`, `_doc` are from `tests/fbqc_helpers.py`.

### ENG-01  量子點閃爍或泵浦漂移時，T1 超過 64 shots 就在最後當掉

**[EN]** T1 runs of more than 64 shots crash with "inconsistent chunks" when the QD blinks or the pump drifts
- Severity: High
- Location: qcsope/backends/longrun.py:125-129 (`merge_t1_results`); cause in qcsope/engines/t1/engine.py (`run_pattern`: `presurvival` = max over the trajectories of that chunk)
- Reproduce (`repro.py 1`): `p2_fbqc_small`, preset `literature_2026`, tier T1, default `sampling="auto"`; add `environment.pump_drift: {std: 0.1, correlation_time: 1 us}` or `design.blinking: {on_rate: 1e6 Hz, off_rate: 1e5 Hz}` on the QD; compile `bell()` with `multiplexing=64`, then `v.run(p, 130, seed=1)`
- Actual: 10 shots → `{'00': 6, '11': 4}`; 130 shots → `ValueError: 區塊不一致 / inconsistent chunks`, raised only after all chunks were computed. Per-chunk `presurvival`: pump drift `[9.621e-05, 9.214e-05, 8.812e-05]`, blinking `[9.63e-05, 0.0, 9.63e-05]`.
- Expected: counts. Blinking and pump drift are sampled per trajectory by spec §7/§8, so the analytic survival legitimately differs per chunk; the comment "presurvival is analytic, equal in all chunks" is false here.
- Fix: merge to the common maximum: rescale each chunk's weights by `exp(log_presurvival_chunk − log_presurvival_max)` (for unweighted chunks turn the ratio into weights), and accept chunks with presurvival 0 as zero weight. Keep the check only for shape/weighting mode.

### ENG-02  `configure()` 換裝置後仍沿用舊裝置的邏輯錯誤模型

**[EN]** `VirtualBackend.configure()` keeps the previous device's T3 logical error model
- Severity: High
- Location: qcsope/backends/virtual.py:259-267 (`configure`); caches `_logical_model` (:236,:351) and `_qec_models` (:238)
- Reproduce (`repro.py 2`): `b=VirtualBackend(P2,preset="ideal",tier="T3",qec=QECOptions(shots=200)); b.run(bell(),500,seed=1); b.configure(P2,"literature_2026"); b.run(...)`
- Actual (preset, mean_logical_error_events, threshold_verdict):
```
ideal                    ('ideal', 0.144, 'inconclusive')
configure(literature)    ('literature_2026', 0.144, 'inconclusive')
fresh literature backend ('literature_2026', 4.846, 'above')
```
- Expected: the third line. The manifest claims the new preset while the noise is the old device's.
- Fix: in `configure` clear `_qec_models` and a *derived* `_logical_model` (keep a separate field for a user-supplied one, see ENG-14).

### ENG-03  續跑「故障注入」的執行時，故障默默消失

**[EN]** Resuming a run made on a fault-injected instance silently mixes two different physical devices
- Severity: High
- Location: qcsope/backends/longrun.py:495 (`job_document`: records device, seed, overlays; not injections/sampled parameters) and :602 (`resume`)
- Reproduce (`repro.py 3`): `ex=v.experiment(); ex.inject(det,"dark_count",3e8,mode="set")` on the measurement SNSPDs; `b=v.with_realized(ex.realized())`; `run_resumable(b, ry_wires(1,0.3), 60, …, chunk_shots=10)` once uninterrupted, once with `stop_after_chunks=1` then `resume()`
- Actual:
```
uninterrupted      ({'0': 47, '1': 13}, accepted_fraction 4.97e-14, realized_hash sha256:d86c581c)
interrupted+resume ({'0': 53, '1': 7},  accepted_fraction 2.53e-13, realized_hash sha256:6e72fdcf)
```
  Chunk 1 ran with the fault, chunks 2-6 without, no warning. With a fault that changes the herald probability (e.g. detector_efficiency) resume instead dies with "inconsistent chunks", so the run cannot be resumed at all.
- Expected: spec §12.2, resume is bit-identical (it is for unmodified backends). Any backend from `with_realized`/`Experiment`/a model-uncertainty instance is affected, as are automatic checkpoints of long `run()` calls.
- Fix: store the realized-device hash in job.json and refuse (BACK-E003) when the rebuilt one differs; better, also store and restore the injections/sampled parameters.

### ENG-04  精確結果（無 shots）的成功率為 0、保真度為 NaN

**[EN]** Exact results (no shots) give wrong statistics: probability 0, fidelity NaN
- Severity: Medium
- Location: qcsope/results/result.py:551 (`success_probability`), :568 (`class_fraction`), :574 (`_bootstrap`, used by `fidelity_to`:672, `tvd_to`:677), :643 (`_stat_error`)
- Reproduce (`repro.py 5`): `r=Result.from_probabilities({"00":.4,"11":.4,"erased":.2})`
- Actual: `r.probabilities()` = `{'00': 0.5, '11': 0.5}` (right) but `success_probability(k=="00")` = `value=0.0 [0,1] n=0 wilson`; `fidelity_to({"00":.5,"11":.5})` and `tvd_to` = `nan`; `class_fraction("erased")` = `0.0`.
- Expected: 0.5, 1.0, 0.0 and 0.2 exactly. Consequence: `noise_budget(metric=lambda r: r.success_probability(...).value, shots=None)` reports total 0.0 and every contribution 0.0 without an error, while the same metric through `probabilities()` gives 0.91867.
- Fix: when `exact` is set and there are no shots, compute from it (low = high = value, method "exact").

### ENG-05  預設自動光譜模式對量子點光子沒收斂

**[EN]** Default automatic spectral mode is not converged for QD (Lorentzian) photons in dispersive circuits
- Severity: Medium
- Location: qcsope/backends/executor.py:381 (`AUTO_SPECTRAL_BINS = 16`), :297 (`_spectral_grid`)
- Reproduce (`repro.py 6`): `p1_single_qubit`, `ry(π/2)`, `overrides={mzi: {"arm_length_mismatch": L}}`, `v.exact` with `spectral_bins` default / 400 / 1200
- Actual, P(0):
```
L=5 mm  [0.9128, 0.945 , 0.9451]
L=2 cm  [0.615 , 0.7146, 0.7147]
L=5 cm  [0.7931, 0.3542, 0.3542]
```
- Expected: the converged values (400 and 1200 bins agree). The default equals an explicit 16 bins: spread over ±16 FWHM the spacing is about 2.1 FWHM, so the line itself is hardly sampled. Direct check of the overlap of two Lorentzian photons detuned by one FWHM: 0.621 with 16 bins, 0.5002 with 64, analytic 0.5. No warning; the user did not choose 16. The error shows for path differences comparable to the coherence length (mm-cm); with the shipped nm-scale mismatch it is negligible.
- Fix: place nodes at quantiles of the line (or more bins), and compare with a doubled grid, refining or warning when it moves.

### ENG-06  電路名稱未經處理就放進 checkpoint 路徑（路徑穿越、Windows 不合法字元）

**[EN]** The circuit name goes unsanitised into the checkpoint directory
- Severity: Medium
- Location: qcsope/backends/longrun.py:583 (`runs_dir() / f"{stamp}-{prog.logical_ir.name or 'run'}-{key}"`)
- Reproduce (`repro.py 7`; `checkpoint_every_s=0` stands in for a run over 600 s)
- Actual: name `a/b` → `runs/…Z-a/b-d8471781e2b7a99f` (nested folder); `../../esc` → `runs/20261224T092439Z-../../esc-1a4b043a7a4d002b`, one level above its dated folder; more `../` leaves the runs directory (path traversal from an imported circuit); `t: x?` → folder name containing `: ?`.
- Expected: one folder inside the runs directory. `:` and `?` are illegal on Windows, so the first checkpoint there would abort a run that has been going for 10 minutes (inferred, not run on Windows).
- Fix: keep `[A-Za-z0-9._-]`, replace the rest, cap the length.

### ENG-07  `run_resumable` 寫進既有資料夾會清掉進度，又留下舊結果

**[EN]** `run_resumable` into an existing bundle destroys its progress and leaves the old result readable
- Severity: Medium
- Location: qcsope/backends/longrun.py:410-421 (`run_resumable`)
- Reproduce (`repro.py 9`): complete a 20-shot `bell()` run in `g`; then `run_resumable(v, ry_wires(1), 20, "g", seed=9, stop_after_chunks=1)`; `Result.load("g")`
- Actual: first run `{'00': 7, '11': 13}`; after the second (interrupted, one-qubit circuit) `Result.load("g").counts` is still `{'00': 7, '11': 13}` while job.json/progress.json describe the other circuit with 1 chunk done. An interrupted bundle is reset to zero the same way: re-running the same script after a crash, rather than calling `resume`, discards hours of chunks without a message.
- Expected: refuse a directory that already has a job.json (or continue when the job is identical), and never leave results.json of another job.
- Fix: check job.json first; raise BACK-E003 pointing to `resume`.

### ENG-08  T0/T1 默默忽略部分執行設定，拼錯的 override 也被接受

**[EN]** T0 and T1 silently ignore some ExecutionSettings; misspelt overrides are accepted
- Severity: Medium
- Location: qcsope/backends/virtual.py:480-503 (`_run_mbqc` checks only `fidelity`, `max_source_occupation`); overrides/fidelity ids are not validated on the photonic routes
- Reproduce (`repro.py 12`)
- Actual: T1 `settings=ExecutionSettings(spectral_bins=8, max_photons=1)` runs normally → `{'00': 5, '11': 5}`, and the manifest does not record them. T0 `overrides={det:{"system_eficiency":0.1}}` and `overrides={"typo":{…}}` return exactly the unmodified distribution.
- Expected: BACK-E003. `_reject_settings` in the same file states "unsupported ExecutionSettings fields are rejected, never silently dropped (spec §3 P8, §17)"; T3 does reject them, and the plug-in architectures reject unknown override names.
- Fix: use `_reject_settings` in `_run_mbqc`; validate component ids and parameter names once where settings are applied. (The override half is the root cause of QEC-11.)

### ENG-09  把結果存回裝置來源的 bundle 時中途當掉

**[EN]** Saving a result into the bundle its device was loaded from crashes half-way
- Severity: Low
- Location: qcsope/results/bundle.py (`_bundled_device_doc`, called from `save_result`:205)
- Reproduce (`repro.py 17`): run on `p1_small`, `.save("o")`; load the device from `o/device.qhdl.yaml`, run, `.save("o")`
- Actual: `SameFileError: … overlays/fabrication/sin_lot_2027A.fab.yaml … are the same file`, after manifest.json has already been overwritten with the new run.
- Fix: skip the copy when source and target are the same file.

### ENG-10  覆寫既有 bundle 時殘留舊事件檔

**[EN]** Saving over an existing bundle leaves stale optional files, which load as part of the new result
- Severity: Low
- Location: qcsope/results/bundle.py:205 (`save_result`)
- Reproduce (`repro.py 10`): save a 50-shot result with events, then a 20-shot result without events, to the same directory
- Actual: `saved shots 20 events None | loaded shots 20 events shots 50`
- Expected: loaded events None. Fix: remove the optional files (events, circuit, program…) the new result does not write.

### ENG-11  `mesolve` 在次皮秒動態時失敗

**[EN]** `mesolve` in SI seconds fails for sub-picosecond dynamics
- Severity: Low
- Location: qcsope/engines/lindblad.py:226 and :303 (`step <= 1e-15 * max(1.0, abs(t))`)
- Reproduce (`repro.py 11`): resonant π pulse, `H=2π/T·σx/2`, `t_eval=[0,T/2]`
- Actual: T=1e-12 → 1.0 (right); T=1e-13 rk45 → `SIM-E002 … step size collapsed at t = 0`; T=1e-14 both methods. Random intervals at the ps scale fail intermittently (2 of 150, rk45); the same problem in units of 1 never (0 of 3000).
- Expected: independence of the time unit; P(excited) = 1. Cause: the floor is an absolute 1e-15 s for |t| < 1. Fix: floor relative to the segment length plus a few ulp of |t|.

### ENG-12  損壞的 checkpoint 噴原始 Python 錯誤

**[EN]** Damaged checkpoint files give raw Python errors instead of BACK-E003
- Severity: Low
- Location: qcsope/backends/longrun.py:171 (`read_progress`), :602 (`resume`)
- Reproduce (`repro.py 8`)
- Actual: truncated progress.json or job.json → `JSONDecodeError`; missing progress.json → `FileNotFoundError`. Only a missing job.json gives BACK-E003. A progress.json without `parts` → `KeyError`.
- Expected: the `resume` docstring promises BACK-E003 for missing files. Fix: wrap both reads.

### ENG-13  外掛架構把 `shots` 強制轉型而不檢查

**[EN]** Plug-in architectures coerce `shots` instead of validating it
- Severity: Low
- Location: qcsope/backends/virtual.py:816 (`_run_architecture`, `int(shots)`)
- Reproduce (`repro.py 14`), `sc_minimal` and `ion_minimal`
- Actual: `shots=1.9` → 1 shot, `shots="7"` → 7 shots; the photonic backend raises `BACK-E003 shots must be a positive integer (got 1.9)`.
- Fix: run the photonic check first.

### ENG-14  使用者給的 `logical_error_model` 在 `with_realized`／`experiment()` 後遺失

**[EN]** A user-supplied `logical_error_model` is dropped by `with_realized` / `experiment()`
- Severity: Low
- Location: qcsope/backends/virtual.py:595 and :605 (`other._logical_model = None`)
- Reproduce (`repro.py 16`): `b=VirtualBackend(P2,preset="literature_2026",tier="T3",logical_error_model=LogicalErrorModel.ideal(3),…)`; compare `b` with `b.with_realized(b.realized)`
- Actual: mean_logical_error_events 0.0 → 4.846 for the same realized device, no message.
- Expected: keep the user's model, or refuse. Same root as QEC-07 (overrides); fix together with ENG-02 by separating supplied and derived models.

### ENG-15  `model_uncertainty(n_ensemble=0)` 噴 IndexError

**[EN]** `Result.model_uncertainty(n_ensemble=0)` ends in a numpy IndexError
- Severity: Low
- Location: qcsope/results/result.py:595
- Reproduce (`repro.py 15`). Actual: `IndexError: index -1 is out of bounds for axis 0 with size 0`. Expected: ValueError naming `n_ensemble`.

## 物理與通道 Physics and channels

Setup for every script: `. /home/user/venv/bin/activate; export QCSOPE_CACHE_DIR=off OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1`. Scripts are saved as /home/user/audit/PHYS/repro/NN.py; each "Actual" block is the captured output of that script.

### PHYS-01  自然相位失配為負時，填正確的極化週期反而得到約 0 對光子

**[EN]** Periodic poling with the physically correct period gives ~0 pairs whenever the natural mismatch is negative
- Severity: High
- Location: qcsope/physics/sources/spdc.py:317-323 (`phase_matching`)
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

import math
from qcsope.physics.sources import spdc
dk=spdc._mismatch("KTP",("y","y","z"),775e-9,303.15,None); L=2*math.pi/abs(dk)
print("PPKTP type II 775->1550: natural dk =",dk,"1/m, needed |period| um =",L*1e6)
base=dict(pump_wavelength=775e-9,crystal_length=10e-3,pump_bandwidth=.22e12,pump_power=10e-3,filter_bandwidth=100e9,temperature=303.15)
for lev in("L1","L2"):
    s=spdc.SPDCSource("s",lev,{"crystal":"ppktp","phase_matching":"type_ii"})
    print(lev,"no period:",s.mean_pairs(params(**base)),"correct period:",s.mean_pairs(params(**base,poling_period=L)))
try: spdc.phase_matching("ppktp","type_ii",775e-9,303.15,None,None,-L)
except Exception as e: print("negative period ->",type(e).__name__,str(e)[-60:])
p=params(**base,poling_period=L); p.pop("temperature")
s1=spdc.SPDCSource("s","L1",{"crystal":"ppktp","phase_matching":"type_ii"}); s2=spdc.SPDCSource("s","L2",{"crystal":"ppktp","phase_matching":"type_ii"})
print("temperature unset: efficiency used for the rate",s1.phase_matching_efficiency(p),"| spectrum() efficiency",s2.spectrum(p).phase_matching_efficiency)
```
- Actual:
```
PPKTP type II 775->1550: natural dk = -139767.34598666802 1/m, needed |period| um = 44.95460125413643
L1 no period: 0.01 correct period: 5.541745229884223e-10
L2 no period: 0.01 correct period: 8.663861867908037e-10
negative period -> PhysicsError  poling period must be positive (got -4.495460125413643e-05)
temperature unset: efficiency used for the rate 1.0 | spectrum() efficiency 4.87889761365666e-07
```
- Expected: A grating supplies ±2π/Λ (first-order QPM). At the period that cancels |Δk| the efficiency must be ≈1, i.e. the same mean pair number as the no-period (assumed matched) case. PPKTP type II 775→1550 nm at Λ≈45-46 µm is the standard telecom source. Spec §7.11 (Δk = … − 2π/Λ).
- Cause and suggested fix: Only +2π/Λ is subtracted and a negative Λ is rejected, so a negative natural mismatch can never be compensated (|Δk| doubles instead). Existing tests cover only 405 nm, where Δk>0. Use `dk0 = mismatch − copysign(2π/Λ, mismatch)`. Also, when no temperature is given `poling_period` is silently ignored in the pair rate (last output line): evaluate it at the default temperature, or emit a diagnostic.

### PHYS-02  L3 波導／MZI 的群折射率與色散被隨波長改變的網格破壞

**[EN]** L3 waveguide/MZI group index and dispersion are corrupted by a wavelength-dependent FD grid
- Severity: High
- Location: qcsope/physics/em/geometry.py:93-94,114 (`_fd`, `fd_neff`) with :215-235 (`group_index_numeric`, `dispersion_numeric`)
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

from phys_helpers import WG_SETTINGS
from qcsope.physics.models import MODEL_REGISTRY
from qcsope.physics.environment import EnvironmentSample
from qcsope.physics.em.geometry import ChannelGeometry,fd_neff,dispersion_numeric,group_index_numeric
wg=params(length=1e-3,cross_section__width=700e-9,cross_section__height=300e-9); g=ChannelGeometry(700e-9,300e-9,"Si3N4","SiO2")
for lam in (915e-9,925e-9,935e-9,950e-9):
    r=[MODEL_REGISTRY["waveguide"]("x",l,WG_SETTINGS).derive_dynamics(wg,EnvironmentSample(),lam) for l in("L2","L3")]
    f=lambda l: fd_neff(g,l,padding_m=1.4e-6)
    b2=dispersion_numeric(f,lam)[1]*1e24
    print(round(lam*1e9),"nm  n_g L2 %.4f L3 %.4f | L3 fixed grid %.4f"%(*[x.group_delay_s[0]*299792458/1e-3 for x in r],group_index_numeric(f,lam))," GDD/L ps^2/m L2 %.3f L3 %.3f | fixed grid %.3f"%(*[x.group_delay_dispersion_s2[0]*1e27 for x in r],b2))
print("n_eff(923 nm), n_eff(924 nm) =",fd_neff(g,923e-9),fd_neff(g,924e-9))
```
- Actual:
```
915 nm  n_g L2 2.1148 L3 2.1272 | L3 fixed grid 2.1323  GDD/L ps^2/m L2 0.420 L3 0.039 | fixed grid 0.347
925 nm  n_g L2 2.1120 L3 2.1241 | L3 fixed grid 2.1299  GDD/L ps^2/m L2 0.435 L3 0.096 | fixed grid 0.360
935 nm  n_g L2 2.1091 L3 2.1383 | L3 fixed grid 2.1275  GDD/L ps^2/m L2 0.451 L3 0.682 | fixed grid 0.374
950 nm  n_g L2 2.1047 L3 2.4458 | L3 fixed grid 2.1238  GDD/L ps^2/m L2 0.475 L3 1104.922 | fixed grid 0.397
n_eff(923 nm), n_eff(924 nm) = 1.7352742289494585 1.7341596045626835
```
- Expected: L2 and L3 must agree to roughly the mode-solver difference (n_g ≈2.1, GDD/L ≈0.4 ps²/m), as they do on a fixed grid. Spec §7 / §3 (L2→L3 refinement).
- Cause and suggested fix: Padding is 1.5·λ and nx, ny are `round((w+2·pad)/h)`, so the cell size and cell count jump as λ moves inside the ±0.1 % finite-difference stencil; the discretisation jump is divided by dλ (and by dλ² for GDD). Compute the padding once at the centre wavelength and pass it as `padding_m` to all stencil points (waveguide, coupler and MZI L3 paths).

### PHYS-03  量子點光譜擴散被算了兩次，相關時間沒有作用

**[EN]** Spectral diffusion is applied twice in emissions, and its correlation time never reduces the per-photon M
- Severity: High
- Location: qcsope/physics/sources/qd.py:598 (`derive_dynamics` calls `properties(params, env)` without a delay) together with qcsope/physics/env_model.py:322 and qcsope/backends/executor.py:281-307,468
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

import math,numpy as np
from qcsope.physics.sources.qd import *
from qcsope.physics.environment import EnvironmentSample
from qcsope.backends.executor import _distinguishable
from qcsope.engines.t0.fock import *
sd=1e9; tau=100e-12
pr=params(radiative_lifetime=tau,spectral_diffusion_std=sd,spectral_diffusion_correlation_time=1e-3)
q=[QuantumDotSource(n,"L1",{"phonon.model":"none"}) for n in "ab"]; S=2**-.5
BS=LinearOpticalNetwork(np.array([[S,1j*S],[1j*S,S]]),("a","b"),("c","d")); I=np.eye(2,dtype=complex)
def V(env):
    ems=[x.derive_dynamics(pr,env,925e-9) for x in q]
    p,_=FockEngine().mixed_output_distribution(BS,_distinguishable(MixedInput(1.0,(I[0],I[1])),[0,1],ems)); return 1-2*p.get((1,1),0)
print("M of photons 10 ns apart (diffusion time 1 ms):",q[0].indistinguishability(pr,delay_s=1e-8)," M carried by the emission:",q[0].derive_dynamics(pr,EnvironmentSample(),925e-9).internal["indistinguishability"])
print("two dots at identical frequency, HOM V =",V(EnvironmentSample()))
rng=np.random.default_rng(0); v=[V(EnvironmentSample.of({"a.frequency_offset":rng.normal()*sd,"b.frequency_offset":rng.normal()*sd})) for _ in range(3000)]
print("averaged over the slow offsets: V = %.4f +- %.4f"%(np.mean(v),np.std(v)/3000**.5)," exact:",lorentzian_overlap_average(1/tau,2**.5*2*math.pi*sd))
```
- Actual:
```
M of photons 10 ns apart (diffusion time 1 ms): 0.9999921044182981  M carried by the emission: 0.5587939677373674
two dots at identical frequency, HOM V = 0.5587939677373672
averaged over the slow offsets: V = 0.3832 +- 0.0026  exact: 0.6919299634196484
```
- Expected: At equal offsets V=1; averaged over the slow offsets V must equal the Lorentzian/Gaussian overlap average (0.69). Spec §7.10/§7.16 and the qd.py docstring (slow diffusion does not degrade neighbouring photons).
- Cause and suggested fix: `derive_dynamics` uses ρ=0 (fully decorrelated), putting the whole diffusion loss into M, while the environment model also creates the OU `<qd>.frequency_offset`, which the executor converts to an extra frequency mismatch. When a correlation time is given (OU process exists), exclude the diffusion term from the emission's M. Triggered only if `spectral_diffusion_correlation_time` is set; the shipped devices set σ only.

### PHYS-04  SPDC L2 聯合光譜網格太粗，純度嚴重高估

**[EN]** SPDC L2 joint spectrum is under-resolved: Schmidt number and heralded purity are badly wrong for long pump pulses
- Severity: High
- Location: qcsope/physics/sources/spdc.py:139-168 (`joint_spectral_amplitude`, fixed n_grid=160)
- Reproduce:
```python
import math
from qcsope.physics.sources.spdc import phase_matching,joint_spectral_amplitude,_fwhm_hz_to_sigma
for cr,pm,lp,bw,L in (("ppktp","type_ii",775e-9,.22e12,1e-3),("ppln","type_ii",775e-9,.22e12,1e-3),("bbo","type_ii",405e-9,.22e12,1e-3),("ppktp","type_ii",775e-9,10e9,1e-2)):
    a=phase_matching(cr,pm,lp,293.15,293.15); K=[joint_spectral_amplitude(_fwhm_hz_to_sigma(bw),L,a[0],a[1],n_grid=n).schmidt_number for n in(160,640,1280,2560)]
    print(cr,pm,"pump %g GHz L=%g mm"%(bw/1e9,L*1e3),"K at n_grid 160/640/1280/2560:",[round(k,2) for k in K]," purity default %.3f, finest %.4f"%(1/K[0],1/K[-1]))
```
- Actual:
```
ppktp type_ii pump 220 GHz L=1 mm K at n_grid 160/640/1280/2560: [6.91, 15.44, 15.16, 15.16]  purity default 0.145, finest 0.0659
ppln type_ii pump 220 GHz L=1 mm K at n_grid 160/640/1280/2560: [1.25, 6.69, 13.38, 17.5]  purity default 0.802, finest 0.0571
bbo type_ii pump 220 GHz L=1 mm K at n_grid 160/640/1280/2560: [6.0, 23.58, 23.84, 23.7]  purity default 0.167, finest 0.0422
ppktp type_ii pump 10 GHz L=10 mm K at n_grid 160/640/1280/2560: [6.91, 27.62, 34.65, 33.32]  purity default 0.145, finest 0.0300
```
- Expected: The default result should agree with the grid-converged one. The heralded purity feeds HOM/fusion visibility, so the error is optimistic. Spec §7.11 (Schmidt decomposition at L2).
- Cause and suggested fix: The box is set by the phase-matching width while the ridge width is set by the pump; if pump bandwidth ≪ box/160 the ridge falls between grid points. Choose the step from min(σ_p, 1/(L·|k'|)) (or rotate to sum/difference axes), refine until K converges, and warn if it cannot. The default pump (2 ps, 220 GHz) already triggers this.

### PHYS-05  JSA 縮窗只看 signal 軸，把 idler 切掉

**[EN]** JSA window shrink looks only at the signal axis and clips the idler
- Severity: Medium
- Location: qcsope/physics/sources/spdc.py:168
- Reproduce:
```python
import numpy as np
from qcsope.physics.sources.spdc import joint_spectral_amplitude as J
def ref(sp,L,ds,di,W=6e13,N=1501):
    s=np.linspace(-W,W,N); S,I=np.meshgrid(s,s,indexing="ij"); x=.5*L*(ds*S+di*I)
    l=np.linalg.svd(np.exp(-(S+I)**2/(4*sp**2)-.193*x*x),compute_uv=False)**2; l/=l.sum(); return (l**2).sum()
for ds,di in((3e-10,3e-11),(3e-11,3e-10)):
    j=J(1e13,1e-2,ds,di,apodization="gaussian"); f=abs(j.jsa); print("dk_s,dk_i =",ds,di,"purity",round(j.purity,5),"reference",round(ref(1e13,1e-2,ds,di),5)," |f| on idler edge / max",round(max(f[:,0].max(),f[:,-1].max())/f.max(),3))
```
- Actual:
```
dk_s,dk_i = 3e-10 3e-11 purity 0.87958 reference 0.54245  |f| on idler edge / max 0.912
dk_s,dk_i = 3e-11 3e-10 purity 0.54245 reference 0.54245  |f| on idler edge / max 0.0
```
- Expected: Purity is symmetric under exchange of signal and idler; both must be 0.5424.
- Cause and suggested fix: `rows = np.any(mag > …, axis=1)` measures the signal extent only, and the same reduced span is used for the idler. Use the maximum extent over both axes, or separate spans.

### PHYS-06  `eo_switch` 的切換時間沒算進前饋延遲

**[EN]** `eo_switch` switching time is ignored in the feed-forward latency
- Severity: Medium
- Location: qcsope/physics/electronics.py:322-330
- Reproduce:
```python
import yaml
from qcsope.hardware import load_device
from qcsope.physics.electronics import device_feedforward
D="/home/user/audit/PHYS/devs/"   # scratch copy of devices/photonic
r=yaml.safe_load(open(D+"p2_fbqc_small.qhdl.yaml")); ids={c["id"] for c in r["components"] if c["type"]=="eo_phase_modulator"}
r["components"]=[c for c in r["components"] if c["id"] not in ids]; r["connections"]=[c for c in r["connections"] if not any(i+"." in str(c) for i in ids)]
for c in r["components"]:
    if c["type"]=="eo_switch": c["design"]["switching_time"]={"value":50,"unit":"ns"}
yaml.safe_dump(r,open(D+"dev_eo.qhdl.yaml","w"),sort_keys=False,allow_unicode=True)
f=device_feedforward(load_device(D+"dev_eo.qhdl.yaml").realize(seed=0)); print("eo_s =",f.eo_s,"source:",f.sources["eo"])
```
- Actual:
```
eo_s = 1e-09 source: spec_default
```
- Expected: 50 ns, from the switch's own `switching_time`. Spec §7 feed-forward chain.
- Cause and suggested fix: The loop looks for `rise_time` on both types, but the registry field of `eo_switch` is `switching_time`; the 1 ns default is silently used. It also stops at the first EO component in alphabetical order rather than the slowest, and one L0 component zeroes the whole term. Read `switching_time` for switches and take the maximum.

### PHYS-07  `qd_spin_cluster` 設定忽略單位與未知 key（1 ns 被當成 1 s）

**[EN]** `qd_spin_cluster` generator config ignores units and unknown keys
- Severity: Medium
- Location: qcsope/channels/generators.py:109-111 (`_cfg`)
- Reproduce:
```python
from qcsope.hardware import load_device
from qcsope.channels.generators import resource_state,linear_cluster_target
rd=load_device("/home/user/QCSOPE/devices/photonic/p2_fbqc_small.qhdl.yaml").realize(seed=0)
for c in ({},{"t2_star_s":1e-9},{"t2_star_s":{"value":1,"unit":"ns"}},{"larmor_period_s":1e-9},{"larmor_period_s":{"value":1,"unit":"ns"}},{"t2_star":1e-9}):
    print(c,"fidelity",round(resource_state(rd,"qd_spin_cluster",c).fidelity(linear_cluster_target(3)),5))
```
- Actual:
```
{} fidelity 0.96978
{'t2_star_s': 1e-09} fidelity 0.88507
{'t2_star_s': {'value': 1, 'unit': 'ns'}} fidelity 0.97001
{'larmor_period_s': 1e-09} fidelity 0.96978
{'larmor_period_s': {'value': 1, 'unit': 'ns'}} fidelity 0.125
{'t2_star': 1e-09} fidelity 0.96978
```
- Expected: `{value: 1, unit: ns}` must equal 1e-9 s (0.88507 for T2*), and an unknown key should be rejected. Spec §3 (units on every quantity).
- Cause and suggested fix: `float(v['value'])` drops the unit, so 1 ns becomes 1 s. The same result was obtained when the config came from a device YAML (`fbqc.generators`). Convert with the QHDL unit parser and validate keys.

### PHYS-08  萃取快取的 key 只有基元名稱，自訂基元拿到內建的結果

**[EN]** Extraction cache returns a different primitive's result: key contains only the name
- Severity: Medium
- Location: qcsope/channels/primitives.py:1007 (`_cache_key`)
- Reproduce:
```python
import tempfile,numpy as np
from dataclasses import replace
from qcsope.hardware import load_device
from qcsope.channels.primitives import *
rd=load_device("/home/user/QCSOPE/devices/photonic/p1_primitives.qhdl.yaml",preset="ideal").realize(seed=0)
b=P1_PRIMITIVES["fusion_II"]; c=replace(b,qubits_in=(b.qubits_in[0],b.qubits_in[1][::-1])); v=np.array([1,0,0,1])/2**.5; r=np.outer(v,v)
with tempfile.TemporaryDirectory() as t:
    for n,p,d in(("built-in",b,t),("custom, cache",c,t),("custom, no cache",c,False)):
        x=extract_instrument(rd,p,cache_dir=d); print(n,{m:round(x.probability(m,r),3) for m in x.outcomes if x.probability(m,r)>1e-6})
```
- Actual:
```
built-in {'success_xx0_zz0': 1.0}
custom, cache {'success_xx0_zz0': 1.0}
custom, no cache {'fail_z00': 0.5, 'fail_z11': 0.5}
```
- Expected: A cache hit must equal the fresh result. Spec §9 (extraction cache).
- Cause and suggested fix: `PrimitiveRef` objects are accepted by the API, but only `prim.name` is hashed. Hash all fields of the reference.

### PHYS-09  MZI 忽略 `waveguide.absorption`

**[EN]** MZI model silently ignores `waveguide.absorption`
- Severity: Medium
- Location: qcsope/physics/components/mzi.py:218 (uses only `waveguide.loss`; compare em/waveguide.py:164-165)
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

from phys_helpers import _mzi_base,MZI_SETTINGS,WG_SETTINGS
from qcsope.physics.models import MODEL_REGISTRY
from qcsope.physics.environment import EnvironmentSample
T=lambda t,s,p:(abs(MODEL_REGISTRY[t]("x","L2",s).derive_dynamics(params(**{k.replace(".","__"):v for k,v in p.items()}),EnvironmentSample(),925e-9).matrix)**2).sum(0).round(4).tolist()
print("waveguide 1 cm, absorption 50/m:",T("waveguide",WG_SETTINGS,{"length":1e-2,"cross_section.width":700e-9,"cross_section.height":300e-9,"cross_section.absorption":50.}))
m=_mzi_base()|{"arm_length":1e-2}
for k in("waveguide.loss","waveguide.absorption"): print("MZI arm 1 cm,",k,"= 50/m:",T("mzi",MZI_SETTINGS,m|{k:50.}))
```
- Actual:
```
waveguide 1 cm, absorption 50/m: [0.6065]
MZI arm 1 cm, waveguide.loss = 50/m: [0.6065, 0.6065]
MZI arm 1 cm, waveguide.absorption = 50/m: [1.0, 1.0]
```
- Expected: exp(−0.5)=0.6065 in both components. Spec §7 (α = loss + absorption).
- Cause and suggested fix: Add `waveguide.absorption` to α in the MZI (as em/waveguide.py does).

### PHYS-10  `photon_g2` 的多光子分支沒有正規化，總機率 > 1

**[EN]** `photon_g2` multi-photon branches are not normalised; probabilities exceed 1
- Severity: Medium
- Location: qcsope/channels/primitives.py:566-570
- Reproduce:
```python
from qcsope.hardware import load_device
from qcsope.channels.primitives import extract_preparation
rd=load_device("/home/user/QCSOPE/devices/photonic/p1_primitives.qhdl.yaml",preset="ideal").realize(seed=0)
for g in(0.,.05,.2,1.):
    r=g/2; print("g2",g,"herald_prob",round(extract_preparation(rd,"bell_pair_heralded",photon_g2=g,branch_min_weight=0,cache_dir=False).herald_prob,5)," total input-branch weight (4 sources)",1+4*r+6*r*r)
```
- Actual:
```
g2 0.0 herald_prob 0.125  total input-branch weight (4 sources) 1.0
g2 0.05 herald_prob 0.13788  total input-branch weight (4 sources) 1.10375
g2 0.2 herald_prob 0.18109  total input-branch weight (4 sources) 1.46
g2 1.0 herald_prob 0.52734  total input-branch weight (4 sources) 4.5
```
- Expected: Total branch weight must be 1; an ideal heralded Bell source has P=1/8, and a small g2 should change it only slightly. Spec §9 (sub-unitary instruments).
- Cause and suggested fix: Branches are weighted r^k with no compensating (1−r)^(n−k) for the undoubled sources. Multiply by that factor (or divide by the sum of weights). Reached only when `photon_g2` is passed through the public extraction API.

### PHYS-11  `spectral_bins` 模式忽略 SPDC 溫度造成的頻率偏移

**[EN]** `spectral_bins` mode ignores the SPDC temperature-induced frequency offset
- Severity: Medium
- Location: qcsope/backends/executor.py:271,297 (SPDC branch of `_source_spectrum`/`_spectral_grid`)
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

import math,numpy as np
from qcsope.physics.sources.spdc import SPDCSource
from qcsope.physics.environment import EnvironmentSample
from qcsope.backends.executor import _source_spectrum,_spectral_grid,_packet
from qcsope.engines.t0.wavepacket import overlap
s=SPDCSource("s","L1",{"crystal":"ppktp","phase_matching":"type_ii"}); p=params(pump_wavelength=775e-9,crystal_length=10e-3,pump_power=1e-3,temperature=303.15,phase_matching_temperature=303.15)
e=[s.derive_dynamics(p,EnvironmentSample.of({"s.temperature":t}),1550e-9) for t in(303.15,323.15)]; o=[x.internal["frequency_offset_hz"] for x in e]; nu=_spectral_grid(e,1550e-9,801)
print("offsets Hz",o,"| |overlap|^2 spectral bins:",abs(np.vdot(*[_source_spectrum(x,nu) for x in e]))**2," wave packets:",abs(overlap(*[_packet(x,0,0,2*math.pi*f) for x,f in zip(e,o)]))**2)
```
- Actual:
```
offsets Hz [0.0, 270455454109.1743] | |overlap|^2 spectral bins: 1.0  wave packets: 0.12305982135120738
```
- Expected: Both representations must see the 270 GHz detuning (overlap² ≈0.12). Spec §7.11/§22.
- Cause and suggested fix: The QD branch shifts the spectrum by `frequency_offset_hz`; the SPDC branch does not. Apply the same shift and enlarge the grid accordingly.

### PHYS-12  脈衝面積為 0 時，量子點 L2 模型除以零

**[EN]** Quantum-dot L2 model crashes when nothing is excited (pulse area 0, or pump drift clipped to 0)
- Severity: Medium
- Location: qcsope/physics/sources/qd_master.py:169-170
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

import math
from qcsope.physics.sources.qd import *
from qcsope.physics.environment import EnvironmentSample
for lev in("L1","L2"):
    for a,f in((0.,1.),(math.pi,0.)):
        try: r=QuantumDotSource("q",lev,{}).properties(params(radiative_lifetime=100e-12,excitation__pulse_area=a,excitation__pulse_fwhm=5e-12),EnvironmentSample.of({"q.pump_power_factor":f})).efficiency
        except Exception as e: r=type(e).__name__+": "+str(e)
        print(lev,"pulse_area",round(a,3),"pump_power_factor",f,"->",r)
```
- Actual:
```
L1 pulse_area 0.0 pump_power_factor 1.0 -> 0.0
L1 pulse_area 3.142 pump_power_factor 0.0 -> 0.0
L2 pulse_area 0.0 pump_power_factor 1.0 -> ZeroDivisionError: float division by zero
L2 pulse_area 3.142 pump_power_factor 0.0 -> ZeroDivisionError: float division by zero
```
- Expected: Efficiency 0, as at L1. 0 is a legal, validated `pulse_area` (off-state / Rabi scan start).
- Cause and suggested fix: Division by n_emit². Return g2=0 and M=1 (or nan) when n_emit is 0. Also reached at run time: with `pump_drift: {std: 0.5}` on p1_small and the QD at L2, all 4 of 200 environment draws clipped to 0 crashed (t9.py).

### PHYS-13  同時給功率與相位目標時，MZI 的 L0 與 L1 相位不同

**[EN]** MZI L0 resolves power + phase target differently from L1
- Severity: Medium
- Location: qcsope/physics/components/mzi.py:181-184 (contrast components/phase_shifter.py:169)
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

from phys_helpers import _mzi_base,MZI_SETTINGS
from qcsope.physics.models import MODEL_REGISTRY
from qcsope.physics.environment import EnvironmentSample
for lev in("L0","L1"):
    p=params(**{k.replace(".","__"):v for k,v in (_mzi_base()|{"internal_phase.target":0.}).items()}); print(lev,"power 5 mW and target 0 rad -> internal phase",float(MODEL_REGISTRY["mzi"]("x",lev,MZI_SETTINGS).phases(p,EnvironmentSample(),925e-9)[0]))
```
- Actual:
```
L0 power 5 mW and target 0 rad -> internal phase 0.0
L1 power 5 mW and target 0 rad -> internal phase 1.6641950273070256
```
- Expected: The same precedence at every level: the heater states that explicit drive power wins, as at L1. Spec §3.
- Cause and suggested fix: The L0 branch drops the heater whenever a target exists. Use one precedence rule.

### PHYS-14  負的相位目標在 L1/L2 被默默夾成 0

**[EN]** Negative phase target is silently clamped to 0 at L1/L2
- Severity: Low
- Location: qcsope/physics/components/phase_shifter.py:187
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

from phys_helpers import _mzi_base,MZI_SETTINGS
from qcsope.physics.models import MODEL_REGISTRY
from qcsope.physics.environment import EnvironmentSample
q={k.replace(".","__"):v for k,v in _mzi_base().items() if not k.endswith("power")}
for lev in("L0","L1","L2"): print(lev,"target -1 rad ->",float(MODEL_REGISTRY["mzi"]("x",lev,MZI_SETTINGS).phases(params(**q,internal_phase__target=-1.),EnvironmentSample(),925e-9)[0]))
```
- Actual:
```
L0 target -1 rad -> -1.0
L1 target -1 rad -> 0.0
L2 target -1 rad -> 0.0
```
- Expected: −1 rad, equivalently 2π−1, or a diagnostic. A 1 rad error should not be silent.
- Cause and suggested fix: `power = max(target/π·Pπ, 0)`. Wrap the target modulo 2π before converting to power.

### PHYS-15  恢復型偵測器 `count_rate` 在零計數率當掉、高計數率算錯

**[EN]** `count_rate` for exponential-recovery detectors: ZeroDivisionError at zero rate and wrong at high rate
- Severity: Low
- Location: qcsope/physics/detectors/dynamics.py:55-70
- Reproduce:
```python
import math,numpy as np
from qcsope.physics.base import DetectorPOVM
from qcsope.physics.detectors.dynamics import count_rate,simulate_poisson_clicks
R=lambda tau:DetectorPOVM(1.,0,0,"d","L2",(),memory="recovery",recovery_time_s=tau,afterpulse_probability=0,afterpulse_time_s=0)
for tau,r in((50e-9,0.),(0.,1e6)):
    try: print(count_rate(R(tau),r))
    except Exception as e: print("tau",tau,"rate",r,type(e).__name__,e)
rng=np.random.default_rng(1)
for r in(1e8,1e10,1e12): T=2e6/r; print("rate %g: count_rate %.4g, Monte Carlo %.4g"%(r,count_rate(R(50e-9),r),len(simulate_poisson_clicks(R(50e-9),r,T,rng))/T))
```
- Actual:
```
tau 5e-08 rate 0.0 ZeroDivisionError float division by zero
tau 0.0 rate 1000000.0 ZeroDivisionError float division by zero
rate 1e+08: count_rate 3.136e+07, Monte Carlo 3.135e+07
rate 1e+10: count_rate 3.227e+08, Monte Carlo 3.532e+08
rate 1e+12: count_rate 1.407e+53, Monte Carlo 3.584e+09
```
- Expected: 0 at zero rate, r at zero reset time; at rτ≫1 the renewal rate tends to √(2r/πτ) (3.57e8 at 1e10). A rate can never exceed the incident rate.
- Cause and suggested fix: 1/r is evaluated unguarded, and the infinite-range quadrature misses the narrow integrand at large rτ. Guard r=0/τ=0 and integrate in units of √(τ/r). The function is public but no engine calls it.

### PHYS-16  空氣濕度沒檢查範圍，帶單位或文字的值被丟掉

**[EN]** Air humidity is not range-checked, and unit or string values are silently dropped
- Severity: Low
- Location: qcsope/physics/env_model.py:122-123
- Reproduce:
```python
import yaml
from qcsope.hardware import load_device
from qcsope.physics.env_model import EnvironmentModel
from qcsope.physics.materials import air_index
D="/home/user/audit/PHYS/devs/"   # scratch copy of devices/photonic
for h in(0.45,45,-3,"45%",{"value":45,"unit":"%"}):
    r=yaml.safe_load(open(D+"b1_polarization.qhdl.yaml")); r["environment"].setdefault("air",{})["humidity"]=h; yaml.safe_dump(r,open(D+"dev_h.qhdl.yaml","w"),sort_keys=False,allow_unicode=True)
    rd=load_device(D+"dev_h.qhdl.yaml").realize(seed=0); print(repr(h),"->",EnvironmentModel.from_device(rd).nominal().scalar("relative_humidity",-1),"diagnostics",[d.code for d in rd.diagnostics])
print("(n-1)e8 at RH 1 and RH 45:",(air_index(633e-9,101325,293.15,450,1.)-1)*1e8,(air_index(633e-9,101325,293.15,450,45.)-1)*1e8)
```
- Actual:
```
0.45 -> 0.45 diagnostics []
45 -> 45.0 diagnostics []
-3 -> -3.0 diagnostics []
'45%' -> -1 diagnostics []
{'value': 45, 'unit': '%'} -> -1 diagnostics []
(n-1)e8 at RH 1 and RH 45: 27094.950964490217 24748.821968301192
```
- Expected: Relative humidity in [0,1] (or % converted), otherwise a diagnostic. Spec §3 validation. (−1 above means "not set".)
- Cause and suggested fix: `isinstance(v, int|float)` passes anything numeric and silently skips the rest. Parse as a quantity and validate the range.

### PHYS-17  通道萃取接受非物理的穿透率、純度與未知控制 key

**[EN]** Extraction accepts unphysical `transmission`, `input_purity` and unknown control keys
- Severity: Low
- Location: qcsope/channels/primitives.py:526-547
- Reproduce:
```python
from qcsope.hardware import load_device
from qcsope.channels.primitives import extract_preparation,extract_instrument
rd=load_device("/home/user/QCSOPE/devices/photonic/p1_primitives.qhdl.yaml",preset="ideal").realize(seed=0)
for t in(2.,-1.,float("nan")): print("transmission",t,"herald_prob",extract_preparation(rd,"bell_pair_heralded",transmission=t,cache_dir=False).herald_prob)
for x in([1.5,1.],[-.5,1.],[1,1,1]):
    try: print("input_purity",x,"tp_error",extract_instrument(rd,"fusion_II",input_purity=x,cache_dir=False).tp_error())
    except Exception as e: print("input_purity",x,type(e).__name__,e)
print("unknown control key accepted, tp_error",extract_instrument(rd,"fusion_II",{"nope.phase":1.0},cache_dir=False).tp_error())
```
- Actual:
```
transmission 2.0 herald_prob 0.125
transmission -1.0 herald_prob 0.0
transmission nan herald_prob 0.125
input_purity [1.5, 1.0] tp_error 2.220446049250313e-16
input_purity [-0.5, 1.0] tp_error 0.4999999999999998
input_purity [1, 1, 1] IndexError list assignment index out of range
unknown control key accepted, tp_error 2.220446049250313e-16
```
- Expected: ValueError for values outside [0,1], wrong lengths, or unknown controls. Spec §9.2 requires a trace-preserving instrument.
- Cause and suggested fix: No input validation in `_simulate`; add it at the public entry points.

### PHYS-18  PBS 消光比 0 dB 被當成無限大

**[EN]** PBS extinction ratio of 0 dB is treated as infinite
- Severity: Low
- Location: qcsope/physics/components/pbs.py:61-62
- Reproduce:
```python
import sys; sys.path.insert(0,'/home/user/QCSOPE/tests/physics')
from phys_helpers import params

from qcsope.physics.models import MODEL_REGISTRY
from qcsope.physics.environment import EnvironmentSample
for er in(0.,.01,20.):
    m=abs(MODEL_REGISTRY["polarizing_beam_splitter"]("x","L1",{}).derive_dynamics(params(extinction_ratio_t=er,extinction_ratio_r=20.),EnvironmentSample(),925e-9).matrix)**2; print("extinction_ratio_t",er,"dB\n",m.round(4))
```
- Actual:
```
extinction_ratio_t 0.0 dB
 [[0.99 0.  ]
 [0.   0.  ]
 [0.01 0.  ]
 [0.   1.  ]]
extinction_ratio_t 0.01 dB
 [[1.     0.    ]
 [0.     0.9977]
 [0.     0.    ]
 [0.     0.0023]]
extinction_ratio_t 20.0 dB
 [[0.9901 0.    ]
 [0.     0.0099]
 [0.0099 0.    ]
 [0.     0.9901]]
```
- Expected: 0 dB should be continuous with 0.01 dB (no polarisation selectivity in that port).
- Cause and suggested fix: `self._opt(...) or math.inf` treats 0.0 as missing. Test `is None`.

### PHYS-19  `extract_instrument_family` 網格值重複時除以零

**[EN]** `extract_instrument_family` with repeated grid values divides by zero
- Severity: Low
- Location: qcsope/channels/primitives.py:1511 (`_grid_weights`), :1614
- Reproduce:
```python
from qcsope.hardware import load_device
from qcsope.channels.primitives import extract_instrument_family
from qcsope.physics.environment import EnvironmentSample
rd=load_device("/home/user/QCSOPE/devices/photonic/p1_primitives.qhdl.yaml",preset="ideal").realize(seed=0)
try: print(extract_instrument_family(rd,"fusion_II",{},{"chip_temperature":[298.,298.]},cache_dir=False).at(EnvironmentSample.of({"chip_temperature":298.})).tp_error())
except Exception as e: print(type(e).__name__,e)
```
- Actual:
```
ZeroDivisionError float division by zero
```
- Expected: The instrument at 298 K, or a clear ValueError when the family is built.
- Cause and suggested fix: Deduplicate/validate the axis (strictly increasing, non-empty).

### PHYS-20  不支援或拼錯的 SPDC 相位匹配類型默默變成 type II

**[EN]** Unsupported SPDC phase-matching type silently becomes type II
- Severity: Low
- Location: qcsope/physics/sources/spdc.py:298
- Reproduce:
```python
from qcsope.physics.sources.spdc import phase_matching
print("BBO type_0 :",phase_matching("bbo","type_0",405e-9,293.15,293.15)); print("BBO type_ii:",phase_matching("bbo","type_ii",405e-9,293.15,293.15)); print("BBO 'typo'  :",phase_matching("bbo","typo",405e-9,293.15,293.15))
```
- Actual:
```
BBO type_0 : (2.662386526720627e-10, 7.659689950656295e-11, 3.725290298461914e-09, 0.7294270106364976)
BBO type_ii: (2.662386526720627e-10, 7.659689950656295e-11, 3.725290298461914e-09, 0.7294270106364976)
BBO 'typo'  : (2.662386526720627e-10, 7.659689950656295e-11, 3.725290298461914e-09, 0.7294270106364976)
```
- Expected: An error: BBO type 0 is not in the model's table (and cannot be birefringently phase matched), and arbitrary strings are not phase-matching types.
- Cause and suggested fix: `table.get(type, table.get('type_ii', …))` falls back without a diagnostic. Raise PhysicsError listing the supported types.

## 硬體描述、單位、前端 QHDL, units, front end

Scripts: `/home/user/audit/HW/*.py`. Run with `bash /home/user/audit/HW/run.sh <script>`. The snippets below assume this preamble
(`repro_common.py`; `doc()` = parsed `p1_single_qubit.qhdl.yaml`, `comp(d,id)` = its component dict, `write(name,d)` = dump to a
scratch file, `diags(p)` = `validate_qhdl` codes without W001, `counts(d)` = H gate, 20000 shots, seed 1, preset `literature_2026`).
Most of HW-02, 03, 04, 11, 13 is reproduced by `bash run.sh repro.py`.

### HW-01  通道快取的 key 沒包含 QHDL 的 `runtime:`，改了泵浦脈衝面積仍拿到舊結果

**[EN]** Channel cache key ignores the QHDL `runtime:` block: editing e.g. the pump pulse area silently returns old results
- Severity: High (wrong results; persists between processes through the default disk cache `~/.qcsope/cache/channels`)
- Location: qcsope/channels/primitives.py:~1002-1012 (`_cache_key`, `"device": rd.hash()`), qcsope/channels/extraction.py:323-341 and :436ff
  (same key), in-memory `_shared` keys in qcsope/compiler/modules.py:583-630, `VirtualBackend.module_instruments` key virtual.py:469
- Reproduce (`h5.py`; end to end `h11.py h|p|q` on p2):
  ```python
  from qcsope.hardware import load_device; from qcsope.channels.primitives import extract_preparation
  p='/home/user/QCSOPE/devices/photonic/p1_primitives.qhdl.yaml'; C='/tmp/fresh_cache'
  A=load_device(p,preset='literature_2026').realize(0)
  B=load_device(p,preset='literature_2026',overrides={'qd_gen.runtime.excitation.pulse_area':{'value':1.5708,'unit':'rad'}}).realize(0)
  print(A.hash()==B.hash())
  print('B no cache', extract_preparation(B,'ghz3_heralded',cache_dir=False).herald_prob)
  print('A', extract_preparation(A,'ghz3_heralded',cache_dir=C).herald_prob)
  print('B after A', extract_preparation(B,'ghz3_heralded',cache_dir=C).herald_prob)
  ```
- Actual: `True` / `B no cache 0.00434` / `A 0.01924` / `B after A 0.01924` (A's result).
  End to end, Bell on `p2_fbqc_small`, T1, three separate processes, `log10_accepted_fraction`:
  pi/2 pulse, empty cache **-7.78**; pi pulse **-4.48**; pi/2 pulse after the pi run with the same cache dir **-4.48** (2000x too high).
- Expected: the pi/2 result whatever was run before (P7 reproducibility; the extraction docstring says the key is "the SHA-256 of all inputs").
- Cause: `Device.hash()` deliberately excludes the runtime layer (tests/hardware/test_ac_01_hash.py `runtime_and_calibration_not_in_hash`), but the
  extractor reads the initial runtime values (`_runtime(rd, control)` starts from `rd.device.runtime_state()`), which never enter the key.
- Fix: leave `hash()` alone; add `rd.device.runtime_state().snapshot()` plus the non-numeric runtime fields (`excitation.scheme`) to every
  disk and in-memory key. The manifest should also record them: two runs with different physics now carry identical device_hash/realized_hash.

### HW-02  `environment` 區塊沒驗證：單位錯、裸數字、拼錯字都被默默丟掉並改變結果

**[EN]** The `environment` block is not validated; wrong units, bare numbers and typos are silently dropped and change the result
- Severity: High (common user mistake, wrong numbers, no diagnostic)
- Location: qcsope/hardware/environment.py:64-70 (`_q` swallows QHDLUnitError), :99-124 (`check_environment` checks only `correlation_time`);
  schema qhdl-0.2.json `"environment": {"type":"object"}`; consumer qcsope/physics/env_model.py:103-125 falls back to `T_REF_K`
- Reproduce: `d=doc(); d['environment']['chip_temperature']=V; print(diags(write('a.qhdl.yaml',d)), counts(d))`
- Actual:
  ```
  298.15 K     [] {'0': 6134, '1': 4802}
  25 degC      [] {'0': 4797, '1': 6143}     <- value ignored, reference temperature used
  bare 298.15  [] {'0': 4797, '1': 6143}
  298.15 m     [] {'0': 4797, '1': 6143}
  ```
  Also accepted with no diagnostic: `chip_temprature: ...` (typo), `cryostat.epsilon: {-1.5 K}` or in metres, chip temperature -5 K, `residual_std`
  negative / in mm / bare number (drift silently switched off or kept), `air.humidity: 45`, `air.pressure: -1 Pa`, `vibration.psd_model: xx`.
- Expected: §6.2 "A dimension mismatch MUST raise QHDLUnitError (QHDL-E010)", §6.6 E006 for non-physical values.
- Fix: validate every environment field in `check_environment` (E010 / E006 / E013 for unknown keys); do not swallow unit errors.

### HW-03  一個光學輸出接到兩個輸入也會被接受，光子被憑空複製

**[EN]** One optical output wired to two inputs is accepted and the photon is duplicated
- Severity: Medium
- Location: qcsope/hardware/qhdl_parser.py `_parse_connections` (~line 455: only `inputs_used` is counted, never outputs)
- Reproduce: one lossy rail feeding mzi_q0.in0, then the same output also wired to in1 (repro.py #03):
  ```python
  d=doc(); r=comp(d,'rail0'); r['fabrication'].pop('loss'); r['design']['loss']={'value':8,'unit':'dB/cm'}
  d['connections']=[c for c in d['connections'] if c['to']!='mzi_q0.in1']
  d['connections'].append({'from':'rail0.out','to':'mzi_q0.in1'}); print(diags(write('b.qhdl.yaml',d)), counts(d))
  ```
- Actual: without the extra line `[]`, 4694 of 20000 detected; with it `[]`, 9346 detected (twice the light from a passive wire). With a low-loss rail
  `validate` still says OK and the run then fails with `PHYS-E004 ... sigma_max = 1.33755 > 1`, which does not name the wiring error.
- Expected: energy conservation; a passive connection cannot copy a mode. E005 covers only the input side in §6.6, so either extend E005 or add a code.
- Fix: count `from` for optical ports and raise an error on the second connection.

### HW-04  製程抽樣不管物理範圍：效率 > 1、負損耗、無限長度

**[EN]** Fabrication sampling ignores the field's physical range: efficiency > 1, negative loss, infinite length
- Severity: Medium
- Location: qcsope/hardware/device.py `_realize`/`_sample` (no check); fieldparse.py `_check_ranges` returns early for distributions although
  `absd(..., phys)` stores a range
- Reproduce: `for c in ('det_r0','det_r1'): comp(d,c)['fabrication']={'system_efficiency':{'distribution':'normal','mean':.95,'sigma':.03}}`, then
  realize seeds 0..39 and run H for 50 shots
- Actual: `validate` clean; max sampled efficiency 1.0489; a run with such a seed ends in a raw numpy traceback
  `ValueError: p < 0, p > 1 or p contains NaNs` (6 of 40 backend seeds, h8.py). `loss: normal mean 0.5 sigma 0.5 dB/cm` gives -14.2 1/m (gain).
  `sigma: .inf` is accepted and gives `rail0.length = -inf`.
- Expected: E006 limits hold for realized instances as well; `with_parameter_sample` already clips to `fs.physical`.
- Fix: clip or redraw to `FieldSpec.physical` of the target parameter in `_realize`; reject non-finite distribution parameters and absolute means outside the range.

### HW-05  `qc.measure(i)` 用 NumPy 整數時，任何執行都會當掉

**[EN]** `qc.measure(i)` with a NumPy integer crashes every run
- Severity: Medium (`for i in np.arange(n)` is a very common pattern)
- Location: qcsope/frontend/circuit.py:~112 — `append` converts qubits with `int(q)` but stores `tuple(clbits)` unconverted
- Reproduce: `qc=QuantumCircuit(1).h(0); [qc.measure(i) for i in np.arange(1)]; VirtualBackend(load_device(P/'p1_single_qubit.qhdl.yaml'),seed=1).run(qc,100)`
- Actual: `TypeError: Object of type int64 is not JSON serializable` from compiler/pir.py:184 (also from `qc.to_ir().dumps()`). Expected: works, as gates with NumPy indices do.
- Fix: `tuple(int(c) for c in clbits)`.

### HW-06  `thermal.crosstalk` 載入時沒檢查，格式錯會直接丟 KeyError/TypeError

**[EN]** `thermal.crosstalk` is not checked at load; malformed entries end in KeyError/TypeError
- Severity: Medium
- Location: qcsope/hardware/thermal.py:88-117 (`r["value"]`, `r["unit"]`, `"uncertainty" in r`); parse_document never calls `parse_crosstalk`
- Reproduce (h2.py, h6.py) and actual:
  - design `thermal: {crosstalk: [{heater: nope.internal_phase, ...}]}` -> `validate` returns `[]`; `realize(0).crosstalk_links()` raises E012. Same for `r_th` in `K` (E010 only later).
  - design `r_th: {nominal: 400, unit: K/W}` (legal quantity spelling, passes the schema) -> `KeyError: 'value'`
  - calibration overlay `r_th: {value: 400}` -> `validate_qhdl` raises `KeyError: 'unit'`; `r_th: 400` -> `TypeError: argument of type 'int' is not iterable`
  - a misspelt shifter (`mzi_q0.extrnal`) and a negative `r_th` are accepted silently.
- Expected: `validate_qhdl` reports it (its docstring: "never raises"; §6.6).
- Fix: parse the block in `parse_document`, use `parse_quantity(r, "K/W")`, check that the shifter exists.

### HW-07  非 UTF-8（cp950、UTF-16）或部分壞檔讓 `validate` 直接噴 traceback

**[EN]** Non-UTF-8 and some malformed files escape as raw tracebacks from `validate_qhdl` / `load_device`
- Severity: Medium (Windows: editors on a Traditional-Chinese system can save as cp950 or UTF-16)
- Location: qcsope/hardware/qhdl_parser.py `_read_yaml` (catches only OSError and YAMLError), `load_overlay` the same, `_merge_include`; units.py `_as_float`
- Reproduce (h6.py, h7.py, h2.py) and actual, all raised from `validate_qhdl`, documented as never raising:
  - file with a Chinese comment saved as cp950, or as UTF-16: `UnicodeDecodeError` without the file name (the CLI prints only `'utf-8' codec can't decode byte 0xb3 in position 2`)
  - unquoted invalid date `2027-13-45`: `ValueError: month must be in 1..12`
  - included file with `components: 5` / `templates: [1]` / `presets: x`: `TypeError` / `TypeError` / `ValueError`
  - quantity with a 400-digit integer: `OverflowError`; unit `nm^-9999`: `OverflowError`
- Expected: QHDL-E011 / E010 diagnostics naming the file.
- Fix: catch `UnicodeDecodeError`, `ValueError`, `RecursionError` in `_read_yaml`; type-check sections before merging; catch OverflowError in units.

### HW-08  YAML 重複的 key 被默默接受，後者蓋掉前者

**[EN]** Duplicate YAML keys are silently accepted (last one wins)
- Severity: Medium (copy-paste mistake)
- Location: qcsope/hardware/yamlio.py
- Reproduce: `safe_load('a: 1\na: 2')` -> `{'a': 2}`; a QHDL file with `system_efficiency: 0.95` followed by `system_efficiency: 0.5` in one block -> `diags == []`, value 0.5.
  A second top-level `environment:` block silently discards the first.
- Expected: YAML 1.2 (required by §6.1) demands unique keys; duplicate ids are already an error (E002).
- Fix: override `construct_mapping` in `_QHDLLoader` to raise on duplicates (allow `<<` merges).

### HW-09  `include` 會丟掉整個區塊，而且後面的檔案不只在 preset 上獲勝

**[EN]** Includes: whole blocks are dropped, and the later include wins for more than presets
- Severity: Medium
- Location: qcsope/hardware/qhdl_parser.py `_merge_include`, `load_document`
- Reproduce (h7.py) and actual:
  - `include: [tmpl.yaml, env1.yaml, env2.yaml]`, env1 = chip 300 K + room 290 K, env2 = chip 310 K -> `{'chip_temperature': 310}`; room temperature is gone, no diagnostic.
  - main file has only `environment: {cryostat: ...}` and an include defines the temperatures -> the temperatures are dropped silently.
  - two includes define template `wg_sin_925` with 0.5 and 5 dB/cm -> 5 dB/cm is used, no diagnostic.
- Expected: §6.1 "relative paths, merged in order (later wins only for presets)"; the function's docstring says "mappings fill gaps".
- Fix: merge mappings key by key; report conflicting duplicates (E002 for templates).

### HW-10  被 include 的檔案裡，overlay 路徑以主檔資料夾為準

**[EN]** Overlay paths in an included file resolve against the main file's folder
- Severity: Low
- Location: qcsope/hardware/qhdl_parser.py `parse_document` (`base_dir / rel`), while `include` itself resolves against the including file
- Reproduce: `sub/part.yaml` with `overlays: {calibration: [s.cal.yaml]}` and `sub/s.cal.yaml` next to it; main file includes `sub/part.yaml` (h7.py)
- Actual: `QHDL-E011 cannot read file: .../inc/s.cal.yaml`. Expected: `.../inc/sub/s.cal.yaml`. Fix: make overlay paths absolute when an include is loaded.

### HW-11  `QuantumCircuit.compose` 保留不存在的 clbit，並丟掉第二個電路的 metadata

**[EN]** `QuantumCircuit.compose` keeps clbits the result does not have, and drops the second circuit's metadata
- Severity: Medium
- Location: qcsope/frontend/circuit.py `compose` (extends `_ops` without checks)
- Reproduce: `m=QuantumCircuit(1,1).compose(QuantumCircuit(1,3).measure(0,2)); print(m.n_clbits, m.ops)`, then run `m`
- Actual: `1 (LogicalOp(name='measure', ..., clbits=(2,)),)`, run -> `IndexError: index 2 is out of bounds for axis 1 with size 1`; `ideal_distribution` -> IndexError. `other.metadata` is lost.
- Expected: result has max(n_clbits), or CIRC-E001.

### HW-12  `range` 沒寫單位時，不同裝置得到相同 hash

**[EN]** Different devices get the same hash when `range` has no unit of its own
- Severity: Low
- Location: qcsope/hardware/canonical.py `_canon_quantity` (`range` inherits the parent's unit in the parser, but the hash scales only `_SCALED_KEYS`)
- Reproduce (h4.py): qd0 `stark_tuning_coefficient: {value: 1, unit: GHz/V, range: {min: 0, max: 30}}` vs `{value: 1000, unit: MHz/V, range: {min: 0, max: 30}}`
- Actual: `hash()` and `design_hash()` equal, parsed ranges 0-30e9 vs 0-30e6. Expected: different hashes (AC-01.3 allows only equivalent spellings to match).
- Fix: canonicalize a unit-less `range` with the parent's unit.

### HW-13  preset 根本載不進來的檔案，`qcsope validate` 仍說 OK

**[EN]** `qcsope validate` says OK for a file whose presets cannot be loaded
- Severity: Low
- Location: qcsope/hardware/device.py `validate_qhdl` (builds with preset=None only)
- Reproduce: `d['presets']['mine']={'rail9.loss':{'value':1,'unit':'dB/cm'}}` -> `diags == []`; `load_device(p, preset='mine')` -> `QHDL-E009 ... matches no component or template`
- Fix: also build every preset in `validate_qhdl` and prefix the location with `presets[...]`.

### HW-14  電路前端接受不合法的 qubit／clbit 編號

**[EN]** Circuit front end accepts invalid indices
- Severity: Low
- Location: qcsope/frontend/circuit.py `barrier`, `append`, `__init__`
- Actual (f1.py): `QuantumCircuit(2).barrier(7)` and `.barrier(-1,-1)` accepted, and such a circuit runs; `h(0.9)` becomes `h` on qubit 0; `QuantumCircuit(1.9)` has 1 qubit;
  `QuantumCircuit(1,-2).n_clbits == -2`; `append('measure',(0,))` and `append('rz_if',(0,),(1.,))` without a clbit accepted, the former ends in `IndexError` in `ideal_distribution`.
- Expected: CIRC-E001 / E002. Fix: `operator.index`, route `barrier` through `append`, check the clbit count per operation.

### HW-15  `from_qasm3`：`//` 註解裡的 `/*` 會默默吃掉後面的閘

**[EN]** `from_qasm3`: a `/*` inside a `//` comment silently deletes gates
- Severity: Low (rare trigger, but the module promises "nothing is guessed or skipped")
- Location: qcsope/frontend/qasm3.py `_statements` (block comments are removed before line comments)
- Reproduce: `from_qasm3('qubit[2] q;\n// see /* note\nx q[0];\n// end */\nh q[1];').ops` -> only `h (1,)`; `x q[0]` is gone. Fix: one scanner for both comment kinds.

### HW-16  `from_qasm3`：壞角度噴原始 Python 錯誤，部分合法寫法被拒

**[EN]** `from_qasm3`: bad angles raise raw Python errors, and valid spellings are refused
- Severity: Low
- Location: qcsope/frontend/qasm3.py `_angle`, `_CALL`, `_CONST`
- Actual (f2.py): `rx(pi/0) q[0];` -> ZeroDivisionError; `rx((-1)**0.5) q[0];` -> TypeError (complex); `rx(9.0**9999) q[0];` -> OverflowError. Expected QASMUnsupported/CircuitError (docstring "Raises").
  `rz(ℇ) q[0];` is refused although `ℇ` is in `_CONST` (`ast` NFKC-normalizes the name to another character); `rx(pi/2)q[0];` (valid QASM, no space) is refused.

### HW-17  manifest 的 `git_commit` 可能是使用者自己的無關 repo

**[EN]** `git_commit` in the manifest can be the user's own repository
- Severity: Low (wrong provenance)
- Location: qcsope/provenance/manifest.py `git_commit`
- Reproduce: copy the package to `foreign/site/qcsope` inside an unrelated git repository (equivalent to a venv inside the user's project) and call `git_commit()`
- Actual: `c433a933...`, the HEAD of the unrelated repository. Expected: `unknown` (docstring: "unknown for an installed wheel without git").
- Fix: accept HEAD only if `git ls-files --error-unmatch` finds the package file in that work tree.

### HW-18  `truncated_normal` 可能回傳範圍外的值

**[EN]** `truncated_normal` can return a value outside its bounds
- Severity: Low (only when the window lies more than about 8 sigma above the mean)
- Location: qcsope/hardware/device.py `_sample`
- Reproduce: `_sample(Distribution('truncated_normal','absolute',mean=0,sigma=1,low=10,high=12),0,0.3)` -> `8.2095`; the mirrored window [-12,-10] gives a correct -10.05
- Fix: use the survival function for the upper tail and clip to [low, high].

### HW-19  `dB / cm`（有空格）被拒，但 `kW / m^2` 可以

**[EN]** `dB / cm` with spaces is rejected while `kW / m^2` works
- Severity: Low
- Location: qcsope/units.py `_parse_unit` (looks up `_SPECIAL` before removing spaces)
- Actual: `parse_quantity({'value':1,'unit':'dB / cm'},'attenuation')` -> E010 "dimension [m^-1·dB], expected [m^-1]". Fix: strip spaces first.

### HW-20  八進位與六十進位數字仍照 YAML 1.1 解讀

**[EN]** Numbers still follow YAML 1.1 for octal and base 60
- Severity: Low
- Location: qcsope/hardware/yamlio.py (only the float rule was replaced)
- Actual: `safe_load('a: 010\nb: 12:30\ng: 0o17')` -> `{'a': 8, 'b': 750, 'g': '0o17'}`; YAML 1.2 (§6.1) gives 10, the string '12:30' and 15. Fix: replace the int resolver too.

### HW-21  沒有時區的時間戳讓 hash 隨電腦時區改變，或丟 TypeError

**[EN]** Time-zone problems with naive timestamps
- Severity: Low
- Location: qcsope/hardware/canonical.py `canonicalize` (`obj.astimezone` treats naive as local; the parser treats naive as UTC); qhdl_parser.py `check_calibration_staleness`
- Actual (h10.py): the same document with a design quantity carrying a naive `calibrated_at` hashes to `402b318f...` with TZ=UTC and `1f9feb53...` with TZ=Asia/Taipei.
  `load_device(p1_small, now=datetime(2027,3,5))` -> `TypeError: can't subtract offset-naive and offset-aware datetimes`.
- Fix: treat naive datetimes as UTC in both places.

### HW-22  空的 overlay 檔被默默忽略

**[EN]** An empty overlay file is ignored without a diagnostic
- Severity: Low
- Location: qcsope/hardware/qhdl_parser.py `parse_document` (`if raw_ov is not None else None` followed by `continue`)
- Actual: a listed 0-byte calibration overlay gives `diags == []`, so the calibration is simply absent. Expected E011, as for any other non-mapping overlay.

## 糾錯、演算法、分析 QEC, algorithms, analysis

Repo main 771d039. All scripts and raw outputs are in `/home/user/audit/QEC/`. Common setup for every snippet:
`. /home/user/venv/bin/activate; export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1`, and `P=/home/user/QCSOPE/devices/photonic/`.

### QEC-01  T3 後端的 `noise_budget` 用預設群組必定失敗

**[EN]** `noise_budget` on a T3 backend always raises with the default groups
- Severity: High
- Location: qcsope/analysis/noise_budget.py:~345 (`ideal_settings`, `fixed_env`), ~560 (`noise_budget`); rejection in qcsope/backends/virtual.py:373
- Reproduce: `t3c.py`
  ```python
  b = VirtualBackend(P+"p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T3", qec=QECOptions(d=2, shots=60))
  noise_budget(b, qc, lambda r: r.probabilities().get("0", 0.), shots=100)      # qc = H H measure
  ```
- Actual: `BackendError [BACK-E003] T3 執行不支援 ExecutionSettings 的 environment（支援：overrides）` (also with preset `ideal`).
  With `groups=["source_multiphoton","detector_efficiency"]` the same call works.
- Expected: spec §17 takes any `VirtualBackend`; `backends/t3.py` docstring says noise-budget idealizations reach the logical error rates.
- Cause / fix: the device has a stochastic environment, so `environment_drift` counts as applicable and `ideal_settings` sets
  `environment=…`, which T3 rejects. Because the all-ideal run includes every group, the whole budget fails. Either support a fixed
  environment in the T3 model derivation (drop `drift_nodes`/`flip_drifts`) or put the group in `excluded` with a reason on T3.

### QEC-02  兩個碼距都零失敗時，`crossing_threshold` 把第一個掃描點當成閾值

**[EN]** `crossing_threshold` reports the first scan point as the threshold when both distances have zero failures there
- Severity: High
- Location: qcsope/qec/experiment.py, `crossing_threshold.cross` (`if diff[0] == 0: return xs[0]`, and `diff[i+1] == 0`)
- Reproduce: `thr.py`
  ```python
  erasure_only_threshold(planar_code_graph, (5, 9), (.05,.1,.2,.3,.4,.5,.6), 400, seed=1)[0]
  crossing_threshold(np.array([.1,.2,.5]), np.array([.01,.2,1.]), np.array([.02,.3,1.]), 1000, 1000)
  ```
- Actual: first call `value=0.05, low=0.05, high=0.05, std_error≈7e-18`; the same scan started at 0.3 gives `0.485 [0.435, 0.571]`.
  Second call (d_large always worse, both curves saturated at 1): `value=0.5`.
- Expected: square-lattice bond percolation 0.5 (spec §14 / C15); second call None. Two equal estimates (0/n vs 0/n, n/n vs n/n) carry
  no information and are not a crossing. Reported with zero uncertainty, so it looks precise.
- Used by `memory_experiment(sweep=…)` (`threshold_estimate`), `erasure_only_threshold`, `qec_threshold_report` (x*).
- Fix: drop points where the difference is zero (or insignificant), require an actual sign change between the remaining neighbours.
  An empty scan also raises `IndexError`; return None or a clear error.

### QEC-03  只有一種延遲線長度時，解碼緩衝損耗默默變成 0

**[EN]** Decoder buffering loss is silently zero on a device with one delay-line length
- Severity: Medium
- Location: qcsope/qec/experiment.py, `device_qec_model` (`alpha = 0.0; if len(lines) >= 2: … if dl > 0`)
- Reproduce: `one.py` — p2_fbqc_small (preset ideal, `bf_d*` SNSPD 0.995 at L1, `dl*` and `dec0` L1), full device vs a copy that keeps
  only `dl_5m` (same fiber, 2 dB/km); decoder clock ×1e-3, d = 3, 400 shots.
- Actual: `all nine lines alpha 0.002 eta_buffer 0.444 pL 0.925` / `dl_5m alpha 0.0 eta_buffer 1.0 pL 0.0175`.
  Giving all nine lines equal length has the same effect (`al.py`).
- Expected: same fiber, same η_buffer = 10^(−αcΔt/(10 n_g)) (spec §14.6).
- Cause / fix: α is inferred only from the ratio of two different lengths; otherwise it stays 0 with no warning. Read the line's
  `loss` + `absorption` when a ratio cannot be formed, or raise.

### QEC-04  不同邏輯模型共用同一個 bundle id 並互相覆寫

**[EN]** Different logical-model runs share one run-bundle id and overwrite each other
- Severity: Medium (provenance records become wrong; returned numbers are right)
- Location: qcsope/logical/model.py, `_save_bundle` (id = hash of manifest), `_bundle`, `_block_bundle`
- Reproduce: `log.py`, `b2.py` (d = 2, 200 shots, `bf_d*` SNSPD efficiency 0.97)
  1. `build_logical_error_model(rd, 2, …, resource="ring6_encoded22", run_dir="runs")`, then the same with `resource="ring6"`.
  2. `logical_model_for(rd, opts)`, then `logical_model_for(rd, opts, overrides={…system_efficiency: 1.0})`.
- Actual:
  1. All five block bundles (idle, h, s, cnot, measure) have equal ids. The first model's CNOT bundle changes from p_L 0.765 to 0.905
     after the second build, while its `derived_from` still cites it.
  2. Also the memory bundle collides: `nominal qec-0c57b59e60180be3 (mean_p_erase 0.1246, p_L 0.45)`,
     `override qec-0c57b59e60180be3 (0.0393, 0.035)`, `nominal bundle now (0.0393, 0.035)`.
     Every T3 `noise_budget` therefore overwrites the nominal bundles.
- Expected: spec §15 `derived_from` = run bundles of the experiments used; §21.1 a bundle reproduces its run.
- Fix: put `resource` in the block manifest and `overrides` (or the instrument hashes) plus a hash of the
  `DeviceQECModel`/`BlockErrorModel` in both manifests.

### QEC-05  `memory_experiment(sweep=…)` 忽略未知參數與解碼器／控制器參數

**[EN]** `memory_experiment(sweep=…)` ignores unknown and decoder/controller parameters without an error
- Severity: Medium
- Location: qcsope/qec/experiment.py, `_sweep_point` (`latency=base.latency`; overrides not validated)
- Reproduce: `sweep.py` (100 shots; the numbers below are from an identical 200-shot run), d = 3, `dec0`, `fpga0` at L1
  ```python
  memory_experiment(rd,3,3,200,model=m,seed=1,sweep={"dec0.clock_frequency":[1e6,250e6]})
  sweep={"fpga0.io_latency":[1e-9,1e-5]} ; sweep={"nosuch.system_efficiency":[.5,.9]} ; sweep={"bf_d0.nosuch":[.5,.9]}
  ```
- Actual: all four give the same mean p_erase: 0.05364 / 0.05366 (the last digit is only the pilot-shot randomness).
  `sweep={"decoder.f_clk_scale":[0.001,1]}` gives 0.6634 / 0.0536, so a slow clock should matter. An empty value list raises `IndexError`.
- Expected: the documented form `{"component.param": [SI values]}` either works or raises; the clock sweep should show the backlog.
- Fix: validate component and parameter against the device; do not restore `base.latency` when the swept component is in the
  feed-forward chain (and apply overrides in `device_feedforward`).

### QEC-06  `noise_budget(method="inclusion")` 選部分群組時回傳的是 ablation 值

**[EN]** `noise_budget(method="inclusion", groups=[subset])` returns ablation values; `ideal` is not ideal
- Severity: Medium
- Location: qcsope/analysis/noise_budget.py, `noise_budget` (`ideal_settings(rd, gs, eb)` and `[h for h in gs if h != g]`)
- Reproduce: `nb.py` (p1_single_qubit, literature_2026, H·H, P(0), exact)
- Actual: all groups: `ideal = 1`, detector_efficiency Δ = +0.05. With `groups=["dark_counts","detector_efficiency"]`: `ideal = 0.571967`,
  detector_efficiency Δ = +0.028486, which is exactly the ablation value.
- Expected: spec §17 inclusion starts from *all ideal* and enables only g (Δ = 0.05 whatever subset is listed); the `ideal` field is
  documented "metric with every group ideal". `fbqc_noise_budget` already does it right ("`groups` only limits which contributions are listed").
- Fix: use every applicable group for `ideal` and the inclusion baseline, as `fbqc_noise_budget` does.

### QEC-07  後端自帶的 `logical_error_model` 在 T3 noise budget 被默默換掉

**[EN]** A backend's own `logical_error_model` is silently replaced in the T3 noise budget
- Severity: Medium
- Location: qcsope/backends/virtual.py:331-376 (`logical_error_model(opts, overrides)`), used by analysis/noise_budget.py
- Reproduce: `t3b.py` — `VirtualBackend(dev, preset=None, tier="T3", logical_error_model=LogicalErrorModel.ideal(3))`, then
  `noise_budget(v, HH, P0, shots=200, groups=["detector_efficiency","dark_counts"])`
- Actual: `full = 1, ideal = 0.995; dark_counts Δ = −0.265 ± 0.036` — making dark counts ideal "loses" 26 %.
- Expected: contributions relative to one model. The full run uses the injected (error-free) model, the ablations a model newly derived from the device.
- Fix: reject overrides when an explicit logical model was supplied (settings are "never dropped silently" elsewhere in the file).

### QEC-08  `shor_factor` 預設參數高估每 shot 成功率（0.689，應為 0.5）

**[EN]** `shor_factor` overstates the per-shot success probability with its default arguments
- Severity: Medium
- Location: qcsope/algorithms/shor.py, `shor_factor` (stop at first success; estimate from the shots taken)
- Reproduce: `bias.py` — ideal logical model, a = 7, default `shots_per_run=1`, 150 seeds
- Actual: mean `p_success_per_shot` = 0.689 ± 0.026; half of the runs report 1.0. No uncertainty is given.
- Expected: 0.5 (spec §16.2). The docstring promises "the true per-shot success probability". The value matches E[1/N] = ln 2 = 0.693 for a
  geometric stopping time, i.e. optional-stopping bias. `p_success_given_accepted` and `p_correct_r_given_accepted` share it.
  With `shots_per_run=200` the estimate is 0.52.
- Fix: exclude the stopping shot ((k−1)/(n−1) type estimator), or estimate from a fixed-size batch, and report an interval.

### QEC-09  未知的 Shor variant 被接受，並建出不同的電路

**[EN]** Unknown Shor variant is accepted and builds a different circuit
- Severity: Low
- Location: qcsope/algorithms/shor.py, `shor_circuit` (`else:` branch treats any other string as textbook)
- Reproduce: `shor_circuit(15, 7, "foo")`
- Actual: 7-qubit circuit `shor15_a7_foo`, metadata `variant: "foo"`; `shor_factor(..., variant="foo")` reports success.
- Expected: `ValueError` ("Raises: … unknown N, a or variant" in the docstring).
- Same class: `build_logical_error_model(distillation="foo")` is accepted and treated as no distillation (`log.py`);
  `grover(2, "11", iterations=-3)` silently runs zero iterations (`alg.py`); an unknown decoder string gives a bare `KeyError`.

### QEC-10  斷層掃描丟掉古典條件，條件閘一律執行

**[EN]** Tomography drops classical conditions, so the gate always acts
- Severity: Low
- Location: qcsope/analysis/tomography.py, `_body` / `_circuit` (`qc.append(op.name, op.qubits, op.params)`; measurements removed)
- Reproduce: `t3.py`
  ```python
  q = QuantumCircuit(1,1)
  with q.if_bit(0, 1): q.x(0)          # c0 = 0, so X must not act
  state_tomography(vb, q).bloch
  ```
- Actual: `[-0.231, -0.231, -0.945]` (state |1>). Expected z ≈ +0.95 (|0>). A circuit with `rz_if` raises a misleading `COMP-E001`.
- Fix: raise a clear error for circuits with conditions or mid-circuit measurement, instead of removing them.

### QEC-11  what-if 中拼錯的元件或參數被默默忽略

**[EN]** Noise-budget what-if scenarios with a misspelt component or parameter are silently ignored
- Severity: Low
- Location: qcsope/analysis/noise_budget.py (`what_if`), `ExecutionSettings.overrides` is not validated
- Reproduce: `proof.py`
- Actual: total 0.54348; `{det: {"system_efficiency": .5}}` → 0.28657, `{"sytem_efficiency": .5}` → 0.54348, `det+"x"` → 0.54348.
- Expected: an error; otherwise the user concludes that the parameter does not matter.
- Fix: validate override ids and parameter names once, where `ExecutionSettings` is applied.

### QEC-12  `Experiment.inject` 不檢查物理範圍

**[EN]** `Experiment.inject` does not check the physical range
- Severity: Low
- Location: qcsope/experiment/core/experiment.py `_apply`/`inject`; `Effect.encode` returns `x` unchecked for identity encodings
- Reproduce: `inj.py` (p1_single_qubit)
- Actual:
  - `inject("*","dark_count",-1e6,"Hz","set")` runs; exact probabilities contain `'invalid': -0.000477`.
  - `inject("*","jitter",-1e-9,"s","set")` runs and lowers acceptance 0.546 → 0.404 (exact result still says 0.5536).
  - `inject("*","source_g2",5,mode="set")` runs.
  - `inject("*","detector_efficiency",.5)` (default mode is *add*, so η > 1), −1 and NaN fail with raw numpy
    `ValueError: p < 0, p > 1 or p contains NaNs`.
- Expected: `ExperimentError EXP-E003` ("unphysical value"), as already done for bandwidth, g2 < 0 and negative temperature.
- Fix: range per effect (efficiency and g2 in [0, 1]-type limits, rates/times/attenuation ≥ 0, finite) checked on the combined value.

### QEC-13  `erase_or_flip` 群組的邊際機率算錯

**[EN]** Marginals (decoder weights, `iid_model`) are wrong for `erase_or_flip` groups
- Severity: Low (no built-in device model uses this effect; it is public API and in spec §14.2)
- Location: qcsope/qec/errors.py, `LatticeErrorModel.marginals` (`q = hit / 2`)
- Reproduce: `thr.py` — ring6 3×3×3 with one group p_event 0.6, p_conditional 0.9, effect `erase_or_flip`
- Actual: `marginals()` p_flip = 0.3007; sampled P(flip | not erased) = 0.3841; `iid_model()` samples 0.3010.
- Expected: equal marginals. The effect erases with hit/2 and flips with hit/2 *exclusively*, so given "not erased" the flip probability is
  (hit/2)/(1 − hit/2). Without the group, or with `erase` groups, marginals and sampling agree.
- Fix: `q = (hit/2) / (1 - hit/2)`.

### QEC-14  `qcsope qec --decoder lookup` 永遠不可能成功

**[EN]** `qcsope qec --decoder lookup` can never succeed
- Severity: Low
- Location: qcsope/cli.py (`--decoder` choices), qcsope/qec/decoders.py `LookupDecoder.max_edges = 16`
- Reproduce: `qcsope qec --device …/p2_fbqc_small.qhdl.yaml --d 2 --rounds 2 --decoder lookup --shots 50 --out cli_lk`
- Actual: `✗ LookupDecoder 只支援 E ≤ 16 / only for tiny graphs (E = 48)`. d = rounds = 2 is the smallest lattice the command allows.
- Expected: spec §14.4 lists lookup "for d = 2 tests"; the smallest FBQC graph already has 48 edges per side.
- Fix: remove the choice from the CLI, or build the table by syndrome (2^8 syndromes at d = 2) instead of by 2^E corrections.

### QEC-15  shots ≤ 0 時丟出無關的 numpy 錯誤

**[EN]** `memory_experiment` / `build_logical_error_model` with shots ≤ 0 fail with an unrelated numpy error
- Severity: Low
- Location: qcsope/qec/experiment.py `_decode_both`
- Reproduce: `memory_experiment(rd, 3, 3, 0)` or `shots=-5`; `build_logical_error_model(rd, 2, None, 0)`
- Actual: `ValueError: need at least one array to concatenate`. A negative decoder clock (`latency=m.latency.scaled_clock(-1)`) is accepted and
  returns a normal-looking result; clock 0 gives `ZeroDivisionError`.
- Expected: a clear argument error (the CLI does check shots).

### QEC-16  `compare_sources` 的泵浦掃描缺文件所寫的 `p_multi`

**[EN]** `compare_sources` pump-sweep points lack the documented `p_multi`
- Severity: Low
- Location: qcsope/analysis/comparison.py, `compare_sources` (`pts.append`), `_source_run`
- Reproduce: `cmp1.py` — `compare_sources({"bell": bell}, qd, spdc, pump_powers_w=[5e-3]).pump_sweep["bell"][0]`
- Actual keys: pump_power_w, mean_pairs, accepted_fraction, success, success_single, multiphoton_effect.
- Expected: `SourceComparison` documents `{pump_power_w, mean_pairs, p_multi, accepted_fraction, …}`. From reading: simply adding `r.p_multi` would be
  wrong too, because `_source_run` computes it without the pump override.

### QEC-17  `fbqc_noise_budget(step=0)` 除以零

**[EN]** `fbqc_noise_budget(method="sensitivity", step=0)` gives a raw ZeroDivisionError
- Severity: Low
- Location: qcsope/analysis/fbqc.py, `fbqc_noise_budget` (`noise_budget` validates `step`, this function does not)
- Reproduce: `cmp2.py` ("fb step0"); actual `ZeroDivisionError: float division by zero`; expected the same `ValueError` as `noise_budget`.

## 外掛與校正 Plug-ins and calibration

Scripts and raw outputs: `/home/user/audit/PLUG/`. Run with `. /home/user/audit/PLUG/env.sh; python <script>` (venv, 1 BLAS thread). Tested at main 771d039.

### PLUG-01  離子阱 MS 閘校正受捨入誤差影響，不同電腦選到不同失諧（Windows nightly 失敗的原因）

**[EN]** Ion MS calibration stops early on round-off, so the CPU/OS decides red or blue detuning (the Windows nightly failure)
- Severity: High
- Location: plugins/qcsope-trapped-ion/src/qcsope_trapped_ion/compiler.py:179 (`least_squares(... xtol=1e-13 ...)`, status never checked) and the tie-break in `candidates` (`round(infidelity, 6) + 1e-9`)
- The failing nightly ran at 5dc2361, which ALREADY contains the tie-break "fix" from f39565d (#71). That fix does not work, and main still has the bug.
- Reproduce: `python noise.py 1e-15 16` (adds 1e-15 absolute noise, i.e. a few ulp, to the propagator, as another BLAS/libm would); `python ms3.py` (optimizer status); `python ms2.py` (forces each side).
- Actual:
  ```
  noise.py, 11 noise seeds finished: seeds 2, 5, 10 choose BLUE, the other 8 red
    seed 2 : red 0.0361289 (stopped early)   blue 0.0359622
    seed 5 : red 0.0359622                   blue 0.0359550 (stopped early)
    seed 10: red 0.0359621                   blue 0.0358740 (stopped early)
  ms3.py seed 2, red:  status 3 `xtol` satisfied, nfev 29, cost 0.0196174798, gradient [-0.0144 -0.0141]   <- not a minimum
         no noise:     status 2 `ftol` satisfied, nfev 23, cost 0.0196174293, gradient ~1e-7
  ms2.py forced red : P00+P11 = 0.98085   (what Linux gets; test passes)
         forced blue: 0.481443 + 0.480995 = 0.962438   (Windows log: 0.4814436 + 0.4809960 = 0.962440; test needs > 0.97)
  ```
- Expected: the same compiled program and physics on every platform (spec P7); the calibration returns a converged minimum.
- Cause, in three layers:
  1. Default finite-difference step (~1.5e-8) plus tolerances of 1e-13 make the Jacobian noise-limited. Round-off of 1e-15 can then end the fit away from the minimum, with infidelity errors of 7e-6 to 1.7e-4. That is far above the ~1e-8 the tie-break assumes, so rounding to 1e-6 does not hide it.
  2. In the known model red and blue are mirror images and tie, so any such error decides the winner.
  3. In the full L2 circuit the sides are NOT equivalent, because the uncompensated light shift (PLUG-05) gives Bell parity 0.981 vs 0.962. The flip becomes a 2 % physics change.
- Confidence: that Windows compiled the blue path is inferred from its probabilities matching blue to 1e-6 and red not at all. The premature stop was reproduced by injected noise, not on Windows. Changing only the OpenBLAS kernel on this Linux box (`core.py`, 6 `OPENBLAS_CORETYPE` values) always gave red.
- Suggested fix: pass `diff_step=1e-6`. Checked in `fixcheck.py`: for noise seeds 2, 5, 10 both sides then give 0.0359622. Also raise if the optimality is not small, and calibrate ONE side and mirror it (δ → −δ) so the tie is exact. The regression test `test_ion_ms_side_does_not_depend_on_rounding` only injects ±1e-8 into the result, so it misses this; inject noise in the propagator instead. Do not loosen the 0.97 threshold.

### PLUG-02  θ > 45° 的 MZI，`mzi_fringe` 寫出錯誤分支的耦合角

**[EN]** `mzi_fringe` writes coupler angles on the wrong branch for every MZI with θ > 45°, up to ~100σ off
- Severity: High
- Location: qcsope/calibration/routines.py `_angles_from_xy` / `_fringe_result`
- Reproduce: `python ang.py`; `python pull.py mzi_fringe 0 60 > p_mzi.txt; python stat.py p_mzi.txt`; `python ang2.py`
- Actual (calibration bench, MockLab, defaults):
  ```
  design theta 0.7851
  4 mzi_a true (a,b)=(0.8363,0.8363) fit a=0.7365±0.0011 b=0.7365±0.0011
  5 mzi_b true (a,b)=(0.8484,0.8484) fit a=0.7208±0.0013 b=0.7208±0.0013
  ang2.py (seed 4 mzi_a): single-rail max |dP| 0.0008; superposition input max |dP| 0.1983 (0.1983 after the best constant phase shift)
  ```
  Over 60 lab seeds × 2 MZIs, coupling_angle_a is more than 4σ from the truth in 46 of 120 fits and more than 10σ in 29 (worst 116σ). All other fringe parameters behave (pull sd 0.83–1.09).
- Expected: §12.5 / AC-07.3, hidden parameters recovered within the quoted σ.
- Cause: X = cos2a·cos2b and Y = sin2a·sin2b are unchanged by (a,b) → (π/2−b, π/2−a), so a single-rail fringe cannot tell the branches apart. The code always returns a+b ≤ π/2 and quotes only the statistical σ. Fabrication puts θ above π/4 about half the time. Single-rail intensities stay right (why Test C passes), but any MZI fed a superposition is mispredicted by up to 0.20 in probability. The existing test compares only X and Y, never the angles.
- Suggested fix: choosing the branch nearest the design is no cure here (design θ = 0.7851 sits on the boundary). Either measure with both inputs / a second MZI, or do not write the angles as resolved: report the ambiguity and widen σ to cover both branches.

### PLUG-03  外掛模擬器忽略真實頻率與編譯頻率的差

**[EN]** Plug-in simulators ignore the detuning caused by a real device frequency differing from the compiled one
- Severity: High (superconducting), Medium (ion)
- Location: qcsope_superconducting/physics.py `hamiltonian_at` (each qubit rotates at its own TRUE idle frequency, the drive has no frequency); qcsope_trapped_ion/physics.py `hamiltonian_at` (`detuning_hz` from the PIR is used as the true sideband detuning)
- Reproduce: `python det.py`; `python qt.py` (independent qutip model)
- Actual:
  ```
  SC : q1 +0 / +20 / +200 MHz: X on q1 gives P(01) = 1.000000000 in every case
       fabricated q0 (23.9 MHz off) and nominal q0 give bit-identical X results
  qutip, drive at the compiled frequency, qubit off by -23.9 MHz: P(1) = 0.6571;  +20 MHz: 0.7314
  ION: trap frequency error    2 kHz    10 kHz   30 kHz
       Bell fidelity, plug-in  0.99999  0.99994  0.99947
       with the detuning shift 0.99804  0.94690  0.61177
  ```
- Expected: "the physics uses the full instance, not the compiler's known model" (simulator docstrings); spec §24.3 rule 3 (a perturbed parameter must change the output). `VirtualBackend` samples these deviations by default (σ = 20 MHz and 2 kHz in the shipped devices). The manifest even lists `superconducting:flux_detuning` as included.
- Note: the SC dialect says pulses are "described in each qubit's idle-frequency frame". That is a convention, but it hides the error. The CZ does react (Bell parity 0.745 at +20 MHz).
- Suggested fix: write the compiler's assumed idle / mode frequencies into the PIR; simulate with H += 2π(f_true − f_assumed)·n, and δ_true = δ − (ν_true − ν_assumed) with the sign following the sideband convention.

### PLUG-04  無法辨識的擬合被當成有效校正（σ = 0 或 68 km）

**[EN]** Unidentifiable fits are returned as valid calibrations: σ = 0, σ = 68 km, or tens of σ wrong
- Severity: Medium
- Location: qcsope/calibration/fitting.py `_finish` (only catches an exactly singular matrix), `CountFit.sigma` (`max(cov, 0)`); routines.py `hom_dip` (no check that a dip was seen)
- Reproduce: `python unit.py`; `python hom2.py`; `python cal2a.py`
- Actual:
  ```
  unit.py, flat data through the HOM-dip model, 200 trials: 6 raised, 194 returned, 4 of them with sigma(u0) = 0 (negative variance)
  hom2.py, hom_dip run alone (dots not yet aligned), 5000 shots, true x0 always within 4 mm:
    seed 5 : fit -0.1151±0.0048 m   pull -24.2
    seed 10: fit  0.0830±0.0044 m   pull  19.0
    seed 19: fit -0.1349±67955 m
  cal2a.py, mzi_fringe points=3: mzi_a offset -0.54±1.9e+05 rad;  mzi_b offset 0.558099±0, power_per_pi 0.00815774±0
  ```
  All are written as overlay entries (e.g. `path_h1.length`) with no error or warning.
- Expected: CAL-E001, whose own text is "singular Fisher matrix (unidentifiable parameters)"; uncertainties that mean something (§6.3 rule 3).
- Cause: `np.linalg.inv` succeeds on numerically singular matrices and can return negative variances, which are clipped to 0.
- Suggested fix: scale J, reject on condition number or any non-positive variance; in `hom_dip` / `source_tuning` require a significant visibility and a minimum inside the scan before writing entries.

### PLUG-05  離子 L2 光頻移說有補償，其實沒有（每個 MS 閘 3.6 %）

**[EN]** Ion L2 light shift is documented as compensated by the compiler, but is not: 3.6 % known-model error per MS gate
- Severity: Medium
- Location: qcsope_trapped_ion/specs.py (comment above `NOISE_GROUPS`), compiler.py `calibrate_ms` (fits only δ and τ), `candidates` (carrier pulses)
- Reproduce: `python ion2.py`
- Actual: `l2`: `COMP-W070 ... MS residual infidelity 3.60e-02`. The `ideal` and `literature_2026` presets give no warning. My qutip model agrees with the plug-in to 6e-8, so the simulation is right and the compiler is what falls short.
- Expected: specs.py: "the light shift is compensated by the compiler's known model". On that ground it has no noise-budget group, so the budget never names the largest error in the L2 MS gate.
- Suggested fix: compensate the known shift (a laser-frequency offset field in `raman_pulse` / `ms_gate`), or correct the comment and add a noise group. Compensation should also remove the red/blue asymmetry behind PLUG-01.

### PLUG-06  Stark 係數為負時 `source_tuning` 當掉

**[EN]** `source_tuning` crashes when the Stark coefficient is negative
- Severity: Medium
- Location: qcsope/calibration/routines.py `source_tuning` (`w0 = 1/(2π τ k0)` used for the bounds)
- Reproduce: first case of `python cal2a.py` (both dots at −20 GHz/V; the device loads without error)
- Actual: `ValueError Each lower bound must be strictly less than each upper bound.`
- Expected: a fit with negative k, or a CAL-E00x error. The sign depends on the dot and field direction.
- Suggested fix: use |k0| for the width and scan, restore the sign in `k_fit` and the offset.

### PLUG-07  CZ 相位錯 1.5 rad 的外掛仍通過一致性測試

**[EN]** Conformance suite passes a plug-in whose CZ has a 1.5 rad phase error
- Severity: Medium
- Location: qcsope/testing/plugin_suite.py `_bell_quality` and the `ideal` check
- Reproduce: `python suite.py` (adds 1.5 rad to the tunable qubit's CZ phase)
- Actual: `plugin suite for superconducting: PASS`, all 8 checks; the same plug-in gives P(00) = 0.0050 for H·CZ·CZ·H, where ideal is 1.
- Expected: check 6 of the suite's docstring: "under `ideal` the Bell result is the ideal Bell state". Only Z-basis parity is measured, so a phase error or a classical mixture passes.
- Also: checks that never ran are listed as passed (`suite.py`, wrong architecture: ✓ probabilities, ✓ ideal, ✓ imperfect).
- Suggested fix: add an X-basis Bell circuit and a few interference circuits; report unrun checks as skipped.

### PLUG-08  `energy_relaxation` 群組把 T1 衰減變成額外去相位，貢獻可為負

**[EN]** `superconducting:energy_relaxation` budget group turns T1 decay into extra dephasing; its contribution can be negative
- Severity: Medium
- Location: qcsope_superconducting/specs.py `NOISE_GROUPS`; models.py `Transmon.rates`
- Reproduce: `python nb2.py` (H, six CZ, H on q1; ablation, exact)
- Actual: `energy_relaxation: -4.77e-05`, `pure_dephasing: 2.97e-03`: removing T1 decay makes the result worse.
- Cause: T1 → ∞ at fixed T2 raises Γφ = 1/T2 − 1/(2T1) from 1/67 µs to 1/40 µs on q0. For a Bell circuit the gain is 3.33e-3 instead of 3.76e-3 at fixed Tφ (`nb.py`).
- Note: spec §5.5 literally gives "sets the transmon T1 to infinity" as the example, so the fix needs a spec decision: hold Tφ fixed when T1 is idealized.

### PLUG-09  T2 > 2·T1 被接受並默默改掉

**[EN]** Unphysical T2 > 2·T1 is accepted and silently replaced
- Severity: Low
- Location: qcsope_superconducting/models.py `Transmon.rates` (`max(..., 0.0)`)
- Reproduce: `python t2.py`
- Actual: `T1=50us, T2=120 us: diags []; T2 actually simulated = 100.0 us`
- Expected: a diagnostic, or an error.

### PLUG-10  外掛 override 接受未知參數、NaN、負時間

**[EN]** Plug-in overrides accept unknown parameter names, NaN and negative times
- Severity: Low
- Location: qcsope/physics/models.py `component_params`; the plug-ins' `rates` / `dephasing_rate`
- Reproduce: `python edge.py`
- Actual (both plug-ins): `{'no_such_param': 1.0}` changes nothing and raises nothing; `t2 = NaN` and `t2 = -1e-6` run with no error; `t2 = 0` gives a bare `ZeroDivisionError`.
- Expected: BACK-E003 or similar. Spec §5.5 mandates it for unknown components and says overrides must not be silently dropped.

### PLUG-11  `max_coupling: 0` 除以零

**[EN]** `max_coupling: 0` gives a bare ZeroDivisionError at compile time
- Severity: Low
- Location: qcsope_superconducting/compiler.py `calibrate_cz` (`u0 = 1/(2√2 g_max area)`)
- Reproduce: `python t2.py` → `{'c01.max_coupling': 0 MHz} EXC ZeroDivisionError float division by zero`
- Expected: COMP-E020. The field's allowed range includes 0.

### PLUG-12  `thermal_crosstalk` 校正把加熱器推過宣告的範圍

**[EN]** `thermal_crosstalk` drives heaters beyond the design's declared range
- Severity: Low
- Location: routines.py `thermal_crosstalk` (`3.0*ppi_a`, `2.6*ppi_b`; `mzi_fringe` does clip to `range`)
- Reproduce: first case of `python cal2b.py` (range max 20 mW)
- Actual: `mzi_a.internal_phase.power: (0.0, 0.0236)` with a 20 mW limit. `mzi_fringe` stops at 0.02 on the same limit.
- Expected: clip to the range. MockLab accepts it; from reading `integration/drivers/safety.py`, a real lab's guard should refuse the write (HW-E001) and abort the routine (not run).

### PLUG-13  `LiteratureDatum.deviation()` 對數量級資料除以零

**[EN]** `LiteratureDatum.deviation()` divides by zero for order-of-magnitude data
- Severity: Low
- Location: qcsope/calibration/literature.py `bound` / `deviation`
- Reproduce: `python misc.py` → ZeroDivisionError for Fowler2012 C16, Liyanage2023 helios_latency_per_round, Prevedel2007 C17_delay_fibre
- Expected: a defined result or a clear error for text tolerances (`order`). No caller in `qcsope/` hits it today.

### PLUG-14  nightly 從未上傳任何 run bundle

**[EN]** Nightly never uploads any run bundle
- Severity: Low
- Location: .github/workflows/nightly.yml (`path: runs/`)
- Actual (/tmp/nightly.log, windows job): `No files were found with the provided path: runs/. No artifacts will be uploaded.` The tests I found that write a `runs` folder put it under `tmp_path`; `if-no-files-found: ignore` hides it.
- Expected: spec §24.4: nightly "uploads run bundles as artifacts".

## 真實硬體整合 Real-hardware integration

Scripts: `/home/user/audit/INT/t*.py`; captured output of the last run in `/home/user/audit/INT/out/`. Preamble for everything below:
```bash
cd /home/user/audit/INT; . ./env.sh        # venv, scratch QCSOPE_HOME and QCSOPE_DATAPACKS, R=/home/user/QCSOPE/devices/photonic
D=$R/p1_lab_bench.qhdl.yaml
```
In Python snippets, `from t1 import *` gives `pack(name, doc=…, part=…, files=…)` (writes a small user pack to the scratch folder; default binding
`type:snspd -> Acme:D1@A`), `run(*cli_args, env=pack)` (calls `qcsope.cli.main`) and the malformed `CASES`; `from t8lib import *` gives
`asm(yaml_text, device)` (assembles with that text as the pack's assembly file). The repository was not modified.
`cli.main` (cli.py:482-490) catches only `QCSOPEError` and `ValueError`; that is why other exceptions below reach the user as raw tracebacks.

## High

### INT-01  校正時儀器一次回答太慢，加熱器會一直開著，使用者也不知道

**[EN]** One late instrument answer during a calibration leaves the heater on, and the user is not told
- Severity: High (hardware left energised, documented guarantee broken)
- Location: qcsope/integration/drivers/transport.py:106-118 (`_timeout` closes the socket, nothing reopens it); qcsope/calibration/calset.py:181-187 (`suppress(QCSOPEError)` around `session.restore()`)
- Reproduce: `python t4.py` — all instruments are real TCP servers on 127.0.0.1; the heater server drops its 30th `POW?` answer (timeout 0.4 s) during `run_calibration(..., ['mzi_fringe'])`.
- Actual:
  ```
  == heater loses 1 answer -> HardwareError [HW-E003] tcp://127.0.0.1:37279: no answer to 'SOUR2:POW?' in 0.4 s
    notes None
    heater power left on the instrument (W): {'mzi_a.internal_phase': 0.00716} | heater connections made 1
    user tries set 0 -> [HW-E003] write failed ([Errno 9] Bad file descriptor)
  ```
- Expected: docs/hardware.md §3 "Touched controls are restored if anything fails". The instrument was healthy and reachable. (A lost *tagger* answer restores correctly.)
- Cause: the timeout closes the connection to avoid reading a stale answer, so the restore write goes to a closed socket; that second error is suppressed.
- Fix: reopen the connection on the next write (at least for restore). If restore still fails, attach the controls that were not restored to the original error (`add_note`/message).

### INT-02  `restore()` 遇到第一個失敗就停，其他正常儀器仍通電

**[EN]** `LabSession.restore()` stops at the first control that fails; healthy instruments stay energised
- Severity: High
- Location: qcsope/calibration/session.py:206-213
- Reproduce: `python t5.py` (heater, EO and Stark controls touched; heater server then stops answering; `restore()`).
- Actual: `restore: HardwareError HW-E003` / `EO still at 1.5 V; Stark still at 0.7 V`
- Expected: every other control returns to its initial value (docs/hardware.md §3).
- Cause: plain loop without per-control error handling. Fix: try each control, collect the failures, raise one error naming them, clear only those restored. Independent of INT-01.

### INT-03  安全檔裡對不到任何通道的限制被默默忽略

**[EN]** Safety-file limits whose key matches nothing are silently ignored, so an intended tighter limit has no effect
- Severity: High (safety limits)
- Location: qcsope/integration/drivers/safety.py:74 (`from_device`) and :152 (`load_safety_file`)
- Reproduce: last block of `python t3.py`. Safety file:
  ```yaml
  safety_schema: "1.0"
  limits:
    "type:mzi.power": {min: 0, max: 0.001, unit: mW}
    "type:mzi.control.internal_phase.power": {min: 0, max: 0.001, unit: mW}
    "mzi_typo.internal_phase.power": {min: 0, max: 0.001, unit: mW}
    "mzi_*.internal_phase.power": {min: 0, max: 0.001, unit: mW}
  ```
  then `SafetyLimits.from_device(load_device(D), load_safety_file('s.yaml')).limits['mzi_a.internal_phase.power']`
- Actual: `Limit(lo=0.0, hi=0.06, …)`, i.e. still 60 mW, no error or warning. The second line only creates unused entries `mzi_a.control.internal_phase.power`.
- Expected: an error (as for other malformed safety entries), or at least a warning in `data check`, `lab check` and `--dry-run`.
- Fix: compare the file's keys with the device's writable channels and refuse/report the unmatched ones.

### INT-04  匯出的 GDS 把不同波導疊在一起，LVS／DRC 卻說沒問題

**[EN]** The generated GDS lays separate waveguides exactly on top of each other; LVS and DRC report it clean
- Severity: High (the exported chip is wrong for p1_primitives and p2_fbqc_small)
- Location: qcsope/integration/layout_io.py:605 (`_route`, buses share the port's y), :800 (`check_design_rules`, no spacing/overlap check between routes)
- Reproduce: `python t7.py; python t10.py; python t6.py` (t7 intersects the drawn polygons with gdstk, independent of the router)
- Actual:
  ```
  p1_primitives  route[0] be_ac.out0->be_m1.in0 / route[29] bb_u.out0->bb_m1.in1 : same line, centre distance 0.000 um over 180.0 um
  p2_fbqc_small  route[32] gb_p0.out0->gb_s0.in0 / route[61] fz_bs2.out1->io     : same line, centre distance 0.000 um over 240.0 um
  p1_primitives.qhdl.yaml 57 52 lvs 0 drc 0      p2_fbqc_small.qhdl.yaml 67 58 lvs 0 drc 0
  ```
  11 long overlaps in p1_primitives, 4 in p2_fbqc_small; the other 6 devices with a chip have only 90-degree crossings.
- Expected: spec 21 / AC-17.6: the exported layout implements the QHDL connections, and the checks detect shorts.
- Fix: give every horizontal and vertical run its own lane; in the checks, report any overlap (or gap below `min_gap`) between shapes of different nets that is not a crossing.

### INT-05  波導或加熱器被切斷、刪除、縮放時，LVS 回報 0 個問題

**[EN]** LVS reports 0 findings when component waveguides or heaters are cut, deleted or scaled
- Severity: High (AC-17.6: must detect deliberately broken connections)
- Location: qcsope/integration/layout_io.py:625 (`_read_component`), :686 (`_measure`), :722 (`check_layout_vs_qhdl`)
- Reproduce: `python t6.py` — edits the exported p1_lab_bench GDS, imports it, runs LVS and DRC.
- Actual: `[wg_cut_in_two] 0 findings`, `[wg_empty] 0`, `[dc_one_rail_gone] 0`, `[mzi_no_waveguides] 0`, `[mzi_no_heaters] 0`, `[eo_no_waveguide] 0`, `[dc_magnified_2x] 0`.
  (Broken *routes between* components, stray waveguides and changed gaps are detected.)
- Expected: a finding in each case.
- Cause: when the shapes do not fit the expected pattern `_measure` returns `{}`, and LVS compares only what was measured; a reference's magnification is ignored.
- Fix: a component of a drawable type whose geometry cannot be measured is itself a finding; check that ports are joined by continuous core shapes; apply or refuse magnification.

### INT-06  `calibrate --save-data` 寫進既有資料夾時，量完才失敗並丟掉全部資料

**[EN]** `calibrate --save-data` into an existing folder fails only after the whole measurement and discards everything
- Severity: High (loss of measured lab data)
- Location: qcsope/cli_hardware.py:265
- Reproduce (run twice; the second time with another `--out`):
  `qcsope calibrate --device $D --save-data cal/run1 --shots 1000 --out cal/b1` then `… --save-data cal/run1 … --out cal/b2`
- Actual: the second run measures for 11 s, then `✗ [HW-E008] cal/run1：已有資料集，不覆寫`, rc=1; neither `cal/b2` nor any new data exists.
- Expected: refuse before touching an instrument, or keep the results (save elsewhere and still write the bundle).
- Fix: check the target before measuring; write the calibration bundle independently of the dataset.

### INT-07  驅動程式把 numpy 數值送成 `np.float64(0.0005)`

**[EN]** Drivers send numpy values as `np.float64(0.0005)`
- Severity: Medium
- Location: qcsope/integration/drivers/reference.py:118, 135, 143, 182, 190 (`{watts!r}` etc.); the Guard passes the value through
- Reproduce: `python t3.py`: `lab.drivers.heater.set_power('mzi_a.internal_phase', np.linspace(0,1e-3,3)[1])`
- Actual: `[HW-E003] … instrument error -200,"could not convert string to float: 'np.float64(0.0005)'" (SOUR2:POW np.float64(0.0005))`; the same value as a Python float works.
- Expected: a scan written with numpy works; on a real instrument this text is a malformed command.
- Fix: `float(value)` in the Guard and in the drivers.

### INT-08  `typ` 是文字時被丟掉改用 min/max，還附錯誤說明

**[EN]** A `typ` that is text ("0.92" quoted, "0,92", "<100") is dropped and min/max used, with the false note "no typ in the datasheet"
- Severity: Medium (wrong simulated performance)
- Location: qcsope/integration/profiles.py:191 (`spec_points`); qcsope/integration/importers.py:27 (`import_csv` keeps the text)
- Reproduce: `python t2.py`; part with `system_efficiency: {typ: "0.92", min: 0.5}`, or a CSV with `"0,92"` (Excel with a decimal comma)
- Actual: device simulated with efficiency **0.5**, warning `no typ in the datasheet, min used`; CSV with min 0.88 gives 0.88; `dark_count_rate` typ `<100`, max 300 accepted. `data check` rc 0 and does not mention it.
- Expected: HW-E005/HW-E006 naming the field.
- Fix: `spec_points` must refuse a typ/min/max that is present but not a number.

### INT-09  `data check` 放行其實載不進來或數值不可能的資料包

**[EN]** `data check` accepts packs that then fail on every device load, or that hold impossible values
- Severity: Medium
- Location: qcsope/integration/readiness.py:154 (`check_pack`); qcsope/integration/catalog.py:333 (`int(v)`)
- Reproduce: `python t1.py; python t12.py` (`[case] check rc … bom/load rc …`)
- Actual: check rc=0 but every load fails for `spec_point: typical`, unknown `operating_point`, `system_efficiency: 92`, negative dark count or reset time, infinite reset time, PDK cell loss in `nm` or negative, variation in `dB`, negative layer thickness. Accepted all the way: design rule `min_gap: -1 nm`; `pnr_levels: 15.7` (truncated to 15).
- Expected: docs/hardware.md and the pack README present `data check` as the format/unit check before `data use`.
- Fix: resolve each binding and PDK cell/variation against its type's schema in `check_pack`.

### INT-10  資料包檔案的常見錯誤噴 traceback，或不寫檔名

**[EN]** Ordinary mistakes in pack files give raw Python tracebacks, or errors without a file name
- Severity: Medium
- Location: readiness.py:64-213; catalog.py / profiles.py part parsing; pdk.py loader; assembly.py:277-330; drivers/safety.py:164 and drivers/lab.py:175 (`read_text`)
- Reproduce: `python t1.py; python t12.py`
- Actual (from `data check`):
  | mistake | result |
  |---|---|
  | `"type:snspd": "Acme:D1@A"`; `pdk: file.yaml`; `devices`, `shapes`, `reference`, `alias` or `operating_points` as a list; PDK `design_rules` as a list | AttributeError traceback |
  | `mechanical.cavity` without unit | KeyError('unit') (also in `assemble`) |
  | PDK layer without `name` / corner without `value` / corner as text | KeyError('name') / KeyError('value') / TypeError |
  | syntax error in the assembly YAML | yaml ParserError traceback |
  | `interfaces` or `mechanical` as text | `✗ dictionary update sequence element #0 has length 1; 2 is required` (no file) |
  | safety.yaml or lab.yaml saved in cp950 (Windows default in Taiwan) | `✗ 'utf-8' codec can't decode byte 0xa6 in position 2` (no file) |
- Expected: HW-E005/E006/E007/E010 with file and field, as for all other malformed entries.
- Fix: type-check mappings when loading; wrap YAMLError/UnicodeDecodeError with the file name.

### INT-11  組裝檔「只寫要改的 key」在區塊內不成立

**[EN]** Assembly file: "write only the keys that change" does not work inside a block
- Severity: Medium
- Location: qcsope/integration/assembly.py:277 (`_settings` replaces whole top-level keys), :299 (`check_assembly_file`)
- Reproduce: `python t2.py` (cases asm_partial, asm_pkg_partial)
- Actual: `rack: {units: 24}` -> `data check`: HW-E007 "missing … 'size'", `assemble`: raw `KeyError('size')`. `chip_package: {size: …}` -> `data check` **rc 0**, `assemble`: raw `KeyError('cavity')`.
- Expected: datapacks/README.md:23 "write only the keys that change".
- Fix: merge mappings recursively with the defaults, then validate the merged result.

### INT-12  針對特定裝置的綁定蓋不過通用的 `*`

**[EN]** A binding for a specific device does not override a general `*` glob
- Severity: Medium (silently the wrong part)
- Location: qcsope/integration/datapack.py:104 (`binding_for`, first match wins), :463 (`device_entry`)
- Reproduce: `python t2.py`: `"*": {"det_*": D1 (0.92)}` and `qcsope_p1_lab_bench: {"det_a*": D2 (0.5)}`
- Actual: `det_a0 eff = 0.92`
- Expected: 0.5; the docstring says more specific patterns win.
- Fix: search the specific device's bindings before those of `*`.

### INT-13  `data use` 存的選擇與所在資料夾有關，換資料夾就載不進裝置

**[EN]** `data use` stores a choice that depends on the current folder; elsewhere every device load fails
- Severity: Medium
- Location: qcsope/integration/datapack.py:335 (`activate`)
- Reproduce: `(cd a; qcsope data init my_lab; qcsope data use my_lab); (cd b; qcsope bom --device $D)`; also with `data use ./datapacks/my_lab`
- Actual: the state file contains just `my_lab`; in `b`: `✗ [HW-E010] my_lab: data pack not found (available: ['public', 'standin'])`.
- Expected: the user-wide selection works from any folder.
- Fix: store the resolved absolute path for packs that are not built in.

### INT-14  組裝檔裡的固定位置對某些物件默默無效

**[EN]** Fixed positions in the assembly file are silently ignored for some kinds of body
- Severity: Medium
- Location: qcsope/integration/assembly.py:473 (`_fixed_floor`), :653 (`_fill`), :788 (`_place_racks`), :900 (`_table`)
- Reproduce: `python t8.py; python t16.py`
- Actual: `chip_drawer: {position: …}` stays at `[0.0, -0.2, 1.178]`, fixed=False; `det_a0: {position: …}` and `cryo0: {rack: 1, u: 3}` ignored; `pbs0: {position: …, yaw: 45}` keeps yaw 0.0; all without a message. `chip_drawer: {rack: 0, u: 3}` -> raw `IndexError`.
- Expected: spec 12.6.8: user-fixed places are kept; one that cannot be used must be reported (unknown names already are).
- Fix: refuse `position` for rack/cryostat contents and `rack/u` for floor bodies; apply yaw to optics; validate `rack >= 1`.

### INT-15  `twin fit` 接受無法決定參數的資料，還說模型適當

**[EN]** `twin fit` accepts data that cannot determine the parameters, and reports the model as adequate
- Severity: Medium
- Location: qcsope/integration/twin.py:112, 170, 290-340
- Reproduce: `python t11.py` (needs `cal/run1` from INT-06), cases "no clicks at all" and "two points only"
- Actual: every scan without a single click -> exit 0, `✓ … 0.0000`, `mzi_b.internal_phase.offset = -2.10 ± 18 rad`, `power_per_pi 0.009 ± 0.039 W`; two points per scan -> ± 3.2e6 rad and ± 2.5e4 W, exit 0, no warning. The overlay is written in both cases.
- Expected: refusal or warning (no counts, fewer points than parameters, sigma larger than the period/value); such parameters not written.

### INT-16  `loop run` 把不同晶片的校正歷史混在一起

**[EN]** `loop run` mixes calibration histories of different chips
- Severity: Medium (state leaks between chips; invented drift)
- Location: qcsope/cli_hardware.py:365 (`runs/loops/<device id>`, `--instance` not used); qcsope/integration/history.py and drift.py:129 never compare instances
- Reproduce: in an empty folder, with `t_chipB` = stand-in lab with `seed=9` (another virtual chip):
  ```bash
  qcsope loop run --device $D --auto --shots 5000 --max-loops 1 --instance chipA --tvd 0.02
  QCSOPE_DATAPACK=t_chipB qcsope loop run --device $D --auto --shots 5000 --max-loops 1 --instance chipB --tvd 0.02
  ```
- Actual: the second chip becomes version 2 of the same history (`0001` instance_id chipA, `0002` chipB). The difference between the chips is fitted as drift: `det_a1.system_efficiency` rate 0.0018/s, significant=True, and the tool demands recalibration at the very second the calibration finished (`next calibration: 2026-12-24T09:10:49Z — mzi_a.internal_phase.offset drift reaches its tolerance`).
- Expected: one history per chip, or refusal when instance/source differs. The same path is also used for simulated and real labs (by reading; not run).
- Fix: put the instance in the default path and store/verify instance and source in the history.

### INT-17  `parts --where` 用一般文字或未知規格時，默默找不到

**[EN]** `parts --where` with an ordinary text value or an unknown spec silently finds nothing
- Severity: Medium
- Location: qcsope/cli_hardware.py:114 (`_WHERE`), :117 (`parse_where`)
- Reproduce: `qcsope parts snspd --where "manufacturer=QCSOPE-StandIn"`; `--where "part_number=SNSPD-FIBER"`; `--where "nosuchspec>=1"`
- Actual: `0 個零件 / part(s)`, rc 0, each time; `--where "manufacturer=QCSOPE*"` finds 1.
- Expected: the first two find the part; an unknown spec name is an error.
- Cause: the value group `[A-Za-z_*]+` stops at `-`, digits or `.`, and the rest is taken as a unit.

### INT-18  `import_json` 遇到 BOM 或壞 JSON 噴原始錯誤

**[EN]** `import_json`: a BOM or invalid JSON raises a raw JSONDecodeError
- Severity: Medium
- Location: qcsope/integration/importers.py:70; qcsope/integration/catalog.py:399
- Reproduce: `python t2.py` ("json bom", "json bad", "json empty"), i.e. `PartCatalog().load('b.json')`
- Actual: `JSONDecodeError: Unexpected UTF-8 BOM (decode using utf-8-sig): line 1 column 1 (char 0)`
- Expected: BOM accepted as for CSV; bad JSON gives HW-E006 with the file name. Fix: read with `utf-8-sig`; catch `JSONDecodeError`.

### INT-19  「採用繪製值」不會採用 MZI 耦合器尺寸

**[EN]** "Adopt drawn values" does not adopt MZI coupler dimensions, although the LVS hint says so
- Severity: Medium
- Location: qcsope/integration/layout_io.py:133-140 (`design_overrides` skips names containing ".")
- Reproduce: `python t6.py`, last case (one coupler rail moved by 50 nm)
- Actual: LVS: `mzi_a.coupler_a.gap is drawn as 0.3500 µm; the QHDL says 0.3000 µm`; `design_overrides()` for the MZI contains only `arm_length`; after loading with these overrides the same two findings remain. Overriding `mzi_a.design.coupler_a.gap` by hand is refused with QHDL-E011 because the couplers are template references.
- Expected: the values are adopted, or the hint/command says which findings cannot be adopted.

### INT-20  `QCSOPE_DATAPACK` 仍優先時，`data use` 照樣回報成功

**[EN]** `data use X` reports success while `QCSOPE_DATAPACK` still wins
- Severity: Low
- Location: qcsope/integration/datapack.py:318-335; cli_hardware.py `_cmd_data`
- Reproduce: `QCSOPE_DATAPACK=public qcsope data use standin; QCSOPE_DATAPACK=public qcsope data status`
- Actual: `✓ active data pack: standin`, then `active data pack: public（QCSOPE_DATAPACK）`. Expected: a warning in `data use`.

### INT-21  `data init standin` 會遮蔽內建資料包

**[EN]** `data init standin` shadows the built-in stand-in pack
- Severity: Low
- Location: qcsope/integration/readiness.py:342 (`init_pack`); datapack.py:211 (`discover`)
- Reproduce: in an empty folder: `qcsope data init standin; qcsope data use standin; qcsope assemble --device $D`
- Actual: `active data pack: standin (真實資料 real)`, then `✗ [HW-E007] no mechanical shape for component type qd_single_photon_source`. The documented way back (`data use standin`) no longer works in that folder.
- Expected: built-in names refused.

### INT-22  一個壞資料包讓 `data list` 全部失敗

**[EN]** One broken pack folder makes `data list` fail for all packs
- Severity: Low
- Location: qcsope/cli_hardware.py `_cmd_data` (list)
- Reproduce: `qcsope data init ok_pack; mkdir -p datapacks/broken; echo 'x: [' > datapacks/broken/datapack.yaml; qcsope data list`
- Actual: rc 1, ends in the YAML error. Expected: the broken pack marked, the others listed.

### INT-23  輸出資料夾不存在時 `assemble --out`、`layout --adopt` 當掉

**[EN]** `assemble --out` and `layout --adopt` crash when the folder does not exist
- Severity: Low
- Location: qcsope/cli_hardware.py:212, 235
- Reproduce: `qcsope assemble --device $D --out new/x.json`
- Actual: `FileNotFoundError: [Errno 2] No such file or directory: 'new/x.json'` (traceback). `bom --out` creates the folder (line 165).

### INT-24  `support:` 項目互撞、`per`/`every` 被忽略、`every: 0` 當掉

**[EN]** Assembly `support:` entries: two `per: rack` items collide; `per`/`every` ignored on the floor; `every: 0` crashes
- Severity: Low
- Location: qcsope/integration/assembly.py:760-767, 796-808, 877
- Reproduce: `python t8.py`
- Actual: `support:ups:1 and support:pdu:1 overlap by 44.0 mm` (both placed automatically at U1); a floor item `per: [mzi], every: 1` gives 1 body for 2 MZIs; `every: 0` -> `ZeroDivisionError`.
- Expected: free rack units used one after another; 2 bodies; HW-E006/E007.

### INT-25  自動放置的低溫恆溫器疊到使用者固定的壓縮機上

**[EN]** The automatic cryostat is placed onto a compressor the user fixed
- Severity: Low (reported as a conflict, but the tool caused it)
- Location: qcsope/integration/assembly.py:473-500 (fixed supports are placed after the automatic bodies)
- Reproduce: `python t16.py`, last line
- Actual: `cryo0 and support:compressor:1 overlap by 505.0 mm`. Expected (spec 12.6.8): automatically placed bodies move around fixed ones. Fix: place all fixed bodies first.

### INT-26  Excel 空白列讓整個 CSV 被拒；重複列默默取最後值

**[EN]** CSV import: an empty Excel row rejects the file; duplicate rows silently use the last value
- Severity: Low
- Location: qcsope/integration/importers.py:27-68; metrology reader in qcsope/integration/dataset.py
- Reproduce: `python t2.py` ("blankrow", "dup"), `python t11.py` ("metro dup")
- Actual: a trailing `,,,,,,,,,,` -> `[HW-E006] missing manufacturer`; `system_efficiency` twice (0.92, then 0.2) -> 0.2 without a message; duplicate `dc_e1.measured_gap` in the metrology file accepted, rc 0 (duplicate scans are refused).
- Expected: empty rows skipped; duplicates refused.

### INT-27  資料包 `parts/` 裡的 CSV/JSON 被默默忽略

**[EN]** CSV/JSON part files in a pack's `parts/` folder are silently ignored
- Severity: Low
- Location: qcsope/integration/datapack.py (pack catalog loads only the YAML part files); readiness.py:154
- Reproduce: `python t1.py csv_part`
- Actual: `data check` rc 0, no mention of `parts/more.csv`; its part does not exist. The importers work only through `PartCatalog.load(path)`. Expected: imported, or a warning.

### INT-28  沒有時區的校正時間戳讓漂移排程當掉

**[EN]** A calibration timestamp without time zone is accepted, then crashes drift scheduling
- Severity: Low
- Location: qcsope/integration/drift.py:149 (`_stamps`); overlay loader
- Reproduce: `python t9.py`, last line (one overlay entry `calibrated_at: '2026-12-01'`, another with `Z`); `python t11.py` shows `load_overlay` accepts it
- Actual: `TypeError: can't compare offset-naive and offset-aware datetimes`. Expected: refused at load, or treated as UTC.

### INT-29  歷史缺 overlay 檔時丟出錯誤的錯誤碼

**[EN]** History with a missing overlay file raises QHDL-E011 instead of the history error HW-E008
- Severity: Low
- Location: qcsope/integration/history.py:162-190 (`_read` catches only KeyError/TypeError/ValueError)
- Reproduce: `python t9.py` ("missing overlay file")
- Actual: `QHDLValidationError [QHDL-E011] cannot read overlay: … 'hist/0002/overlay_0.yaml'`; code that handles damaged history by HW-E008 misses it.

### INT-30  產生的資料包 README 第 6 步把 twin 寫到資料包外

**[EN]** Following step 6 of the generated pack README puts the twin outside the pack
- Severity: Low (documentation command fails)
- Location: README template written by qcsope/integration/readiness.py:342 (`init_pack`), step 6: `--out my_lab/twins/chip_0001`
- Reproduce: `qcsope data init my_lab`; steps 5-6 as printed, from the same folder; then set `twin: twins/chip_0001`; `qcsope data check my_lab`
- Actual: the file goes to `./my_lab/twins/…`; `✗ [HW-E010] my_lab/datapack.yaml: 'twins/chip_0001' not found (paths must stay inside the pack)`.
- Expected: `datapacks/my_lab/twins/chip_0001`, as in docs/hardware.md.

## 指令列、儀表板、文件 CLI, dashboard, docs

All runs used a scratch copy of a502c08 (`git archive`, /home/user/audit/UI/c2) with a private HOME; the repo itself was not touched.
Paths below are relative to the repo. `P=devices/photonic`. Helper scripts and logs: /home/user/audit/UI/.

### UI-01  用 wheel 安裝後什麼都跑不了（沒打包 `devices/`、`data/`）

**[EN]** An installed (non-editable) wheel cannot run anything: `devices/`, presets and `data/` are not packaged
- Severity: High
- Location: pyproject.toml:88-93; users: qcsope/physics/literature.py:48-49, qcsope/experiment/presets.py:49, qcsope/calibration/literature.py:25, qcsope/dashboard/server.py:45
- Reproduce: install the built wheel in a clean venv (UI/wv), then from another folder
  `qcsope run h.qasm --device <copy>/p1_single_qubit.qhdl.yaml --shots 100 --out runs/h` ; `qcsope dashboard --demo`
- Actual: `run` ends in a traceback `FileNotFoundError: .../site-packages/devices/photonic/presets/literature_2026.yaml` even though the device file was given; `dashboard --demo` ends with QHDL-E011 for `site-packages/devices/photonic/p1_single_qubit.qhdl.yaml`; the Experiments knobs fail the same way for `p1_small`. Working: `--version`, `data list|use`, `parts`, `lab drivers`, static files, both data packs.
- Expected: `run` with an explicit device works from a wheel. The project does ship a wheel layout on purpose (the static files are force-included for it).
- Cause / fix: files located with `parents[2]`, i.e. the repo root. Force-include `devices/` and `data/` (e.g. as `qcsope/_data/...`) and resolve them through one helper with the repo as fallback. The sdist `include` list lacks them too. Add a CI job that installs the wheel and runs one circuit.
- Note: the wheel tested was built from 771d039; pyproject.toml and these paths are the same at a502c08.

### UI-02  `runs/` 裡一個壞的 `manifest.json` 讓整個儀表板停擺

**[EN]** One unreadable `manifest.json` in `runs/` stops the whole dashboard; a dataset from `calibrate --save-data runs/x` is enough
- Severity: High
- Location: qcsope/dashboard/api.py:44 (`list_runs`), qcsope/dashboard/bundle.py `read_json`, qcsope/cli.py `_dashboard_report`
- Reproduce: `qcsope calibrate --device $P/p1_lab_bench.qhdl.yaml --save-data runs/data1 --out runs/cal1` then `qcsope dashboard --runs runs`
- Actual: `✗ .../runs/data1/manifest.json 缺少 schema 欄位 / has no schema field` and the program exits. If the bad folder appears while the server runs, `GET /api/runs` is 500 and every page fails. Same for an empty, truncated or BOM-prefixed manifest (UI/badtest.py). `qcsope dashboard` also dies on a run being written at that moment, since `_write` is not atomic.
- Expected: the other runs stay usable; the bad folder is skipped or listed with its error, as `DeviceStore` already does for devices.
- Fix: catch (ValueError, OSError) per folder in `list_runs`, report the error in /api/status; write bundle JSON through a temp file + replace.

### UI-03  切換資料包後，實驗旋鈕與預設實驗仍用第一個資料包

**[EN]** After a data-pack switch the experiment knobs and presets keep using the pack that was active first
- Severity: High
- Location: qcsope/experiment/presets.py:118, 413, 426, 502 (`@cache` on loaded devices)
- Reproduce: `python packcache.py public standin public` vs `python packcache.py standin public` (UI/packcache.py: `activate(p, persist=False); _knob("cryo_epsilon", 4.0)`)
- Actual: started with public: `public M=0.93994`, `standin M=0.93994`, `public M=0.93994`; started with standin: `standin M=0.81532`, `public M=0.81532`. In the browser: menu to public, back to standin, move the ε slider to 5 K: the badge says "替代資料 stand-in" but the card shows M = 0.9399 (public value; stand-in is ~0.80).
- Expected: "after a switch every device `load_device` loads uses it" (README; spec §12.6.7).
- Fix: key the caches on `active_pack().sha256` (as `DeviceStore` does), or drop them.

### UI-04  照 docs/hardware.md 操作會建出錯的 twin（預設 preset 不一致）

**[EN]** docs/hardware.md as written builds a wrong twin: `twin fit` uses another default preset than `calibrate`
- Severity: High
- Location: qcsope/cli_hardware.py:421 and 455 (`--preset` default `none`) against qcsope/cli.py:543 (default `literature_2026`)
- Reproduce (built-in stand-in pack, steps 3 and 4 of docs/hardware.md):
  `qcsope calibrate --device $P/p1_lab_bench.qhdl.yaml --save-data data/run1 --instance chip_0042 --out runs/cal1`
  `qcsope twin fit --device $P/p1_lab_bench.qhdl.yaml --data data/run1 --out tw; echo $?`
- Actual: exit code 1, "⚠ the model may be missing physics: thermal_crosstalk:…" with discrepancies 0.3415 and 0.1702 (threshold 0.03); the twin's `mzi_a.internal_phase.offset` is −0.5480 while the calibration of the same data wrote −0.7144 (MockLab truth −0.7118); mzi_b +0.6138 against +0.4474 (truth +0.4467), about 47σ off.
- Expected: same device, same data, same model. With `twin fit … --preset literature_2026`: exit 0, discrepancies 0.0179 and 0.0136.
- Cause / fix: one shared default for every `--device` command. Also store the preset in the dataset manifest and refuse or warn when it differs. `lab`, `loop`, `assemble`, `bom`, `layout` share the odd default.

### UI-05  QEC 頁的解碼延遲顯示錯誤（MWPM 小了 16000 倍）

**[EN]** QEC page shows a wrong decoder latency: ×16 000 too small for MWPM, about ×2 too large for union-find
- Severity: High
- Location: qcsope/dashboard/reports.py:117-118 (`qec_doc`); shown as "平均解碼延遲 mean decode latency" and "per-layer decode latency"
- Reproduce: `qcsope qec --device $P/p2_fbqc_small.qhdl.yaml --preset ideal --d 5 --rounds 5 --shots 300 --decoder mwpm --out runs/q_mwpm` (and `uf`); compare mean of `latency_s` with `result.decoder_latency.t_decode_mean_s` in the same qec.json
- Actual: mwpm: page 27.9 ns, engine 4.54e-4 s (and `backlog_ok` false on the same page); uf: page 22.4 ns, engine 11.4 ns.
- Cause / fix: the page always uses the device's union-find timing (the engine uses `decoder.hardware_latency_model().on_hardware(...)`), and passes cluster/work totals of the whole block where the model wants values per layer (the engine divides by `rounds`). Use the engine's latency model and its per-layer values (queueing also missing).

### UI-06  任何網頁都能改變儀表板狀態（CSRF、DNS rebinding）

**[EN]** Any web page can change the dashboard's state (CSRF); Host is not checked (DNS rebinding)
- Severity: Medium
- Location: qcsope/dashboard/server.py `create_app` (`use_pack`, `submit`)
- Reproduce: UI/br6.py: Chromium opens a page on http://localhost:8999 which does `fetch('http://127.0.0.1:8912/api/datapacks',{method:'POST',mode:'no-cors',body:'{"use":"public"}'})`
- Actual: `before standin` → `after cross-origin POST public`; the choice is saved, so later CLI runs use it as well. `POST /api/experiments` accepts jobs the same way. A GET with `Host: evil.example:8912` returns the run list (200).
- Expected: bound to 127.0.0.1 only (spec §20.2) is meant to keep it local; a visited site must not switch the data source of the simulations.
- Fix: `TrustedHostMiddleware(["127.0.0.1","localhost"])`, require `Content-Type: application/json` on POST and reject a foreign `Origin`.

### UI-07  run bundle 裡的文字會被當成腳本執行

**[EN]** Script injection from bundle contents
- Severity: Medium
- Location: web/core.js:56-60 (`cards` inserts values unescaped); web/run.js:27 (`box.innerHTML = ir.pattern_svg`); callers in app.js renderResults / renderFailures, pages2.js renderQEC / renderCalibration / renderTwin
- Reproduce: bundles in UI/xss with `<img src=x onerror=…>` in the fields, UI/br2.py in Chromium
- Actual: script ran from results.json `n_shots`, `success_keys`, `model_uncertainty.metric`, manifest `sampling`, `twin_level`, `instance_id`, `device_id`, calibration `routines`, qec `resource`, failure_rates `multiplexing`, and `pattern_svg`. Run id, run name, device file name and component ids are escaped correctly.
- Impact: only for bundles received from someone else (bundles are made to be passed on), but the script can then use the whole local API.
- Fix: escape inside `cards()` (and drop the callers' `esc`), show the SVG through `<img src="data:image/svg+xml…">`; a Content-Security-Policy header as second line.

### UI-08  `qcsope run` 的 bundle 缺儀表板需要的檔案，Run 頁因此說錯話

**[EN]** `qcsope run` bundles lack what the dashboard needs; the Run page then says something false
- Severity: Medium
- Location: qcsope/cli.py:271 (`write_run_bundle` without `program`, `ideal`, `failure_rates`)
- Reproduce: README command `qcsope run bell.py --device $P/p2_fbqc_small.qhdl.yaml --multiplexing 64 --shots 1000 --out runs/bell`, open the dashboard
- Actual: no `ir.json`, `results.json` has `ideal: null`, no `failure_rates.json`. Run page of this MBQC run: "此程式沒有 MBQC 圖樣（單 qubit 或 postselected 路線）/ no MBQC pattern for this route"; Results titled "vs 理想 · vs ideal" without ideal bars or TVD; Failures page empty.
- Expected: spec §20.2 pages Run (pattern, fusion network), Results (counts vs ideal), Failure rates.
- Fix: pass the compiled program, `ideal_distribution(qc.to_ir())` for small circuits and `fbqc_failure_rates` for FBQC. The README snippet with `fbqc_report` + `write_run_bundle` misses `program=` and `failure_rates=` too. Say "not stored in this bundle" when `ir.json` is missing and the tier is T1.

### UI-09  校正頁拿有效參數去比不同定義的「真值」，正確的校正顯示 z = 1500

**[EN]** Calibration page compares effective parameters with a different "truth": |z| = 1500 for a correct calibration
- Severity: Medium
- Location: qcsope/dashboard/reports.py:211-223 (`calibration_report`)
- Reproduce: `qcsope calibrate --device $P/p1_lab_bench.qhdl.yaml --mocklab --lab-seed 4 --out runs/ml4` (same on p1_calibration_bench), read calibration.json
- Actual: `eo_e.offset` after −1.2694, truth +1.4497, z = −1523; `det_a0.system_efficiency` 0.8066 against 0.8808, z = −48.9 (det_a1 −60, det_b0 −55, det_b1 −51); `path_h1.length` z = −10.2. The page shows max |z| = 1523 and the error of these detectors after calibration as a failure.
- Expected: these entries are by design effective values (routines.py: end-to-end efficiency is folded into the detector; tests/calibration/test_ac_07_3_routines.py: "identifiable only as effective combinations" and compares them accordingly).
- Fix: compute the truth of the same effective quantity, or leave truth and z empty for those paths with a note. Also: the table drops the `unit` that each entry has, and the thermal cross-talk R_th results are not listed at all.

### UI-10  在 Device 頁切換資料包後頁面壞掉

**[EN]** Switching the data pack on the Device page breaks the page until a reload
- Severity: Medium
- Location: web/pages2.js:36 (`if (!sel.options.length)`: the option list is built once), :57
- Reproduce: UI/br4.py: `/?run=h-p1#device`, choose `public` in the data menu
- Actual: status "錯誤 / error: Cannot read properties of null (reading 'auto_layout')", console 404 for the old hash. When it does not fail (device whose hash is unchanged), 24 of 28 options are still old hashes, and choosing one fails the same way.
- Fix: rebuild the options at each render and re-select by file + preset, as `renderMachine` does; handle a null layout.

### UI-11  前一個 run 的 what-if 結果出現在新選的 run 底下

**[EN]** A what-if result of the previous run appears on the run selected now
- Severity: Medium
- Location: web/run.js:97-113 (looks up `#whatif-result` again after the job is done)
- Reproduce: UI/br3.py: Noise page of h-p1, move detector efficiency to 0.6, select run bell-p2 right away
- Actual: under bell-p2 (metric P(11)) the cards read "P(1) 基準 baseline 0.2879, P(1) @ detector_efficiency = 0.600 → 0.1822": values of h-p1.
- Fix: keep the element from before the await and write only if it is still in the document; same for two quick slider moves.

### UI-12  對理想（L0）元件提供沒有作用的 what-if 滑桿

**[EN]** What-if sliders are offered for ideal (L0) components, where they do nothing
- Severity: Medium
- Location: qcsope/analysis/what_if.py `bundle_knobs` / `_targets`
- Reproduce: `bundle_what_if("runs/bell-p2", {"detector_efficiency": v})` on the demo run for v = 0.5, 0.8, 0.9, 1.0
- Actual: always baseline = what-if = 0.29379, Δ = 0.0000 ± 0.0483; all 40 detectors and the source are at L0. The slider shows 0.950 although the simulated detector is ideal. On a `literature_2026` run it works (0.95 → 0.7: 1.65e-5 → 6.4e-7).
- Fix: offer only targets whose fidelity level uses the parameter, or say "ideal (L0): no effect".

### UI-13  程式庫寫出的 T2 bundle 沒有 QEC 頁，並顯示「shots undefined」

**[EN]** T2 bundles written by the library (`run_dir="runs"`, README T3 example) have no QEC page and show "shots undefined"
- Severity: Medium
- Location: qcsope/logical/model.py:479-499 writes `qec/<name>.json` (the §21.1 layout); qcsope/dashboard/bundle.py `BUNDLE_FILES` reads only `qec.json`; web/app.js `renderResults`
- Reproduce: README "Algorithms with QEC (T3)" snippet (`QECOptions(..., run_dir="runs")`), then the dashboard on `runs`
- Actual: runs `qec-<hash>` are listed; `GET …/qec` 404 and the QEC page says "no QEC data"; the Results page shows accepted_fraction "—", shots "undefined" and two empty charts, though results.json holds p_logical 0.008 for 2000 shots.
- Fix: read `qec/*.json` of these bundles (p_L, distance, output errors) and treat a results.json without counts as "no counts".

### UI-14  不合法請求或壞檔讓 API 回 HTTP 500

**[EN]** API: HTTP 500 for malformed requests and damaged bundle files
- Severity: Low
- Location: qcsope/dashboard/server.py:240; qcsope/dashboard/jobs.py `_work`; api.py `document`, `events`, `shot`, `_provenance`; server.py `what_if_knobs`
- Reproduce: UI/api.py, UI/badtest.py
- Actual: 500 for `POST /api/datapacks {"use":[1]}` (unhashable); `POST /api/experiments` with `value` null / "abc" / [1], `kwargs` as list or text, slider value null, `shots` "x" / Infinity; GET of a truncated results.json, provenance.jsonl, events or decoded npz, `what_if` with an invalid circuit.json or device file. A symlinked run folder is listed by /api/runs, but each of its documents is 404.
- Expected: 4xx with a message, as the other bad requests give.
- Fix: catch (TypeError, ValueError, OverflowError) around `_work` → JobError; map unreadable files to 422.

### UI-15  沒有外形的裝置，Machine 頁按鈕無效且不說明原因

**[EN]** Machine page: dead controls and no reason for devices without shapes
- Severity: Low
- Location: web/machine.js (`showMachine` returns before resetting the handlers), web/core.js `getJSON`
- Reproduce: Machine page, choose `ion_minimal` or `sc_minimal`, press "整機 all" or a check box
- Actual: only "/api/devices/sha256:…/assembly: HTTP 422" is shown, not the server's text (HW-E007, no mechanical shape for component type trapped_ion); the previous device's log stays; the buttons throw "Cannot read properties of null (reading 'look')" / "(reading 'solo')". `postJSON` and `getJSON` drop the `detail` for every other error too.
- Fix: include `detail` in the thrown error; clear log/info and disable the toolbar when `view` is null.

### UI-16  README 硬體段落照順序執行會失敗

**[EN]** README hardware block fails when run in order
- Severity: Low
- Location: README.md, "真實零件與一鍵切換 · Real parts and the one-step switch"
- Reproduce: run the block line by line
- Actual: after line 1 (`data use public`), line 4 `calibrate … --dry-run` → `✗ [HW-E010] data pack 'public' has no drivers entry`, exit 1; `assemble` → 2 conflicts HW-E007 (fibre 762 mm and 1662 mm short), exit 1. Both succeed with `standin`. `loop run` needs drivers as well.
- Fix: put `qcsope data use standin` before those lines or move `data use public` to the end.

### UI-17  `budget --metric` 接受不可能出現的字串並存下全零結果

**[EN]** `budget --metric` accepts a string that cannot occur and saves an all-zero budget
- Severity: Low
- Location: qcsope/cli.py `_cmd_budget`
- Reproduce: `qcsope budget runs/h --metric zz`
- Actual: exit 0, every contribution `+0 ± 0`, and noise_budget.json is overwritten. The job API's `metric_key: "zz"` behaves the same.
- Fix: require 0/1 characters and the length of the result's keys.

### UI-18  `loop run --max-loops 0` 噴 IndexError

**[EN]** `loop run --max-loops 0` ends in IndexError
- Severity: Low
- Location: qcsope/cli_hardware.py:416
- Reproduce: `qcsope loop run --device $P/p1_single_qubit.qhdl.yaml --auto --history lp --max-loops 0`
- Actual: traceback `IndexError: list index out of range`. Fix: require ≥ 1 in the parser.

### UI-19  電路檔無法 import 同資料夾的模組

**[EN]** Circuit files cannot import a module next to them
- Severity: Low
- Location: qcsope/cli.py:181 (`runpy.run_path`)
- Reproduce: `helper.py` beside `withhelper.py` (`from helper import QuantumCircuit`), `qcsope run withhelper.py …`
- Actual: `ModuleNotFoundError: No module named 'helper'`, even when run from that folder; `python withhelper.py` works.
- Fix: put the file's folder on `sys.path` during `run_path`.

### UI-20  從 stdin 讀腳本且自動多工時可能永不結束

**[EN]** Script read from stdin with automatic workers never ends
- Severity: Low
- Location: qcsope/backends/executor.py `spawn_safe`
- Reproduce: `python - < UI/st.py` in a folder with `devices/` (T0 run on p1_postselected_cz_spdc; `workers="auto"` is the default)
- Actual: every worker process dies with `FileNotFoundError: …/<stdin>` and is replaced at once: 1650 such tracebacks in 60 s, so no result can ever arrive. Seen by chance first with a `bundle_what_if` call from a heredoc (hung for over 2 min); that one is intermittent, because workers start only when the first batch takes ≥ 2 s (a repeat finished in 8 s). Run as a file, st.py stays serial and has no crash (it is slow: not finished after 300 s). `sys.argv[0]` is "-", which is not a file, so `spawn_safe` treats it as interactive.
- Fix: return False when `__main__.__file__` is set but does not exist.

### UI-21  Windows 上把範例輸出重導到檔案會當掉

**[EN]** Examples and a tool crash when their output is redirected on Windows
- Severity: Low
- Location: examples/02, 03, 06, 07, 09; tools/lint_shared_interfaces.py
- Reproduce (simulated on Linux): `PYTHONIOENCODING=cp950 python examples/02_polarization_qubit.py` ; `PYTHONIOENCODING=cp1252 python examples/03_hom_interference.py`
- Actual: cp950 (Traditional Chinese Windows): 02 fails with UnicodeEncodeError on '²'; cp1252: 03, 06, 07, 09 and the lint tool fail. The CLI itself is protected by `_safe_stdout`.
- Fix: the same `reconfigure(errors="replace")` in `_common.py` and the tools.

### UI-22  p_L 對 p 圖默默丟掉零失敗的點

**[EN]** p_L vs p chart silently drops points with zero failures
- Severity: Low
- Location: web/pages2.js `renderQEC`
- Reproduce: demo run qec-p2, QEC page
- Actual: the legend lists d = 5 but nothing is drawn (p_L = 0 on a log axis), so the page never shows the d = 3 / d = 5 comparison it is for; a CLI `qec` run has no curve at all and shows empty axes without a message.
- Fix: draw zero-failure points as upper limits (the interval is in the data) and show a note when `curve` is empty.

### UI-23  低亮度預告光源的精確機率略過了決定結果的多光子組態

**[EN]** Exact probabilities of dim heralded sources skip the source configurations that decide the result
- Severity: Medium
- Location: qcsope/backends/executor.py `batch_physics` (the engine's fixed `w_min` = 1e-7), qcsope/backends/virtual.py `exact`, qcsope/analysis/comparison.py `compare_sources`
- Reproduce: `compare_sources({"bell": bell}, qd, spdc, pump_powers_w=[5e-5, 2e-4, 1e-3, 2e-3, 5e-3, 2e-2])` on p1_postselected_cz and p1_postselected_cz_spdc, preset `literature_2026`
- Actual: the multi-photon effect is −0.0085 at 5 mW but −3e-9 at 2 and 1 mW. At 0.2 mW the single-pair configurations are skipped as well: acceptance 4.5e-22 and P(success | accepted) = 0.5000. Configurations below 1e-7 per trigger are skipped, but the results are conditioned on accepted shots, which are only about μ² of the triggers.
- Expected: effect ∝ μ and acceptance ∝ μ². After the fix: −0.00345 at 2 mW, −0.00174 at 1 mW, −0.00035 at 0.2 mW, acceptance 3.2e-9 at 0.2 mW. Results at 5 mW and above do not change.
- Fix: `VirtualBackend.exact` lowers `w_min` until the skipped weight is at most 1e-3 of the acceptance; `w_min` is a field of `ExecutionSettings` (the default of spec §8.1 stays).

### UI-24  不存在的 `fusion_kind` 噴原始 KeyError

**[EN]** An unknown `fusion_kind` raises a bare KeyError
- Severity: Low
- Location: qcsope/compiler/modules.py `fusion`, `fusion_at`, `fusion_family`; analytic_cost.py
- Reproduce: `device_qec_model(rd, fusion_kind="bogus")` or `QECOptions(fusion_kind="bogus")` at T3
- Actual: `KeyError: 'bogus'`. Fix: a ValueError that lists the fusion modules of the device.

### UI-25  接受 ≤ 0 的 `synthesis_epsilon`

**[EN]** A `synthesis_epsilon` ≤ 0 is accepted
- Severity: Low
- Location: qcsope/logical/model.py `build_logical_error_model`; lowering.py `op_cost` treats ε ≤ 0 as the ideal model
- Reproduce: `build_logical_error_model(rd, 2, shots=5, synthesis_epsilon=-1e-3)`, then a circuit with `rz(0.3)`
- Actual: the rotation has no T gates, no error and takes no time. Compiling to Clifford+T already refuses such values.
- Fix: require 0 < ε < 1; `LogicalErrorModel.ideal` keeps its exact rotations.

### UI-26  儀表板的 job 從不刪除

**[EN]** Dashboard jobs are never removed
- Severity: Low
- Location: qcsope/dashboard/jobs.py `JobManager`
- Actual: every slider move and preset run stays in memory, with its result, until the server stops. Fix: keep the last 200 finished jobs.

## 未確認 · Unconfirmed（先查證再修 check before fixing）

### 編譯器 Compiler

- `CompiledProgram.with_setting` and `PhysicalIR.with_setting` drop `plan` and `layout` respectively. `lab.py` refuses an FBQC PIR without `layout`; reading only, no run made.
- `route="mbqc"` or `"direct"` together with `entangling_route="postselected_cz"` compiles post-selected without a note (observed); which option should win is not specified.
- `solve_multiplexing` prints "the device allows at most M = 0" when the program total exceeds the generator count (reading only).

### 引擎、後端、結果 Engines, backends, results

- Running the bare FBQC PIR (`v.run(prog.physical_ir, 300)`) returns empty counts with all 300 shots `aborted_herald` and no warning, while the program itself gives counts. Observed; whether a bare FBQC PIR is meant to be runnable was not established.
- Weighted bootstrap (`Result._bootstrap`) rounds v·n_eff: with synthetic weights P(0)=0.6, `fidelity_to({"0":1}).value` = 0.6667. On real runs (n_eff 64) the difference was 1e-6.
- Passing `settings` without `env_batches` appears to use 16 rather than the backend's own `env_batches`; may be intended.
- By reading only: `AssemblyStep` weight 1−(1−q·w)^R is nonlinear in w, hence possibly biased if w varies between paths; two overlays with the same file name would overwrite each other in a bundle; T3 holds shots × 2^n complex numbers without batching (12 qubits, 1e5 shots ≈ 6.5 GB); `Job.id` comes from `id(result)` and can repeat.
- Hand-edited job.json is accepted: shots 20→4 with 8 done returns 8 shots; chunk_shots 4→5 returns 18 of 20. Observed, but needs manual editing.

### 物理與通道 Physics and channels

- Fibre delay line (and wave plates) at L2 take `chip_temperature`, not `air_temperature`, when the device defines a chip temperature: 10 m fibre at 925 nm, air +1 K leaves the phase at -1.8618 rad, chip +1 K changes it to 0.2284 rad (u.py). physics/base.py documents this fallback, so it may be intended; spec §7.16 describes chip temperature as shared by on-chip parts. Shipped fibres run at L1, which is unaffected.
- `target` plus a calibrated `offset` gives target+offset at L1/L2 (offset not compensated for a direct phase target). Possibly intended; the calibration routine itself handles offsets correctly.
- Type-0/type-I degenerate SPDC: group-index mismatch vanishes to first order, so the JSA is limited only by the box and K depends on the box size (|f| at the edge = 1.0). Limitation of first-order dispersion; no warning is given.
- QD L2 at pure dephasing 1e12 /s: M = 0.0103 against 0.0050 at L1 (time-grid resolution); outside the realistic range.
- `telegraph_correlation(0, 0, t)` raises ZeroDivisionError.

### 硬體描述、單位、前端 QHDL, units, front end

- `RealizedDevice.with_injections({'rail0.lss': 1.0})` (misspelt parameter) and NaN values are accepted. Reproduced at this level, but the docstring promises an error only for an unknown
  component or environment key, and the experiment layer above may check it; not followed further.
- An unknown *field* in a calibration overlay gives QHDL-E013, while the §6.6 table and diagnostics.py describe E012 for "unknown component/field". Reproduced; may be a deliberate choice.
- Calibration timestamps in the future (e.g. 2099) raise no diagnostic. Reproduced; the spec defines only expiry.
- From reading only: with a shape (0,0) rho, C++ `lindblad_rhs` computes `size % 0`, which could kill the process. Not run; no real caller does this.

### 糾錯、演算法、分析 QEC, algorithms, analysis

- E4 (`photon_bandwidth`): `trend_ok` is True, but the coherence changes only from 0.49013232 to 0.49013207 between 0.1 and 10 THz (`e4.py`).
  A hand estimate from the half-wave plate's own Γ(λ) gives about 2e-4, some 1000 times more. My guess, not checked: the compiler merges the
  H gate with the tomography basis rotation into one plate setting, so tomography does not see the dephasing of the H gate alone. If so, all
  tomography-based metrics (E1, E2, E4) describe merged settings rather than the named gate.
- `threshold_verdict` uses the 6-ring erasure threshold (0.1198) for `resource="rhg"` too, whose erasure threshold is about 0.249. An
  inconclusive RHG run with p_erase between them would be called "above". Read only.
- `qec_threshold_report` with few shots words an unresolved comparison as a negative result: ideal device, 100 shots, d=3 p_L 0.01, d=5 p_L 0, mean
  erasure 0.039 (threshold 0.12) gives "near threshold" and "no single group reaches threshold on its own" (`cmp2.out`). Possibly accepted wording.
- `noise_budget(shots=None)` on T3 raises `AttributeError: 'LogicalIR' object has no attribute 'physical_ir'`: same family as the known
  `budget --exact` problem on FBQC, so not listed as a new bug.

### 外掛與校正 Plug-ins and calibration

- Low-count bias in `fit_counts` (minimum Pearson χ²): for 41 points with a constant mean of 20 / 5 / 2 counts the estimate is 2.5 / 9 / 21 % high, mean pull +0.65 / +1.2 / +1.7 (`unit.py`). The estimator is documented and default shot counts are far above this, so I do not call it a bug.
- SC `residual_coupling`: comments say the compiler compensates it, but at 0.5 MHz the ideal Bell shows P(01) = 0.00104 (`t2.py`). I did not separate the cause.
- `bench.yml`: `--time-limit-s 21600` equals the 360 min job timeout. `bench.py` keeps a 10 % margin only for workloads whose budget is ABOVE the limit; a 6 h budget (qec_d5) gets none. From reading only.
- `load_literature()` reads `<repo>/data/literature`, which the wheel config does not include, so a non-editable install should get an empty dict. From reading only.

### 真實硬體整合 Real-hardware integration

From reading, or observed but arguably by design:
- `calibration/session.py` `measure`: no `finally` stops the tagger if `trigger` raises, so detectors may stay recording.
- An old entry in an instrument's error queue would be blamed on the first write after connecting.
- `COUN?` answering a non-integer would give a raw ValueError.
- The provenance record of a binding omits `operating_point`.
- A history overlay edited by hand loads although it disagrees with the stored parameters (observed: 9.10 vs 3.10; there is no checksum). An interrupted append makes the whole history unreadable (HW-E008, clear message, but no recovery command).
- The equality test in part search uses an absolute tolerance of 1e-12, so sub-picosecond times compare as equal.
- The Guard does not compare the read-back value with the requested one.

### 指令列、儀表板、文件 CLI, dashboard, docs

- E7 (cryo ε) with the `public` pack: M is 0.93994 at 0.5, 20 and 300 K because the pack's source filters the phonon sideband and has a temperature coefficient of 0; the preset still expects "decreasing". May be intended for the data; I did not check the 300 K physics.
  Checked: the pack does this on purpose (`Prometheus.part.yaml`: the catalogue's HOM figure already contains phonons and dephasing, so `phonon.model: none` and coefficient 0). The catalogue states no temperature response, so with `public` the ε knob has no effect on the source and E7 shows its trend as ✗. Not changed: a response could only come from other data or from an assumption.
- A fresh `data init` template has `origin: real`, so it is shown as "真實資料 real" with 0/30 real items (CLI and dashboard badge). Possibly intended.
  Checked: intended. `origin: real` (spec §12.6) says what the pack is for; the count of real items stands next to it in the badge (`0/30`), `data use` and `data check`, and every part taken from the stand-in pack is labelled in the results.
- `jobs` in JobManager are never removed: confirmed and fixed, now UI-26.
