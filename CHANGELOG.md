# 變更紀錄 · Changelog

**[中]** 格式依 [Keep a Changelog](https://keepachangelog.com/)；每個 checkpoint 完成時打 tag `cpNN`（spec §25.1）。
**[EN]** Format follows [Keep a Changelog](https://keepachangelog.com/); each completed checkpoint is tagged `cpNN` (spec §25.1).

## [Unreleased]

### CP0 — 基礎建設 · Foundations

- 套件骨架 `qcsope/`（spec §23.1 的所有層級，含雙語 docstring）· package skeleton for every layer in spec §23.1, with bilingual docstrings
- `qcsope.units`：§6.2 單位文法、`parse_quantity` / `format_quantity`、QHDL-E010 · unit grammar, `parse_quantity` / `format_quantity`, QHDL-E010
- `qcsope.rng`：由單一 `SeedSequence` 衍生的可序列化亂數串流 · serializable random streams derived from one `SeedSequence`
- `qcsope.kernels.registry`：numpy / cpp / mojo 明確字典註冊表與 `SPEC.md` · explicit-dict kernel registry and `SPEC.md`
- `qcsope.errors`：附錯誤碼與修正建議的雙語例外 · bilingual exceptions with codes and hints
- `pyproject.toml [tool.importlinter]`：§23.4 三個架構合約（放在 TOML 以確保 Windows 以 UTF-8 讀取）· the three §23.4 architecture contracts (in TOML so Windows reads them as UTF-8)
- GitHub Actions：`ci.yml`（Windows + Linux × Python 3.11 / 3.12）與 `nightly.yml` · CI and nightly workflows
