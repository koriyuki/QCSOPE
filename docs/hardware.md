# 連接真實儀器與建立數位分身 · Real instruments and digital twins

**[中]** 內建資料包的儀器全是協定模擬器，背後是一顆隱藏參數的模擬晶片（MockLab），所以下面每個指令現在就能執行。
換成真實資料包之後，同樣的指令操作真實儀器。
**[EN]** The built-in data pack consists of protocol simulators wired to a simulated chip with hidden parameters
(MockLab), so every command below runs today. With a real data pack the same commands operate real instruments.

## 1. 設定儀器 · Describe the instruments

```bash
qcsope data init my_lab            # 建立資料包；templates/ 內有 lab.yaml 與 safety.yaml 範本
pip install "qcsope[lab]"          # 只有 serial:// 與 visa:// 需要 / only for serial:// and visa://
qcsope lab drivers                 # 列出並測試已安裝的驅動 / list and test the installed drivers
```

**[中]** `lab.yaml` 寫每台儀器的驅動、位址，以及元件通道對應到哪個儀器通道。`safety.yaml` 寫允許範圍；design 層已有
範圍的欄位只能再收緊。沒有限制的欄位一律拒絕寫入（HW-E001）。鍵寫成 `type:<型別>.<欄位>` 或 `<元件 id>.<欄位>`；
對不到這個裝置任何可寫入欄位的鍵是錯誤（HW-E010），不支援萬用字元。
**[EN]** `lab.yaml` states each instrument's driver, address and channel map. `safety.yaml` states allowed ranges
and can only tighten a range the design already has. A field without a limit is never written (HW-E001). Keys read
`type:<type>.<field>` or `<component id>.<field>`; a key that matches no writable field of the device is an error
(HW-E010), and globs are not supported.

## 2. 檢查與預演 · Check and rehearse

```bash
qcsope data use my_lab
qcsope lab check --device chip.qhdl.yaml              # 連線並讀身分，不寫入 / connect and identify, write nothing
qcsope calibrate --device chip.qhdl.yaml --dry-run    # 列出每個會寫入的欄位與範圍，不連線 / list all writes, offline
```

## 3. 校正並存下資料 · Calibrate and keep the data

```bash
qcsope calibrate --device chip.qhdl.yaml --save-data data/run1 --instance chip_0042 --out runs/cal1
```

**[中]** 中途出錯時，動過的控制量會還原到初始值：斷掉的連線會重新開啟，一台儀器失敗不影響其他台。還原不了的控制量會在
錯誤訊息中逐一列出（`NOT restored`），請到儀器上手動關閉。已完成的掃描仍會存下。`data/run1` 是資料集
（`manifest.json` + CSV）；格式說明在 `qcsope/integration/dataset.py`，別的程式量到的資料寫成同樣格式也能用。
**[EN]** Touched controls go back to their initial values if anything fails: a lost connection is reopened, and one
failing instrument does not stop the others. Controls that could not be restored are named in the error
(`NOT restored`); switch those off at the instrument. Finished scans are saved all the same. `data/run1` is a
dataset (`manifest.json` + CSV); the format is documented in `qcsope/integration/dataset.py`, and data taken with
other software can use it too.

## 4. 建立數位分身 · Build the twin

```bash
qcsope twin fit --device chip.qhdl.yaml --data data/run1 --out datapacks/my_lab/twins/chip_0042
```

**[中]** 沒有給 `--preset` 時，`twin fit` 使用資料集記錄的 preset（即校正時的裝置模型）；給了不同的 preset 會在報告中警告。
**[EN]** Without `--preset`, `twin fit` uses the preset recorded in the dataset, that is, the device model of the
calibration; a different one is accepted with a warning in the report.

