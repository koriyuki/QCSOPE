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
