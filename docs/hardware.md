# 連接真實儀器與建立數位分身 · Real instruments and digital twins

**[中]** 內建資料包的儀器全是協定模擬器，背後是一顆隱藏參數的模擬晶片（MockLab），所以下面每個指令現在就能執行。
換成真實資料包之後，同樣的指令操作真實儀器。
**[EN]** The built-in data pack consists of protocol simulators wired to a simulated chip with hidden parameters
(MockLab), so every command below runs today. With a real data pack the same commands operate real instruments.

## 1. 設定儀器 · Describe the instruments

```bash
qcsope data init my_lab            # 建立資料包；templates/ 內有 lab.yaml 與 safety.yaml 範本
pip install "qcsope[lab]"          # qcodes-* 驅動、serial:// 與 visa:// 需要 / for qcodes-* drivers, serial:// and visa://
qcsope lab drivers                 # 列出並測試已安裝的驅動 / list and test the installed drivers
```

**[中]** `lab.yaml` 寫每台儀器的驅動、位址，以及元件通道對應到哪個儀器通道。`safety.yaml` 寫允許範圍；design 層已有
範圍的欄位只能再收緊。沒有限制的欄位一律拒絕寫入（HW-E001）。鍵寫成 `type:<型別>.<欄位>` 或 `<元件 id>.<欄位>`；
對不到這個裝置任何可寫入欄位的鍵是錯誤（HW-E010），不支援萬用字元。
**[EN]** `lab.yaml` states each instrument's driver, address and channel map. `safety.yaml` states allowed ranges
and can only tighten a range the design already has. A field without a limit is never written (HW-E001). Keys read
`type:<type>.<field>` or `<component id>.<field>`; a key that matches no writable field of the device is an error
(HW-E010), and globs are not supported.

**[中]** 每次寫入後都會讀回。讀回值與要求值相差超過允差時（例如要求 10 mW、儀器只到 2 mW），命令列立刻印出
**嚴重警告** `⚠ [CRITICAL]`，工作照常繼續，但結果可能不能用。允差由每台儀器的 `readback_tolerance` 決定（可省略，預設 0.01），是該控制量安全範圍（上限減下限）的比例：
安全範圍 0–60 mW 時，0.01 就是 0.6 mW。以範圍計算，所以要求 0 附近的值時允差也不會變成 0。角度差整圈視為相同，
範圍以一圈為限。設為 0 時，任何差異都會警告；不是有限值或小於 0 時是錯誤（HW-E010）。儀器解析度較粗時請調大。
**[EN]** Every write is read back. When the read-back differs from the request by more than a tolerance (10 mW
requested, only 2 mW reached, for example), the command line prints a **critical warning**, `⚠ [CRITICAL]`, right
away. The work goes on, but its results may be unusable. The tolerance is each
instrument's `readback_tolerance` (optional, 0.01 by default), a fraction of the control's safe range (upper minus
lower limit): 0.01 of 0–60 mW is 0.6 mW. Because it counts from the range, it does not vanish for requests near 0.
Angles that differ by whole turns are the same, and their range counts as one turn at most. With 0 every difference
is reported; a value that is negative or not finite is an error (HW-E010). Raise it for an instrument of coarse
resolution.

### 選擇驅動 · Choose the drivers