**[中]** 在 `datapack.yaml` 的裝置下填 `twin: twins/chip_0042`，之後所有模擬都用量測值。等級由資料來源決定：真實硬體
為 V3，MockLab 為 V3-mock，其他模擬為 V2。報告出現「模型可能缺少物理效應」時結束碼為 1：分身對那些掃描的預測
不可信，應該補上模型，而不是調整參數。資料決定不了的參數（例如不確定度比值本身還大）不會寫入，並列在報告的警告；連相位、
P_π 或 V_π 都決定不了時（例如沒有任何點擊）是 CAL-E001，不產生分身。即時校正也依相同規則。
**[EN]** Set `twin: twins/chip_0042` under the device in `datapack.yaml`; every simulation then uses the measured
values. The level follows the data's origin: V3 for hardware, V3-mock for MockLab, V2 for other simulations. When
the report says that the model may be missing physics (exit code 1), do not trust the twin for those scans; extend
the model instead of tuning parameters. A parameter the data do not determine (its uncertainty exceeds its value,
for example) is not written and is listed among the warnings of the report; when not even the phase, P_π or V_π is
determined (no clicks at all, for example), the result is CAL-E001 and no twin. Live calibration follows the same rule.

## 5. 閉環校正 · Closed-loop calibration

```bash
qcsope loop run --device chip.qhdl.yaml --instance chip_0042    # 量測 → 擬合 → 重新編譯 → 驗證
qcsope loop status --device chip.qhdl.yaml                      # 版本與下一次校正的時間
qcsope loop rollback --device chip.qhdl.yaml --version 3        # 回到第 3 版的校正
```

**[中]** 每顆晶片有自己的紀錄，預設在 `runs/loops/<裝置>/<晶片>`；同一種裝置有多顆晶片時，`status` 與 `rollback` 也要給
`--instance`。紀錄屬於別的晶片或別種實驗室（模擬、真實）時拒絕接續（HW-E008）。已寫出的版本請勿手動修改。
**[EN]** Every chip has its own history, by default in `runs/loops/<device>/<chip>`; with several chips of one device,
give `--instance` to `status` and `rollback` as well. A history that belongs to another chip or another kind of lab
(simulated, real) is not continued (HW-E008). Do not edit a version once it is written.

**[中]** 每次循環問兩次：掃描前列出會動到的控制量與範圍，寫入前列出每個新控制量的舊值與新值。只有輸入 `yes` 才會
繼續；沒有確認時不寫入任何控制量，驅動層也會擋下確認範圍以外的寫入（HW-E009）。`--auto` 不詢問，但只能用在模擬的
實驗室。真實與虛擬結果的 TVD 低於 `--tvd`（預設 0.01）才接受，否則為警示。
**[EN]** Every loop asks twice: before the scans, with the controls they move and their ranges; and before writing,
with the old and new value of every control. Only `yes` continues. Without approval no control is written, and the
driver layer refuses writes outside the approved scope (HW-E009). `--auto` does not ask and works on simulated labs
only. A calibration is accepted when the TVD between the real and the virtual result is below `--tvd` (default
0.01); otherwise the loop raises an alert.

**[中]** 下一次校正的時間取兩者中較早的：校正過期（QHDL-W003），或量測到的漂移到達容許值。
**[EN]** The next calibration is due at the earlier of expiry (QHDL-W003) and the measured drift reaching its
tolerance.

## 寫自己的驅動 · Writing a driver

**[中]** 繼承 `qcsope.integration.drivers.DriverPlugin`，以 entry point `qcsope.drivers` 登錄，並附協定模擬器；
`check_plugin(plugin)` 回傳空清單即通過。範本是 `qcsope/integration/drivers/reference.py`。
**[EN]** Subclass `qcsope.integration.drivers.DriverPlugin`, register it under the `qcsope.drivers` entry point and
ship a protocol simulator; `check_plugin(plugin)` must return an empty list. Take
`qcsope/integration/drivers/reference.py` as a template.

## 硬體測試 · Hardware tests

```bash
QCSOPE_HARDWARE=1 QCSOPE_HARDWARE_PACK=my_lab QCSOPE_HARDWARE_DEVICE=chip.qhdl.yaml pytest -m hardware -s
```

**[中]** 會讓每個致動器移動安全範圍的 1 % 再回來。沒有設定 `QCSOPE_HARDWARE=1` 時（包括 CI）一律跳過。
**[EN]** Moves every actuator by 1 % of its safe range and back. Always skipped without `QCSOPE_HARDWARE=1`,
including in CI.
