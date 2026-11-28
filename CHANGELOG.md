# 變更紀錄 · Changelog

**[中]** 格式依 [Keep a Changelog](https://keepachangelog.com/)；每個 checkpoint 完成時打 tag `cpNN`（spec §25.1）。
**[EN]** Format follows [Keep a Changelog](https://keepachangelog.com/); each completed checkpoint is tagged `cpNN` (spec §25.1).

## [Unreleased]

### CP3 — 單 qubit MVP · Single-qubit MVP

- `qcsope.compiler`：layout、MZI／波片控制合成（prepare 與 measure 模式、最低功率解、COMP-W050 近似診斷）、`compile_measurement`、Physical IR v0.1（JSON schema、PIR-E001–E005）· layout, control synthesis, measurement compilation and the PIR
- `qcsope.physics.env_model`：晶片／室溫、氣壓、旋轉台重複性的環境抽樣 · environment sampling
- `qcsope.engines.t0`：光路組裝、Fock 引擎（SIM-E001 光子上限）、探測器佔據數與點擊樣式；向量化 Glynn 永久式（約 15 倍）· network assembly, Fock engine, detection, vectorized permanent
- `qcsope.backends`：`VirtualBackend`（compile / exact / run / extract_measurement）、事件層抽樣（暗計數、jitter、多光子）、完整 run manifest · virtual backend, event sampling and manifests
- `qcsope.results`：shot 分類（accepted／aborted_herald／erased／invalid）、Wilson 區間、`Result` 存檔 bundle · shot classes, intervals and result bundles
- `qcsope.channels.extraction`：由物理模擬萃取量測 instrument（含 SHA-256 快取）· instrument extraction with cache
- `qcsope.analysis`：狀態／過程斷層掃描（線性反演 + MLE）、noise budget（ablation／inclusion）· tomography and noise budget
- 測試 AC-03.1–AC-03.8：PIR、理想比較（測試 B）、文獻預設、敏感度（測試 A）、斷層掃描、隨機 U3、事件、平台標記 · acceptance tests AC-03.1–AC-03.8
- 修正：demux 切換時間不再當作光學延遲；dn/dT = 0 時回報 COMP-E050 · fixes: demux switching time is not an optical delay; dn/dT = 0 gives COMP-E050

### CP2 — 線性光學物理 · Linear-optics physics

- `qcsope.physics.materials`：Sellmeier／極點色散資料（SiO₂、Si₃N₄、α-石英、方解石、LiNbO₃、KTP）、dn/dT、群折射率、Ciddor 空氣折射率 · dispersion data, thermo-optic coefficients, group index and Ciddor air index
- `qcsope.physics.em`：解析平板模式、1D/2D 有限差分模式求解器（TM 以調和平均達二階）、有效折射率法、耦合器超模、L0–L3 波導與定向耦合器 · analytic slab, 1D/2D FD mode solver, EIM, coupler supermodes, L0–L3 waveguide and coupler models
- `qcsope.physics.components`：熱光相移器與 R_th 串擾網路、MZI、EO 相位調變器與開關、光纖延遲與耦合、自由空間、半波片／四分之一波片（含寬頻偏振密度矩陣）、PBS · thermo-optic shifter with R_th crosstalk, MZI, EO modulator / switch, fiber, free space, wave plates (incl. broadband polarization density), PBS
- `qcsope.physics.linear`：以 SVD 建構的 Sz.-Nagy 么正擴張與存活機率 · SVD-based Sz.-Nagy dilation and survival probabilities
- 每個模型每個精度層級的 `ValidityDomain`、`effects_included()`（§27.H 受控詞彙）、QHDL-W004 · validity domains, effect lists and W004 per model and level
- `MODEL_REGISTRY`、`build_component`、`component_params`：由 `RealizedDevice` 直接建立物理模型 · build models straight from a realized device
- `PhysicsError`（PHYS-E001–E004）· physics error codes
- 範例裝置：925 nm 50:50 耦合長度 27.78 µm；810 nm 零階石英波片厚度 · example devices updated with physically derived coupler length and wave-plate thickness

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
