# 真實資料包 · Real data packs

**[中]** 把真實資料表、PDK、量測資料放在這裡的子資料夾。除了本檔案之外，這個資料夾的內容都不會進入 git，
因此 NDA 資料只留在你的電腦。

```bash
qcsope data init my_lab      # 建立範本
qcsope data check my_lab     # 檢查，並列出仍缺少的真實資料
qcsope data use my_lab       # 一次切換：之後所有模擬、BOM、3D 畫面與儀器設定都用它
qcsope data use standin      # 切回內建的替代資料
```

**[EN]** Put real datasheets, PDKs and measurements into sub-folders here. Nothing in this folder except this
file enters git, so NDA material stays on your machine. The commands above create a template, check it (and
list what is still missing), switch everything to it at once, and switch back to the built-in stand-ins.

**[中]** `parts/` 可以放 `*.part.yaml`、CSV 與 JSON（欄位見 `qcsope/integration/importers.py`）；同一個零件只能寫在一個
檔案。`devices` 裡較具體的裝置樣式優先於 `"*"`；`data use` 記住的選擇在每個資料夾都有效，但環境變數
`QCSOPE_DATAPACK` 仍優先。`standin` 與 `public` 是保留名稱。
**[EN]** `parts/` takes `*.part.yaml`, CSV and JSON files (columns: `qcsope/integration/importers.py`); a part may
be defined in one file only. Under `devices` a more specific device pattern wins over `"*"`. The choice made with
`data use` holds in every folder, but the environment variable `QCSOPE_DATAPACK` still wins. `standin` and `public`
are reserved names.

## 整機 3D · The 3D machine

**[中]** 零件檔的 `mechanical` 給尺寸，`model` 給 CAD（`.step`、`.stl`、`.glb`）；`qcsope data init` 的範本裡有說明。
資料包的 `assembly` 檔可指定機架、固定位置與實際送廠的 GDS，只寫要改的鍵（區塊內也一樣，例如 `rack: {units: 24}`），
例如：

**[EN]** `mechanical` in a part file states the size and `model` the CAD file. The pack's `assembly` file sets
racks, fixed places and the taped-out GDS; write only the keys that change (also inside a block, such as
`rack: {units: 24}`), for example:

```yaml
layout: chip/tapeout.gds                                   # 實際晶片版圖 / the real layout
fixed:
  cryo0: {position: {value: [900, 0, 0], unit: mm}, yaw: 0}  # 底面中心 / centre of the base
  chip_drawer: {rack: 1, u: 20}                              # 機架與起始 U / rack and lowest unit
```

**[中]** 放不下、重疊或光纖太短時，`qcsope assemble` 與「整機」頁會列出 HW-E007、相關零件與差多少 mm，
不會自動改你指定的位置；自動擺放的設備會避開它們。落地設備與光學桌上的元件寫 `position`，機架內的設備寫 `rack` 與
`u`；用不到的位置也會列出。
**[EN]** Anything that does not fit is listed as HW-E007 with the parts and the amount in mm; your fixed places
are never moved, and automatically placed equipment keeps clear of them. Floor-standing equipment and parts on the
optical table take `position`, equipment in a rack takes `rack` and `u`; a place that cannot be used is listed too.

## 儀器、量測與驗證 · Instruments, measurements and checks

**[中]** 儀器連線（`lab.yaml`）、安全限制（`safety.yaml`）、校正、數位分身與閉環校正的步驟見
[docs/hardware.md](../docs/hardware.md)。`reference` 放只有外部資料才能做的驗證，放好後執行
`qcsope data verify my_lab`；檔案格式見 `qcsope/integration/reference.py`。儀器讀回值與要求值相差多少才是嚴重警告，由
`lab.yaml` 中每台儀器的 `readback_tolerance` 決定（安全範圍的比例，預設 0.01）。
**[EN]** Instrument connections (`lab.yaml`), safety limits (`safety.yaml`), calibration, digital twins and the
closed loop are described in [docs/hardware.md](../docs/hardware.md). Each instrument's `readback_tolerance` in
`lab.yaml` (a fraction of the safe range, 0.01 by default) sets how far a read-back may be from the request before
it is a critical warning. `reference` holds data for checks that only outside data make possible; run them with
`qcsope data verify my_lab`. The formats are documented in `qcsope/integration/reference.py`.
