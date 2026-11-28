# 文獻校準資料 · Literature calibration data (spec §22)

**[中]** 每個 YAML 檔是一篇論文；每筆數據 `{key, doi, quantity, value, uncertainty, conditions, verified, verified_by, verified_on}`。`verified: true` 表示 DOI（Crossref）與數值（arXiv 原文或摘要）已逐一核對，並在 `source` 註明出處位置。只有 verified 的數據可作為 CI 閘門；其餘只能產生 xfail 警告。`model` 區塊記錄重現該條件所用的模型參數：`from_paper` 為論文報告值，`fitted` 為模型的等效擬合參數（不是論文量測值）。

**[EN]** One YAML file per paper; each datum is `{key, doi, quantity, value, uncertainty, conditions, verified, verified_by, verified_on}`. `verified: true` means the DOI (Crossref) and the number (arXiv full text or abstract) were checked one by one, with the location noted in `source`. Only verified data may gate CI; the rest may only drive xfail warnings. The `model` block records the model parameters used to reproduce the conditions: `from_paper` are values reported in the paper, `fitted` are effective model parameters (not measured values).
