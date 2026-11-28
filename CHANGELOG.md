# 變更紀錄 · Changelog

**[中]** 格式依 [Keep a Changelog](https://keepachangelog.com/)；每個 checkpoint 完成時打 tag `cpNN`（spec §25.1）。
**[EN]** Format follows [Keep a Changelog](https://keepachangelog.com/); each completed checkpoint is tagged `cpNN` (spec §25.1).

## [Unreleased]

### CP1 — QHDL v0.1

- `qcsope.hardware.registry`：22 種光子元件型別的 `ComponentSpec`（五層欄位、物理範圍、文獻典型範圍、模型適用範圍、中英原理、文獻、限制）· `ComponentSpec` for 22 photonic types (per-layer fields, physical / literature / validity ranges, bilingual principles, references, limitations)
- `qcsope/hardware/schema/qhdl-0.2.json`：JSON Schema（draft 2020-12）結構檢查 · structural JSON Schema
- QHDL 解析器：include（偵測循環）、templates 與 `{ref: …}`、presets 與點路徑 overrides（含萬用字元）、overlay 檔（`*.fab.yaml`、`*.instance.yaml`、`*.cal.yaml`）、§6.6 全部 18 個診斷碼 · parser with includes, templates, presets / overrides, overlay files and all 18 §6.6 diagnostic codes
- `Device` / `RealizedDevice` / `RuntimeState` / `ResolvedParam`：runtime ≻ calibration ≻ instance ≻ design 解析、`realize(seed)` 以逆 CDF 抽樣（支援相關群組）、design hash 與 device hash、`twin_level`（V1/V2/V3/V3-mock）· five-layer resolution, seeded sampling with correlation groups, hashes and twin level
- QHDL 以 YAML 1.2 數字規則讀取（`1.2e4` 為浮點數）· YAML 1.2 number rules
- 範例裝置 `devices/photonic/`：`p1_small`（含 overlay 檔，V3）、`p1_single_qubit`、`b1_polarization`（V1）· example devices
- CLI：`qcsope validate <file>` · CLI subcommand

### CP0 — 基礎建設 · Foundations

- 套件骨架 `qcsope/`（spec §23.1 的所有層級，含雙語 docstring）· package skeleton for every layer in spec §23.1, with bilingual docstrings
- `qcsope.units`：§6.2 單位文法、`parse_quantity` / `format_quantity`、QHDL-E010 · unit grammar, `parse_quantity` / `format_quantity`, QHDL-E010
- `qcsope.rng`：由單一 `SeedSequence` 衍生的可序列化亂數串流 · serializable random streams derived from one `SeedSequence`
- `qcsope.kernels.registry`：numpy / cpp / mojo 明確字典註冊表與 `SPEC.md` · explicit-dict kernel registry and `SPEC.md`
- `qcsope.errors`：附錯誤碼與修正建議的雙語例外 · bilingual exceptions with codes and hints
- `pyproject.toml [tool.importlinter]`：§23.4 三個架構合約（放在 TOML 以確保 Windows 以 UTF-8 讀取）· the three §23.4 architecture contracts (in TOML so Windows reads them as UTF-8)
- GitHub Actions：`ci.yml`（Windows + Linux × Python 3.11 / 3.12）與 `nightly.yml` · CI and nightly workflows