| 儀器 · instrument | 驅動 · driver |
|---|---|
| 雷射 · lasers | `qcodes-laser` |
| 電壓源：EO 調變器、Stark 調諧 · voltage sources: EO modulators, Stark tuning | `qcodes-voltage` |
| 加熱器 · heaters | `qcodes-heater` |
| 溫控器、光功率計（唯讀）· temperature controllers, power meters (read only) | `qcodes-monitor` |
| 時間標記器、序列器、馬達 · time taggers, sequencers, motors | 廠商 SDK 的外掛，見[下面](#寫自己的驅動--writing-a-driver) · a plug-in on the vendor's SDK, see [below](#寫自己的驅動--writing-a-driver) |
| 離線模擬 · offline simulation | `mock-scpi-*` |

**[中]** `qcodes-*` 經由 [QCoDeS](https://qcodes.github.io/Qcodes/) 控制儀器。每個量是 QCoDeS 類別的一個參數，或手冊上的一對
`set`、`get` 指令；`{ch}` 是 `channels` 右邊的儀器通道，`{value}` 是數值（可加格式）。單位取自 QCoDeS 參數，或寫在
`unit`。`mock-scpi-*` 的協定不屬於任何廠商，只接受 `sim://` 與本機的 TCP 位址。
**[EN]** `qcodes-*` operates instruments through [QCoDeS](https://qcodes.github.io/Qcodes/). Each quantity is a parameter of a
QCoDeS class, or a pair of `set` and `get` commands from the manual; `{ch}` is the instrument channel, on the right-hand side
of `channels`, and `{value}` the number, with a format if needed. The unit is the one of the QCoDeS parameter, or is given as
`unit`. The protocol of `mock-scpi-*` belongs to no vendor: these accept only `sim://` and TCP addresses of this computer.

```yaml
      # QCoDeS 的類別：電壓源推動已知的電阻，讀回量到的 V × I
      # a class of QCoDeS: a voltage source across a known resistance; the measured V × I is read back
      - id: heaters
        driver: qcodes-heater
        address: visa://TCPIP0::192.168.0.20::inst0::INSTR
        channels: {mzi_a.internal_phase: 1, mzi_a.external_phase: 2}
        readback_tolerance: 0.002              # 安全範圍的 0.2 % / 0.2 % of the safe range
        options:
          instrument: qcodes.instrument_drivers.Keysight:KeysightN6705B
          voltage: "ch{ch}.source_voltage"
          measured_voltage: "ch{ch}.voltage"
          measured_current: "ch{ch}.current"
          resistance: {1: 812, 2: 790}         # Ω，先自己量好 / measure it first
      # 手冊上的指令，不需要 QCoDeS 類別 / commands from the manual; no QCoDeS class is needed
      - id: pump
        driver: qcodes-laser
        address: serial://COM3?baud=115200
        channels: {pump_laser: 1}
        options:
          power: {set: "SOUR{ch}:POW {value:.6f}", get: "SOUR{ch}:POW?", unit: mW}
          emission: {set: "OUTP{ch} {value}", get: "OUTP{ch}?", states: ["0", "1"]}   # 關、開 / off, on
      # 唯讀：讀值記錄在每次執行的 manifest（lab_readings）/ read only: recorded in the manifest of every run
      - id: cryostat
        driver: qcodes-monitor
        address: tcp://192.168.0.30:7777
        options:
          readings: {chip: {get: "KRDG? A", unit: K}}
```

**[中]** 使用真實儀器前請確認：
**[EN]** Before you use real instruments:

* 供應器的輸出開關不由 QCSOPE 控制：先在面板設為 0 V 再開啟輸出。輸出關著時讀回的功率是 0，會出現嚴重警告。 · QCSOPE does not
  switch the output of a supply: set 0 V at its front panel, then switch the output on. While it is off the power reads back as 0,
  which is a critical warning.
* 有些 QCoDeS 類別在連線時就送出指令（例如重設）。QCSOPE 會擋下並指出是哪一個（HW-E009）；在手冊確認它不改變任何輸出後，才列入
  `options` 的 `allowed_commands`。 · Some QCoDeS classes send commands while connecting, a reset for instance. QCSOPE refuses and
  names the command (HW-E009); list it under `allowed_commands` in `options` only once the manual shows that it changes no output.
* 讀回必須來自儀器。QCoDeS 只記得上一次設定的參數是錯誤（HW-E010），請換成會查詢儀器的參數或指令。 · A read-back must come from
  the instrument. A parameter for which QCoDeS only remembers the last setting is an error (HW-E010); use one that asks the instrument.

## 2. 檢查與預演 · Check and rehearse

```bash
qcsope data use my_lab
qcsope lab check --device chip.qhdl.yaml              # 連線並讀身分，不寫入 / connect and identify, write nothing
qcsope calibrate --device chip.qhdl.yaml --dry-run    # 列出每個會寫入的欄位與範圍，不連線 / list all writes, offline
```

**[中]** 只要有一台真實儀器，在有人確認之前只能讀取；寫入（電壓、功率、角度、雷射的輸出開關）與指令（開關時序、觸發、同步、開始記錄）
都會被拒絕（HW-E009）。`qcsope calibrate` 會列出儀器、控制量與安全範圍並詢問，輸入 `yes` 才開始；在 Python 中呼叫 `approve()`。
確認只在這次連線有效。模擬的實驗室與預演不詢問。真實儀器一律由 `open_lab` 連線；自己組成的 `DriverSet` 沒有這些檢查，執行與校正都會拒絕（HW-E001）。
**[EN]** As soon as one instrument is real, it can only be read until a person has approved: every write (voltages, powers, angles,
the emission of a laser) and every command (switch patterns, triggers, synchronising, the start of a recording) is refused
(HW-E009). `qcsope calibrate` lists the instruments, the controls and their safe ranges, and starts only after `yes`; in Python,
call `approve()`. The approval holds for this connection only. Simulated labs and rehearsals do not ask. Real instruments are
always connected by `open_lab`: a `DriverSet` put together by hand has none of these checks, so runs and calibrations refuse it
(HW-E001).

```python
with open_lab(device) as lab:          # 這時只能讀取 / read only so far
    lab.approve()                      # 列出控制量並詢問 / lists the controls and asks
    result = RealBackend(device, lab.drivers).run(circuit, shots=10_000).result()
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

**[中]** 儀器沒有照要求設定時（見第 1 節的 `readback_tolerance`），每個控制量一則嚴重警告，寫明要求值與讀回值：發生時
立刻顯示，結束時再列一次，並存進 `--out` 的 `manifest.json`；`RealBackend.run` 的 manifest 與閉環校正的報告也有。
儀表板在這個 run 的每一頁以紅色橫幅顯示。在 Python 中由 `logging` 的 `qcsope.lab` 以 CRITICAL 等級發出。

**[中]** 只要掃描中有一點超過允差，擬合與存下的資料就整段改用讀回值，因此 P_π、V_π 對應的是儀器回報的功率與電壓。
允差內則保留要求值，讓校正與之後的執行用同一個刻度，電源的小誤差會互相抵消。警告出現後請先檢查儀器：電路執行時
仍以要求值寫入，不會替儀器補償。控制量完全不動時，掃描決定不了參數，結果是 CAL-E001。
**[EN]** When an instrument does not do as requested (`readback_tolerance` in section 1), every control concerned gets
one critical warning with the requested value and the read-back. It is shown as it happens and again at the end, and
it is kept in the `manifest.json` of `--out`, in the manifest of `RealBackend.run` and in the reports of the closed
loop. The dashboard shows it in a red banner on every page of the run. In Python, the `logging` logger `qcsope.lab`
emits it at level CRITICAL.

**[EN]** As soon as one point of a scan is beyond the tolerance, the fit and the saved data use the read-back values for that whole scan, so P_π and V_π refer to the
power and voltage the instrument reports. Within the tolerance the requested values are kept: calibration and later
runs then share one scale, and a small error of the supply cancels. After such a warning, look at the instrument
first: circuits still write the requested values and do not compensate for it. A control that does not move at all
determines no parameter, and the result is CAL-E001.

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

**[中]** 基準電路與掃描量完就把動過的控制量寫回初始值，所以循環結束時（接受、警示、拒絕、失敗或 Ctrl-C）與等待確認時
都沒有輸出留著；接受的校正保留，下次執行才寫入。還原不了的控制量列為嚴重警告（`NOT restored`）。`RealBackend.run`
失敗或中斷時同樣還原；成功時控制量留在該次的設定，`RealBackend.restore()` 可寫回初始值。
**[EN]** Benchmarks and scans put the controls they moved back to their initial values as soon as they have measured,
so no output stays on when a loop ends (accepted, alert, refused, failed or Ctrl-C) or while it waits for an answer;
the accepted calibration stays, and the next run writes it. A control that could not be restored is a critical warning
(`NOT restored`). `RealBackend.run` restores in the same way when it fails or is interrupted; after a success the
controls keep that run's settings, and `RealBackend.restore()` puts them back.

**[中]** 下一次校正的時間取兩者中較早的：校正過期（QHDL-W003），或量測到的漂移到達容許值。
**[EN]** The next calibration is due at the earlier of expiry (QHDL-W003) and the measured drift reaching its
tolerance.

## 寫自己的驅動 · Writing a driver

**[中]** 繼承 `qcsope.integration.drivers.DriverPlugin`，以 entry point `qcsope.drivers` 登錄，並附協定模擬器；
`check_plugin(plugin)` 回傳空清單即通過。以文字指令控制的儀器，範本是 `qcsope/integration/drivers/mock_scpi.py`。

外掛不必也不能自己處理安全檢查：`open_lab` 把每個驅動包成 `GuardedInstrument`，寫入前檢查安全範圍與人工確認，寫入後讀回比對。
外掛要保證的是下列幾點，`check_plugin` 會逐項測試：

* `create()` 不改變儀器：那時還沒有人確認。需要歸零的馬達先用廠商的軟體歸零。
* `set_*` 在到位或逾時後才返回；`get_*` 每次都詢問儀器，回傳實際到達、已穩定的值，不是最後一次要求的值。提醒與校正都以它為準。
* 逾時與無法解讀的回應是 HW-E003，不是一個數字。
* 數值一律是 SI 單位：W、V、m、rad、s。

**[EN]** Subclass `qcsope.integration.drivers.DriverPlugin`, register it under the `qcsope.drivers` entry point and ship a protocol
simulator; `check_plugin(plugin)` must return an empty list. For an instrument with text commands take
`qcsope/integration/drivers/mock_scpi.py` as a template.

A plug-in need not, and cannot, do the safety checks itself: `open_lab` wraps every driver in a `GuardedInstrument`, which checks the
safe range and the human approval before a write and compares the read-back after it. What the plug-in has to guarantee, and
`check_plugin` tests, is this:

* `create()` changes nothing at the instrument, since nobody has approved anything yet. Home a motor with the software of its vendor first.
* `set_*` returns once the value is reached or a timeout has passed; `get_*` asks the instrument each time and returns the settled value
  it really reached, not the last request. Warnings and calibration rely on it.
* A timeout, or an answer that makes no sense, is HW-E003 and never a number.
* All values are in SI units: W, V, m, rad, s.

### 廠商 SDK 的外掛 · Plug-ins on a vendor's SDK

**[中]** 使用廠商 SDK 的驅動是獨立的套件，例如 `qcsope-timetagger`，有自己的版本庫、授權與 CI；QCSOPE 不相依於它。專有的 SDK 與 GPL 套件
（例如 `pylablib`、`thorlabs-elliptec`）只能是這個外掛的相依套件，外掛的授權要與它們相容。

1. `pyproject.toml` 登錄 entry point；安裝後 `qcsope lab drivers` 就會列出並測試它。
2. 以 `transport.sdk(開啟, 關閉)` 連線，實驗室檔的位址寫成 `sdk://<序號>`。之後每次使用 SDK 都經過 `call(名稱, 函式)`：例外成為
   HW-E003，失敗或 Ctrl-C 之後下一次呼叫會重新開啟。
3. SDK 在「開啟」函式中才匯入，所以沒有 SDK 的電腦與 CI 也能列出並測試外掛。
4. 模擬器是 `SdkSimulator`，它的 `device` 有驅動會呼叫的那些方法。把 SDK 的呼叫集中在一個小類別，模擬器只需要取代它。

**[EN]** A driver on a vendor's SDK is a package of its own, `qcsope-timetagger` for instance, with its own repository, licence and CI;
QCSOPE does not depend on it. A proprietary SDK or a GPL package (`pylablib` or `thorlabs-elliptec`, for example) may only be a
dependency of that plug-in, whose licence has to fit theirs.

1. Register the entry point in `pyproject.toml`; once installed, `qcsope lab drivers` lists and tests it.
2. Connect with `transport.sdk(open, close)`; the address in the lab file is `sdk://<serial number>`. From then on every use of the SDK
   goes through `call(name, function)`: exceptions become HW-E003, and after a failure or Ctrl-C the next call opens the device anew.
3. Import the SDK inside the open function, so that the plug-in can be listed and tested on computers and CI without the SDK.
4. The simulator is an `SdkSimulator` whose `device` has the methods that the driver calls. Keep the calls of the SDK in one small
   class: the simulator then only replaces that class.

| 儀器 · instrument | SDK | 注意 · notes |
|---|---|---|
| Swabian Time Tagger | `Swabian-TimeTagger`（PyPI，專有授權 · proprietary） | 序列器在每個 shot 開始時送一個脈衝到一個輸入，shot 編號由它決定 · the sequencer sends one pulse to an input at the start of every shot; the shots are numbered by it |
| Thorlabs Kinesis | 廠商的 Kinesis 軟體，只有 Windows，加上 `pythonnet`（MIT）· the vendor's Kinesis software, Windows only, and `pythonnet` (MIT) | 旋轉台的角度是度，要換成 rad · angles of rotation mounts are in degrees: convert them to rad |
| Thorlabs Elliptec | 不需要：公開的序列協定 · none: the serial protocol is public | 用 `serial://` 位址的文字外掛 · a text plug-in with a `serial://` address |

```toml
[project]
name = "qcsope-timetagger"
version = "1.0"
dependencies = ["qcsope", "Swabian-TimeTagger"]

[project.entry-points."qcsope.drivers"]
swabian-timetagger = "qcsope_timetagger:TimeTaggerPlugin"
```

**[中]** 完整的範例：Swabian Time Tagger。它通過 `check_plugin`，在模擬晶片上的校正結果與內建的模擬標記器相同；SDK 的呼叫依 2.23 版手冊撰寫，
還沒有接過真的儀器。觸發電平請先在廠商的軟體設定，或加在 `Tagger.__init__`。
**[EN]** A complete example: the Swabian Time Tagger. It passes `check_plugin`, and its calibration of the simulated chip equals that of the
built-in mock tagger; the calls of the SDK follow the manual of version 2.23 and have not met a real instrument yet. Set the trigger levels in
the vendor's software first, or add them to `Tagger.__init__`.

```python
"""Swabian Time Tagger：獨立的套件，不屬於 QCSOPE / a package of its own, not part of QCSOPE."""

import numpy as np

from qcsope.backends.drivers import PhotonDetectorDriver
from qcsope.integration.drivers import DriverPlugin, SdkSimulator
from qcsope.results.events import CAUSE_UNKNOWN, EventBatch

MAX_TAGS = 50_000_000


class Tagger:
    """SDK 的呼叫都在這裡；模擬器有同樣的方法 / every call of the SDK is here; the simulator has the same methods."""

    def __init__(self, serial):
        from Swabian import TimeTagger  # 開啟時才匯入，CI 不需要 SDK / imported on opening: CI needs no SDK

        self._sdk, self._tagger = TimeTagger, TimeTagger.createTimeTagger(serial)

    def start(self, inputs):
        self._stream = self._sdk.TimeTagStream(self._tagger, MAX_TAGS, inputs)
        self._tagger.sync()  # 返回時已在記錄 / recording once this returns

    def stop(self):
        self._tagger.sync()  # 儀器中剩下的標記都到齊 / the tags still in the instrument arrive
        self._stream.stop()
        tags = self._stream.getData()
        if tags.hasOverflows or tags.size >= MAX_TAGS:
            raise RuntimeError("time tags were lost; use fewer shots per run")
        return tags.getChannels(), tags.getTimestamps()  # 輸入編號與 ps / input numbers and ps

    def close(self):
        self._sdk.freeTimeTagger(self._tagger)


class TaggerDriver(PhotonDetectorDriver):
    def __init__(self, transport, config):
        self._sdk = transport.sdk(Tagger, Tagger.close)
        self._detectors = {int(i): d for d, i in config["channels"].items()}  # 輸入 → 探測器 / input → detector
        self._sync = int(config.get("sync_input", 8))  # 序列器在每個 shot 開始時的脈衝 / one pulse per shot

    def start(self):
        self._sdk.call("start", lambda t: t.start([self._sync, *self._detectors]))

    def stop(self):
        def read(tagger):
            inputs, ps = tagger.stop()
            return np.asarray(inputs, np.int64), np.asarray(ps, np.int64)

        self._tags = self._sdk.call("stop", read)

    def get_counts(self):
        return {d: int(np.sum(self._tags[0] == i)) for i, d in self._detectors.items()}

    def get_timestamps(self):
        inputs, ps = self._tags
        shots = ps[inputs == self._sync]
        period = np.median(np.diff(shots)) if len(shots) > 1 else 1e6
        shot = np.searchsorted(shots, ps, side="right") - 1
        click = (inputs != self._sync) & (shot >= 0)
        inputs, ps, shot = inputs[click], ps[click], shot[click]
        column = {i: n for n, i in enumerate(self._detectors)}
        detector = np.array([column[i] for i in inputs.tolist()], np.int32)
        seconds = 1e-12 * (shot * period + (ps - shots[shot]))
        cause = np.full(len(shot), CAUSE_UNKNOWN, np.int8)
        names = tuple(self._detectors.values())
        return EventBatch(shot, detector, seconds, cause, names, len(shots), 1e-12 * period)


class TaggerSimulator(SdkSimulator):
    """``backing`` 是模擬的實驗室；這裡把它的點擊寫成 Tagger 的標記 / the simulated lab ``backing`` in the tags of Tagger."""

    def __init__(self, backing, config):
        self.device, self._lab = self, backing.detectors
        self._inputs = {d: int(i) for d, i in config["channels"].items()}
        self._sync = int(config.get("sync_input", 8))

    def start(self, inputs):
        self._lab.start()

    def stop(self):
        self._lab.stop()
        ev = self._lab.get_timestamps()
        clicks = [self._inputs[ev.detector_table[j]] for j in ev.detector]
        inputs = np.array([self._sync] * ev.n_shots + clicks, np.int64)
        seconds = np.concatenate([np.arange(ev.n_shots) * ev.slot_s, ev.t_click_s])
        order = np.argsort(seconds, kind="stable")
        return inputs[order], np.rint(1e12 * seconds[order]).astype(np.int64)


class TimeTaggerPlugin(DriverPlugin):
    name = "swabian-timetagger"
    version = "1.0"
    supported_parts = ("Swabian:TT-*",)
    implements = (PhotonDetectorDriver,)

    def create(self, transport, config):
        return TaggerDriver(transport, config)

    def simulator(self, backing, config):
        return TaggerSimulator(backing, config)
```

```yaml
      - id: tagger
        driver: swabian-timetagger             # 或 part: "Swabian:TT-Ultra" / or part: "Swabian:TT-Ultra"
        address: sdk://1947000ABC
        channels: {det_a0: 1, det_a1: 2}
        options: {sync_input: 8}
```

**[中]** 在外掛自己的 CI 放這一個測試：
**[EN]** Put this one test into the plug-in's own CI:

```python
from qcsope.integration.drivers import check_plugin


def test_conformance():
    assert check_plugin(TimeTaggerPlugin()) == []
```

## 硬體測試 · Hardware tests

```bash
QCSOPE_HARDWARE=1 QCSOPE_HARDWARE_PACK=my_lab QCSOPE_HARDWARE_DEVICE=chip.qhdl.yaml pytest -m hardware -s
```

**[中]** 先列出控制量並詢問，再讓每個致動器移動安全範圍的 1 % 然後回來。沒有設定 `QCSOPE_HARDWARE=1` 時（包括 CI）一律跳過。
**[EN]** Lists the controls and asks first, then moves every actuator by 1 % of its safe range and back. Always skipped without
`QCSOPE_HARDWARE=1`, including in CI.
