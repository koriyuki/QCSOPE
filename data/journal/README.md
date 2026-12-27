# 期刊原始數據 · Raw journal data

**[中]** 公開在 Zenodo、Figshare、GitHub 的量測原始檔，用來檢查模擬器差多少。`manifest.yaml` 列出每個檔案的來源、DOI、授權與 SHA-256；檔案內容一個位元組都沒改。只有授權允許（CC-BY-4.0、MIT）且夠小的檔案放在這裡，其餘用 `python tools/journal_data.py fetch` 下載到 `runs/journal/`。`optica2026/reduced_clicks.npz` 是例外：原始檔有 36 GB，這是我們由其中 7 個檔案數出的每時槽點擊數，來源檔的 SHA-256 也在 manifest。

`results.json` 由 `python tools/compare_journal_data.py --write` 產生（需要全部原始檔）。不符的項目照實記錄，沒有為了貼近數據而調任何參數。`kind` 與 `verdict` 的意義見該程式開頭。這裡和 `data/literature/` 不同：那裡是由論文抄錄、當作 CI 閘門的數值，這裡是原始檔，測試只釘住差距的大小。

**[EN]** Measured raw files published on Zenodo, Figshare and GitHub, used to see how far off the simulator is. `manifest.yaml` gives the source, DOI, licence and SHA-256 of every file; no byte has been changed. Only small files whose licence allows it (CC-BY-4.0, MIT) are kept here; `python tools/journal_data.py fetch` downloads the others to `runs/journal/`. The exception is `optica2026/reduced_clicks.npz`: the originals are 36 GB, and this holds the clicks per bin that we counted in 7 of them, whose SHA-256 are in the manifest.

`results.json` is written by `python tools/compare_journal_data.py --write` (needs every raw file). Misses are recorded as they are, and no parameter was tuned towards the data. The head of that script defines `kind` and `verdict`. Unlike `data/literature/`, whose values are read from papers and gate CI, these are raw files and the tests only pin the size of the gaps.

引用時請引用原作者的資料庫與論文 / when using these files, cite the authors' repository and paper (`manifest.yaml`).
