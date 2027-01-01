# QCSOPE 工程規格書 · Engineering Specification

**Physics-Based Quantum Computer Simulator (PBQCS) — Photonic First**

| 欄位 Field | 值 Value |
|---|---|
| 文件版本 Document version | 0.3.2 (open-source replacements complete, see §23.6 and §27.G) |
| 日期 Date | 2027-01-02 |
| 狀態 Status | 待審核 Under review |
| 授權 License | MIT |
| Repo | https://github.com/koriyuki/QCSOPE |
| 套件名稱 Package name | `qcsope` |

---

## 0. 如何閱讀本文件 · How to Read This Document

**[中]** 本文件是 QCSOPE 的唯一權威工程規格。實作時，凡與本文件衝突的程式碼即視為錯誤；若規格本身有誤，必須先以 PR 修改本文件，再修改程式碼。本文件以「每個細節都能被自動測試驗證」為撰寫目標：每個模組都寫到類別與函式介面層級，每個 checkpoint 都有可量測的驗收條件。

**[EN]** This document is the single authoritative engineering specification for QCSOPE. Code that conflicts with it is a bug; if the specification itself is wrong, a PR must amend this document before the code changes. It is written so that every detail can be verified by automated tests: every module is specified down to class and function interfaces, and every checkpoint has measurable acceptance criteria.

**[中]** 規範用語依 RFC 2119：**MUST**（必須）、**MUST NOT**（不得）、**SHOULD**（應該）、**MAY**（可以）。程式介面、公式、檔案格式只寫一次（語言中立）；說明文字中英並列。

**[EN]** Normative keywords follow RFC 2119: **MUST**, **MUST NOT**, **SHOULD**, **MAY**. Interfaces, equations and file formats are written once (language-neutral); prose is bilingual.

**[中]** 數值後標示 `[verify]` 者，代表引用自文獻但尚未逐一核對原文；使用該數值的 checkpoint 必須先核對 DOI 與原文數值，再寫入 `data/literature/`（見 §22）。

**[EN]** Values tagged `[verify]` come from the literature but have not yet been checked against the original paper; the checkpoint that first uses such a value MUST verify the DOI and the number before entering it into `data/literature/` (see §22).

### 章節索引 · Table of Contents

1. 目標與非目標 · Goals and Non-Goals
2. 已確認決策 · Confirmed Decisions
3. 設計原則 · Design Principles
4. 系統架構 · System Architecture
5. 參考硬體架構 · Reference Hardware Architecture
6. QHDL 硬體描述語言 v0.1 · QHDL v0.1
7. 物理模型 · Physics Models
8. 量子態與數值引擎 · Quantum-State and Numerical Engines
9. 通道萃取 · Channel Extraction (Physics → Noise Channels)
10. 編譯器 · Compiler
11. Physical IR 格式 · Physical IR Format
12. 後端 · Backends (Virtual / Real / MockLab)
13. 量測與結果處理 · Measurement and Result Processing
14. 量子錯誤更正 · Quantum Error Correction (FBQC surface code)
15. 邏輯層 · Logical Layer
16. 演算法 · Algorithms (Grover, Shor-15)
17. Noise Budget 與敏感度分析 · Noise Budget and Sensitivity
18. 故障注入與實驗模式 · Fault Injection and Experiment Mode
19. 使用者 API 與 CLI · User API and CLI
20. 儀表板與視覺化 · Dashboard and Visualization
21. 資料格式 · Data Formats
22. 文獻校準 · Calibration Against Literature
23. 專案結構與程式規範 · Repository Layout and Coding Standards
24. 驗證與測試策略 · Verification and Test Strategy
25. Checkpoint 表 · Checkpoint Table
26. 風險與開放問題 · Risks and Open Issues
27. 附錄 · Appendices

---

## 1. 目標與非目標 · Goals and Non-Goals

### 1.1 目標 · Goals

**[中]**
- G1：在一般 Windows / Linux 個人電腦上，建立一台「虛擬量子電腦」：使用者寫量子電路，系統先把它編譯成真實可製造的硬體操作（加熱器功率、電光開關電壓、波片角度、觸發時序），再由物理求解器算出光子偵測事件。
- G2：以光量子（photonic）架構為第一版：dual-rail 路徑編碼為主、偏振編碼為輔；雙 qubit 操作採 fusion-based / 量測式（MBQC）路線。
- G3：展示 Grover（2 與 3 qubit）與 Shor 分解 15，並如實呈現真實硬體會碰到的問題（光子損失、可區分性、暗計數、fusion 失敗、feed-forward 延遲等）。
- G4：展示失敗率，並以 distance-3 表面碼（fusion-based）展示 QEC 降低失敗率，包含解碼延遲與 feed-forward 時間。
- G5：硬體描述（QHDL）與 Physical IR 的設計須讓未來能近乎 1:1 架設真實機器；並可擴充至超導與離子阱。
- G6：提供直觀的 Python API，以及顯示 noise budget 與失敗率的網頁儀表板與 3D 光路視覺化。

**[EN]**
- G1: Build a "virtual quantum computer" that runs on an ordinary Windows/Linux PC. The user writes a quantum circuit; the system first compiles it into manufacturable hardware operations (heater powers, electro-optic switch voltages, waveplate angles, trigger timing), then a physics solver computes the photon detection events.
- G2: Photonic architecture first: dual-rail path encoding primary, polarization encoding secondary; two-qubit operations via the fusion-based / measurement-based (MBQC) route.
- G3: Demonstrate Grover (2 and 3 qubits) and Shor factoring 15, faithfully exhibiting the problems real hardware meets (photon loss, distinguishability, dark counts, fusion failure, feed-forward latency, etc.).
- G4: Show failure rates, and demonstrate failure-rate reduction with a distance-3 fusion-based surface code, including decoder latency and feed-forward timing.
- G5: The hardware description (QHDL) and Physical IR are designed so a real machine can later be built nearly 1:1, and so the platform extends to superconducting and trapped-ion architectures.
- G6: Provide an intuitive Python API, plus a web dashboard showing noise budgets and failure rates, and a 3D optical-layout visualization.

### 1.2 非目標 · Non-Goals

**[中]**
- NG1（僅短期）：CP16 之前不連接任何真實硬體；Real backend 只有抽象介面與 MockLab，L4 校正使用 MockLab 的量測結果。**這只是短期範圍，不是永久的非目標**：CP17–CP19（§12.6、§25）會加入對應現實元件的功能（實際晶片版圖與製程參數、BOM 與型號規格、真實雷射/調變器/馬達/探測器 Driver、由真實量測資料建立 Digital Twin、真實與虛擬硬體的閉環校正），並以 plugin 方式設計，以快速對接最新的元件標準。
- NG2：不模擬低溫系統本身。低溫只以「0 K + ε」表示，ε 由使用者旋鈕調整。
- NG3：不追求原子尺度或全 FDTD 精度；採多精度（multi-fidelity）模型。
- NG4（僅短期）：CP17 之前不保證元件參數對應特定商品型號，但每個元件必須是有文獻依據、物理上可實現的概念。CP17 起，任何元件都可以透過零件目錄（§12.6.2）綁定到真實型號。
- NG5：不把 Unity / Unreal / Godot 等遊戲引擎用於物理核心。
- NG6：OpenQASM 3 為選配，不是第一優先。

**[EN]**
- NG1 (short-term only): Up to and including CP16 no real hardware is connected; the real backend has abstract interfaces plus MockLab, and L4 calibration uses MockLab measurements. **This is a short-term scope, not a permanent non-goal**: CP17–CP19 (§12.6, §25) add real-component mapping (chip layout and process data, BOM and part numbers, real instrument drivers, digital twins built from real measurement data, and closed-loop real ↔ virtual calibration), designed as plug-ins so that new component standards can be adopted quickly.
- NG2: The cryogenic system itself is not simulated. Cryogenics is represented only as "0 K + ε", with ε a user knob.
- NG3: No atomistic or full-FDTD accuracy; a multi-fidelity model ladder is used instead.
- NG4 (short-term only): Until CP17, component parameters need not match specific commercial part numbers, but every component MUST be a physically realizable concept backed by literature. From CP17 on, any component MAY be bound to a real part through the part catalog (§12.6.2).
- NG5: Game engines (Unity / Unreal / Godot) are not used for the physics core.
- NG6: OpenQASM 3 is optional, not a first priority.

---

## 2. 已確認決策 · Confirmed Decisions

| # | 主題 Topic | 決策 Decision |
|---|---|---|
| D1 | 範圍 Scope | 分階段 checkpoint（§25），終點為可在傳統電腦執行的虛擬量子電腦 · Staged checkpoints (§25) ending in a virtual quantum computer on a classical PC |
| D2 | 物理引擎 Physics engine | 自寫 Python + NumPy 物理引擎；遊戲引擎只做視覺化 · Own Python + NumPy physics engine; game engines only for visualization |
| D3 | 語言 Language | Python + NumPy，須為 Mojo 全面重構做準備（§23.5）；C++ 版本已依 SPEC-OSS-001 移除（§23.6）· Python + NumPy, prepared for a full Mojo rewrite (§23.5); SPEC-OSS-001 removed the C++ version (§23.6) |
| D4 | 架構 Architecture | 光量子第一版，可擴充至超導、離子阱 · Photonic first, extensible to superconducting and trapped-ion |
| D5 | 編碼 Encoding | Dual-rail 為主，偏振為輔 · Dual-rail primary, polarization secondary |
| D6 | 雙 qubit 操作 Two-qubit ops | Fusion-based / MBQC 為主；KLM 式 postselected CZ 僅作對照 · Fusion-based / MBQC primary; KLM-style post-selected CZ as comparison only |
| D7 | 硬體真實性 Realism | 不得使用「魔法硬體」；無既有概念時須在引擎內提供可行實作 · No magic hardware; where no existing concept exists, provide a feasible implementation inside the engine |
| D8 | 模擬分層 Layering | 元件雜訊由物理模型導出 → 大電路用 stabilizer / 軌跡模擬 · Component noise derived from physics → stabilizer / trajectory simulation for large circuits |
| D9 | 目標演算法 Targets | Grover 2–3 qubit；Shor 分解 15（無 QEC 版用完整物理雜訊，有 QEC 版用邏輯錯誤率）· Grover 2–3 qubits; Shor-15 without QEC (full physical noise) and with QEC (logical error rates) |
| D10 | QEC | d=3 表面碼，含解碼延遲與 feed-forward · d=3 surface code incl. decoder latency and feed-forward |
| D11 | 執行時間 Runtime | 單次 Shor 模擬可跑一整晚（≤ 10 h，參考機器見 §24.6）· One Shor run may take one night (≤ 10 h on the reference machine, §24.6) |
| D12 | 光源 / 探測器 Sources / detectors | 量子點單光子源為主、SPDC 對照；SNSPD 探測器 · Quantum-dot single-photon sources primary, SPDC comparison; SNSPD detectors |
| D13 | 低溫 Cryogenics | 0 K + ε，ε 為使用者旋鈕 · 0 K + ε, ε is a user knob |
| D14 | 校準 Calibration | 以已發表實驗數據校準（HOM、fusion 成功率等）· Calibrate against published experiments (HOM, fusion success, …) |
| D15 | 介面 UI | 直觀 Python API；網頁儀表板顯示 noise budget 與失敗率；OpenQASM 3 選配 · Intuitive Python API; web dashboard for noise budget and failure rates; OpenQASM 3 optional |
| D16 | 開發流程 Workflow | Claude 自寫測試；全部通過即可自行開 PR 並 merge（本 spec PR 除外）· Claude writes its own tests; if all pass, Claude may open and self-merge PRs (except this spec PR) |
| D17 | CI | 每個 checkpoint 皆有自動測試，GitHub Actions 跑 Windows + Linux · Automated tests per checkpoint on GitHub Actions, Windows + Linux |
| D18 | 文件 Docs | Spec 與程式註解中英並列；MIT 開源 · Spec and code comments bilingual zh-TW + EN; MIT open source |
| D19 | 視覺化 Visualization | 網頁 3D（Three.js）+ Plotly，本機瀏覽器執行（§20）· Web 3D (Three.js) + Plotly in a local browser (§20) |
| D20 | 真實硬體路線 Real-hardware roadmap | 短期 MockLab；CP17–CP19 加入版圖/製程、BOM/型號、真實 Driver、真實資料 Digital Twin、閉環校正，皆以 plugin 設計（§12.6）· MockLab short-term; CP17–CP19 add layout/process, BOM/parts, real drivers, real-data digital twin, closed-loop calibration, all as plug-ins (§12.6) |
| D21 | Digital Twin 等級 Levels | V1 概念模型 / V2 具體硬體 / V3 真實校正（§4.5）· V1 concept / V2 concrete hardware / V3 calibrated-to-real (§4.5) |
| D22 | 物理溯源 Provenance | 每個邏輯操作都有 Physical Provenance Trace，記錄元件、物理效應、近似與被丟棄的資訊（§9.5）· every logical op carries a Physical Provenance Trace (§9.5) |
| D23 | QHDL 狀態分層 State layers | design / fabrication / instance / calibration / runtime 五層持久化狀態分開（§6.1），另加第 6 層暫態實驗注入層 `experiment`：只供 §18 故障注入在記憶體中使用，不得寫入任何 QHDL 檔案，不得用於繞過測試或修改 Result（§6.3、§18）· five separate persisted layers (§6.1) plus a sixth, transient experiment-injection layer `experiment`: in-memory only for §18 fault injection, never written to any QHDL file, never used to bypass tests or modify a Result (§6.3, §18) |
| D24 | 編譯器 Compiler | 硬體感知的物理路徑搜尋與成本模型（§10.6）· hardware-aware physical path search with a cost model (§10.6) |

---

## 3. 設計原則 · Design Principles

### P1. 求解器不得接收理想閘矩陣 · Solvers never receive ideal gate matrices

**[中]** 編譯器不直接計算量子態；物理求解器（T0、T1 層，見 §4.3）不得接收理想量子閘矩陣作為演化指令。求解器只接收元件的材料、幾何、控制參數（例如「加熱器 12.31 mW」），並由物理模型自行推導模式轉換矩陣。理想閘矩陣只存在 `qcsope.gatedefs`，且只允許 `qcsope.validation`、抽象層 T2/T3 匯入（以 import-linter 強制，§23.4）。

**[EN]** The compiler never computes quantum states; physics solvers (tiers T0 and T1, §4.3) MUST NOT receive ideal gate matrices as evolution instructions. Solvers receive only material, geometry and control parameters (e.g. "heater 12.31 mW") and derive mode-transfer matrices from physical models. Ideal gate matrices live only in `qcsope.gatedefs`, importable only by `qcsope.validation` and the abstract tiers T2/T3 (enforced by import-linter, §23.4).

**[中]** 編譯器可以持有「閘的參數化分解」（例如 H = e^{iπ/2}·Rz(π/2)Rx(π/2)Rz(π/2) 的角度），並透過裝置的校正模型把角度換算成控制量；這與真實機器的校準流程相同，不違反 P1。

**[EN]** The compiler MAY hold parametric gate decompositions (e.g. the Euler angles of H) and convert angles to control values through the device's calibration model; this mirrors how real machines are calibrated and does not violate P1.

### P2. 不使用魔法硬體 · No magic hardware

**[中]** 每一種 component type 都必須在元件註冊表中附上：(a) 物理原理、(b) 至少一篇已發表的實驗或製程文獻、(c) 已知限制。若某功能目前沒有現成硬體（例如即時解碼器），必須在引擎內提供可實作的模型（例如 FPGA 上的 union-find 解碼器時序模型），不得假設零延遲或完美效率。

**[EN]** Every component type MUST carry in the component registry: (a) its physical principle, (b) at least one published experimental or fabrication reference, (c) its known limitations. Where no off-the-shelf hardware exists for a function (e.g. a real-time decoder), the engine MUST provide an implementable model (e.g. a timing model of a union-find decoder on an FPGA); zero latency or perfect efficiency MUST NOT be assumed.

### P3. 所有數值都有單位 · Every number has a unit

**[中]** QHDL 中所有物理量都必須帶單位。進入核心後一律轉為 SI 單位的 float64；單位只存在於邊界（解析與輸出）。核心內不得出現單位物件，以利 C++ / Mojo 移植。

**[EN]** Every physical quantity in QHDL MUST carry a unit. Inside the core everything is SI float64; units exist only at boundaries (parsing and output). No unit objects inside the core, to ease C++/Mojo porting.

### P4. 雜訊來自物理 · Noise comes from physics

**[中]** 任何雜訊通道都必須能追溯到某個物理參數（例如波導損耗 dB/cm、量子點純相位退相干率 γ*、SNSPD 暗計數率）。不得在理想閘之後隨意加上一個固定錯誤率。每個通道都附帶 provenance（來源元件、參數、模型版本、QHDL 雜湊）。

**[EN]** Every noise channel MUST trace back to physical parameters (e.g. waveguide loss in dB/cm, QD pure-dephasing rate γ*, SNSPD dark-count rate). No arbitrary fixed error rate after an ideal gate. Every channel carries provenance (source component, parameters, model version, QHDL hash).

### P5. 多精度 · Multi-fidelity

**[中]** 每個元件模型提供 L0–L4 精度層級（§4.4），每個模擬提供 T0–T3 模擬層（§4.3）。上層使用的雜訊通道必須由下層求得，並有交叉驗證測試。

**[EN]** Every component model offers fidelity levels L0–L4 (§4.4) and every simulation runs at one of tiers T0–T3 (§4.3). Channels used at a higher tier MUST be derived from a lower tier, with cross-validation tests.

### P6. 可移植 · Portability

**[中]** 數值核心（kernels）為純函式、固定 dtype 的 NumPy 陣列輸入輸出，不依賴 Python 動態特性，並有語言中立的 conformance 測試向量，讓 C++ 與 Mojo 版本可直接驗證（§23.5）。

**[EN]** Numerical kernels are pure functions over fixed-dtype NumPy arrays, free of Python dynamic features, with language-neutral conformance test vectors so C++ and Mojo versions can be verified directly (§23.5).

### P7. 可重現 · Reproducibility

**[中]** 所有隨機性使用 `numpy.random.Generator`，由單一 `SeedSequence` 衍生。同一份 QHDL、同一版程式、同一個 seed 在同一平台上必須產生位元相同的結果；跨平台必須在統計容差內一致。

**[EN]** All randomness uses `numpy.random.Generator` derived from a single `SeedSequence`. Same QHDL, same code version, same seed on the same platform MUST give bit-identical results; across platforms results MUST agree within statistical tolerance.

### P8. 如實回報 · Honest reporting

**[中]** 結果必須同時回報：被丟棄（heralded abort）的 shot 比例、被接受 shot 的成功率、以及使用的抽象層級。例如以現今文獻參數若 QEC 仍在閾值之上，系統必須如實顯示「目前參數下 QEC 無法降低錯誤率」，並同時顯示需要改善哪些參數才會低於閾值。任何「編譯捷徑」（如已知答案的 Shor 編譯版）必須明確標示。

**[EN]** Results MUST report: the fraction of discarded (heralded-abort) shots, the success rate among accepted shots, and the abstraction level used. If, with today's literature parameters, QEC is still above threshold, the system MUST say plainly "QEC does not reduce the error rate at these parameters" and show which parameters must improve to go below threshold. Any compilation shortcut (such as a Shor circuit compiled using the known answer) MUST be labelled as such.

### P9. 近似必須可追溯 · Approximations must be traceable

**[中]** 本系統並非「所有物理效應在每一層都由底層統一推導」：T0 → T1 → T2 → T3 每升一層都會壓縮資訊（例如 T2 不再知道光子在波導中的頻率相位）。這是刻意的工程取捨，但必須公開：每個結果都附 Physical Provenance Trace（§9.5），列出決定該結果的物理元件、納入的物理效應、使用的 instrument、每一步近似及其丟棄的資訊。使用者介面 MUST NOT 讓 T2/T3 的結果看起來像保留了全部微觀物理。

**[EN]** The system does not derive every physical effect at every tier from the bottom: each step T0 → T1 → T2 → T3 compresses information (e.g. T2 no longer knows the spectral phase a photon picked up in a waveguide). This is a deliberate engineering trade-off, but it MUST be visible: every result carries a Physical Provenance Trace (§9.5) listing the components that determined it, the physical effects included, the instruments used, each approximation step and the information it discarded. The UI MUST NOT present T2/T3 results as if they kept all microscopic physics.

### P10. 雜訊不得預設為獨立 · Noise is not assumed independent

**[中]** 共同的環境過程（晶片溫度、振動、雷射功率漂移、量子點頻譜擴散、探測器 dead time）會在不同元件與不同時間之間產生相關錯誤與記憶效應。模型 MUST 以共享隨機過程表示它們（§7.16），並把相關性傳到上層（§9.6、§14.2）。任何把雜訊視為 i.i.d. 的簡化必須明確宣告、附理由，並記錄在 provenance trace 中。

**[EN]** Shared environmental processes (chip temperature, vibration, laser power drift, QD spectral diffusion, detector dead time) create correlated errors across components and memory across time. Models MUST represent them as shared stochastic processes (§7.16) and carry the correlations to higher tiers (§9.6, §14.2). Any i.i.d. simplification MUST be declared explicitly with a justification and recorded in the provenance trace.

### P11. 模型有適用範圍與不確定度 · Models have validity domains and uncertainty

**[中]** 每個物理模型都是「有效模型」，不是完整物理。每個模型 MUST 宣告適用範圍（參數區間、假設）與參數不確定度（§7.17）；超出範圍時發出警告，結果附上模型不確定度區間。文件與介面不得把有效模型稱為「完整物理模擬」。

**[EN]** Every physics model is an effective model, not complete physics. Each model MUST declare its validity domain (parameter ranges, assumptions) and parameter uncertainty (§7.17); out-of-domain use raises a warning, and results carry model-uncertainty bands. Documentation and UI MUST NOT call an effective model a "complete physical simulation".

---

## 4. 系統架構 · System Architecture

### 4.1 分層 · Layers

```
┌──────────────────────────────────────────────────────────────────────┐
│ L1  Programming Interface   QuantumCircuit (Python) · OpenQASM 3 (opt) │
├──────────────────────────────────────────────────────────────────────┤
│ L2  Compiler                Logical IR → decomposition → MBQC pattern │
│                             → fusion network → control synthesis      │
│                             → scheduling & feed-forward → Physical IR │
├──────────────────────────────────────────────────────────────────────┤
│ L3  Hardware Description    QHDL (device · component · physical ·    │
│                             control · calibration · timing)           │
├──────────────────────────────┬───────────────────────────────────────┤
│ L4A Virtual backend          │ L4B Real backend (abstract)           │
│  Physics Evolution Engine    │  Driver interfaces                    │
│  ├ Material / EM solver      │  ├ HeaterDriver / SwitchDriver        │
│  ├ Source models (QD, SPDC)  │  ├ WaveplateDriver                    │
│  ├ Multi-photon engine (T0)  │  ├ PhotonDetectorDriver               │
│  ├ Channel extraction        │  └ TimingController                   │
│  ├ Qubit trajectory eng.(T1) │  Implementations: MockLab only        │
│  ├ Stabilizer/frame eng.(T2) │                                       │
│  ├ Logical engine (T3)       │                                       │
│  ├ Detector engine           │                                       │
│  └ Decoder + timing model    │                                       │
├──────────────────────────────┴───────────────────────────────────────┤
│ L5  Measurement & Results   time-tagged events · coincidences ·      │
│                             decoding · statistics · tomography ·      │
│                             noise budget · run bundle                 │
├──────────────────────────────────────────────────────────────────────┤
│ L6  Dashboard & Viz         web server · Plotly charts · Three.js 3D │
└──────────────────────────────────────────────────────────────────────┘
```

**[中]** 虛擬與真實後端共用同一份 QHDL 與同一份 Physical IR；兩者的差異只在 L4 執行層。

**[EN]** Virtual and real backends share the same QHDL and the same Physical IR; they differ only at the L4 execution layer.

### 4.2 資料流 · Data Flow

```
QuantumCircuit ──P1──▶ LogicalIR ──P2──▶ NativeLogicalIR ──P3──▶ MeasurementPattern
      ──P4──▶ FusionNetwork ──P5──▶ ControlProgram ──P6──▶ PhysicalIR (JSON)
PhysicalIR + QHDL(+calibration) ──▶ VirtualBackend
      ├─ ChannelLibrary  (T0 → derived instruments, cached by hash)
      ├─ Executor (T1 / T2 / T3 chosen per §4.3)
      └─ DetectorEngine ──▶ EventStream ──▶ ResultProcessor ──▶ Result + RunBundle
```

### 4.3 模擬層 · Simulation Tiers

| 層 Tier | 狀態表示 State representation | 用途 Use | 上限 Limits (reference machine) |
|---|---|---|---|
| T0 | 多光子 Fock / 一次量子化光子 + 內部模式（頻譜、時間）· Multi-photon Fock / first-quantized photons with internal modes | 元件與小型光路的精確模擬；通道萃取；HOM、fusion、GHZ 產生 · Exact simulation of components and small circuits; channel extraction; HOM, fusion, GHZ generation | n ≤ 8 photons, (spatial modes × internal modes) ≤ 64 |
| T1 | Qubit 層狀態向量 + 量子軌跡（Kraus 抽樣）+ erasure 旗標 + Pauli frame · Qubit-level state vector with quantum trajectories, erasure flags and Pauli frame | 無 QEC 的 MBQC 執行（Grover、Shor）；使用 T0 導出的 instrument · MBQC execution without QEC (Grover, Shor) using T0-derived instruments | ≤ 24 live qubits |
| T2 | Stabilizer tableau 與向量化 Pauli-frame（位元封裝，跨 shot 並行）· Stabilizer tableau and vectorized bit-packed Pauli frames across shots | QEC：fusion-based 表面碼、解碼器 · QEC: fusion-based surface code, decoders | ≥ 10⁶ shots/night at d=3 |
| T3 | 邏輯 qubit 狀態向量 + 由 T2 導出的邏輯錯誤通道 · Logical-qubit state vector with logical error channels derived from T2 | 有 QEC 的 Shor / Grover · Shor / Grover with QEC | ≤ 16 logical qubits |

**[中]** T0、T1 為「物理層」，受 P1 約束。T2、T3 為「抽象層」：允許使用理想 Clifford / 邏輯閘動作，但其錯誤通道必須由下層導出，且 run manifest 必須記錄 `abstraction_level`。`tier="auto"` 時依下表選擇：純元件實驗 → T0；無 QEC 電路 → T1；QEC 記憶體/閾值實驗 → T2；有 QEC 的演算法 → T3。

**[中]** 每次升層丟棄的資訊（MUST 記錄在 provenance trace，§9.5）：

**[EN]** Information discarded at each step up (MUST be recorded in the provenance trace, §9.5):

| 轉換 Step | 保留 Kept | 丟棄 Discarded |
|---|---|---|
| 物理模型 → T0 · physics → T0 | 模式轉換、內部頻譜/時間模式、光子數分布 · mode transfer, internal spectral/temporal modes, photon-number distribution | 空間場分布細節（L3 除外）、元件內部熱場 · spatial field detail (except L3), internal thermal fields |
| T0 → T1 | 每個基元的 instrument（含 erasure、herald）、環境條件化（§9.6）· per-primitive instruments incl. erasure/herald, environment conditioning | 內部頻譜模式、跨基元的細時間相關、基元之間殘留的光子模式糾纏 · internal spectral modes, fine-grained cross-primitive timing correlations, residual mode entanglement between primitives |
| T1 → T2 | Pauli + erasure 機率、宣告的相關結構 · Pauli + erasure probabilities, declared correlation structure | 非 Pauli（相干）錯誤成分（以 twirl_infidelity 記錄）、非 Clifford 細節 · coherent (non-Pauli) error parts (recorded as twirl_infidelity), non-Clifford detail |
| T2 → T3 | 每個邏輯操作的邏輯錯誤通道 · per-logical-op error channels | 解碼器個別 syndrome 歷史、邏輯錯誤的時間相關（除非模型宣告）· individual syndrome histories, temporal correlation of logical errors unless declared |

**[EN]** T0 and T1 are "physical tiers" and are bound by P1. T2 and T3 are "abstract tiers": they MAY use ideal Clifford/logical gate actions, but their error channels MUST be derived from lower tiers, and the run manifest MUST record `abstraction_level`. With `tier="auto"`: component-only experiments → T0; circuits without QEC → T1; QEC memory/threshold experiments → T2; algorithms with QEC → T3.

### 4.4 元件精度層級 · Component Fidelity Levels

| 層級 Level | 模型 Model | 例：MZI · Example: MZI | 例：量子點源 · Example: QD source |
|---|---|---|---|
| L0 | 理想元件規格 · Ideal spec | 理想 50:50 耦合器，相位 = 指令值 · ideal 50:50 couplers, phase = command | 完美單光子 · perfect single photon |
| L1 | 有效物理模型 · Effective physical model | 耦合模理論 + 熱光係數 + 傳播損耗 · coupled-mode theory + thermo-optic coeff. + loss | 效率鏈、g2、M 的解析公式 · efficiency chain, analytic g2 and M |
| L2 | 真實幾何與材料 · Real geometry & materials | Sellmeier 色散、有效折射率模式解、熱串擾矩陣、製程變異抽樣 · Sellmeier dispersion, effective-index mode solve, thermal crosstalk, sampled fab variation | 脈衝激發 Lindblad 主方程 + 聲子模型 · pulsed-excitation Lindblad + phonon model |
| L3 | 完整場/動力學 · Full field / dynamics | 2D 有限差分模式求解器 + 耦合重疊積分 · 2D finite-difference mode solver + overlap integrals | 頻譜擴散時間序列 + 腔 QED · spectral-diffusion time series + cavity QED |
| L4 | 校正後數位孿生 · Calibrated digital twin | 以量測（MockLab）擬合後的參數 · parameters fitted to (MockLab) measurements | 同左 · same |

**[中]** 每個元件 MUST 實作 L0 與 L1；L2 依 checkpoint 表要求；L3 為選配；L4 由校正流程（§12.5）產生。L0 元件不帶入抽樣的製程偏差（所有架構）：`fabrication` 層的抽樣從 L1 起才作用。

**[EN]** Every component MUST implement L0 and L1; L2 as required by the checkpoint table; L3 optional; L4 produced by the calibration flow (§12.5). An L0 component takes no sampled fabrication deviation (all architectures): the sampled `fabrication` layer acts from L1 on.

### 4.5 Digital Twin 等級 · Digital-Twin Levels (V1 / V2 / V3)

**[中]** 精度層級（L0–L4）描述「模型有多細」；Digital Twin 等級描述「模型對應到多具體的硬體」。兩者正交，每個 run manifest 都必須記錄 `twin_level`。

**[EN]** Fidelity levels (L0–L4) say how detailed a model is; digital-twin levels say how concrete the hardware it represents is. They are orthogonal; every run manifest MUST record `twin_level`.

| 等級 Level | 名稱 Name | 參數來源 Parameter source | QHDL 必填層 Required QHDL layers | 可聲稱 What may be claimed | 首次可用 First available |
|---|---|---|---|---|---|
| V1 | 概念模型 Concept model | 元件類型的文獻典型值 · literature-typical values for a component type | design | 「此架構概念在典型參數下的行為」· behaviour of the architecture concept at typical parameters | CP1 |
| V2 | 具體硬體 Concrete hardware | 特定晶片版圖、製程規格、BOM 型號的 datasheet · a specific layout, process spec, BOM part datasheets | design + fabrication (+ part bindings, §12.6.2) | 「這份具體設計（尚未製造）預期的行為與良率分布」· expected behaviour and yield distribution of this specific design | CP17 |
| V3 | 真實校正 Calibrated-to-real | 實際製造出的元件之量測資料（instance + calibration），持續閉環更新 · measurements of manufactured parts, continuously updated | design + fabrication + instance + calibration (+ runtime) | 「這台實際機器的數位孿生」· a digital twin of this physical machine | CP18 (offline data), CP19 (closed loop) |

**[中]** MockLab 的隱藏裝置是「假裝的 V3」：它用於在沒有硬體時測試 V3 的流程，但其結果 MUST 標示 `twin_level = "V3-mock"`，不得宣稱為真實機器的孿生。沒有任何量測值的校正 MUST NOT 改變等級。

**[EN]** MockLab's hidden device is a "pretend V3": it tests the V3 workflow without hardware, but its results MUST be labelled `twin_level = "V3-mock"` and never claimed as a twin of a real machine. A calibration without any measured value MUST NOT change the level.

---

## 5. 參考硬體架構 · Reference Hardware Architecture

### 5.1 雙 qubit 路線評估 · Evaluation of Two-Qubit Routes

**[中]** 使用者要求「越貼近現實越好」。以下為評估結果：

**[EN]** The user asked for the most realistic route. Evaluation:

| 路線 Route | 原理 Principle | 成功率 Success | 現實狀態 Real-world status | 決定 Decision |
|---|---|---|---|---|
| KLM / postselected CZ | 線性光學 + 後選擇 · linear optics + post-selection (Ralph et al. 2002; O'Brien et al. 2003) | 1/9（postselected）| 已實驗，但無法擴展 · demonstrated, not scalable | 對照組 · comparison baseline |
| Heralded CNOT (KLM full) | 輔助光子 + 傳送 · ancillas + teleportation | ≤ 1/4 typical | 資源昂貴 · resource-heavy | 不實作 · not implemented |
| **FBQC**（fusion-based）| 小型資源態 + type-II fusion（Bell 量測）· small resource states + type-II fusions (Browne & Rudolph 2005; Bartolucci et al. 2023) | 1/2，boosted 3/4 | 業界主流路線；所有元件已個別驗證 · leading industrial route; all components individually demonstrated | **主要路線 Primary** |
| QD 自旋 cluster 源 · QD spin "photon machine gun" | 自旋-光子糾纏直接產生線性 cluster · spin–photon entanglement emits linear cluster (Lindner & Rudolph 2009; Schwartz et al. 2016; Cogan et al. 2023) | 確定性但保真度有限 · deterministic, limited fidelity | 研究階段 · research stage | 可插拔替代資源態產生器（CP14 選配）· pluggable alternative resource-state generator (optional, CP14) |

**[中]** 決定：主要路線為 FBQC。資源態由量子點單光子經線性光學「heralded GHZ-3 產生器」產生（6 光子 → 3 光子 GHZ，理論成功率 1/32），再以多工（multiplexing）提高成功率；qubit 間的糾纏由 type-II fusion 建立；所有適應性量測由快速電光相位調變器 + feed-forward 完成。

**[EN]** Decision: the primary route is FBQC. Resource states are made from quantum-dot single photons by a linear-optics "heralded GHZ-3 generator" (6 photons → 3-photon GHZ, theoretical success 1/32), boosted by multiplexing; entanglement between qubits is created by type-II fusions; all adaptive measurements use fast electro-optic phase modulators with feed-forward.

### 5.2 參考機器 QCSOPE-P1 · Reference Machine QCSOPE-P1 (dual-rail FBQC)

```
 Pump laser (pulsed, f_rep) ─┬─▶ QD source #1 ─▶ Active demux (EO switch tree + fiber delays) ─┐
                             ├─▶ QD source #2 ─▶ Active demux ───────────────────────────────────┤
                             └─▶ ...  N_src                                                     │
                                                                                                ▼
   ┌───────────────────────────── SiN photonic chip (TEC-stabilized, room temp) ─────────────────────┐
   │  Rail encoders (single photon → dual-rail |0⟩_L)                                                 │
   │  GHZ-3 generators (6-in/6-out MZI networks + 3 herald detectors each)  × N_gen                 │
   │  Multiplexer (M-to-1 switch tree of EO MZIs) per resource-state slot                             │
   │  Fusion modules (type-II, optional boosting ancilla)                                             │
   │  Adaptive measurement modules (EO phase modulator + MZI + 2 detectors)                           │
   └────────────────────────────────────────────────────────────────────────────────────────────────┘
          │ fiber delay lines (feed-forward buffers)            │ waveguide/fiber to cryostat
          ▼                                                     ▼
   ┌──────────── Cryostat @ 0 K + ε ────────────┐        ┌──────── Classical control ────────┐
   │ SNSPD array (threshold detectors)           │──────▶│ TDC/time tagger → FPGA:           │
   │ QD sources also live here (shared stage)    │       │  heralding logic, Pauli frame,    │
   └─────────────────────────────────────────────┘       │  real-time decoder (UF), DAC →    │
                                                          │  EO modulators / switches         │
                                                          └───────────────────────────────────┘
```

**[中]** 元件清單與預設值（`literature_2026` preset）：

**[EN]** Component list and default values (`literature_2026` preset):

| 元件 Component | QHDL type | 物理原理 Principle | 關鍵參數（預設）Key parameters (default) | 文獻 Reference |
|---|---|---|---|---|
| 脈衝雷射 Pump laser | `pulsed_laser` | 鎖模雷射 · mode-locked laser | λ_pump 920 nm（準共振）, f_rep 80 MHz, 脈寬 5 ps, 功率波動 0.5 % rms | — |
| 量子點源 QD source | `qd_single_photon_source` | 微腔中 InAs/GaAs 量子點，Purcell 增強 · InAs/GaAs QD in micro-cavity, Purcell-enhanced | λ 925 nm, τ_rad 0.15 ns, η_fiber 0.57, g2(0) 0.021, M 0.975 | Tomm 2021; Somaschi 2016 |
| SPDC 源（對照）SPDC source | `spdc_source` | PPKTP type-II 參量下轉換 · PPKTP type-II down-conversion | 泵浦功率、晶體長度、極化週期、濾波 · pump power, crystal length, poling period, filter | Graffitti 2018 `[verify]` |
| 主動解多工器 Active demux | `active_demux` | EO 開關樹 + 光纖延遲，將時間序列光子轉為空間平行 · EO switch tree + fiber delays, temporal→spatial | 每級損耗 0.2 dB, 開關時間 5 ns | Wang 2017 `[verify]` |
| SiN 波導 Waveguide | `waveguide` | 全內反射導波 · guided mode | n_eff(λ), 損耗 0.5 dB/cm `[verify]`, n_g | Luke 2015 (Sellmeier) |
| 定向耦合器 Directional coupler | `directional_coupler` | 耦合模理論 · coupled-mode theory | gap 300 nm, L_c, κ(λ, gap), 製程 σ_gap 5 nm | — |
| 熱光相移器 Thermo-optic PS | `thermo_optic_phase_shifter` | dn/dT · thermo-optic effect | dn/dT 2.45e-5 K⁻¹ (SiN) `[verify]`, R_th 3.2e3 K/W, L 200 µm, P_π = λ/(2 L (dn/dT) R_th) ≈ 30 mW at 925 nm, τ_th 10 µs | Arbabi 2013 `[verify]`; Yong 2022 (P_π) |
| 電光相位調變器 EO phase modulator | `eo_phase_modulator` | Pockels 效應（薄膜 LiNbO₃）· Pockels effect (thin-film LiNbO₃) | V_π 2 V, 頻寬 > 10 GHz, 插入損耗 0.5 dB | Wang (C.) 2018 Nature 562 `[verify]` |
| EO 開關 EO switch | `eo_switch` | EO-MZI | 消光比 25 dB, 損耗 0.3 dB, 切換 < 1 ns | 同上 same |
| 光纖延遲線 Fiber delay | `fiber_delay_line` | 單模光纖 · single-mode fiber | 損耗 2 dB/km @925 nm `[verify]`, n_g 1.47, 熱相位漂移 | — |
| 波片 Waveplates (polarization) | `half_wave_plate`, `quarter_wave_plate` | 雙折射晶體（石英）· birefringent crystal (quartz) | 石英 Sellmeier (o/e), 厚度, 晶軸角 · quartz Sellmeier, thickness, axis angle | Ghosh 1999 `[verify]` |
| 偏振分光器 PBS | `polarizing_beam_splitter` | 多層介電膜 · dielectric multilayer | 消光比 T_p:T_s 1000:1 | — |
| SNSPD | `snspd` | 超導奈米線熱點 · superconducting nanowire hotspot | η 0.95 @925 nm `[verify]`, R_dc 1 Hz, τ_reset 20 ns, jitter 15 ps FWHM | Reddy 2020; Korzh 2020 |
| SPAD（對照）| `spad` | 矽雪崩二極體 · Si avalanche diode | η 0.65, R_dc 100 Hz, dead 22 ns, afterpulse 0.5 % | draft |
| 時間標記器 Time tagger | `time_tagger` | TDC | 解析度 1 ps, 抖動 5 ps rms | — |
| FPGA 控制器 FPGA controller | `fpga_controller` | 同步邏輯 · synchronous logic | f_clk 250 MHz, I/O 延遲 8 ns | — |
| 即時解碼器 Real-time decoder | `realtime_decoder` | FPGA 上的 union-find · union-find on FPGA | 週期數模型（§14.6）· cycle model (§14.6) | Delfosse & Nickerson 2021; Liyanage 2023 `[verify]` |
| 低溫平台 Cryostat stage | `cryostat_stage` | 0 K + ε | ε 預設 1.5 K（旋鈕）· ε default 1.5 K (knob) | — |

### 5.3 參考機器 QCSOPE-B1（偏振，桌上型）· Reference Bench QCSOPE-B1 (polarization, tabletop)

**[中]** 對應草稿 MVP：自由空間光路，量子點或 SPDC 源 → 光纖耦合 → 馬達旋轉台上的 HWP/QWP → PBS → 兩個探測器。用於 CP3 的單 qubit MVP、偏振編碼的 Bell 態與 HOM 實驗，以及作為「偏振 ↔ 路徑」轉換的參考（PBS + HWP 可把偏振 qubit 轉為 dual-rail）。

**[EN]** Matches the draft MVP: free-space optics, QD or SPDC source → fiber coupling → HWP/QWP on motorized rotation stages → PBS → two detectors. Used for the CP3 single-qubit MVP, polarization Bell-state and HOM experiments, and as the reference for polarization ↔ path conversion (a PBS + HWP converts a polarization qubit into dual-rail).

| 元件 Component | QHDL type | 參數 Parameters |
|---|---|---|
| 馬達旋轉台 Motorized rotation stage | `rotation_stage` | 解析度 0.01°, 重複性 σ 0.02°, 移動速度 20°/s · resolution, repeatability σ, speed |
| 自由空間傳播 Free-space path | `free_space_path` | 長度、空氣折射率（Ciddor）、振動 PSD · length, air index (Ciddor), vibration PSD |
| 光纖耦合器 Fiber coupler | `fiber_coupler` | 模場重疊效率 · mode-overlap efficiency |

### 5.3.1 B1 與 P1 的關係 · Relationship between B1 and P1

**[中]** 兩套硬體可以共存，但角色固定如下（MUST）：
- **B1** 是簡化的驗證平台，只用來驗證單光子物理、元件模型（波片、PBS、探測器、光源）與偏振轉換。
- **P1** 才是未來完整量子電腦的主要硬體架構；所有演算法（Grover、Shor）、fusion、QEC 的結論只能在 P1 上取得。
- B1 的模型與測試 MUST NOT 被當作 P1 整體架構已被驗證的證據。測試以 marker 區分（`@pytest.mark.platform_b1` / `platform_p1`），每個驗收條件都標示其適用平台；儀表板與報告在 B1 結果上顯示「驗證平台，非目標架構」標籤。
- B1 與 P1 共用的是元件模型（例如 SNSPD、量子點源），而非架構結論；共用元件模型在 B1 上通過驗證，只代表該元件模型可信，不代表 P1 的整合行為可信。

**[EN]** The two platforms may coexist, but their roles are fixed (MUST):
- **B1** is a simplified validation bench, used only to validate single-photon physics, component models (waveplates, PBS, detectors, sources) and polarization conversion.
- **P1** is the primary architecture of the future full quantum computer; all conclusions about algorithms (Grover, Shor), fusion and QEC come only from P1.
- B1 models and tests MUST NOT be taken as evidence that the P1 architecture as a whole is validated. Tests are separated by markers (`@pytest.mark.platform_b1` / `platform_p1`), every acceptance criterion names the platform it applies to, and the dashboard and reports label B1 results "validation bench, not the target architecture".
- B1 and P1 share component models (e.g. SNSPD, QD source), not architectural conclusions; a shared component model passing on B1 only means that component model is credible, not that P1's integrated behaviour is.

### 5.4 時脈與時序 · Clocking and Timing

**[中]** 系統時脈由泵浦雷射 f_rep 定義（「時槽」t_slot = 1/f_rep = 12.5 ns）。所有 Physical IR 指令以時槽索引 + 時槽內偏移 `offset_s`（秒，0 ≤ offset_s < t_slot；範圍外為 PIR-E003）表示。Feed-forward 延遲鏈：SNSPD 偵測 → 讀出放大（預設 5 ns）→ 時間標記器（10 ns）→ FPGA 邏輯（n_cycles / f_clk）→ DAC 與驅動（10 ns）→ EO 調變器穩定（1 ns）。總延遲決定所需光纖延遲長度：L_delay = c · t_ff / n_g，以及額外損耗 10^(−α L_delay / 10)。

**[EN]** The system clock is set by the pump laser f_rep (time slot t_slot = 1/f_rep = 12.5 ns). All Physical IR instructions use slot index + in-slot offset `offset_s` (seconds, 0 ≤ offset_s < t_slot; PIR-E003 outside it). Feed-forward latency chain: SNSPD detection → readout amplifier (default 5 ns) → time tagger (10 ns) → FPGA logic (n_cycles / f_clk) → DAC and driver (10 ns) → EO modulator settling (1 ns). The total latency sets the required fiber delay length L_delay = c · t_ff / n_g and the extra loss 10^(−α L_delay / 10).

### 5.5 擴充架構 · Extension Architectures

**[中]** 超導（transmon + 共振腔 + 微波線 + 可調耦合器）與離子阱（離子 + 電極 + 雷射 + 螢光探測器）在 CP15 以最小模型實作：從 Hamiltonian 與 Lindblad 主方程導出單 qubit 閘與一種雙 qubit 閘（超導：CZ via flux pulse；離子：Mølmer–Sørensen），證明同一份上層電路可產生不同的 Physical IR。光量子專屬的概念（fusion、dual-rail）不得滲入共用介面。

**[EN]** Superconducting (transmon + resonator + microwave line + tunable coupler) and trapped-ion (ions + electrodes + lasers + fluorescence detector) are implemented as minimal models in CP15: single-qubit gates and one two-qubit gate (superconducting: CZ via flux pulse; ion: Mølmer–Sørensen) derived from Hamiltonians and Lindblad equations, proving that the same high-level circuit yields different Physical IR. Photonic-only concepts (fusion, dual-rail) MUST NOT leak into shared interfaces.

**[中]** 跨架構 plugin：新架構以 plugin 套件加入，不修改核心。plugin 透過 entry points 註冊：`qcsope.components`（ComponentSpec + PhysicalComponent）、`qcsope.physics_models`（Hamiltonian / Lindblad 模型）、`qcsope.path_generators`（§10.6 的架構專屬路徑產生器）、`qcsope.channel_extractors`、`qcsope.pir_dialects`（架構專屬 PIR 指令集）。plugin 必須通過共用的 conformance 測試套件（`qcsope.testing.plugin_suite`）。

**[EN]** Cross-architecture plug-ins: new architectures are added as plug-in packages without core changes, registered via entry points: `qcsope.components` (ComponentSpec + PhysicalComponent), `qcsope.physics_models` (Hamiltonian/Lindblad models), `qcsope.path_generators` (§10.6 architecture-specific path generators), `qcsope.channel_extractors`, `qcsope.pir_dialects` (architecture-specific PIR instruction sets). Plug-ins MUST pass the shared conformance suite (`qcsope.testing.plugin_suite`).

**[中]** Plugin 效應詞彙：§27.H 只列核心詞彙。plugin 的架構專屬物理效應（例如 transmon 漏能、離子加熱）MUST 使用帶命名空間的詞彙 `<namespace>:<term>`（namespace = plugin 的架構名，例如 `superconducting:leakage`、`trapped_ion:motional_heating`），由 `qcsope.components` entry point 的 `ComponentPlugin.effects` 登錄，並在 plugin 文件列出定義。namespace 不得與其他 plugin 重複；元件類型、物理模型、路徑產生器、萃取器與 PIR 指令集的名稱也不得與核心或其他 plugin 重複，重複時報錯並指出雙方；未登錄的詞彙（無論有無 namespace）一律報錯，不得靜默過濾；plugin 不得以無 namespace 的方式加入或改寫核心詞彙。

**[EN]** Plug-in effect vocabulary: §27.H lists core terms only. Architecture-specific effects of a plug-in (e.g. transmon leakage, ion heating) MUST use namespaced terms `<namespace>:<term>` (namespace = the plug-in's architecture name, e.g. `superconducting:leakage`, `trapped_ion:motional_heating`), registered through `ComponentPlugin.effects` of the `qcsope.components` entry point and defined in the plug-in's documentation. Namespaces MUST be unique across plug-ins; so MUST the names of component types, physics models, path generators, extractors and PIR dialects, across the core and all plug-ins (a duplicate raises and names both sides); any unregistered term (namespaced or not) raises and is never silently filtered; plug-ins MUST NOT add or alter un-namespaced core terms.

**[中]** Plugin override 通道：noise budget 的理想化（§17）與其他「單次執行的參數覆寫」（元件 id → 參數 → SI 值）對 plugin 架構與光量子架構同樣生效，MUST NOT 被拒絕或靜默丟棄。核心把覆寫交給 plugin 的入口：`qcsope.channel_extractors` 的萃取器簽名為 `simulate(program, rd, env, overrides)`，`qcsope.physics_models` 的模型為 `model(rd, env, overrides)`；plugin 讀元件參數 MUST 經由 `component_params(rd, component_id, overrides=overrides)`，語意與 T0 光路相同：被覆寫的參數取覆寫值，其他參數照 §6.3 的優先序解析。覆寫只存在於這次執行，MUST NOT 寫回 `RealizedDevice` 或 QHDL。覆寫指向裝置上不存在的元件時報 BACK-E003。plugin MAY 在 `ComponentPlugin.noise_groups` 登錄帶命名空間的誤差群組（`<namespace>:<group>` → 一組「元件型別、參數、理想值」規則，例如 `superconducting:energy_relaxation` 把 transmon 的 T1 設為無限大），noise budget 在該架構的裝置上使用這些群組；核心群組中對該裝置沒有作用的照常排除。規則的理想值可為 `None`（= 控制系統已知的值，用於製程偏差）；沒有理想值的效應列在 `ComponentPlugin.noise_exclusions` 並附理由。全部群組理想化後，度量 MUST 等於理想值，否則 `excluded` MUST 說明差額。

**[EN]** Plug-in override channel: the noise-budget idealizations (§17) and any other per-run parameter overrides (component id → parameter → SI value) act on plug-in architectures exactly as on the photonic one and MUST NOT be refused or silently dropped. The core passes the overrides to the plug-in entry points: a `qcsope.channel_extractors` extractor has the signature `simulate(program, rd, env, overrides)` and a `qcsope.physics_models` model is `model(rd, env, overrides)`; plug-ins MUST read component parameters through `component_params(rd, component_id, overrides=overrides)`, with the same meaning as in the T0 network: an overridden parameter takes the override value, every other parameter resolves by the §6.3 precedence. Overrides live for that run only and MUST NOT be written back to the `RealizedDevice` or to QHDL. An override naming a component that is not on the device raises BACK-E003. Plug-ins MAY register namespaced error groups in `ComponentPlugin.noise_groups` (`<namespace>:<group>` → rules of component type, parameter and ideal value; e.g. `superconducting:energy_relaxation` sets the transmon T1 to infinity), which the noise budget uses on devices of that architecture; core groups that do not act on the device are excluded as usual. The ideal value of a rule may be `None` (= the value the control system knows, for fabrication deviations); an effect without an ideal value goes to `ComponentPlugin.noise_exclusions` with a reason. With every group ideal the metric MUST equal the ideal value, or `excluded` MUST explain the rest.

---

## 6. QHDL 硬體描述語言 v0.1 · QHDL v0.1

### 6.1 檔案結構 · File Structure

**[中]** QHDL 檔以 YAML 1.2 序列化，副檔名 `.qhdl.yaml`。一份裝置可由多個檔案組成（`include:`）。頂層區塊為 device、environment、timing、components、connections、templates、presets。每個元件的參數 MUST 依「狀態層」分開描述（§6.3）：

**[EN]** QHDL files are YAML 1.2 with extension `.qhdl.yaml`. A device MAY span several files (`include:`). Top-level blocks are device, environment, timing, components, connections, templates, presets. Each component's parameters MUST be separated by state layer (§6.3):

| 狀態層 Layer | 內容 Content | 誰寫入 Written by | 變動頻率 Changes |
|---|---|---|---|
| `design` | 設計圖、元件規格、拓樸、名義尺寸、控制介面 · drawings, component specs, topology, nominal dimensions, control interface | 設計者 · designer | 每次改版 · per design revision |
| `fabrication` | 製程、材料批次、尺寸公差與統計分布 · process, material lot, tolerances and distributions | 製程 / 晶圓廠 PDK · process / foundry PDK | 每個製程或批次 · per process or lot |
| `instance` | 實際製造出的元件之量測尺寸與性質（或由 fabrication 抽樣得到）· measured as-built dimensions and properties (or sampled from fabrication) | 量測 / `realize(seed)` · metrology / `realize(seed)` | 每個實體 · per physical part |
| `calibration` | 實測校正參數（相位偏移、P_π、效率、角度偏差）與時間戳 · measured calibration parameters with timestamps | 校正流程 · calibration routines | 每次校正 · per calibration run |
| `runtime` | 當下溫度、馬達位置、控制器狀態、開關狀態 · current temperature, motor position, controller state | 執行期（模擬或驅動回報）· runtime (simulated or reported by drivers) | 每個時槽 / 每個 shot · per slot / shot |

**[中]** Schema 以 JSON Schema（draft 2020-12）定義於 `qcsope/hardware/schema/qhdl-0.2.json`。`design` 層可以單獨構成合法的 QHDL（V1）；其他層以「overlay 檔」形式疊加（`*.fab.yaml`、`*.instance.yaml`、`*.cal.yaml`），使同一份設計可以對應多個製程批次、多個實體晶片與多次校正。

**[EN]** The schema is JSON Schema (draft 2020-12) at `qcsope/hardware/schema/qhdl-0.2.json`. The `design` layer alone is valid QHDL (V1); the other layers are overlay files (`*.fab.yaml`, `*.instance.yaml`, `*.cal.yaml`) so one design maps to many process lots, many physical chips and many calibration runs.

```yaml
qhdl_version: "0.2"
include: []                       # relative paths, merged in order (later wins only for presets)
overlays:                         # optional state-layer overlay files (§6.3)
  fabrication: [fab/sin_lot_2027A.fab.yaml]
  instance:    [inst/chip_0042.instance.yaml]
  calibration: [cal/chip_0042_2027-03-01.cal.yaml]

device:
  id: qcsope_p1_fbqc_small
  architecture: photonic          # photonic | superconducting | trapped_ion
  encoding:
    primary: dual_rail            # dual_rail | polarization | time_bin (reserved)
    secondary: [polarization]
  coordinate_system: laboratory_xyz
  description: "Small FBQC machine for CP8-CP13"

environment:
  room_temperature: {value: 293.15, unit: K, fluctuation_std: {value: 0.2, unit: K},
                     correlation_time: {value: 600, unit: s}}     # OU τ_corr (§7.14); default 600 s
  chip_temperature: {value: 298.15, unit: K, stabilization: tec, residual_std: {value: 1.0, unit: mK},
                     correlation_time: {value: 60, unit: s}}      # OU τ_corr (§7.14); default 60 s
  cryostat:
    epsilon: {value: 1.5, unit: K}     # T_cryo = 0 K + epsilon  (user knob)
  vibration:
    enabled: true
    psd_model: one_over_f              # one_over_f | white | table
    # table: instead of band, psd_table: [{frequency: {value: 1, unit: Hz}, psd: {value: 0.01, unit: nm^2/Hz}}, …]
    #        (one-sided, log-log interpolated; amplitude_rms is then optional and rescales the table)
    amplitude_rms: {value: 1.0, unit: nm}
    band: {min: {value: 1, unit: Hz}, max: {value: 1, unit: kHz}}
  air: {pressure: {value: 101325, unit: Pa}, humidity: 0.45, co2_ppm: 420}
  pump_drift: {std: 0.005, correlation_time: {value: 1, unit: s}}   # optional: relative pump power, OU (§7.16);
                                       # the laser's power_rms_fraction is only recorded

timing:
  clock_source: pump_laser
  f_rep: {value: 80, unit: MHz}

components:
  - id: qd0
    type: qd_single_photon_source
    fidelity: L1
    design:
      wavelength: {value: 925.0, unit: nm}
      radiative_lifetime: {value: 0.15, unit: ns}
      beta_factor: 0.95
      pure_dephasing_rate_0K: {value: 0.05, unit: 1/ns}
      phonon:
        model: super_ohmic
        alpha: {value: 0.027, unit: ps^2}          # [verify]
        omega_c: {value: 2.2, unit: 1/ps}          # [verify]
      spectral_diffusion_std: {value: 0.1, unit: GHz}
      cavity_outcoupling_efficiency: 0.80
      fiber_coupling_efficiency: 0.85
    runtime:                       # control settings currently applied
      excitation: {scheme: resonant_pi_pulse, pulse_area: {value: 3.1416, unit: rad},
                   pulse_fwhm: {value: 5, unit: ps}}
      stark_tuning: {value: 0.0, unit: GHz, range: {min: -50, max: 50, unit: GHz}}
    ports: {out: {kind: optical_out}}

  - id: wg_003
    type: waveguide
    fidelity: L2
    design:
      length: {nominal: 10, unit: mm}
      width: {nominal: 700, unit: nm}
      cross_section: {ref: wg_sin_925}
    fabrication:
      length_deviation: {distribution: normal, sigma: 0.01, unit: mm}
      width_deviation:  {distribution: normal, sigma: 10, unit: nm}
      loss: {distribution: lognormal, median: 0.5, sigma_log: 0.2, unit: dB/cm}
    instance:                        # filled by metrology, or by realize(seed) when absent
      measured_length: {value: 10.006, unit: mm}
    calibration:
      loss: {value: 0.52, unit: dB/cm, uncertainty: 0.02, calibrated_at: "2027-03-01T09:00:00Z", routine: cutback}
    runtime:
      temperature: {value: 298.15, unit: K, source: chip_tec}
    ports: {in: {kind: optical_in}, out: {kind: optical_out}}

  - id: mzi_q0
    type: mzi
    fidelity: L2
    design:
      platform: sin_on_insulator
      coupler_a: {ref: dc_default}
      coupler_b: {ref: dc_default}
      arm_length: {nominal: 300, unit: um}
      waveguide: {ref: wg_sin_925}
      control:
        internal_phase: {actuator: thermo_optic_phase_shifter, ref: ps_default, range: {min: 0, max: 60, unit: mW}}
        external_phase: {actuator: thermo_optic_phase_shifter, ref: ps_default, range: {min: 0, max: 60, unit: mW}}
    fabrication:
      coupler_gap_deviation: {distribution: normal, sigma: 5, unit: nm}
      arm_length_mismatch:   {distribution: normal, sigma: 10, unit: nm}
    calibration:
      internal_phase: {offset: {value: 0.12, unit: rad}, power_per_pi: {value: 29.4, unit: mW}}
    runtime:
      internal_phase.power: {value: 0, unit: mW}
      external_phase.power: {value: 0, unit: mW}
    ports: {in0: {kind: optical_in}, in1: {kind: optical_in},
            out0: {kind: optical_out}, out1: {kind: optical_out}}

  - id: det_q0_r0
    type: snspd
    fidelity: L1
    design:
      system_efficiency: 0.95
      dark_count_rate: {value: 1, unit: Hz}
      reset_time: {value: 20, unit: ns}
      timing_jitter_fwhm: {value: 15, unit: ps}
      pnr: false
    ports: {in: {kind: optical_in}, out: {kind: electrical_out}}

templates:                       # reusable parameter blocks, referenced by {ref: <id>}
  dc_default:  {type: directional_coupler, gap: {value: 300, unit: nm}, length: {value: 40, unit: um}}
  wg_sin_925:  {type: waveguide, width: {value: 700, unit: nm}, height: {value: 300, unit: nm},
                core: Si3N4, cladding: SiO2, loss: {value: 0.5, unit: dB/cm}}
  ps_default:  {type: thermo_optic_phase_shifter, length: {value: 200, unit: um},
                thermal_resistance: {value: 3.2e3, unit: K/W}, time_constant: {value: 10, unit: us}}

connections:
  - {from: qd0.out, to: demux0.in, medium: {type: fiber, length: {value: 1.0, unit: m}}}
                                 # medium.type: fiber | free_space (optical), electrical (others);
                                 # an on-chip guide is a component
  - {from: mzi_q0.out0, to: det_q0_r0.in}

# Overlay file example: cal/chip_0042_2027-03-01.cal.yaml  (layer: calibration)
#   layer: calibration
#   applies_to: {design_hash: "sha256:…", instance_id: chip_0042}
#   entries:
#     mzi_q0.internal_phase: {offset: {value: 0.12, unit: rad}, power_per_pi: {value: 29.4, unit: mW},
#                             calibrated_at: "2027-03-01T09:00:00Z", chip_temperature: {value: 298.15, unit: K}}

presets:                          # named parameter overlays; dotted path → value
  ideal:            {"*.fidelity": L0}
  literature_2026:  {}
  projected_10x:    {"wg_sin_925.loss": {value: 0.05, unit: dB/cm}, "qd*.design.fiber_coupling_efficiency": 0.98}
```

### 6.2 單位文法 · Unit Grammar

**[中]** 數量一律寫成 `{value: <number>, unit: <unit-expr>}`；無因次量（效率、β 等）可直接寫數字，但其欄位在 schema 中必須標為 `dimensionless`。單位運算式文法：

**[EN]** Quantities are always `{value: <number>, unit: <unit-expr>}`; dimensionless fields (efficiencies, β, …) MAY be bare numbers but MUST be declared `dimensionless` in the schema. Unit-expression grammar:

```
unit_expr := term (("*" | "/") term)*
term      := prefix? symbol ("^" signed_int)?     # the symbol "1" takes no prefix · 符號 "1" 不加字首
prefix    := "y"|"z"|"a"|"f"|"p"|"n"|"u"|"µ"|"m"|"c"|"k"|"M"|"G"|"T"
symbol    := "m"|"g"|"s"|"A"|"K"|"mol"|"cd"|"Hz"|"W"|"J"|"V"|"Ohm"|"Pa"|"rad"|"deg"|"degree"|"dB"|"eV"|"1"
special   := "dB/cm" | "dB/km" | "dB/m"          # loss, converted to 1/m (power attenuation coefficient)
```

**[中]** `qcsope.units` 只提供 `parse_quantity(obj, expected_dimension) -> float`（回傳 SI 值）與 `format_quantity(value_si, unit) -> dict`。維度不符 MUST 拋出 `QHDLUnitError`（QHDL-E010）。`dB/cm` 轉換：α[1/m] = value · ln(10)/10 · 100。

**[EN]** `qcsope.units` exposes only `parse_quantity(obj, expected_dimension) -> float` (SI value) and `format_quantity(value_si, unit) -> dict`. A dimension mismatch MUST raise `QHDLUnitError` (QHDL-E010). `dB/cm` conversion: α[1/m] = value · ln(10)/10 · 100.

### 6.3 狀態層模型 · State-Layer Model

**[中]** 每個參數的「有效值」由五層依下列優先序解析（後者覆蓋前者）：

**[EN]** Each parameter's effective value is resolved through the five layers in this precedence (later overrides earlier):

```
effective(p) = runtime(p)      if defined          # e.g. current temperature, motor position
             ≻ experiment(p)   if defined          # transient fault injection (§18), in memory only
             ≻ calibration(p)  if defined          # measured, with uncertainty and timestamp
             ≻ instance(p)     if defined          # as-built measurement, or sampled by realize(seed)
             ≻ design(p).nominal                    # with fabrication(p) only used to sample instance(p)
```

**[中]** 規則：
1. `design` 層使用 `nominal`；`fabrication` 層使用 `distribution`（`normal`、`lognormal`、`uniform`、`truncated_normal`、`table`）描述偏差或絕對值分布，並可帶 `lot` 與 `correlation`（例如同一晶圓上所有耦合器 gap 的共同偏移，§7.16）。
2. `Device.realize(seed)` 只在 `instance` 層缺值時，依 `fabrication` 抽樣補上，並把來源標為 `sampled`；量測來的值標為 `measured`。同一 seed MUST 產生同一實例。
3. `calibration` 值 MUST 帶 `uncertainty`、`calibrated_at`、`routine` 與（若有）校正時的 runtime 條件；過期（超過 `calibration_validity`，預設 24 h）時發出 QHDL-W003。
4. 設計檔中的 `runtime` 區塊只給控制量的初始值；執行時的值由 `RuntimeState` 物件維護（模擬器或真實驅動回報），可匯出為快照。
5. 每個有效值都記得它來自哪一層（`ResolvedParam.source_layer`），並寫入 provenance trace（§9.5）。
6. 某一層不得寫入屬於其他層的欄位（例如在 `design` 寫 `measured_length`）：QHDL-E013。
7. `experiment` 層只由 `RealizedDevice.with_injections()` 在記憶體中建立（§18），不得出現在 design / fabrication / instance / calibration 檔案；`RealizedDevice.known()`（控制系統所知的裝置，供編譯器反解控制量）MUST 剝除 `experiment` 層與 `fabrication_sampled` 值，使注入的故障對編譯器而言是未知的。所有讀取 `source_layer` 的程式 MUST 依上列完整優先序處理，不得只檢查 `calibration` 而忽略 `experiment`。
8. overlay 檔可帶 `attestation`：`origin`（`hardware`／`mocklab`／`simulation`）、`dataset_sha256`（64 位十六進位）與 `routines`，說明它由哪一份量測資料擬合而得；沒有 `attestation` 的檔案最多使 `twin_level` 升到 V2，只有 `origin: hardware` 可為 V3。`origin: example` 標示隨附的示意值，使用真實資料包（§12.6.7）時 MUST 略過。

**[EN]** Rules:
1. `design` uses `nominal`; `fabrication` uses `distribution` (`normal`, `lognormal`, `uniform`, `truncated_normal`, `table`) for deviations or absolute values, optionally with `lot` and `correlation` (e.g. a common gap offset for all couplers on one wafer, §7.16).
2. `Device.realize(seed)` fills `instance` values only where absent, sampling from `fabrication` and marking them `sampled`; metrology values are marked `measured`. The same seed MUST produce the same instance.
3. `calibration` values MUST carry `uncertainty`, `calibrated_at`, `routine` and, if any, the runtime conditions during calibration; stale values (older than `calibration_validity`, default 24 h) raise QHDL-W003.
4. A `runtime` block in a design file only gives the initial control values; during execution they are maintained by a `RuntimeState` object (simulated, or reported by drivers) and can be exported as a snapshot.
5. Every effective value remembers its source layer (`ResolvedParam.source_layer`), recorded in the provenance trace (§9.5).
6. A layer MUST NOT contain fields belonging to another layer (e.g. `measured_length` in `design`): QHDL-E013.
7. The `experiment` layer is created only in memory by `RealizedDevice.with_injections()` (§18) and MUST NOT appear in design / fabrication / instance / calibration files; `RealizedDevice.known()` (the device as the control system knows it, used by the compiler to invert controls) MUST strip the `experiment` layer and `fabrication_sampled` values, so injected faults are unknown to the compiler. Any code reading `source_layer` MUST honour the full precedence above and MUST NOT check only `calibration` while ignoring `experiment`.
8. An overlay file may carry an `attestation` with `origin` (`hardware` / `mocklab` / `simulation`), `dataset_sha256` (64 hex digits) and `routines`, naming the measurement dataset it was fitted to. A file without one raises `twin_level` to V2 at most; only `origin: hardware` may give V3. `origin: example` marks shipped illustrative values, which MUST be skipped when a real data pack (§12.6.7) is in use.

```python
@dataclass(frozen=True, slots=True)
class ResolvedParam:
    path: str; value_si: float; uncertainty_si: float | None
    source_layer: Literal["design", "fabrication_sampled", "instance_measured", "calibration", "experiment",
                          "runtime"]
    source_ref: str                                   # file + key, or driver id
    calibration: Mapping[str, str]                    # calibrated_at, routine and conditions; empty if not calibrated
class Device:                                         # design (+ fabrication overlays)
    def realize(self, seed: int, instance: InstanceOverlay | None = None) -> "RealizedDevice": ...
class RealizedDevice:                                 # design + fabrication + instance
    def with_calibration(self, cal: CalibrationOverlay) -> "RealizedDevice": ...
    def with_injections(self, params: Mapping[str, float] | None = None,
                        environment: Mapping[str, float] | None = None) -> "RealizedDevice": ...   # §18
    def without_injections(self) -> "RealizedDevice": ...
    def known(self) -> "RealizedDevice": ...          # strips fabrication_sampled and experiment (rule 7)
    def resolve(self, path: str, runtime: "RuntimeState | None" = None) -> ResolvedParam: ...
    twin_level: Literal["V1", "V2", "V3-mock", "V3"]
class RuntimeState:
    def get(self, path: str) -> float: ...; def set(self, path: str, value_si: float, t_s: float) -> None: ...
    def snapshot(self) -> Mapping[str, float]: ...
```

### 6.4 元件型別註冊表 · Component Type Registry

**[中]** 每個 type 由 `ComponentSpec` 描述，註冊於 `qcsope/hardware/registry/`。新增 type 必須提供：schema 片段、ports、支援的精度層級、物理原理說明（中英）、文獻（DOI）、已知限制。

**[EN]** Each type is described by a `ComponentSpec` registered in `qcsope/hardware/registry/`. A new type MUST provide: a schema fragment, ports, supported fidelity levels, a bilingual physics description, references (DOI), and known limitations.

```python
@dataclass(frozen=True)
class PortSpec:
    name: str
    kind: Literal["optical_in", "optical_out", "electrical_in", "electrical_out", "microwave_in", "microwave_out"]
    modes: int = 1                     # optical spatial modes carried by this port

@dataclass(frozen=True)
class ComponentSpec:
    type_name: str                     # e.g. "mzi"
    architecture: Literal["photonic", "superconducting", "trapped_ion", "classical"]
    ports: tuple[PortSpec, ...]
    extra_port_kinds: tuple[str, ...]  # kinds of ports a QHDL file may declare beyond `ports`
    fidelity_levels: tuple[str, ...]   # subset of ("L0","L1","L2","L3")
    design_fields: Mapping[str, FieldSpec]        # per state layer (§6.3)
    fabrication_fields: Mapping[str, FieldSpec]
    instance_fields: Mapping[str, FieldSpec]
    calibration_fields: Mapping[str, FieldSpec]
    runtime_fields: Mapping[str, FieldSpec]       # incl. control settings
    validity: "ValidityDomain"                    # §7.17
    principle_zh: str
    principle_en: str
    references: tuple[str, ...]        # bibliography keys (§27.F)
    limitations: tuple[str, ...]
    model_factory: str                 # import path of the PhysicalComponent subclass
```

### 6.5 共同元件介面 · Common Component Interface

```python
class PhysicalComponent(ABC):
    """所有元件的共同介面 / Common interface for all components."""
    id: str
    spec: ComponentSpec
    fidelity: str

    def get_geometry(self) -> Geometry: ...
    def get_material_parameters(self) -> Mapping[str, float]: ...          # SI
    def get_control_parameters(self) -> Mapping[str, float]: ...           # SI
    def set_control_parameters(self, values: Mapping[str, float]) -> None: ...
    def derive_dynamics(self, params: Mapping[str, ResolvedParam], env: EnvironmentSample,
                        wavelength_m: float) -> ComponentAction: ...   # params resolved per §6.3
    def effects_included(self) -> tuple[str, ...]: ...                 # physical effects modelled at this fidelity (§9.5)
    def calibrate(self, measurements: CalibrationData) -> CalibrationRecord: ...
    def failure_modes(self) -> tuple[str, ...]: ...                        # fault-injection effect names (§18)
```

**[中]** `derive_dynamics` 回傳 `ComponentAction`，依元件種類為下列之一：
- `ModeTransfer`：線性光學（含損耗）的模式轉換矩陣 `S`（m_out × m_in 複數，|σ_max| ≤ 1），以及對內部自由度的作用（時間延遲、頻率相位 φ(ω)）。
- `SourceEmission`：光子數分布、內部模式波包、與泵浦的時間關係。
- `DetectorPOVM`：threshold / PNR 偵測的 POVM 與時間響應。
- `Hamiltonian`：H(t) 與 Lindblad 算符（物質系統：量子點、transmon、離子）。
- `ClassicalTiming`：延遲與吞吐量（FPGA、解碼器）。
- `EnvironmentAction`：沒有光學埠、只經由共享環境（§7.14、§7.16）影響其他元件的型別（低溫平台、馬達旋轉台）對環境鍵的貢獻：`values` 為確定值（SI），`spreads` 為每次環境抽樣加上的零均值高斯誤差的 1σ（SI），`targets` 為受影響的元件 id。

**[EN]** `derive_dynamics` returns a `ComponentAction`, one of:
- `ModeTransfer`: the (lossy) linear-optical mode-transfer matrix `S` (complex m_out × m_in, |σ_max| ≤ 1) plus the action on internal degrees of freedom (time delay, spectral phase φ(ω)).
- `SourceEmission`: photon-number distribution, internal-mode wavepacket, timing relative to the pump.
- `DetectorPOVM`: threshold/PNR detection POVM and time response.
- `Hamiltonian`: H(t) and Lindblad operators (matter systems: QD, transmon, ion).
- `ClassicalTiming`: latency and throughput (FPGA, decoder).
- `EnvironmentAction`: for types with no optical port that act on other components only through the shared environment (§7.14, §7.16), such as the cryostat stage and the motorized rotation stage, their contribution to environment keys: `values` are deterministic values (SI), `spreads` the 1σ (SI) of a zero-mean Gaussian error added at every environment draw, and `targets` the ids of the affected components.

**[中]** `EnvironmentAction` 規則：
1. 元件模型本身不抽亂數；`spreads` 的誤差由環境模型（§7.14）在每次環境抽樣時，以該次抽樣的亂數串流加到對應的鍵上，所以同一次抽樣中所有讀取該鍵的元件看到同一個值（§7.16）。
2. 低溫平台（§7.13）：`values = {"cryo_temperature": ε}`，`spreads` 為空，`targets` 為讀取 T_cryo 的元件（量子點、SNSPD）。
3. 馬達旋轉台（§7.8）：對它承載的每一個波片 `<plate>`，`values["<plate>.angle_error"]` = 指令角度依旋轉台解析度量化後的殘差 + 旋轉台校正偏移 `offset`，`spreads["<plate>.angle_error"]` = `repeatability_sigma`；兩者合起來就是 §7.8 中 θ_actual 的旋轉台誤差 ε_stage，在 L1 以上列為效應 `stage_positioning_error`（§27.H）；L0 為理想定位（`values` 與 `spreads` 皆為 0）。

**[EN]** `EnvironmentAction` rules:
1. The component model draws no randomness itself. The environment model (§7.14) adds the `spreads` errors to their keys at every environment draw, from that draw's random stream, so every component reading a key in one draw sees the same value (§7.16).
2. Cryostat stage (§7.13): `values = {"cryo_temperature": ε}`, empty `spreads`, and `targets` are the components that read T_cryo (QD, SNSPD).
3. Motorized rotation stage (§7.8): for every waveplate `<plate>` it carries, `values["<plate>.angle_error"]` = the residual of quantizing the commanded angle to the stage resolution + the stage calibration offset `offset`, and `spreads["<plate>.angle_error"]` = `repeatability_sigma`; together these are the stage error ε_stage in the §7.8 θ_actual formula; from L1 up it is listed as the effect `stage_positioning_error` (§27.H), while L0 positions ideally (all `values` and `spreads` are 0).

### 6.6 解析與驗證規則 · Parsing and Validation Rules

| Code | 條件 Condition |
|---|---|
| QHDL-E001 | 未知 component type · unknown component type |
| QHDL-E002 | 重複 id · duplicate id |
| QHDL-E003 | 連線端點不存在 · connection endpoint does not exist |
| QHDL-E004 | 連線方向或種類不符（out→in、optical→optical）· port direction/kind mismatch |
| QHDL-E005 | 輸入 port 有多於一條連線；或一個光學輸出 port 接到多個輸入（被動連線不能複製光子，分光必須使用耦合器或分束器元件；雷射的古典光束與電訊號可以分接）· more than one connection into an input port, or one optical output port feeding several inputs (a passive connection cannot copy photons, so light MUST be split by a coupler or beam-splitter component; a laser's classical beam and electrical signals MAY fan out) |
| QHDL-E006 | 非物理值（效率 ∉ [0,1]、負長度、負損耗、非正的 `correlation_time`）· non-physical value (incl. non-positive `correlation_time`, §7.14) |
| QHDL-E007 | 不支援的精度層級 · unsupported fidelity level |
| QHDL-E008 | 循環 include · include cycle |
| QHDL-E009 | `ref` 指向不存在的 template · dangling template ref |
| QHDL-E010 | 單位維度不符 · unit dimension mismatch |
| QHDL-E011 | 缺少必要欄位 · missing required field |
| QHDL-E012 | calibration 指向不存在的元件或欄位 · calibration targets unknown component/field |
| QHDL-E013 | 欄位寫在錯誤的狀態層 · field placed in the wrong state layer |
| QHDL-E014 | overlay 的 design_hash / instance_id 與裝置不符 · overlay does not match device design hash / instance id |
| QHDL-W001 | 光學輸出 port 未連線（將視為吸收）· unconnected optical output (treated as absorbed) |
| QHDL-W002 | 參數超出文獻常見範圍 · parameter outside typical literature range |
| QHDL-W003 | 校正資料過期 · stale calibration |
| QHDL-W004 | 參數超出模型適用範圍（§7.17）· parameter outside model validity domain |

```python
def load_device(path: str | Path, preset: str | None = None,
                overrides: Mapping[str, Any] | None = None) -> Device: ...
class Device:
    id: str; architecture: str; components: Mapping[str, ComponentDecl]
    graph: OpticalGraph                       # nodes = ports, edges = connections
    def realize(self, seed: int) -> RealizedDevice: ...
    def hash(self) -> str: ...                # SHA-256 of canonical JSON (sorted keys, SI values)
    def with_overrides(self, overrides: Mapping[str, Any]) -> "Device": ...
def validate_qhdl(path: str | Path) -> list[Diagnostic]: ...
```

---

## 7. 物理模型 · Physics Models

**[中]** 本節定義每個元件在各精度層級的方程式。凡標示「MUST 測試」者，必須在對應 checkpoint 有自動測試。

**[EN]** This section defines each component's equations per fidelity level. Items marked "MUST test" require automated tests in the corresponding checkpoint.

### 7.1 材料 · Materials (`qcsope.physics.materials`)

**[中]** 折射率由 Sellmeier 方程式給出：

**[EN]** Refractive indices follow the Sellmeier equation:

```
n²(λ) = 1 + Σ_i  B_i λ² / (λ² − C_i)          (λ in µm)
n(λ, T) = n(λ, T0) + (dn/dT) (T − T0)
n_g(λ) = n − λ dn/dλ          (computed by analytic derivative of the Sellmeier form)
```

| 材料 Material | 係數來源 Coefficient source |
|---|---|
| Si₃N₄ (LPCVD) | Luke et al., Opt. Lett. 40, 4823 (2015) `[verify]` |
| SiO₂ (fused silica) | Malitson, JOSA 55, 1205 (1965) |
| α-quartz (o, e) | Ghosh, Opt. Commun. 163, 95 (1999) `[verify]` |
| LiNbO₃ (o, e) | Zelmon et al., JOSA B 14, 3319 (1997) `[verify]` |
| KTP (x, y, z) | Kato & Takaoka, Appl. Opt. 41, 5040 (2002) `[verify]` |
| Air | Ciddor, Appl. Opt. 35, 1566 (1996) |

**[中]** MUST 測試：在 1550 nm 的 SiO₂ 折射率 = 1.4440 ± 0.0002；n_g > n（正常色散區）。

**[EN]** MUST test: SiO₂ index at 1550 nm = 1.4440 ± 0.0002; n_g > n in the normal-dispersion region.

### 7.2 波導與模式求解 · Waveguides and Mode Solving (`qcsope.physics.em`)

**[中]**
- L1：n_eff(λ) 以使用者提供的二次多項式或查表；損耗 α（1/m）；傳播相位 φ = 2π n_eff L / λ；振幅透射 t = exp(−αL/2)。
- L2：有效折射率法（effective index method）：先解垂直方向 slab 模，再解水平方向；得到 n_eff(λ, w, h)。
- L3：2D 有限差分（Yee 網格的半向量本徵值問題）模式求解器，`scipy.sparse.linalg.eigs`，回傳模場 E(x,y) 供重疊積分（耦合器、光纖耦合效率）。這就是本專案的「電磁求解器」：對結構不隨傳播方向變化的元件，模式求解 + 耦合模理論已足夠，不需要 3D FDTD。
- 內部自由度：傳播對頻率分量施加 φ(ω) = n_eff(ω) ω L / c，展開至二階得群延遲 τ_g = n_g L / c 與 GVD；這些用於導出可區分性與偏振退相干（§7.8、§9.4）。

**[EN]**
- L1: n_eff(λ) from a user quadratic polynomial or table; loss α (1/m); propagation phase φ = 2π n_eff L / λ; amplitude transmission t = exp(−αL/2).
- L2: effective index method: solve the vertical slab mode, then the lateral one, giving n_eff(λ, w, h).
- L3: 2D finite-difference (semi-vectorial eigenproblem on a Yee grid) mode solver using `scipy.sparse.linalg.eigs`, returning E(x,y) for overlap integrals (couplers, fiber coupling). This is the project's "EM solver": for structures invariant along propagation, mode solving + coupled-mode theory is sufficient; 3D FDTD is not required.
- Internal DOF: propagation applies φ(ω) = n_eff(ω) ω L / c; to second order this gives group delay τ_g = n_g L / c and GVD, used to derive distinguishability and polarization decoherence (§7.8, §9.4).

**[中]** MUST 測試：L3 求解器對對稱 slab 波導的 n_eff 與解析超越方程式解相差 < 1e-4；網格加密時收斂。

**[EN]** MUST test: the L3 solver matches the analytic transcendental slab solution to < 1e-4 in n_eff, and converges under grid refinement.

### 7.3 定向耦合器 · Directional Coupler

```
κ(λ, gap)   L1: κ = κ0 · exp(−(gap − gap0)/d_decay) · (λ/λ0)^p          (fit parameters in template)
            L2/L3: κ = (π/λ)(n_even − n_odd)  from supermode solve
θ = κ L_c + θ_bend
S_dc = t_dc · [[cos θ, i sin θ], [i sin θ, cos θ]]       t_dc = excess-loss amplitude
```

**[中]** `t_dc` 是耦合器的總額外損耗，含其中的傳播損耗；波導 template 只提供截面。

**[EN]** `t_dc` is the coupler's total excess loss, propagation inside it included; the waveguide template supplies only the cross-section.

**[中]** MUST 測試：無損時 S_dc 為么正；改變 gap 改變分光比；以 gap σ = 5 nm 抽樣得到的分光比分布與解析線性化結果一致。

**[EN]** MUST test: S_dc is unitary when lossless; changing the gap changes the splitting ratio; sampling with σ_gap = 5 nm gives a splitting distribution consistent with the analytic linearization.

### 7.4 熱光相移器 · Thermo-Optic Phase Shifter

```
ΔT_i   = Σ_j  R_th[i,j] · P_j                         (thermal crosstalk matrix, diag = R_th)
Δφ_i   = (2π/λ) · (dn/dT) · ΔT_i · L_ps
τ_th   : first-order response  ΔT(t) = ΔT_∞ (1 − e^{−t/τ_th})
drift  : chip temperature residual (TEC) → common-mode Δφ
```

**[中]** 熱光相移器僅用於「靜態」設定（τ_th ~ 10 µs ≫ t_slot）。編譯器 MUST NOT 使用熱光相移器實作 feed-forward；feed-forward 只能使用 EO 元件。違反時拋出 COMP-E021。

**[EN]** Thermo-optic shifters are for static settings only (τ_th ~ 10 µs ≫ t_slot). The compiler MUST NOT implement feed-forward with thermo-optic shifters; only EO components may be used for feed-forward. Violation raises COMP-E021.

### 7.5 MZI · Mach–Zehnder Interferometer

```
S_mzi = P(φ_ext) · S_dc_b · P_arm(φ_int, Δ_arm) · S_dc_a
P(φ) = diag(e^{iφ}, 1)
```

**[中]** MUST 測試（草稿測試 A 的 dual-rail 版本）：(1) 在 50:50 耦合器下，φ_int 掃描得到 cos² 條紋；(2) 改變 dn/dT、臂長、gap 會改變輸出；(3) 耦合器誤差使最大消光比有限，且與解析式 ER = 1/tan²(2δθ) 一致。

**[EN]** MUST test (dual-rail version of the draft's Test A): (1) with 50:50 couplers, sweeping φ_int gives cos² fringes; (2) changing dn/dT, arm length or gap changes the output; (3) coupler errors limit the extinction ratio consistently with the analytic ER = 1/tan²(2δθ).

### 7.6 電光元件 · Electro-Optic Components

```
Δφ(V) = π V / V_π                       (Pockels, linear)
EO switch = MZI with EO arms;  extinction ratio ER from coupler imbalance (as §7.5)
switching: φ(t) follows V(t) with 10–90 % rise time t_r (default 100 ps)
```

### 7.7 光纖延遲線 · Fiber Delay Line

```
τ = n_g L / c ;  η = 10^{−α_dB L / 10} ;  phase drift φ(t) = (2π/λ)(dn/dT·L + n·dL/dT·... ) ΔT(t) + vibration term
```

**[中]** 延遲線長度由排程器（§10.8）根據 feed-forward 延遲自動決定，不由使用者手填。

**[EN]** Delay-line lengths are derived by the scheduler (§10.8) from feed-forward latency, not entered by hand.

### 7.8 波片與 PBS（偏振）· Waveplates and PBS (Polarization)

```
Γ(λ, T)  = 2π (n_e(λ,T) − n_o(λ,T)) d / λ                 (retardance)
J(θ, Γ)  = R(−θ) · diag(e^{−iΓ/2}, e^{iΓ/2}) · R(θ)       (Jones matrix, fast axis at θ)
θ_actual = θ_command + offset_cal + ε_stage,  ε_stage ~ N(0, σ_repeat²)
PBS      : J_T = diag(√T_p, √T_s'), J_R = diag(√R_p', √R_s)   (finite extinction)
```

**[中]** 光譜效應：Γ 對 ω 的依賴使不同頻率分量得到不同偏振轉換；對有頻寬的單光子，偏振相干性 ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω（草稿 §13.1），由 T0 引擎的內部模式自動得到，不另設 T₂。

**[EN]** Spectral effect: Γ depends on ω, so different frequency components get different polarization transformations; for a finite-bandwidth photon the polarization coherence is ρ_HV ∝ ∫|f(ω)|² e^{iΔφ(ω)} dω (draft §13.1). The T0 engine obtains this automatically from internal modes; no separate T₂ is set.

**[中]** MUST 測試（草稿測試 A 原表）：HWP 22.5° 使 |H⟩ → 接近 |+⟩；20° 與 25° 偏離；改變石英厚度或折射率，結果依模型改變；全部輸出與理想值的偏差與解析 Jones 計算一致（< 1e-12）。

**[EN]** MUST test (draft Test A table): HWP at 22.5° maps |H⟩ to near |+⟩; 20° and 25° deviate; changing quartz thickness or index changes the result per the model; all deviations agree with analytic Jones calculus (< 1e-12).

### 7.9 損耗的量子描述 · Quantum Description of Loss

**[中]** 損耗以「分光到環境模式」表示：m 個系統模式的有損 S（m×m）以 Sz.-Nagy 擴張嵌入 2m×2m 么正矩陣 U = [[S, (I−SS†)^{1/2}], [(I−S†S)^{1/2}, −S†]]，環境模式最後被 trace out。這是 T0 的標準作法，保證 CPTP。

**[EN]** Loss is modelled as beam-splitting into environment modes: the lossy m×m S is embedded into a 2m×2m unitary by the Sz.-Nagy dilation U = [[S, (I−SS†)^{1/2}], [(I−S†S)^{1/2}, −S†]], and the environment modes are traced out. This is T0's standard method and guarantees CPTP.

**[中]** MUST 測試：U 為么正（‖U†U − I‖ < 1e-12）；單光子存活機率 = ‖S e_i‖²。

**[EN]** MUST test: U is unitary (‖U†U − I‖ < 1e-12); single-photon survival = ‖S e_i‖².

### 7.10 量子點單光子源 · Quantum-Dot Single-Photon Source (`qcsope.physics.sources.qd`)

**[中]** L1（解析）：

**[EN]** L1 (analytic):

```
γ          = 1/τ_rad   (Purcell-enhanced radiative rate)
γ*(T)      = γ*_0 + a_ph · T^q_ph                 (pure dephasing; default q_ph = 1 effective, fit) [verify]
M_ZPL      = γ / (γ + 2γ* + 2γ_sd)                (ZPL indistinguishability; γ_sd from spectral diffusion)
B²(T)      = exp(−∫ J(ω)/ω² coth(ħω/2k_BT) dω),  J(ω) = α ω³ exp(−ω²/ω_c²)     (Debye–Waller / ZPL fraction)
η_total    = p_exc · β · η_out · η_fiber · η_filter(B²)
p(1)       = η_total (1 − p2) ;  p(2) ≈ g2(0) · η_total² / 2 ;  p(0) = 1 − p(1) − p(2)
g2(0)      = re-excitation model:  g2 ≈ c_re · (t_pulse / τ_rad)            (L1); from L2 Lindblad otherwise
internal wavepacket:  ξ(t) = √γ e^{−γt/2} e^{−iω0 t} Θ(t),  with ω0 sampled per photon from spectral diffusion
```

**[中]** L2：三能階（基態、激子、雙激子可選）主方程式，脈衝 π 激發的時變 Hamiltonian H(t) = (Ω(t)/2)(σ⁺ + σ⁻)，Lindblad 算符 √γ σ⁻ 與 √(2γ*) σ⁺σ⁻。以量子迴歸定理計算 g2(0) 與兩光子干涉可見度 M（Kiraz, Atatüre & Imamoğlu, PRA 69, 032305 (2004)）。溫度只透過 γ*(T) 與 B²(T) 進入，T = 0 K + ε。

**[EN]** L2: a three-level (ground, exciton, optional biexciton) master equation with pulsed π excitation, H(t) = (Ω(t)/2)(σ⁺ + σ⁻), Lindblad operators √γ σ⁻ and √(2γ*) σ⁺σ⁻. g2(0) and two-photon interference visibility M are computed via the quantum regression theorem (Kiraz, Atatüre & Imamoğlu, PRA 69, 032305 (2004)). Temperature enters only via γ*(T) and B²(T), with T = 0 K + ε.

**[中]** M 是兩個一般光子的重疊，不含 g2 的損失；L2 由 M = M_tot/(1 − p_b)² 得到，p_b = g2 N/2 + f_leak 是額外光子（再激發、雷射洩漏）的比例，額外光子與所有光子可區分。HOM 可見度 V = M(1 − p_b)² − g2 ≈ M − (1 + M) g2。所選精度層級沒有模型的激發方式 MUST 以 PHYS-E002 拒絕：L1 有 `resonant_pi_pulse` 與 `two_photon`；L2 另有 `cross_polarized_resonant` 與 `cavity_filtered_detuned`；`phonon_assisted` 與 `above_band` 尚無模型。

**[EN]** M is the overlap of two regular photons and leaves out the g2 loss; L2 obtains it as M = M_tot/(1 − p_b)², where p_b = g2 N/2 + f_leak is the share of extra photons (re-excitation, laser leakage), which are distinguishable from every photon. The HOM visibility is V = M(1 − p_b)² − g2 ≈ M − (1 + M) g2. An excitation scheme that the chosen fidelity level does not model MUST be rejected with PHYS-E002: L1 models `resonant_pi_pulse` and `two_photon`; L2 also `cross_polarized_resonant` and `cavity_filtered_detuned`; `phonon_assisted` and `above_band` have no model yet.

**[中]** 不同量子點之間的光子：各點中心頻率不同，經 Stark 調諧後殘差 Δω ~ N(0, σ_tune²)；兩光子重疊 |⟨ξ_a|ξ_b⟩|² 由波包解析計算。這是「遠端量子點 HOM 可見度低於單一量子點」的物理來源（校準目標：Zhai et al. 2022 `[verify]`）。

**[EN]** Photons from different QDs: each dot has its own centre frequency; after Stark tuning the residual is Δω ~ N(0, σ_tune²); the overlap |⟨ξ_a|ξ_b⟩|² is computed analytically from wavepackets. This is the physical origin of remote-QD HOM visibility being lower than single-dot visibility (calibration target: Zhai et al. 2022 `[verify]`).

**[中]** MUST 測試：(1) γ* = 0、無頻譜擴散時 M = 1（預設 5 ps 脈寬）；(2) M 隨 ε（溫度）單調下降；(3) L2 在弱 γ* 極限與 L1 解析式相符（預設 5 ps 脈寬，相對誤差 < 1 %）；(4) g2 隨脈寬增加。

**[EN]** MUST test: (1) M = 1 with γ* = 0 and no spectral diffusion (default 5 ps pulse); (2) M decreases monotonically with ε (temperature); (3) L2 agrees with L1 in the weak-γ* limit (default 5 ps pulse, < 1 % relative); (4) g2 increases with pulse width.

### 7.11 SPDC 源 · SPDC Source (`qcsope.physics.sources.spdc`)

```
JSA  f(ω_s, ω_i) = α(ω_s + ω_i) · φ(ω_s, ω_i)                 pump envelope × phase matching
φ    = sinc(Δk L / 2) · e^{iΔk L/2}  (or Gaussian-apodized),  Δk = k_p − k_s − k_i − 2π/Λ
Schmidt:  f = Σ_k √λ_k u_k(ω_s) v_k(ω_i)  (SVD on a discretized grid)
purity P = Σ λ_k² ;   per Schmidt mode: two-mode squeezed vacuum, p(n) = (1−x_k) x_k^n,  x_k = tanh² r_k
heralding: herald detector POVM (§7.12) applied to idler; signal state conditioned on click
```

**[中]** MUST 測試：Schmidt 數 K = 1/P ≥ 1；高增益時多對事件比例與熱分布一致；heralded g2 隨泵浦功率線性上升（低增益）。

**[EN]** MUST test: Schmidt number K = 1/P ≥ 1; multi-pair fraction matches thermal statistics at high gain; heralded g2 rises linearly with pump power (low gain).

### 7.12 探測器 · Detectors (`qcsope.physics.detectors`)

```
Threshold POVM with efficiency η and dark-count probability p_d per gate window:
  Π_off = (1 − p_d) Σ_n (1 − η)^n |n⟩⟨n|
  Π_on  = I − Π_off
PNR (optional, k-resolving):  Π_k = Σ_n C(n,k) η^k (1−η)^{n−k} |n⟩⟨n|   (convolved with dark counts)
p_d = R_dc · t_window
Dead time / reset: efficiency after a click at t0:  η(t) = η0 · (1 − e^{−(t−t0)/τ_reset})   (SNSPD)
                   SPAD: η(t) = 0 for t − t0 < t_dead, then η0; afterpulse prob p_ap · e^{−(t−t0)/τ_ap}
Jitter: click time = t_arrival + Δ,  Δ ~ Gaussian(σ = FWHM/2.355) ⊕ exponential tail (weight w_tail, τ_tail)
Internal modes: detectors do not resolve frequency/time inside the window → POVM acts as identity on internal DOF.
SNSPD at T = ε: R_dc(ε) and η(ε) via optional model  R_dc = R_dc0 · exp((ε − ε0)/T_s)  (knob, default off) [verify]
```

**[中]** MUST 測試：Σ POVM = I；有 n 個光子時的點擊機率 = 1 − (1−p_d)(1−η)^n；dead-time 模擬在高計數率下呈現飽和曲線，與解析非癱瘓/癱瘓模型一致。

**[EN]** MUST test: Σ POVM = I; click probability with n photons = 1 − (1−p_d)(1−η)^n; dead-time simulation saturates at high rates, consistent with analytic non-paralyzable/paralyzable models.

### 7.13 低溫平台 · Cryostat Stage

**[中]** 唯一參數為 ε（K）。T_cryo = 0 + ε 傳給量子點（γ*、B²）與 SNSPD（可選暗計數模型）。不模擬冷卻功率、熱負載或振動。儀表板提供 ε 旋鈕（0.01–20 K）。低溫平台模型以 `EnvironmentAction` 提供 T_cryo（§6.5）。

**[EN]** The only parameter is ε (K). T_cryo = 0 + ε feeds the QD (γ*, B²) and the SNSPD (optional dark-count model). Cooling power, heat load and cryo vibration are not modelled. The dashboard provides an ε knob (0.01–20 K). The cryostat-stage model supplies T_cryo as an `EnvironmentAction` (§6.5).

### 7.14 環境 · Environment (`qcsope.physics.environment`)

```
Room/chip temperature: Ornstein–Uhlenbeck process T(t), parameters (mean, σ, τ_corr)
Vibration: phase noise φ_vib(t) with PSD S(f) ∝ 1/f in band, scaled to amplitude_rms; free-space & fiber only
Air index (free space): Ciddor(λ, P, T, RH, CO2)
EnvironmentState(t) is sampled once per shot batch (slow drift) and per slot (fast noise) as configured.
```

**[中]** OU 參數對應 QHDL `environment`：平均 = `value`；σ = `chip_temperature.residual_std` / `room_temperature.fluctuation_std`；τ_corr = 各自的 `correlation_time`（時間量）。規則：
1. `correlation_time` 為選填；未給時使用預設值 晶片 60 s、室溫 600 s（§7.16 表「s–min」範圍內；亦列於 §27.E），且所用預設值 MUST 以字串（例如 `"chip_temperature.correlation_time = 60 s (default)"`）記錄在 RunManifest 的 `environment_assumptions` 欄位（§21.1）。此欄位記錄預設參數假設，與 `independence_assumptions`（§7.16 獨立性近似）分開。
2. 驗證在 QHDL 解析期進行（§6.6）：`correlation_time` 單位維度不是時間時拋出 QHDL-E010；非正值或非有限值拋出 QHDL-E006。
3. σ 為 0 或未給 `residual_std` / `fluctuation_std` 時，該溫度為常數，不建立 OU 過程，也不記錄 `correlation_time` 的預設值。
4. 未給 `chip_temperature`（例如 B1 桌上型裝置）時，晶片溫度沿用 `room_temperature` 的同一條 OU 軌跡（τ_corr 取室溫的值，預設 600 s），而不另建一條獨立的晶片軌跡。

**[EN]** OU parameters map to QHDL `environment`: mean = `value`; σ = `chip_temperature.residual_std` / `room_temperature.fluctuation_std`; τ_corr = the respective `correlation_time` (a time quantity). Rules:
1. `correlation_time` is optional; when absent the defaults are 60 s (chip) and 600 s (room), within the §7.16 "s–min" range (also listed in §27.E), and each default used MUST be recorded as a string (e.g. `"chip_temperature.correlation_time = 60 s (default)"`) in the RunManifest field `environment_assumptions` (§21.1). That field holds default-parameter assumptions and is separate from `independence_assumptions` (§7.16 independence approximations).
2. Validation happens at QHDL parse time (§6.6): a `correlation_time` whose dimension is not time raises QHDL-E010; a non-positive or non-finite value raises QHDL-E006.
3. When σ is 0 or `residual_std` / `fluctuation_std` is absent, that temperature is constant: no OU process is built and no `correlation_time` default is recorded.
4. When `chip_temperature` is absent (e.g. a B1 tabletop device), the chip follows the same OU trajectory as `room_temperature` (τ_corr taken from the room, default 600 s) instead of a separate chip trajectory.

### 7.15 古典時序電子學 · Classical Timing Electronics

```python
@dataclass(frozen=True)
class LatencyModel:
    fixed_ns: float                 # pipeline latency
    per_item_ns: float              # per-event processing cost
    jitter_ns_rms: float
    throughput_events_per_ns: float
def total_feedforward_latency(chain: Sequence[LatencyModel], n_events: int, rng) -> float: ...
```

**[中]** 預設鏈（§5.4）：readout 5 ns → tagger 10 ns → FPGA（cycles/f_clk）→ DAC 10 ns → EO 1 ns。

**[EN]** Default chain (§5.4): readout 5 ns → tagger 10 ns → FPGA (cycles/f_clk) → DAC 10 ns → EO 1 ns.

### 7.16 環境相關性與記憶效應 · Environmental Correlations and Memory Effects (`qcsope.physics.environment`)

**[中]** 錯誤不得預設為彼此獨立（P10）。下列機制 MUST 以「共享隨機過程」建模：同一個樣本同時作用在所有受影響的元件上，並在時間上有相關性。

**[EN]** Errors MUST NOT be assumed independent (P10). The following mechanisms MUST be modelled as shared stochastic processes: one sample acts on every affected component at once, with temporal correlation.

| 機制 Mechanism | 共享範圍 Shared across | 時間尺度 Time scale | 模型 Model | 造成的相關 Resulting correlation |
|---|---|---|---|---|
| 晶片溫度漂移 Chip temperature drift | 同一晶片所有熱光相移器 · all thermo-optic shifters on a chip | s–min | OU 過程 · OU process | 所有 MZI 相位共模誤差 · common-mode phase errors |
| 熱串擾 Thermal crosstalk | 鄰近相移器 · neighbouring shifters | µs | R_th 矩陣（§7.4）· matrix | 空間相關相位誤差 · spatially correlated phase errors |
| 晶圓製程共同偏移 Wafer-level fab offset | 同一 lot / 晶圓的元件 · parts from one lot / wafer | 固定 static | fabrication `correlation`（§6.3）| 耦合器分光比的系統性偏差 · systematic splitting bias |
| 振動 Vibration | 同一光學桌 / 光纖束 · one table / fiber bundle | ms | 1/f PSD | 光纖延遲相位相關 · correlated fiber-delay phases |
| 泵浦功率漂移 Pump power drift | 同一雷射驅動的所有量子點 · all QDs on one pump | s | OU | 激發機率、g2 同步變化 · correlated p_exc, g2 |
| 頻譜擴散 Spectral diffusion | 同一量子點連續發出的光子 · successive photons of one QD | ns–ms | OU 頻率過程 · OU frequency process | 光子間可區分性相關、HOM 隨時間差變化 · correlated distinguishability vs. emission delay |
| 量子點閃爍 Blinking | 同一量子點 · one QD | µs–ms | 二態馬可夫鏈 · telegraph process | 光子數的群聚丟失 · bursty photon loss |
| 探測器 dead time / reset | 同一探測器的連續點擊 · successive clicks of one detector | ns | §7.12 | 效率依賴前一次點擊（記憶）· efficiency depends on previous click (memory) |
| 解碼器 backlog | 連續 QEC 層 · successive QEC layers | ns–µs | 佇列模型 · queue model | 延遲與損耗在時間上相關 · temporally correlated latency and loss |

```python
class EnvironmentProcess(ABC):
    name: str; affects: tuple[str, ...]                 # component-id globs
    def sample_path(self, t_s: np.ndarray, rng: np.random.Generator) -> np.ndarray: ...   # shared trajectory
class EnvironmentModel:
    processes: tuple[EnvironmentProcess, ...]
    def sample(self, rng, runtime: RuntimeState | None = None,
               processes: Mapping[str, float] | None = None) -> "EnvironmentSample": ...   # one joint draw
    def stream(self, period_s: float) -> "EnvironmentStream": ...    # correlated samples, one per shot (or batch)
@dataclass(frozen=True, slots=True)
class EnvironmentSample:
    values: Mapping[str, np.ndarray]                    # process name → value(s) of this shot (or batch)
    seed_key: tuple[int, ...]
```

**[中]** QHDL 的 `blinking.on_rate` 為暗 → 亮、`off_rate` 為亮 → 暗的速率；亮態機率 = on_rate/(on_rate + off_rate)。晶片外的光纖與波片在 L2 沒有自己的溫度時跟隨 `chip_temperature`。

**[EN]** `blinking.on_rate` is the off → on and `off_rate` the on → off rate; the on-probability is on_rate/(on_rate + off_rate). At L2 an off-chip fibre or wave plate without a temperature of its own follows `chip_temperature`.

**[中]** 傳遞規則：(1) T0 在每個 `EnvironmentSample` 下推導 `ComponentAction`；(2) 通道萃取對環境做「條件化」而非直接平均（§9.6）；(3) T1 每條軌跡抽一個 `EnvironmentSample`，所有基元共用；(4) T2 使用相關錯誤模型（§14.2）；(5) 若為了效能而改用 i.i.d. 近似，必須以 `independence_assumption` 宣告並在 provenance 記錄。

**[EN]** Propagation rules: (1) T0 derives `ComponentAction` under each `EnvironmentSample`; (2) channel extraction conditions on the environment rather than averaging it away (§9.6); (3) T1 draws one `EnvironmentSample` per trajectory, shared by all primitives; (4) T2 uses correlated error models (§14.2); (5) any i.i.d. approximation used for speed MUST be declared via `independence_assumption` and recorded in provenance.

**[中]** MUST 測試：(a) 開啟晶片溫度漂移時，兩個 MZI 的相位誤差相關係數與解析值一致，關閉時 ≈ 0；(b) 頻譜擴散使相隔 Δt 的兩光子 HOM 可見度隨 Δt 下降，與 OU 解析式一致；(c) 以相關模型與 i.i.d. 模型跑同一 QEC 實驗，結果差異可被偵測並在報告中呈現。

**[EN]** MUST test: (a) with chip drift on, the phase-error correlation of two MZIs matches the analytic value, and ≈ 0 when off; (b) spectral diffusion lowers the HOM visibility of two photons Δt apart as Δt grows, matching the OU formula; (c) running the same QEC experiment with correlated vs. i.i.d. models gives a detectable difference that the report shows.

### 7.17 模型適用範圍與不確定度 · Model Validity Domains and Uncertainty

```python
@dataclass(frozen=True, slots=True)
class ValidityDomain:
    ranges: Mapping[str, tuple[float, float]]           # SI ranges where the model is trusted
    assumptions_zh: tuple[str, ...]; assumptions_en: tuple[str, ...]   # e.g. "weak phonon coupling", "single-mode waveguide"
    neglected_effects: tuple[str, ...]                  # effects known to be outside the model
    references: tuple[str, ...]
@dataclass(frozen=True, slots=True)
class ParameterUncertainty:
    path: str; kind: Literal["normal", "lognormal", "uniform", "samples"]; params: tuple[float, ...]
```

**[中]** 規則：(1) 每個元件模型的每個精度層級都有 `ValidityDomain`；(2) 參數超出範圍時發出 QHDL-W004，結果 manifest 記錄；(3) `Result.model_uncertainty(n_ensemble)` 以參數不確定度抽樣多個裝置實例重跑（或以敏感度線性傳遞），給出結果的模型不確定度區間，與統計誤差分開顯示；(4) 文件與儀表板使用「有效模型（effective model）」一詞，不使用「完整物理模擬」。

**[EN]** Rules: (1) every fidelity level of every component model has a `ValidityDomain`; (2) out-of-range parameters raise QHDL-W004, recorded in the manifest; (3) `Result.model_uncertainty(n_ensemble)` re-runs over device instances sampled from parameter uncertainties (or propagates linearly via sensitivities) to give a model-uncertainty band, shown separately from statistical error; (4) docs and dashboard say "effective model", never "complete physical simulation".

### 7.18 以 S 參數檔描述的元件 · Parts Described by S-Parameter Files

```yaml
design:
  s_parameters: {file: sparams/dc.s4p, ports: [in0, in1, out0, out1], time_convention: auto}   # auto | exp(+jwt) | exp(-iwt)
```

**[中]** `waveguide`、`directional_coupler` 與 `mzi` 可以用電磁模擬軟體或網路分析儀匯出的 Touchstone 檔（`.sNp`、`.ts`；scikit-rf，extra `[photonics]`）取代解析模型。`photonic_subcircuit` 是任意多埠的被動光路，埠由 QHDL 宣告，行為完全由檔案決定；綁定的零件（§12.6.2）只用於選型、BOM 與組裝。沒有檔案的元件 MUST 維持 §7.2–§7.5 的模型，結果不變。規則：
1. 被動性：求值波長兩側的取樣 MUST 滿足 σ_max(S) ≤ 1 + 1e-6，否則拒絕；整個檔案都不被動時，載入即為 QHDL-E006。
2. 波長不在檔案頻帶內 MUST 報錯（PHYS-E004），不得外推。
3. 取樣點上的矩陣與檔案相同；取樣點之間先分離整個矩陣的共同延遲，再以三次樣條內插，奇異值不得超過相鄰取樣。共同相位每步超過 1/4 圈，或估計的內插誤差超過 1e-3 時 MUST 拒絕，並說明需要的間隔。
4. 檔案的每個埠對應元件的一個光學埠或 `null`，每個光學埠剛好出現一次（QHDL-E004）。時間慣例在讀檔時統一；`auto` 由群延遲的正負判斷，判斷不了時 MUST 要求寫明，不得猜測。
5. L0 仍是理想元件；L1–L3 使用同一個矩陣。加熱器、相移器的溫度變化，以及校正、注入或覆寫的損耗、分光比與相位都作用在檔案的矩陣上。被檔案取代的參數（幾何、材料、製程變異）不再作用：注入為 EXP-E004，製程或量測值則警告。`s_parameter_loss_scale`（預設 1）是檔案損耗（dB）的倍率，noise budget 以它計算損耗的貢獻；檔案中的分光比誤差與相位誤差無法分開，MUST 註明未列入。
6. 載入時數值寫進裝置，因此裝置雜湊涵蓋檔案內容，run bundle 重跑不需要原檔。
7. 只有輸入到輸出的傳輸：反射、進入未使用埠的光都算損耗，元件之間的多次反射不計。

MUST 測試：解析模型匯出成 `.sNp` 再匯入，整個頻帶 ‖ΔS‖_F < 1e-9；有增益的檔案、頻帶外的波長與取樣太疏的檔案都被拒絕。

**[EN]** `waveguide`, `directional_coupler` and `mzi` can replace their analytic model by a Touchstone file (`.sNp`, `.ts`; scikit-rf, extra `[photonics]`) exported from an electromagnetic solver or a network analyser. `photonic_subcircuit` is a passive circuit with any number of ports, which the QHDL file declares; the file alone decides its behaviour, and a part bound to it (§12.6.2) serves selection, the BOM and the assembly only. Parts without a file MUST keep the models of §7.2–§7.5 with unchanged results. Rules:
1. Passivity: the samples on either side of the wavelength MUST have σ_max(S) ≤ 1 + 1e-6, or evaluation is refused; a file that is passive nowhere is QHDL-E006 on loading.
2. A wavelength outside the band of the file MUST be an error (PHYS-E004), never an extrapolation.
3. At a sample the matrix equals the file. Between samples the delay common to the whole matrix is separated first and the rest is interpolated by cubic splines, with singular values no larger than those of the neighbouring samples. More than a quarter turn of common phase per step, or an estimated interpolation error above 1e-3, MUST be refused with the spacing that is needed.
4. Every port of the file is one optical port of the component or `null`, and every optical port appears exactly once (QHDL-E004). Time conventions are unified when the file is read; `auto` decides by the sign of the group delay, and where that is impossible the user MUST be asked to state it, never guessed for.
5. L0 stays the ideal part; L1–L3 use the same matrix. Heaters, temperature changes of phase shifters, and a loss, splitting ratio or phase that is calibrated, injected or overridden act on top of the matrix of the file. Parameters that the file replaces (geometry, materials, fabrication spread) no longer act: injecting one is EXP-E004, and fabrication or measured values give a warning. `s_parameter_loss_scale` (default 1) multiplies the loss of the file in dB, and the noise budget uses it for the contribution of the loss; splitting and phase errors inside a file cannot be told apart and MUST be reported as not included.
6. Loading writes the numbers into the device: its hash covers the content of the file, and a run bundle can be re-run without the file.
7. Only transmission from inputs to outputs exists: reflections and light sent to unused ports count as loss, and multiple reflections between parts are not modelled.

MUST test: analytic models exported to `.sNp` and imported again agree to ‖ΔS‖_F < 1e-9 over the whole band; files with gain, wavelengths outside the band and files sampled too coarsely are refused.

---

## 8. 量子態與數值引擎 · Quantum-State and Numerical Engines

### 8.1 T0 多光子引擎 · T0 Multi-Photon Engine (`qcsope.engines.t0`)

**[中]** 光子以「一次量子化」表示：每個光子有空間模式索引與內部態（頻率/時間波包，以 K 維離散基底展開）。部分可區分性的處理方式：把所有光子的內部態做 Gram–Schmidt，得到 K_eff 個正交內部模式；總模式數 = m_spatial × K_eff。輸出振幅由永久式（permanent）給出，偵測時對內部模式求和（探測器不解析內部模式）。損耗以 §7.9 擴張處理。

**[EN]** Photons are first-quantized: each photon has a spatial-mode index and an internal state (frequency/time wavepacket expanded in a K-dimensional discrete basis). Partial distinguishability: Gram–Schmidt all photons' internal states into K_eff orthonormal internal modes; total modes = m_spatial × K_eff. Output amplitudes are permanents; detection sums over internal modes (detectors do not resolve them). Loss uses the §7.9 dilation.

```
Amplitude for input occupation s → output occupation t (bosons, unitary U on all modes):
  ⟨t| U |s⟩ = Perm(U[t,s]) / sqrt(Π s_i! Π t_j!)
Perm via Glynn's formula with Gray-code ordering, O(n 2^n)   (reference: Ryser for cross-check)
Mixed inputs (source p(0), p(1), p(2)): enumerate input configurations with weight ≥ w_min (default 1e-7),
  report truncated weight in result.metadata["t0_truncated_weight"].
```

```python
@dataclass(frozen=True)
class PhotonInput:
    spatial_mode: int
    internal: np.ndarray            # complex128[K], normalized
    t_emit_s: float

@dataclass(frozen=True)
class LinearOpticalNetwork:
    S: np.ndarray                   # complex128[m, m] lossy transfer (system modes)
    internal_phase: np.ndarray      # complex128[m, K] per-mode spectral phase factors e^{iφ_m(ω_k)}
    delays_s: np.ndarray            # float64[m]

class FockEngine:
    def __init__(self, max_photons: int = 8, max_modes: int = 64, w_min: float = 1e-7): ...
    def output_distribution(self, net: LinearOpticalNetwork, inputs: Sequence[MixedInput]
                            ) -> Mapping[tuple[int, ...], float]: ...       # spatial occupation → prob
    def conditional_state(self, net: LinearOpticalNetwork, inputs: Sequence[MixedInput],
                          herald_modes: Sequence[int], herald_pattern: Sequence[int],
                          output_modes: Sequence[int], detector_povms: Mapping[int, DetectorPOVM]
                          ) -> tuple[float, DensityMatrixFock]: ...         # (herald prob, state)
    def sample(self, net, inputs, detectors, shots: int, rng: np.random.Generator) -> EventBatch: ...
```

**[中]** MUST 測試：(1) HOM：兩個相同光子進入 50:50 → P(1,1) = 0（< 1e-12）；內部重疊 |⟨ξ_a|ξ_b⟩|² = M 時 P(1,1) = (1 − M)/2；(2) Glynn 與 Ryser 對隨機 6×6 矩陣一致（< 1e-10）；(3) 與 Fock 截斷狀態向量法（小系統）一致；(4) 機率總和 = 1 − 截斷權重。

**[EN]** MUST test: (1) HOM: identical photons on 50:50 → P(1,1) = 0 (< 1e-12); with internal overlap |⟨ξ_a|ξ_b⟩|² = M, P(1,1) = (1 − M)/2; (2) Glynn and Ryser agree on random 6×6 matrices (< 1e-10); (3) agreement with truncated Fock state-vector method on small systems; (4) probabilities sum to 1 − truncated weight.

### 8.2 主方程式求解器 · Master-Equation Solver (`qcsope.engines.lindblad`)

```python
def mesolve(H: Callable[[float], np.ndarray] | np.ndarray, rho0: np.ndarray,
            c_ops: Sequence[np.ndarray], t_eval: np.ndarray,
            method: Literal["rk45", "expm_piecewise"] = "rk45",
            rtol: float = 1e-8, atol: float = 1e-10) -> np.ndarray: ...     # rho(t) [len(t), d, d]
def correlation_2op(H, rho0, c_ops, A, B, taus, t0) -> np.ndarray: ...       # quantum regression
```

**[中]** 積分由 QuTiP（≥ 5.0.3，§23.6）執行。QuTiP MUST 延遲匯入：只在實際求解主方程式時載入，`qcsope validate` 與 L1 執行不得載入它。物理層只透過 `qcsope.physics.master` 取得求解器。MUST 測試：trace 保持 < 1e-9；正定性；與二能階解析 Rabi 衰減一致；與凍結的舊版結果差 ‖Δρ‖_F < 1e-7。

**[EN]** QuTiP (≥ 5.0.3, §23.6) integrates. QuTiP MUST be imported lazily, only when a master equation is solved: `qcsope validate` and L1 runs never load it. The physics layer reaches the solver only through `qcsope.physics.master`. MUST test: trace preserved to < 1e-9; positivity; agreement with the analytic damped two-level Rabi solution; ‖Δρ‖_F < 1e-7 against the frozen results of the old solver.

### 8.3 T1 Qubit 軌跡引擎 · T1 Qubit Trajectory Engine (`qcsope.engines.t1`)

**[中]** T1 執行 MBQC 量測圖樣。狀態為「活著的 qubit」的狀態向量（按需配置、量測後移除），每條軌跡依 Kraus 機率抽樣。所有作用都是由 T0 萃取出的 `Instrument`（§9）：資源態製備、fusion 量測、單 qubit 適應性量測；引擎本身不含任何閘定義。

**[EN]** T1 executes MBQC measurement patterns. The state is a state vector over "live" qubits (allocated on demand, removed after measurement); each trajectory samples Kraus branches by probability. Every action is a T0-extracted `Instrument` (§9): resource-state preparation, fusion measurement, single-qubit adaptive measurement; the engine contains no gate definitions.

```python
class TrajectoryState:
    n_live: int
    psi: np.ndarray                     # complex128[2**n_live]
    labels: list[int]                   # global qubit ids of live qubits
    erased: set[int]                    # qubits flagged erased (loss / failed fusion)
    frame: PauliFrame                   # classical X/Z byproduct record
class T1Engine:
    def __init__(self, max_live: int = 24, rng: np.random.Generator | None = None): ...
    def prepare(self, qubits: Sequence[int], instr: PreparationInstrument) -> int: ...      # returns herald outcome
    def apply_instrument(self, qubits: Sequence[int], instr: Instrument) -> Outcome: ...
    def measure(self, qubit: int, instr: MeasurementInstrument, frame_adjusted_setting: float) -> Outcome: ...
    def run_pattern(self, pattern: ExecutablePattern, shots: int) -> T1Result: ...
```

**[中]** 混合態的資源態（ρ 非純態）以「純化取樣」處理：將 ρ 做本徵分解，按權重抽一個純態分量（每條軌跡一次）。MUST 測試：軌跡平均收斂到密度矩陣法結果（小系統，3σ 內）；erasure 正確傳播；`max_live` 超出時拋出 SIM-E003，不得悄悄截斷。

**[EN]** Mixed resource states are handled by "purification sampling": eigendecompose ρ and draw one pure component by weight (once per trajectory). MUST test: trajectory averages converge to the density-matrix result on small systems (within 3σ); erasures propagate correctly; exceeding `max_live` raises SIM-E003, never silently truncating.

### 8.4 T2 Stabilizer / Pauli-frame 引擎 · T2 Stabilizer and Pauli-Frame Engine (`qcsope.engines.t2`)

```python
class Tableau:                           # Aaronson–Gottesman, bit-packed uint64
    def __init__(self, n: int): ...
    def h(self, q: int) -> None: ...; def s(self, q: int) -> None: ...; def cz(self, a: int, b: int) -> None: ...
    def measure_pauli(self, pauli: PauliString, rng) -> int: ...
class FrameSimulator:                    # vectorized over shots: frames X,Z: uint64[n_qubits, ceil(shots/64)]
    def __init__(self, n_qubits: int, shots: int): ...
    def apply_clifford_layer(self, layer: CliffordLayer) -> None: ...
    def inject_pauli(self, qubits: np.ndarray, p_x: np.ndarray, p_y: np.ndarray, p_z: np.ndarray, rng) -> None: ...
    def inject_erasure(self, qubits: np.ndarray, p_e: np.ndarray, rng) -> None: ...  # sets erasure mask + random Pauli
    def measure(self, qubits: np.ndarray, basis: np.ndarray) -> np.ndarray: ...      # flips relative to noiseless ref
```

**[中]** Stim（≥ 1.16，§23.6）負責計算；shot `s` 在 word `s // 64` 的 bit `s % 64`。規則：(1) 相關錯誤 MUST 以 Stim 的相關錯誤指令或逐 shot 抽樣表示，不得平均成獨立錯誤；(2) 隨時間漂移的錯誤率 MUST 依環境樣本分批，不得取平均常數；(3) Stim 的種子 MUST 由傳入的 `Generator` 衍生。Stim 有自己的亂數：同一平台、同一 Stim 版本、同一種子的結果位元相同，不同平台抽出不同的樣本，以統計一致（|z| < 3）驗收；manifest 因此 MUST 記錄 Stim 的版本（§21.1）。MUST 測試：Tableau 與小型狀態向量模擬一致（隨機 Clifford 電路，n ≤ 8）；frame 模擬與 tableau 在相同雜訊下統計一致。

**[EN]** Stim (≥ 1.16, §23.6) does the computing; shot `s` is bit `s % 64` of word `s // 64`. Rules: (1) correlated errors MUST be expressed by Stim's correlated-error instructions or sampled per shot, never averaged into independent errors; (2) error rates that drift MUST be handled in batches per environment sample, never as an averaged constant; (3) Stim's seed MUST be derived from the given `Generator`. Stim has random numbers of its own: results are bit-identical for the same platform, Stim version and seed, other platforms draw other samples, and the criterion there is statistical agreement (|z| < 3); the manifest therefore MUST record the Stim version (§21.1). MUST test: Tableau agrees with small state-vector simulation (random Clifford circuits, n ≤ 8); frame simulation matches tableau statistics under identical noise.

### 8.5 T3 邏輯引擎 · T3 Logical Engine (`qcsope.engines.t3`)

**[中]** 邏輯 qubit 的密度矩陣或軌跡狀態向量；每個邏輯操作 = 理想邏輯動作（來自 `qcsope.gatedefs`）∘ 邏輯錯誤通道（來自 §15 的 `LogicalErrorModel`）。這是唯一允許「理想閘 + 錯誤通道」的執行層，manifest 中 `abstraction_level = "logical"`。

**[EN]** Logical-qubit density matrix or trajectory state vector; each logical operation = ideal logical action (from `qcsope.gatedefs`) ∘ logical error channel (from §15's `LogicalErrorModel`). This is the only tier where "ideal gate + error channel" is allowed; the manifest records `abstraction_level = "logical"`.

### 8.6 Kernel ABI

**[中]** 下列函式構成「核心 kernel」，必須是純函式，只接受下列 dtype：float64、complex128、int64、uint64、bool；不接受 Python 物件。每個 kernel 有參考實作（NumPy）與 conformance 向量（`tests/conformance/<kernel>.npz`），其他後端（未來的 Mojo 版本、選配的 The Walrus）以同一套向量驗證。

**[EN]** The following functions form the "core kernels": pure functions accepting only float64, complex128, int64, uint64, bool arrays; no Python objects. Each has a NumPy reference and conformance vectors (`tests/conformance/<kernel>.npz`), and every other backend (a future Mojo version, the optional The Walrus) is verified against the same vectors.

| Kernel | Signature |
|---|---|
| `permanent_glynn` | `(A: c128[n,n]) -> c128` |
| `sellmeier_n` | `(lam_um: f64[k], B: f64[j], C: f64[j]) -> f64[k]` |
| `dilate_lossy` | `(S: c128[m,m]) -> c128[2m,2m]` |
| `fock_amplitudes` | `(U: c128[M,M], s: i64[M], outs: i64[r,M]) -> c128[r]` |
| `sv_apply_1q` | `(psi: c128[2^n], q: i64, K: c128[2,2]) -> c128[2^n]` |
| `sv_apply_2q` | `(psi: c128[2^n], q0: i64, q1: i64, K: c128[4,4]) -> c128[2^n]` |
| `sv_measure_project` | `(psi, q: i64, P: c128[2,2]) -> (c128[2^(n-1)], f64)` |

**[中]** registry 的後端為 `numpy`、`mojo` 與選配的 `thewalrus`（只提供 `permanent_*`，extra `[fast-optics]`）。引擎一律使用 NumPy；The Walrus 是獨立的核對。`uf_decode`、`tableau_*`、`frame_*`、`lindblad_rhs` 與 C++ 套件已由 §23.6 的替換刪除。

**[EN]** The registry's backends are `numpy`, `mojo` and the optional `thewalrus` (`permanent_*` only, extra `[fast-optics]`). The engines always use NumPy; The Walrus is an independent check. The replacements of §23.6 deleted `uf_decode`, `tableau_*`, `frame_*`, `lindblad_rhs` and the C++ package.

---

## 9. 通道萃取 · Channel Extraction (Physics → Noise Channels)

### 9.1 概念 · Concept

**[中]** 每個「物理基元」（primitive）——例如一個 dual-rail 適應性量測模組、一個 type-II fusion 模組、一個 GHZ-3 產生器——在給定的具體裝置實例與控制設定下，由 T0 模擬所有邏輯基底輸入，重建該基元作用在「qubit 空間 ⊕ erasure 旗標」上的量子 instrument。上層（T1、T2）只使用這些 instrument。這就是「雜訊來自物理」的實作機制。

**[EN]** Each physical primitive — e.g. a dual-rail adaptive measurement module, a type-II fusion module, a GHZ-3 generator — is simulated by T0 on a realized device with given control settings, over all logical-basis inputs, to reconstruct the quantum instrument it implements on "qubit space ⊕ erasure flag". Higher tiers (T1, T2) use only these instruments. This is how "noise comes from physics" is implemented.

### 9.2 資料結構 · Data Structures

```python
@dataclass(frozen=True)
class Provenance:
    device_hash: str; component_ids: tuple[str, ...]; control: Mapping[str, float]
    fidelity_levels: Mapping[str, str]; model_versions: Mapping[str, str]; qcsope_version: str; seed: int

@dataclass(frozen=True)
class Instrument:
    """Quantum instrument on k qubits: outcome label → Kraus list. Includes erasure outcomes.
       量子 instrument：每個結果對應一組 Kraus 算符；含 erasure 結果。
       Invariants 不變量: each outcome m is CP and trace-nonincreasing, Σ_k K_mk† K_mk ≤ I;
       the instrument as a whole is trace-preserving, Σ_m Σ_k K_mk† K_mk = I.
       Heralded preparations with p_herald < 1 are TNI maps; their failure branch is an explicit outcome."""
    n_qubits_in: int
    n_qubits_out: int
    outcomes: Mapping[str, tuple[np.ndarray, ...]]   # label → Kraus ops (complex128[2^out, 2^in])
    erasure_outcomes: frozenset[str]                  # outcomes flagged as erasure (heralded)
    classical_bits: Mapping[str, tuple[int, ...]]     # outcome → reported bit values (e.g. fusion XX, ZZ)
    provenance: Provenance

@dataclass(frozen=True)
class PreparationInstrument:
    n_qubits: int
    herald_prob: float                                # P(success herald)
    state_given_herald: np.ndarray                    # density matrix complex128[2^n, 2^n]
    false_herald_fraction: float                      # weight of non-codespace / wrong states
    provenance: Provenance

@dataclass(frozen=True)
class PauliErasureModel:                              # T2 approximation of an Instrument
    p_erasure: float; p_x: float; p_y: float; p_z: float
    twirl_infidelity: float                           # 1 − F(original, twirled), reported
    provenance: Provenance
```

### 9.3 萃取流程 · Extraction Procedure

**[中]**
1. 取得基元的光路（子圖）與控制設定，呼叫各元件 `derive_dynamics` 組合成 `LinearOpticalNetwork`。
2. 對每個邏輯輸入基底（dual-rail：|0⟩_L = 光子在 rail 0；|1⟩_L = rail 1；以及 |+⟩、|+i⟩ 等以重建相干性），以 T0 計算所有偵測結果的條件輸出態。
3. 用線性反演得到每個 outcome m 的 Choi 矩陣 J_m，必要時以最大概似（MLE）做「整體 instrument 投影」：每個 J_m 必須半正定（CP），每個 outcome 只需 trace-nonincreasing（TNI），而所有 outcome 的總和必須 trace-preserving（TP）。不得把單一 outcome 投影成 CPTP（那會錯誤地把機率 < 1 的 outcome 放大成確定事件）。再把每個 J_m 分解為 Kraus 算符。
4. 偵測模式中「該 rail 無點擊」或「兩 rail 皆點擊」映射到 erasure / invalid outcome。
5. 以 SHA-256（provenance 的 canonical JSON）快取到 `~/.qcsope/cache/channels/`。

**[EN]**
1. Take the primitive's optical sub-graph and control settings; compose a `LinearOpticalNetwork` from each component's `derive_dynamics`.
2. For each logical input basis (dual-rail: |0⟩_L = photon in rail 0; |1⟩_L = rail 1; plus |+⟩, |+i⟩ etc. to reconstruct coherences), compute with T0 the conditional output states for all detection outcomes.
3. Obtain each outcome m's Choi matrix J_m by linear inversion; if needed, apply a maximum-likelihood projection of the whole instrument: each J_m MUST be positive semidefinite (CP), each outcome need only be trace-nonincreasing (TNI), and the sum over outcomes MUST be trace-preserving (TP). A single outcome MUST NOT be projected to CPTP (that would wrongly inflate a probability-< 1 outcome into a certain event). Then decompose each J_m into Kraus operators.
4. Detection patterns with "no click in either rail" or "clicks in both rails" map to erasure / invalid outcomes.
5. Cache by SHA-256 of the provenance canonical JSON in `~/.qcsope/cache/channels/`.

```python
def extract_instrument(rd: RealizedDevice, primitive: PrimitiveRef | str, control: Mapping[str, float] | None = None,
                       engine: FockEngine | None = None, tomography: Literal["exact", "sampled"] = "exact",
                       shots: int | None = None, *, env: EnvironmentSample = NOMINAL_ENVIRONMENT,
                       wavelength_m: float | None = None,
                       overrides: Mapping[str, Mapping[str, float]] | None = None, ...) -> Instrument: ...
def extract_preparation(rd: RealizedDevice, generator: PrimitiveRef | str, engine: FockEngine | None = None, *,
                        control: Mapping[str, float] | None = None, ...) -> PreparationInstrument: ...
def twirl_to_pauli_erasure(instr: Instrument, ideal_label_map: Mapping[str, str]) -> PauliErasureModel: ...
```

**[中]** 未指定工作波長時，萃取使用供應光子的光源的中心波長。

**[EN]** Without a given working wavelength, extraction uses the centre wavelength of the source that feeds the primitive.

**[中]** MUST 測試：(1) 在 L0 理想裝置上，萃取出的 instrument 與 `qcsope.validation.ideal` 中的參考 instrument 相差 < 1e-10（這是理想矩陣唯一合法的使用方式）；(2) 每個 outcome m 滿足 Σ_k K_{m,k}† K_{m,k} ≤ I（最大特徵值 ≤ 1 + 1e-9，CP-TNI），所有 outcome 總和 Σ_m Σ_k K_{m,k}† K_{m,k} = I（< 1e-9，TP）；並驗證 Born 機率 p(m|ρ) = Tr(Σ_k K_{m,k} ρ K_{m,k}†) 與 T0 直接計算的偵測機率一致（< 1e-9），包括 erasure 與 herald 失敗的機率；(3) 加入損耗 η 時 erasure 機率 = 1 − η（單光子基元）；(4) 快取命中時結果位元相同。

**[EN]** MUST test: (1) on an L0 ideal device, the extracted instrument matches the reference instrument in `qcsope.validation.ideal` to < 1e-10 (the only legitimate use of ideal matrices); (2) each outcome m satisfies Σ_k K_{m,k}† K_{m,k} ≤ I (largest eigenvalue ≤ 1 + 1e-9, CP-TNI) and the sum over outcomes satisfies Σ_m Σ_k K_{m,k}† K_{m,k} = I (< 1e-9, TP); and the Born probabilities p(m|ρ) = Tr(Σ_k K_{m,k} ρ K_{m,k}†) match T0's directly computed detection probabilities (< 1e-9), including erasure and failed-herald probabilities; (3) with loss η, erasure probability = 1 − η for single-photon primitives; (4) cache hits are bit-identical.

### 9.4 必須萃取的基元 · Required Primitives

| 基元 Primitive | 光子數 Photons | 輸出 Output | Checkpoint |
|---|---|---|---|
| `dr_measure(θ, φ)`：dual-rail 任意基底量測 · arbitrary-basis measurement (EO PM + MZI + 2 SNSPD) | 1 | Instrument(1→0) outcomes {0,1,erased,invalid} | CP3 |
| `dr_rotate(θ, φ)`：單 qubit 旋轉（靜態 MZI）· static single-qubit rotation | 1 | Instrument(1→1) | CP3 |
| `pol_measure(θ_hwp, θ_qwp)`：偏振量測 · polarization measurement | 1 | Instrument(1→0) | CP3 |
| `bell_pair_heralded`：4 光子 heralded Bell 對 · heralded Bell pair from 4 photons | 4 | PreparationInstrument(2) | CP6 |
| `ghz3_heralded`：6 光子 → GHZ-3（成功率 1/32）· 6 photons → GHZ-3 (p = 1/32) | 6 | PreparationInstrument(3) | CP6 |
| `fusion_II`：type-II fusion（Bell 量測，成功 1/2）| 2 | Instrument(2→0) outcomes {success(XX,ZZ), fail(ZZ only), erased} | CP6 |
| `fusion_II_boosted`：+ Bell 對輔助（3/4）· with Bell-pair ancilla (3/4) | 4 | Instrument(2→0) | CP6 |
| `cz_postselected`：Ralph 型 CZ（1/9，對照組）· Ralph-type CZ (1/9, baseline) | 2 (+2 vac) | Instrument(2→2) with success flag | CP6 |
| `encoded_fusion_22`：(2,2) Shor 碼編碼 fusion（由物理 fusion 組合）· (2,2)-Shor-encoded fusion composed of physical fusions | — | Instrument(composed, T1) | CP11 |

### 9.5 Physical Provenance Trace

**[中]** 每個邏輯操作（以及每個 shot 的最終結果）都能追溯到：由哪些物理元件實作、納入了哪些物理效應、各參數來自哪一個狀態層、萃取出了哪個 instrument、經過哪些近似、每次近似丟棄了什麼資訊（§4.3 表）。這讓使用者知道 T2/T3 的結果「不知道」哪些微觀物理。

**[EN]** Every logical operation (and every shot's final result) can be traced to: which physical components implemented it, which physical effects were included, which state layer each parameter came from, which instrument was extracted, which approximations were applied, and what information each approximation discarded (§4.3 table). This tells users what microscopic physics a T2/T3 result does not know.

```text
Logical gate: H (q0)            circuit op #3        tier: T1        twin_level: V1
Physical implementation (compiled path #2 of 4, §10.6):
    eopm_m7 → mzi_m7 (DirectionalCoupler dc_m7a, dc_m7b; Waveguide wg_m7_arm0/1) → det_m7_r0, det_m7_r1
    feed-forward: rule m7_phase (x: m3, z: m5), latency 58.2 ns, fiber delay 11.9 m
Physical effects included:
    material dispersion (Sellmeier Si3N4, L2) · waveguide loss (calibration layer, 0.52 dB/cm)
    temperature drift (EnvironmentProcess chip_temp, OU) · coupler imbalance (instance: sampled, seed 42)
    thermal crosstalk (R_th) · detector efficiency / dark counts / jitter (SNSPD L1)
Physical effects NOT included (model validity, §7.17):
    surface roughness scattering (L3 only) · nonlinear absorption
Extracted instrument: dr_measure  instrument_hash = sha256:9f1c…   outcomes {0, 1, erased, invalid}
Approximation chain:
    physics → T0   discarded: spatial field profile (L2 effective-index model)
    T0 → T1        discarded: internal spectral modes, fine-grained photon timing correlations
Independence assumptions: none
Error contribution (sensitivity, §17): waveguide loss 41 %, coupler imbalance 22 %, …
```

```python
@dataclass(frozen=True, slots=True)
class ApproximationStep:
    from_tier: str; to_tier: str; method: str               # e.g. "instrument_extraction", "pauli_twirl", "logical_channel"
    discarded: tuple[str, ...]                              # controlled vocabulary (§27.H)
    error_bound: float | None                               # e.g. twirl_infidelity, truncated weight
@dataclass(frozen=True, slots=True)
class ProvenanceTrace:
    logical_op_index: int | None; logical_op: str
    components: tuple[str, ...]; compiled_path_id: str
    params: tuple[ResolvedParam, ...]
    effects_included: tuple[str, ...]; effects_excluded: tuple[str, ...]
    instrument_hashes: tuple[str, ...]
    approximations: tuple[ApproximationStep, ...]
    independence_assumptions: tuple[str, ...]
    twin_level: str; fidelity_levels: Mapping[str, str]
    def render(self, lang: Literal["zh", "en", "both"] = "both") -> str: ...
    def to_json(self) -> dict: ...
# Access 存取:
#   program.trace(op_index) / result.trace(op_index) / result.trace_summary()
#   dashboard page "Provenance" (§20.2); run bundle file provenance.jsonl (§21.1)
```

**[中]** 規則：(1) 每個 instrument、PauliErasureModel、EdgeErrorModel、LogicalErrorModel 都帶有能組成 trace 的欄位；(2) 每升一層都 MUST 附加一個 `ApproximationStep`，`discarded` 使用受控詞彙（§27.H），不得為空（若真的沒丟棄，寫 `none` 並附理由）；(3) T3 結果的 trace MUST 可一路展開到 T0 的元件與參數。

**[EN]** Rules: (1) every Instrument, PauliErasureModel, EdgeErrorModel and LogicalErrorModel carries the fields needed to build a trace; (2) every tier step MUST append an `ApproximationStep` whose `discarded` uses the controlled vocabulary (§27.H) and is never empty (write `none` with a justification if truly nothing is lost); (3) the trace of a T3 result MUST expand all the way down to T0 components and parameters.

**[中]** MUST 測試：Bell、Grover-2、QEC d=3 與 Shor-15 with QEC 各取一個邏輯操作，trace 包含預期的元件、效應、instrument hash，且 approximation chain 的層級正確連續（T3 的 trace 有 T0→T1→T2→T3 三步）。

**[EN]** MUST test: for one logical op each in Bell, Grover-2, QEC d=3 and Shor-15 with QEC, the trace contains the expected components, effects and instrument hashes, and the approximation chain is contiguous (a T3 trace has the three steps T0→T1→T2→T3).

### 9.6 環境條件化的萃取 · Environment-Conditioned Extraction

**[中]** 為了保留 §7.16 的相關性，通道萃取不得只產生「對環境平均後」的單一 instrument。預設作法：慢變環境（溫度、泵浦功率、製程偏移）以參數化 instrument 表示，`Instrument(θ_env)` 在一組網格點萃取並內插（網格與內插誤差記入 trace）；快變環境（頻譜擴散、閃爍）以「每條軌跡抽樣」處理。只有在宣告 `independence_assumption` 時才允許環境平均。

**[EN]** To preserve the correlations of §7.16, extraction MUST NOT only produce a single environment-averaged instrument. Default: slow environment variables (temperature, pump power, fab offsets) yield a parameterized instrument `Instrument(θ_env)`, extracted on a grid and interpolated (grid and interpolation error recorded in the trace); fast variables (spectral diffusion, blinking) are sampled per trajectory. Environment averaging is allowed only under a declared `independence_assumption`.

```python
def extract_instrument_family(device, primitive, control, env_axes: Mapping[str, np.ndarray],
                              engine: FockEngine) -> "InstrumentFamily": ...
class InstrumentFamily:
    def at(self, env: EnvironmentSample, t_s: float) -> Instrument: ...       # interpolated, CP-TNI/TP re-checked
    interpolation_error: float
```

---

## 10. 編譯器 · Compiler (`qcsope.compiler`)

### 10.1 Pass 總覽 · Pass Overview

| Pass | 輸入 → 輸出 Input → Output | 說明 Description |
|---|---|---|
| P1 Frontend | `QuantumCircuit` → `LogicalIR` | 驗證、展開巨集（ccx、swap）· validate, expand macros |
| P2 Decompose | `LogicalIR` → `NativeLogicalIR` | 轉為 {J(α), CZ, Z-measure, X-measure} 或 {Clifford + T}；角度化簡 · to the MBQC-native set; angle simplification |
| P3 Pattern | `NativeLogicalIR` → `MeasurementPattern` | MBQC 圖樣：圖、量測角度、X/Z signal 依賴；標準化與 signal shifting · graph, angles, X/Z signals; standardization & signal shifting |
| P4 Fusion network | `MeasurementPattern` → `FusionNetwork` | 把圖態拆成 GHZ-3 資源態 + type-II fusion；指派多工度 M · decompose graph into GHZ-3 resource states + fusions; assign multiplexing M |
| P4.5 Path search | `FusionNetwork` → `PhysicalPlan` | 對每個邏輯操作列舉可行的完整物理操作序列，以成本模型選擇（§10.6）· enumerate feasible full physical operation sequences per logical op and choose by cost model (§10.6) |
| P5 Control synthesis | `PhysicalPlan` → `ControlProgram` | 每個基元 → 元件控制量（mW、V、deg），用校正模型反解 · each primitive → component controls via calibrated inverse model |
| P6 Schedule | `ControlProgram` → `PhysicalIR` | 時槽排程、feed-forward 截止時間、延遲線長度、資源檢查 · slot scheduling, FF deadlines, delay-line lengths, resource checks |

```python
class CompilerPass(ABC):
    name: str
    def run(self, ir: Any, ctx: CompileContext) -> Any: ...
@dataclass
class CompileContext:
    device: RealizedDevice; known: RealizedDevice       # known = what the control system knows (§6.3 rule 7)
    options: CompileOptions; calibration: tuple[str, ...]   # source refs of the calibration values in use
    diagnostics: DiagnosticLog
@dataclass(frozen=True)
class CompileOptions:
    entangling_route: Literal["fbqc", "postselected_cz", "auto"] = "fbqc"
    fusion_boosting: bool | Literal["auto"] = "auto"
    multiplexing: int | Literal["auto"] = "auto"        # M per resource-state slot
    qec: QECOptions | None = None
    optimization_level: int = 1
    # Hardware-aware optimization (§10.6) 硬體感知最佳化
    optimization_objective: Literal["minimize_total_failure", "maximize_fidelity", "minimize_resources",
                                    "minimize_latency", "weighted"] = "minimize_total_failure"
    weights: Mapping[str, float] | None = None          # for "weighted": keys of CostVector
    max_photon_loss: float | None = None                # per logical op, probability
    max_latency: float | None = None                    # seconds, per feed-forward chain
    min_success_probability: float | None = None        # per shot
    min_fidelity: float | None = None                   # per logical op, predicted process fidelity
    max_resources: Mapping[str, int] | None = None      # e.g. {"sources": 64, "detectors": 128}
    allow_ancilla: bool = True
    cost_model_tier: Literal["analytic", "T0_extracted"] = "T0_extracted"
    # Compiler route and limits 編譯路線與上限
    route: Literal["auto", "direct", "mbqc"] = "auto"   # direct = one optical circuit, mbqc = FBQC pattern
    max_node_degree: int | Literal["auto"] | None = "auto"   # split graph nodes of higher degree
    max_stream_width: int = 24                          # live qubits of T1 (§8.3)
    detection_window_s: float = 1e-9
    max_synthesis_residual: float = 0.05                # COMP-E050 above it
def compile(circuit: QuantumCircuit, device: RealizedDevice, options: CompileOptions = CompileOptions()
            ) -> CompiledProgram: ...                   # holds all intermediate IRs for inspection
```

**[中]** `entangling_route="auto"` 會編譯裝置提供的每條路線，以整個程式的 CostVector 與 `optimization_objective` 選擇；相同時取成功率高者，再取 FBQC。`entangling_route="postselected_cz"` 優先於 `route`。

**[EN]** `entangling_route="auto"` compiles every route the device offers and lets the objective choose by the whole program's CostVector; ties go to the higher success, then to FBQC. `entangling_route="postselected_cz"` takes precedence over `route`.

### 10.2 Logical IR

```python
@dataclass(frozen=True)
class LogicalOp:
    name: Literal["h","x","y","z","s","sdg","t","tdg","rx","ry","rz","cx","cz","ccx","ccz","swap","cswap",
                  "u","rz_if","measure","reset","barrier"]
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()
    clbits: tuple[int, ...] = ()
    condition: ClassicalCondition | None = None         # classically controlled op (the QASM `if`)
@dataclass(frozen=True)
class LogicalIR:
    n_qubits: int; n_clbits: int; ops: tuple[LogicalOp, ...]
```

### 10.3 分解 · Decomposition (P2)

**[中]** 規則以「角度」表示，不以矩陣表示：
- 任意單 qubit 閘 U = e^{iγ} Rz(α) Rx(β) Rz(δ)，再轉為 J(α) = H·Rz(α) 序列：Rz(α) = J(0) J(α) 、Rx(β) = J(β) J(0)。
- CX(c,t) = H_t · CZ(c,t) · H_t。
- CCZ：7 個 T/T† + 6 個 CX 的標準分解；CCX = H·CCZ·H；CSWAP = CX·CCX·CX。
- 角度化簡：合併相鄰 Rz、消去 J(0)J(0) = I（識別規則以表列形式定義於 `rules.yaml`）。

**[EN]** Rules are expressed as angles, not matrices:
- Any single-qubit gate U = e^{iγ} Rz(α) Rx(β) Rz(δ), then converted to J(α) = H·Rz(α) sequences: Rz(α) = J(0) J(α), Rx(β) = J(β) J(0).
- CX(c,t) = H_t · CZ(c,t) · H_t.
- CCZ: standard 7 T/T† + 6 CX decomposition; CCX = H·CCZ·H; CSWAP = CX·CCX·CX.
- Angle simplification: merge adjacent Rz, cancel J(0)J(0) = I (identities tabulated in `rules.yaml`).

**[中]** MUST 測試（驗證層）：對隨機電路，P2 輸出在 `validation.ideal` 下的么正矩陣與原電路相同（至全域相位，< 1e-10）。

**[EN]** MUST test (validation layer): for random circuits, P2 output equals the original circuit's unitary under `validation.ideal` (up to global phase, < 1e-10).

### 10.4 MBQC 圖樣 · Measurement Pattern (P3)

**[中]** 遵循 Danos–Kashefi–Panangaden 的 measurement calculus：每個 J(α) 引入一個新節點，以 CZ 邊連接，舊節點在 XY 平面以角度 (−1)^{s_X} α + s_Z π 量測。CZ 閘直接成為圖的邊。輸出 Pauli 修正記錄於 Pauli frame。

**[EN]** Follows the Danos–Kashefi–Panangaden measurement calculus: each J(α) adds a new node joined by a CZ edge; the old node is measured in the XY plane at (−1)^{s_X} α + s_Z π. CZ gates become graph edges. Output Pauli corrections go to the Pauli frame.

```python
@dataclass(frozen=True)
class PatternNode:
    id: int; plane: Literal["XY","YZ","XZ","X","Z"]; angle: float   # X, Z: fixed Pauli bases
    x_deps: frozenset[int]; z_deps: frozenset[int]         # signal dependencies
    is_input: bool; is_output: bool; logical_wire: int
@dataclass(frozen=True)
class MeasurementPattern:
    nodes: Mapping[int, PatternNode]; edges: frozenset[tuple[int, int]]
    measurement_order: tuple[int, ...]                      # valid w.r.t. flow / gflow
    output_frame: Mapping[int, tuple[frozenset[int], frozenset[int]]]
def pattern_has_gflow(p: MeasurementPattern) -> bool: ...
def simulate_pattern_ideal(p: MeasurementPattern) -> np.ndarray: ...   # validation only
```

**[中]** MUST 測試：所有產生的圖樣有 gflow；ideal 圖樣模擬（validation）結果與 LogicalIR 么正相同；Bell、GHZ、Grover-2 的圖樣節點數符合金樣本（golden file）。

**[EN]** MUST test: every generated pattern has gflow; ideal pattern simulation (validation) equals the LogicalIR unitary; node counts for Bell, GHZ and Grover-2 patterns match golden files.

### 10.5 Fusion 網路 · Fusion Network (P4)

**[中]** 圖態以 GHZ-3（星形，局部等價於 3 節點線/星圖）為積木，相鄰積木以 type-II fusion 連接：成功時兩積木合併為較大圖態（消耗兩個光子），失敗時（Z⊗Z 量測）該連接中斷。無 QEC 模式下的失敗處理：
- 每個資源態位置配置 M 個平行產生器 + M-to-1 開關樹（log₂M 級 EO 開關，每級損耗計入），有效成功率 1 − (1 − p_herald)^M。
- 每個 fusion 位置同理以多工重試（重試需要額外延遲緩衝，延遲損耗計入）。
- 仍失敗時，shot 被標為 heralded abort，計入 `abort_rate`。
`multiplexing="auto"` 時，編譯器解出使排程後（§10.8）的預估 shot 成功率 ≥ `min_success_probability`（未設定時為 0.5）的最小 M，並回報硬體資源（光源數、開關數、偵測器數）。可行的 M 不一定連續，也不一定從 1 開始（M 大時每時槽的模組不夠，M 小時重試占用較多時槽）。沒有 M 達到目標時為 COMP-E030，並回報能預估到的最高成功率或其上限。

**[EN]** The graph state is built from GHZ-3 blocks (locally equivalent to 3-node star graphs); neighbouring blocks are joined by type-II fusion: success merges them (consuming two photons), failure (Z⊗Z measurement) cuts the bond. Failure handling without QEC:
- Each resource-state site gets M parallel generators + an M-to-1 switch tree (log₂M EO switch stages, each with loss).  Effective success 1 − (1 − p_herald)^M.
- Each fusion site likewise retries via multiplexing (retries need extra delay buffering, whose loss is counted).
- If it still fails, the shot is a heralded abort, counted in `abort_rate`.
With `multiplexing="auto"`, the compiler solves for the minimal M with predicted shot success after scheduling (§10.8) ≥ `min_success_probability` (0.5 if unset), and reports hardware resources (sources, switches, detectors). The feasible M need not be contiguous nor start at 1 (a large M lacks modules in a slot, a small one retries for more slots). When no M reaches the target it raises COMP-E030 and reports the best predicted success or an upper bound of it.

```python
@dataclass(frozen=True)
class ResourceStateSlot:
    id: int; kind: Literal["ghz3", "ghz3h"]; qubits: tuple[int, int, int]   # ghz3h: GHZ-3 with a rotated qubit
    multiplexing: int; generator_ids: tuple[str, ...]; node: int            # 6-ring states of QEC: §14
@dataclass(frozen=True)
class FusionSlot:
    id: int; qubits: tuple[int, int]; kind: Literal["II", "II_boosted"]
    basis_rotation: Literal["XX_ZZ", "XZ_ZX"]; retries: int; module_id: str
    purpose: Literal["merge", "edge"]; nodes: tuple[int, ...]   # merge = inside a node's assembly, edge = between nodes
@dataclass(frozen=True)
class FusionNetwork:
    resource_states: tuple[ResourceStateSlot, ...]; fusions: tuple[FusionSlot, ...]
    measurements: tuple[MeasurementSlot, ...]; pattern: MeasurementPattern
    predicted_shot_success: float; resources: HardwareResourceReport
```

**[中]** 若裝置沒有足夠的產生器、fusion 模組或偵測器，MUST 拋出 COMP-E030（資源不足），並在訊息中列出缺少的數量；不得回退到理想 CZ。

**[EN]** If the device lacks enough generators, fusion modules or detectors, MUST raise COMP-E030 (insufficient resources) listing the shortfall; MUST NOT fall back to an ideal CZ.

### 10.6 物理路徑搜尋與成本模型 · Physical Path Search and Cost Model (P4.5)

**[中]** 編譯器不只把 H 換成一組 MZI 設定，而是為每個邏輯操作搜尋「能實現目標操作的整個物理操作序列」。例如 H(q0) 在 P1 上可能的路徑：

**[EN]** The compiler does not just map H to one MZI setting; for each logical op it searches for a whole physical operation sequence that realizes it. Candidate paths for H(q0) on P1, for example:

```text
path A: static MZI_001 rotation (thermo-optic)                                  → no FF, slow to reconfigure
path B: MBQC J-gadget: fusion into resource state → EO PM + MZI_007 measure → FF Pauli frame
path C: MZI_001 → phase shifter PS_004 → MZI_002 → measurement → feed-forward correction on next node
path D: path B with boosted fusion (Bell-pair ancilla) instead of plain fusion
```

**[中]** 每條候選路徑以 `CostModel` 估計一個 `CostVector`；所有指標都由 T0 萃取的 instrument（或在 `cost_model_tier="analytic"` 時由 L1 解析式）計算，不得使用經驗常數：

**[EN]** Each candidate path gets a `CostVector` from the `CostModel`; every metric is computed from T0-extracted instruments (or from L1 analytic formulas when `cost_model_tier="analytic"`), never from empirical constants:

| 指標 Metric | 定義 Definition |
|---|---|
| `infidelity` | 1 − 預測過程保真度（accepted 條件下）· 1 − predicted process fidelity given acceptance |
| `photon_loss` | 路徑上任一需要的光子遺失的機率（含延遲線）· probability any needed photon is lost incl. delay lines |
| `failure_prob` | 1 − 成功率（herald、fusion、多工後）· 1 − success incl. heralds, fusions, multiplexing |
| `total_failure` | 1 − (1 − failure_prob)(1 − photon_loss)(1 − infidelity)（預設目標）· default objective |
| `latency_s` | 最長 feed-forward 鏈延遲，由鏈的第一個 signal 起算，到鏈上最後一次 feed-forward 量測；`max_latency` 限制的是它 · longest feed-forward chain, from its first signal to its last feed-forward measurement; this is what `max_latency` limits |
| `duration_s` | 執行時間（時槽數 × t_slot）· execution time |
| `resources` | 光源、偵測器、開關、延遲線長度、ancilla 光子數 · sources, detectors, switches, delay length, ancilla photons |
| `uses_ancilla` | 是否需要 ancilla · whether ancillas are needed |

```python
@dataclass(frozen=True, slots=True)
class CostVector:
    infidelity: float; photon_loss: float; failure_prob: float; total_failure: float
    latency_s: float; duration_s: float; resources: Mapping[str, int]; uses_ancilla: bool
    uncertainty: Mapping[str, float]                    # from model uncertainty (§7.17)
    log_success: float                                  # ln of the success; does not underflow
@dataclass(frozen=True, slots=True)
class CandidatePath:
    id: str; logical_op_index: int; primitives: tuple[PrimitiveRef | str, ...]; components: tuple[str, ...]
    feedforward: tuple[str, ...]; cost: CostVector; choice: ArchitectureChoice | None
class PathGenerator(ABC):                               # architecture-specific plug-in (photonic, SC, ion)
    def candidates(self, op: Any, ctx: Any) -> Iterable[CandidatePath]: ...   # op and context: per architecture
class CostModel(ABC):
    def evaluate(self, path: CandidatePath, op: OpParts, ctx: PathSearchContext) -> CostVector: ...
    def combine(self, costs: Sequence[CostVector]) -> CostVector: ...    # whole-program aggregation
class PathSelector:
    def select(self, candidates_per_op: Sequence[Sequence[CandidatePath]], options: CompileOptions
               ) -> PhysicalPlan: ...      # constrained optimization; see algorithm below
@dataclass(frozen=True)
class PhysicalPlan:
    chosen: tuple[CandidatePath, ...]; rejected: tuple[tuple[CandidatePath, str], ...]   # with reasons
    program_cost: CostVector; pareto_front: tuple[CostVector, ...]
    alternatives: Mapping[int, tuple[CandidatePath, ...]]   # feasible paths per op, best first
```

**[中]** 選擇演算法：(1) 先以硬限制（`max_photon_loss`、`max_latency`、`min_fidelity`、`max_resources`、`allow_ancilla`、裝置資源）過濾每個操作的候選；(2) 以共享資源（偵測器、延遲線、開關）為耦合，用束搜尋（beam search，寬度由 `optimization_level` 決定）在整個程式上最佳化目標；全程式的 `min_success_probability` 以各路徑成功率的乘積檢查；(3) 回傳 Pareto front 供使用者比較；(4) 無可行解時拋出 COMP-E060，訊息列出最接近可行的路徑與其違反的限制。被拒絕的候選與理由寫入 `PhysicalPlan.rejected` 與 provenance trace。

**[EN]** Selection: (1) filter each op's candidates by hard constraints (`max_photon_loss`, `max_latency`, `min_fidelity`, `max_resources`, `allow_ancilla`, device resources); (2) optimize the objective over the whole program by beam search (width from `optimization_level`), coupled through shared resources (detectors, delay lines, switches); the program-level `min_success_probability` is checked as the product of path success probabilities; (3) return the Pareto front for comparison; (4) if nothing is feasible, raise COMP-E060 listing the nearest-feasible paths and the constraints they violate. Rejected candidates and reasons go to `PhysicalPlan.rejected` and the provenance trace.

```python
options = CompileOptions(
    optimization_objective="minimize_total_failure",
    max_photon_loss=0.1,
    max_latency=100e-9,
    min_success_probability=0.5,
)
prog = backend.compile(qc, options)
prog.plan.pareto_front            # alternatives the user can switch to
prog.plan.explain(op_index=3)     # why path B was chosen over A, C, D
```

**[中]** MUST 測試：(a) 對 H 至少產生 2 條候選路徑；(b) 收緊 `max_latency` 會排除需要長 feed-forward 鏈的路徑；(c) 降低波導損耗後，選擇結果可能改變且 total_failure 單調不增；(d) `allow_ancilla=False` 時不選 boosted fusion；(e) 預測的 CostVector 與實際 T1 模擬結果在 5σ（或模型不確定度）內一致；(f) 無可行解時 COMP-E060。

**[EN]** MUST test: (a) at least 2 candidate paths for H; (b) tightening `max_latency` excludes paths with long feed-forward chains; (c) lowering waveguide loss may change the choice and never increases total_failure; (d) `allow_ancilla=False` never selects boosted fusion; (e) the predicted CostVector agrees with the actual T1 simulation within 5σ (or model uncertainty); (f) COMP-E060 when infeasible.

### 10.7 控制合成 · Control Synthesis (P5)

**[中]** 對每個基元的目標設定（例如量測角 θ = π/4），用校正後的 L1 模型解析反解控制量，再用 L2 模型以 Newton/Levenberg–Marquardt 精修，使「模型預測的 instrument」與目標設定的距離最小。合成結果與殘差（模型預測的不忠實度）寫入 `ControlProgram`。真實機器亦採相同流程（模型 + 校正）。

**[EN]** For each primitive's target setting (e.g. measurement angle θ = π/4), analytically invert the calibrated L1 model for controls, then refine with the L2 model by Newton/Levenberg–Marquardt to minimize the distance between the model-predicted instrument and the target setting. Synthesized controls and residuals (predicted infidelity) go into `ControlProgram`. Real machines use the same flow (model + calibration).

```python
def synthesize_mzi(known: RealizedDevice, mzi_id: str, theta: float, phi: float, wavelength_m: float,
                   power_range: tuple[float, float], ...) -> SynthesisResult: ...
def synthesize_waveplates(known: RealizedDevice, plates: tuple[str, ...], input_pol: str, theta: float, phi: float,
                          wavelength_m: float, ...) -> SynthesisResult: ...
def synthesize_eo_pm(known: RealizedDevice, pm_id: str, phase: float, wavelength_m: float, ...) -> SynthesisResult: ...
# known = RealizedDevice.known(): design values + calibration, without the experiment layer (§6.3 rule 7)
```

### 10.8 排程與 feed-forward · Scheduling and Feed-Forward (P6)

**[中]**
1. 依 gflow 量測次序計算每個節點的「最早可量測時槽」：所有 X/Z 依賴的偵測結果 + feed-forward 延遲（§5.4）都已到達。
2. 光子在等待期間存放於延遲線；延遲 = 該時間差，自動選擇最短的可用延遲線長度（裝置提供離散長度組時取上界）。
3. 檢查：延遲線總長度與數量不得超過裝置可用量（COMP-E040）；EO 調變器的設定時間不得晚於光子到達（COMP-E041）。
4. 輸出每個光子的總延遲，供通道萃取計入額外損耗（延遲越長損耗越大，這讓解碼與 feed-forward 延遲直接影響錯誤率）。
5. 模組（產生器、開關、fusion）在時槽間重複使用。一個時槽不夠時，節點組裝與節點間的 fusion 延後到有空模組的時槽；光子在延遲線中等待，占用的線與損耗照第 3、4 點計算。連空的裝置都不夠，或沒有延遲線可等時為 COMP-E030。

**[EN]**
1. Following the gflow order, compute each node's earliest measurable slot: all X/Z dependency outcomes plus feed-forward latency (§5.4) have arrived.
2. Photons wait in delay lines for that interval; the shortest available delay length is chosen (rounded up when the device offers discrete lengths).
3. Checks: total delay-line length and count MUST NOT exceed device availability (COMP-E040); the EO modulator setting MUST settle before the photon arrives (COMP-E041).
4. Output each photon's total delay so channel extraction includes the extra loss (longer delay → more loss, which couples decoder and feed-forward latency directly into error rates).
5. Modules (generators, switches, fusions) are reused from slot to slot. When a slot has too few left, a node assembly or a fusion between nodes is put off to a slot with free modules; its photons wait in delay lines, whose use and loss count as in items 3 and 4. When even an idle device has too few, or there is no delay line to wait in: COMP-E030.

### 10.9 不支援時 · When Unsupported

| Code | 條件 Condition |
|---|---|
| COMP-E001 | 未知邏輯閘 · unknown logical gate |
| COMP-E010 | 裝置不支援所需編碼 · encoding not supported by device |
| COMP-E020 | 無可行物理實作路徑 · no feasible physical implementation path |
| COMP-E021 | 以慢速元件實作 feed-forward · feed-forward via slow (thermo-optic) actuator |
| COMP-E030 | 資源不足 · insufficient resources |
| COMP-E040 | 延遲線不足 · insufficient delay lines |
| COMP-E041 | Feed-forward 截止時間無法滿足 · feed-forward deadline cannot be met |
| COMP-E050 | 控制合成未收斂或超出致動器範圍 · control synthesis did not converge / actuator out of range |
| COMP-E060 | 成本模型的限制下無可行路徑 · no feasible path under cost-model constraints |

**[中]** 編譯器 MUST NOT 在任何錯誤情況下改用理想矩陣；所有錯誤都必須可被測試觸發（每個 code 至少一個測試）。

**[EN]** The compiler MUST NOT fall back to ideal matrices under any error; every error code MUST be triggerable by at least one test.

---

## 11. Physical IR 格式 · Physical IR Format

**[中]** Physical IR 是虛擬與真實後端共用的低階程式，JSON 格式（schema：`qcsope/compiler/schema/pir-0.1.json`）。它只包含元件 id、控制量（SI 值 + 單位標示）、時序、偵測視窗、feed-forward 規則與古典後處理；不包含任何量子態或閘矩陣。

**[EN]** Physical IR is the low-level program shared by virtual and real backends, in JSON (schema: `qcsope/compiler/schema/pir-0.1.json`). It contains only component ids, control values (SI + unit tag), timing, detection windows, feed-forward rules and classical post-processing; never quantum states or gate matrices.

```json
{
  "pir_version": "0.1",
  "device_hash": "sha256:…",
  "clock": {"source": "pump_laser", "slot_s": 1.25e-8},
  "static_settings": [
    {"component": "mzi_q0", "field": "internal_phase.power", "value": 0.01231, "unit": "W"},
    {"component": "hwp_001", "field": "fast_axis_angle", "value": 0.39270, "unit": "rad"}
  ],
  "instructions": [
    {"slot": 0, "offset_s": 0.0, "op": "trigger_source", "target": "qd0"},
    {"slot": 0, "offset_s": 0.0, "op": "set_switch", "target": "demux0.sw3", "value": 1},
    {"slot": 3, "offset_s": 2.1e-9, "op": "detect_window", "target": "det_q0_r0", "width_s": 1.0e-9},
    {"slot": 4, "offset_s": 0.0, "op": "set_eo_phase", "target": "eopm_m7", "value_expr": "ff.m7_phase", "unit": "rad"}
  ],
  "feedforward": [
    {"id": "m7_phase",
     "inputs": ["click:det_m3_r0", "click:det_m3_r1", "click:det_m5_r0", "click:det_m5_r1"],
     "logic": {"kind": "parity_angle", "base_angle": 0.785398, "x_signals": ["m3"], "z_signals": ["m5"]},
     "latency_budget_s": 6.0e-8}
  ],
  "decoding": {"logical_bits": [{"clbit": 0, "kind": "dual_rail", "rails": ["det_q0_r0", "det_q0_r1"],
                                 "frame": {"x": ["m3"], "z": []}}]},
  "metadata": {"compiler_version": "0.1.0", "pattern_nodes": 14, "predicted_shot_success": 0.62}
}
```

**[中]** 控制值一律是 SI，`unit` 只是標示。`set_eo_phase` 直接給 `value` 時是驅動電壓：省略單位即 V，其他電壓單位會換算，其餘單位拒絕（PIR-E003）；由 feed-forward 決定時（`value_expr`）單位為 rad。FBQC 路線的 PIR 是精簡形式：量測角以邏輯角記在 `metadata.measurements`，不在 `static_settings` 列出 `mx_static` 模組的相位。

**[EN]** Control values are SI and `unit` is a tag. A `set_eo_phase` with a literal `value` is a drive voltage: V when the unit is omitted, other voltage units are converted, any other unit is refused (PIR-E003); with a feed-forward `value_expr` the unit is rad. The PIR of the FBQC route is reduced: measurement angles are logical angles in `metadata.measurements`, and the phases of the `mx_static` modules are not in `static_settings`.

**[中]** MUST 測試：所有 PIR 通過 schema 驗證；PIR 序列化/反序列化往返位元相同；`validate_pir_against_device` 檢查每個 target 存在、值在致動器範圍內。

**[EN]** MUST test: all PIR validates against the schema; PIR round-trips bit-identically; `validate_pir_against_device` checks every target exists and every value is within actuator range.

---

## 12. 後端 · Backends (`qcsope.backends`)

### 12.1 共同介面 · Common Interface

```python
class QuantumBackend(ABC):
    def configure(self, device: Device | str | Path, preset: str | None = None) -> None: ...
    def calibrate(self, routines: Sequence[str] | Literal["all"] = "all") -> CalibrationSet: ...
    def compile(self, circuit: QuantumCircuit, options: CompileOptions | None = None) -> CompiledProgram: ...
    def run(self, program: CompiledProgram | QuantumCircuit, shots: int, seed: int | None = None) -> Job: ...
    def get_results(self, job: Job) -> Result: ...
    def experiment(self) -> "Experiment": ...                    # §18
    @property
    def capabilities(self) -> BackendCapabilities: ...
class Job:
    id: str
    def status(self) -> Literal["queued", "running", "done", "failed", "cancelled"]: ...
    def result(self, timeout_s: float | None = None) -> Result: ...
    def progress(self) -> float: ...                             # 0..1, for long overnight runs
    def cancel(self) -> None: ...
```

**[中]** 草稿中的 `measure()` 併入 `run()`：量測是 Physical IR 的一部分（detect_window 指令），而非另外呼叫的方法。

**[EN]** The draft's `measure()` is folded into `run()`: measurement is part of the Physical IR (detect_window instructions), not a separate call.

**[中]** 目前的後端同步執行：`run()` 回傳時工作已結束，`status()` 為 `done`；失敗直接以例外拋出。長時間執行以 checkpoint 與 `qcsope resume`（§12.2）取代佇列。

**[EN]** The present backends run synchronously: when `run()` returns the job has ended and `status()` is `done`; a failure is raised as an exception. For long runs, checkpoints and `qcsope resume` (§12.2) take the place of a queue.

### 12.2 虛擬後端 · Virtual Backend

```python
class VirtualBackend(QuantumBackend):
    def __init__(self, device: Device | str | Path | None = None, preset: str | None = "literature_2026",
                 tier: Literal["auto", "T0", "T1", "T2", "T3"] = "auto", seed: int = 0,
                 workers: int | Literal["auto"] = "auto", cache_dir: str | Path | None = None,
                 checkpoint_every_s: float = 600.0, *, env_batches: int = 16, keep_events: bool = True,
                 fabrication: Literal["sampled", "known"] = "sampled",
                 calibration: CalibrationOverlay | Sequence[CalibrationOverlay] | None = None,
                 sampling: Literal["auto", "direct", "fusions"] = "auto", qec: QECOptions | None = None,
                 logical_error_model: LogicalErrorModel | None = None): ...
```

**[中]** T2 只用於 QEC 記憶實驗（`memory_experiment`，§14.5）；直接以 `tier="T2"` 執行電路為 BACK-E003。

**[EN]** T2 serves QEC memory experiments only (`memory_experiment`, §14.5); running a circuit with `tier="T2"` is BACK-E003.

**[中]** 長時間執行（Shor 一整晚）MUST 每 `checkpoint_every_s` 秒把進度寫入 run bundle，中斷後可用 `qcsope resume <bundle>` 繼續，結果與不中斷時統計一致（以 SeedSequence 子序列保證）。平行化使用 `multiprocessing`（Windows spawn 安全；所有 worker 函式在模組頂層定義）。

**[EN]** Long runs (overnight Shor) MUST write progress to the run bundle every `checkpoint_every_s` seconds; an interrupted run resumes with `qcsope resume <bundle>`, statistically identical to an uninterrupted run (guaranteed by SeedSequence child streams). Parallelism uses `multiprocessing` (Windows spawn-safe; all worker functions defined at module top level).

### 12.3 真實後端（抽象）· Real Backend (Abstract)

```python
class RealBackend(QuantumBackend):
    def __init__(self, device: Device, drivers: DriverSet): ...
class HeaterDriver(ABC):
    def connect(self, address: str) -> None: ...; def set_power(self, channel: str, watts: float) -> None: ...
    def get_power(self, channel: str) -> float: ...
class SwitchDriver(ABC):
    def load_sequence(self, channel: str, slots: np.ndarray, states: np.ndarray) -> None: ...
class WaveplateDriver(ABC):
    def connect(self, port: str) -> None: ...; def set_angle(self, rad: float) -> None: ...
    def get_angle(self) -> float: ...; def move_to(self, rad: float) -> None: ...; def wait_until_ready(self, timeout_s: float) -> None: ...
class EODriver(ABC):                                    # SourceTuningDriver (Stark voltages of the QDs) has the same methods
    def set_voltage(self, channel: str, volts: float) -> None: ...; def get_voltage(self, channel: str) -> float: ...
class DelayStageDriver(ABC):
    def set_position(self, channel: str, meters: float) -> None: ...; def get_position(self, channel: str) -> float: ...
class LaserDriver(ABC):
    def set_power(self, channel: str, watts: float) -> None: ...; def get_power(self, channel: str) -> float: ...
    def set_emission(self, channel: str, on: bool) -> None: ...; def get_emission(self, channel: str) -> bool: ...
class MonitorDriver(ABC):                               # read-only: temperature controllers, power meters
    def read(self) -> Mapping[str, float]: ...          # name -> present reading (SI)
class PhotonDetectorDriver(ABC):
    def start(self) -> None: ...; def stop(self) -> None: ...
    def get_counts(self) -> Mapping[str, int]: ...; def get_timestamps(self) -> TimeTagStream: ...
class TimingController(ABC):
    def configure_sequence(self, pir: PhysicalIR) -> None: ...; def load_feedforward(self, rules: Sequence[FFRule]) -> None: ...
    def trigger(self, n_shots: int = 1) -> None: ...; def synchronize(self) -> None: ...
```

**[中]** 規則：(1) 唯讀儀器（`MonitorDriver`）的讀值在觸發前記錄到 manifest 的 `lab_readings`，不參與控制；(2) 時間標記器記到的 shot 數與觸發的不同時 MUST 報錯（HW-E003），不得把少掉的 shot 當成沒有點擊；(3) 含有真實儀器的 `DriverSet` MUST 由 `open_lab` 建立（§12.6.4 規則 8），否則執行與校正都以 HW-E001 拒絕。

**[EN]** Rules: (1) readings of read-only instruments (`MonitorDriver`) are recorded as `lab_readings` in the manifest right before the trigger and control nothing; (2) a time tagger that saw another number of shots than were triggered MUST be an error (HW-E003), and missing shots never count as shots without clicks; (3) a `DriverSet` with a real instrument MUST come from `open_lab` (§12.6.4 rule 8); runs and calibrations refuse any other with HW-E001.

### 12.4 MockLab：模擬的真實實驗室 · MockLab: a Simulated Real Lab

**[中]** 為了在沒有硬體的情況下驗證「同一份 PIR 可在虛擬與真實後端執行」（草稿測試 C），提供 `MockLab`：以驅動介面實作，內部持有一個「隱藏的真實裝置」（同一份 QHDL，但以另一個 seed 抽樣製程變異，並加入未知的校正偏移與漂移）。`RealBackend(device, drivers=MockLab(...))` 只透過驅動 API 接觸它，看不到隱藏參數；`drivers` 接受 `DriverSet`，或帶有 `drivers` 屬性的實驗室物件（只保留其驅動）。

**[EN]** To verify without hardware that "the same PIR runs on virtual and real backends" (draft Test C), `MockLab` implements the driver interfaces around a hidden "true device" (same QHDL, fabrication variation sampled with a different seed, plus unknown calibration offsets and drift). `RealBackend(device, drivers=MockLab(...))` touches it only through the driver API and cannot see the hidden parameters; `drivers` takes a `DriverSet` or a lab object with a `drivers` attribute, of which only the drivers are kept.

### 12.5 校正流程 · Calibration Routines (`qcsope.calibration`)

| 名稱 Name | 方法 Method | 擬合參數 Fitted parameters |
|---|---|---|
| `mzi_fringe` | 掃描加熱功率，擬合 cos² 條紋 · sweep heater power, fit cos² fringe | φ offset, P_π, visibility |
| `thermal_crosstalk` | 逐一加熱、量測鄰近 MZI 相位 · heat one, measure neighbours | R_th matrix |
| `waveplate_offset` | 旋轉 HWP、量測 PBS 透射 · rotate HWP, measure PBS transmission | angle offset, retardance |
| `detector_efficiency` | 已知亮度的 heralded 源 · heralded source of known brightness (Klyshko) | η, dark count |
| `hom_dip` | 掃描延遲，擬合 HOM dip · sweep delay, fit HOM dip | M, Δt_0, coherence time |
| `eo_vpi` | 掃描電壓 · sweep voltage | V_π, offset |
| `source_tuning` | Stark 掃描使兩量子點頻率一致 · Stark scan to align two QDs | tuning voltages |

**[中]** 空的流程清單 MUST 以 CAL-E002 拒絕；沒有適用的流程時，CLI 以結束碼 1 結束且不寫入任何校正。

**[EN]** An empty list of routines MUST be refused with CAL-E002; when no routine applies the CLI exits with code 1 and writes no calibration.

**[中]** MUST 測試（測試 C）：在 MockLab 上執行校正後，虛擬後端（使用擬合出的校正參數）與 MockLab 對 10 個基準電路的偵測統計，總變異距離（TVD）從校正前的 > 0.05 降到 < 0.01（10⁵ shots）。

**[EN]** MUST test (Test C): after running calibration on MockLab, the virtual backend (with fitted calibration) and MockLab agree on detection statistics of 10 benchmark circuits, with total variation distance (TVD) dropping from > 0.05 before calibration to < 0.01 after (10⁵ shots).

### 12.6 真實硬體整合層 · Real-Hardware Integration Layer (`qcsope.integration`, CP17–CP19)

**[中]** 真實元件的迭代很快，因此本層的設計原則是「核心不認識任何廠商」：核心只認識 component type 與「能力描述（capability profile）」；具體型號、版圖、驅動都是可替換的資料檔或 plugin。新增一個新型號的探測器，理想上只需要新增一個 YAML 零件檔；新增一台新儀器，只需要一個 driver plugin，不需要改核心程式。本層位於核心之外，允許使用 Python 專屬功能與第三方套件（不受 §23.5 Mojo 規則約束）。

**[EN]** Real components iterate quickly, so the principle here is "the core knows no vendors": the core only knows component types and capability profiles; concrete parts, layouts and drivers are replaceable data files or plug-ins. Adding a new detector model should ideally need only a new part YAML file; adding a new instrument only a driver plug-in, with no core changes. This layer sits outside the core and may use Python-specific features and third-party packages (not bound by the §23.5 Mojo rules).

#### 12.6.1 能力描述 · Capability Profiles

**[中]** 每個 component type 有一個或多個版本化的 capability profile（例如 `snspd/1.0`），定義一個真實零件必須提供哪些規格欄位、單位、量測條件，以及如何映射到 QHDL 的 design / fabrication 欄位。Profile 採語意化版本：新增選填欄位 = minor；改變必填欄位或語意 = major，並 MUST 附遷移函式。

**[EN]** Each component type has one or more versioned capability profiles (e.g. `snspd/1.0`) defining which spec fields, units and measurement conditions a real part must provide, and how they map onto QHDL design/fabrication fields. Profiles use semantic versioning: new optional fields = minor; changed required fields or semantics = major, with a migration function.

```yaml
# qcsope/integration/profiles/snspd-1.0.yaml
profile: snspd/1.0
component_type: snspd
required:
  system_efficiency: {dimension: dimensionless, conditions: [wavelength, bias_fraction]}
  dark_count_rate:   {dimension: 1/s, conditions: [bias_fraction, temperature]}
  reset_time:        {dimension: s}
  timing_jitter_fwhm:{dimension: s}
optional:
  pnr_levels: {dimension: dimensionless}
  max_count_rate: {dimension: 1/s}
maps_to:                       # profile field → QHDL layer.field (with optional transform)
  system_efficiency: design.system_efficiency
  dark_count_rate:   design.dark_count_rate
```

#### 12.6.2 零件目錄與 BOM · Part Catalog and BOM

```yaml
# catalog/parts/<vendor>/<part_number>@<datasheet_rev>.part.yaml
part_schema: "1.0"
manufacturer: ExampleVendor            # placeholder; real entries use the real vendor name
part_number: XYZ-1234
datasheet: {revision: "C", date: "2027-01-15", url: "…", sha256: "…"}
lifecycle: active                      # active | nrnd | obsolete
profile: snspd/1.0
specs:
  system_efficiency: {typ: 0.92, min: 0.88, conditions: {wavelength: {value: 925, unit: nm}, bias_fraction: 0.9}}
  dark_count_rate:   {typ: 10, max: 100, unit: Hz}
  reset_time:        {typ: 25, unit: ns}
  timing_jitter_fwhm:{typ: 20, unit: ps}
interfaces: {electrical: sma, control: {driver: "example_vendor.snspd_controller", protocol: scpi}}
```

```yaml
# in a QHDL design: bind a component to a real part
- id: det_q0_r0
  type: snspd
  binding: {part: "ExampleVendor:XYZ-1234@C", spec_point: typ}   # typ | min | max | distribution
```

```python
class PartCatalog:
    def load(self, *paths: str | Path) -> None: ...
    def find(self, component_type: str, constraints: Mapping[str, Any] | None = None) -> list[PartDefinition]: ...
    def resolve_binding(self, binding: PartBinding) -> Mapping[str, ResolvedParam]: ...   # source_layer="design", source_ref=part
def export_bom(device: Device, catalog: PartCatalog, fmt: Literal["csv", "json"] = "csv") -> str: ...
def suggest_parts(device: Device, catalog: PartCatalog, objective: str) -> list[PartSubstitution]: ...  # uses §17 sensitivity
```

**[中]** 規則：(1) `binding` 的 spec_point 為 `distribution` 時，以 min/typ/max 建立 fabrication 分布；(2) 零件檔有 `sha256` 與 datasheet 版本，provenance 記錄使用的版本；(3) 匯入器（CSV、JSON、廠商格式）是 plugin（entry point `qcsope.part_importers`）；(4) `qcsope bom <device>` 輸出 BOM（數量、型號、版本、lifecycle）。

**[EN]** Rules: (1) with spec_point `distribution`, min/typ/max build a fabrication distribution; (2) part files carry `sha256` and datasheet revision, and provenance records the version used; (3) importers (CSV, JSON, vendor formats) are plug-ins (entry point `qcsope.part_importers`); (4) `qcsope bom <device>` exports a BOM (quantities, part numbers, revisions, lifecycle).

#### 12.6.3 晶片版圖與製程參數 · Chip Layout and Process Data (PDK)

```python
class PDKAdapter(ABC):                                  # plug-in per foundry / process (entry point qcsope.pdks)
    name: str; version: str
    def layer_stack(self) -> LayerStack: ...            # materials, thicknesses → materials models (§7.1)
    def process_variation(self) -> FabricationOverlay: ...   # corners and statistical distributions → fabrication layer
    def cell_models(self) -> Mapping[str, CellModel]: ...    # e.g. foundry directional-coupler cell → κ(gap, λ) model
    def design_rules(self) -> DesignRules: ...
class LayoutIO:
    def export_gds(self, device: Device, pdk: PDKAdapter, path: Path) -> None: ...   # extra [layout]: gdstk
    def import_gds(self, path: Path, pdk: PDKAdapter) -> LayoutGraph: ...
def export_gdsfactory(device: Device, pdk: PDKAdapter, path: Path) -> None: ...      # extra [layout-gdsfactory]
def gdsfactory_component(device: Device, pdk: PDKAdapter) -> "gdsfactory.Component": ...
def gdsfactory_pdk(pdk: PDKAdapter) -> "gdsfactory.Pdk": ...
def check_layout_vs_qhdl(layout: LayoutGraph, device: Device) -> list[Diagnostic]: ...  # LVS-like topology check
def check_design_rules(layout: LayoutGraph, pdk: PDKAdapter) -> list[Diagnostic]: ...   # width, gap, bend radius, crossings
```

**[中]** 自動版圖（`qcsope layout export`）的擺放與走線只有一份，由兩種引擎畫出：預設的 gdstk（圓弧彎），與選用的 gdsfactory（`--engine gdsfactory`；Euler 彎，元件與走線各是有埠的 cell，可在 gdsfactory 中接著加光柵耦合器、金屬走線與晶圓廠的元件）。gdsfactory 依賴 GPL 授權的 KLayout，因此只放在非預設的 extra `[layout-gdsfactory]`。規則：(1) 兩種引擎的元件、連線與尺寸 MUST 相同，且通過同一組 `check_layout_vs_qhdl` 與 `check_design_rules`；波導長度誤差 < 1 µm；相同輸入產生相同檔案；(2) 轉彎、耦合器的 S 形彎與折疊的波導 MUST 符合製程的最小彎曲半徑，不論半徑大小；(3) 彎曲半徑以中心線的曲率檢查：直角轉彎 MUST 回報，座標捨入到格點 MUST NOT 造成誤報；(4) 波導 MUST 畫成 GDS path（直接放在頂層、元件 cell 或走線 cell），波導層上的多邊形 MUST 回報為無法檢查；(5) 只由檔案描述的元件（§7.18）畫成標明 `BLACK BOX` 的方塊與埠，不比對內部。這些檢查不能取代晶圓廠的 DRC。

**[EN]** The automatic layout (`qcsope layout export`) has one placement and one set of routes, drawn by either of two engines: gdstk by default (bends are arcs), or gdsfactory (`--engine gdsfactory`; Euler bends, and every part and route is a cell with ports, so grating couplers, metal routes and foundry cells can be added in gdsfactory). gdsfactory depends on the GPL-licensed KLayout and therefore lives only in the non-default extra `[layout-gdsfactory]`. Rules: (1) both engines MUST give the same parts, connections and dimensions and pass the same `check_layout_vs_qhdl` and `check_design_rules`; waveguide lengths agree to < 1 µm; the same input gives the same file; (2) bends, the S-bends of couplers and folded waveguides MUST keep the smallest bend radius of the process, whatever it is; (3) the bend radius is checked as the curvature of the centre line: square corners MUST be reported, and the rounding of coordinates to the grid MUST NOT raise false alarms; (4) waveguides MUST be GDS paths, in the top cell, a component cell or the cell of a route, and polygons on the waveguide layer MUST be reported as not checkable; (5) a part known by its file only (§7.18) is a block marked `BLACK BOX` with its ports, whose inside is not compared. These checks do not replace the DRC of a foundry.

**[中]** 版圖中的實際幾何（波導長度、耦合長度、gap）寫入 design 層，並與 QHDL 拓樸做一致性檢查（類似 LVS）；製程角（process corners）與統計分布寫入 fabrication 層。

**[EN]** As-drawn geometry (waveguide length, coupling length, gap) goes into the design layer and is checked against the QHDL topology (LVS-like); process corners and statistical distributions go into the fabrication layer.

#### 12.6.4 真實儀器 Driver · Real Instrument Drivers

```python
class Transport(ABC):                                   # visa://, serial://, tcp://, sdk://<serial number>, sim://
    def write(self, cmd: bytes) -> None: ...; def query(self, cmd: bytes, timeout_s: float) -> bytes: ...
    def sdk(self, open_: Callable, close: Callable) -> SdkTransport: ...   # sdk:// only: opened by a vendor's SDK
class DriverPlugin(ABC):                                # entry point "qcsope.drivers"
    name: str; version: str
    supported_parts: tuple[str, ...]                    # "Vendor:PN" globs
    implements: tuple[type, ...]                        # e.g. (PhotonDetectorDriver,) from §12.3
    offline_only: bool                                  # a protocol of no real instrument: sim:// and local TCP only
    def create(self, transport: Transport, config: Mapping[str, Any]) -> Any: ...
class SafetyLimits:                                     # derived from design layer ranges; enforced before every write
    def check(self, component: str, field: str, value_si: float) -> None: ...   # raises HW-E001
```

**[中]** 規則：(1) 每類 driver（雷射、調變器/EO、加熱器、馬達旋轉台、探測器/時間標記器、FPGA 時序控制器）實作 §12.3 的介面；(2) 每個 driver plugin MUST 附一個「協定模擬器」（例如模擬的 SCPI 儀器），讓 conformance 測試在 CI 中不需要硬體就能跑；(3) 所有寫入先經 `SafetyLimits`（雷射功率、加熱功率、電壓、馬達範圍），並支援 `dry_run`；(4) 驅動回報的狀態寫入 `RuntimeState`；(5) driver 與核心的介面版本化（`driver_api: 1.x`）；(6) 內建的文字協定驅動 `mock-scpi-*` 不屬於任何廠商：MUST 標示僅供離線模擬，只接受 `sim://` 與本機的 TCP 位址，結果不得標為 `hardware`；(7) 真實儀器經 QCoDeS 驅動 `qcodes-laser`、`qcodes-voltage`、`qcodes-heater`、`qcodes-monitor`（extra `[lab]`），或獨立的廠商 SDK plugin 連線；專有 SDK 與 GPL 套件只能是該 plugin 的相依套件，QCSOPE MUST NOT 相依於它們；(8) 每個驅動 MUST 由 `open_lab` 以 `GuardedInstrument` 包裹。只要有一台真實儀器，人工確認之前只能讀取：所有寫入與指令（包含雷射輸出開關、開關時序、觸發、同步與開始記錄）MUST 被拒絕（HW-E009）；寫入後 MUST 讀回比對；(9) 驅動函式庫在受保護的寫入以外送出的指令 MUST 被擋下（HW-E009），函式庫記住的上一次設定 MUST NOT 當成讀回（HW-E010）；(10) `create()` MUST NOT 改變儀器，讀回 MUST 來自儀器；兩者由 `check_plugin` 測試。

**[EN]** Rules: (1) each driver class (lasers, modulators/EO, heaters, motorized stages, detectors/time taggers, FPGA timing controllers) implements the §12.3 interfaces; (2) every driver plug-in MUST ship a protocol simulator (e.g. a simulated SCPI instrument) so conformance tests run in CI without hardware; (3) every write passes `SafetyLimits` (laser power, heater power, voltage, motor range) and `dry_run` is supported; (4) driver-reported state goes into `RuntimeState`; (5) the driver ↔ core interface is versioned (`driver_api: 1.x`); (6) the built-in text-protocol drivers `mock-scpi-*` belong to no vendor: they MUST be labelled as offline simulation only, accept nothing but `sim://` and TCP addresses of the same computer, and their results are never labelled `hardware`; (7) real instruments connect through the QCoDeS drivers `qcodes-laser`, `qcodes-voltage`, `qcodes-heater` and `qcodes-monitor` (extra `[lab]`) or through separate plug-ins on a vendor's SDK; proprietary SDKs and GPL packages may only be dependencies of such a plug-in, and QCSOPE MUST NOT depend on them; (8) every driver MUST be wrapped in a `GuardedInstrument` by `open_lab`. As soon as one instrument is real, it can only be read until a person has approved: every write and command (the emission of a laser, switch patterns, triggers, synchronising and the start of a recording included) MUST be refused (HW-E009); writes MUST be read back and compared; (9) commands that a driver library sends outside a guarded write MUST be refused (HW-E009), and a setting that the library merely remembers MUST NOT count as a read-back (HW-E010); (10) `create()` MUST NOT change the instrument and read-backs MUST come from it; `check_plugin` tests both.

#### 12.6.5 由真實量測資料建立 Digital Twin · Digital Twin from Real Measurement Data

```python
class MeasurementDataset:                               # run bundle with manifest.source = "hardware" (§21.1)
    @staticmethod
    def load(path: Path) -> "MeasurementDataset": ...
class TwinBuilder:
    def fit(self, device: RealizedDevice, data: MeasurementDataset, routines: Sequence[str],
            method: Literal["least_squares", "bayesian"] = "least_squares") -> tuple[InstanceOverlay, CalibrationOverlay, FitReport]: ...
class FitReport:
    parameters: Mapping[str, Estimate]; residuals: Mapping[str, float]
    model_discrepancy: Mapping[str, float]              # misfit not explained by any parameter → flags missing physics
    twin_level: Literal["V3"]
```

**[中]** 擬合結果寫成 instance 與 calibration overlay（含不確定度），不覆蓋 design。`model_discrepancy` 超過門檻時，報告 MUST 指出「模型可能缺少物理效應」，而不是把殘差硬塞進某個參數。

**[EN]** Fits are written as instance and calibration overlays (with uncertainties), never overwriting design. When `model_discrepancy` exceeds a threshold, the report MUST say "the model may be missing physics" instead of forcing the residual into some parameter.

#### 12.6.6 閉環校正 · Closed-Loop Calibration

```text
loop: measure (drivers) → fit (TwinBuilder) → update calibration overlay → recompile (§10) → verify on benchmark circuits
      → accept if TVD(virtual, real) < threshold, else alert;  drift tracker schedules the next loop
```

```python
class ClosedLoopCalibrator:
    def __init__(self, backend: RealBackend, twin: VirtualBackend, routines: Sequence[str],
                 benchmarks: Sequence[QuantumCircuit], tvd_threshold: float = 0.01,
                 require_human_approval: bool = True): ...
    def step(self) -> LoopReport: ...
    def run(self, until: Callable[[LoopReport], bool]) -> Sequence[LoopReport]: ...
```

**[中]** 對真實硬體的閉環預設需要人工確認（`require_human_approval=True`）後才寫入新控制量；MockLab 上可自動執行，並作為閉環流程的 CI 測試。

**[EN]** On real hardware the loop by default requires human approval (`require_human_approval=True`) before writing new controls; on MockLab it runs automatically and serves as the CI test of the loop.

**[中]** 規則：(1) 人工確認分兩次：校正掃描前（列出會動到的控制量與安全範圍）與寫入新控制量前（列出舊值與新值）；一次確認只對該份內容有效一次；範圍外的寫入由驅動層拒絕（HW-E009）；(2) 每次循環是一個帶時間戳的版本（overlay、報告、資料集），紀錄只增不減，可回到任一版本；(3) 下一次校正取「校正過期（QHDL-W003）」與「量測到的漂移到達容許值」兩者中較早的；漂移率未達 3σ 時不算漂移；(4) 迴圈結束（接受、警報、拒絕、錯誤、中斷）或等待核准時，所有動過的輸出 MUST 回到初始值；回不去的控制量必須逐一列名並以 `[CRITICAL]` 警告。已接受的校正保留，由下一次執行寫入。`RealBackend.run` 失敗時同樣還原，成功時保留設定。

**[EN]** Rules: (1) approval is asked twice, before the calibration scans (with the controls they move and their safe ranges) and before new controls are written (with old and new values); an approval covers exactly that content, once, and the driver layer refuses writes outside it (HW-E009); (2) every loop is a time-stamped version (overlay, report, dataset) in an append-only history, and any version can be restored; (3) the next calibration is due at the earlier of expiry (QHDL-W003) and the measured drift reaching its tolerance; a rate below 3σ is not a drift; (4) when the loop ends (accepted, alert, refused, error, interrupted) or waits for an approval, every output it moved MUST go back to its initial value, and a control that cannot is named in a `[CRITICAL]` warning. The accepted calibration stays and is written by the next run. `RealBackend.run` restores likewise when it fails and keeps its settings when it succeeds.

#### 12.6.7 資料包與一鍵切換 · Data Packs and the One-Step Switch

**[中]** 一台機器的全部外部資料（零件、PDK、量測分身、儀器連線、安全限制、3D 外型、驗證參考資料）放在一個資料夾：資料包。切換資料包 MUST 不需要修改程式或 QHDL 檔。

**[EN]** All external data of one machine (parts, PDK, measured twin, instrument connections, safety limits, 3D shapes, reference data) live in one folder, the data pack. Switching packs MUST NOT require any change to code or QHDL files.

```yaml
# datapack.yaml
datapack_schema: "1.0"
name: my_lab
origin: real                           # real | stand_in
fallback: stand_in                     # components without data: stand_in | error
devices:
  "*":                                 # glob on the QHDL device.id
    bindings: {"type:snspd": {part: "Vendor:PN@Rev", spec_point: typ}}
    pdk: {file: pdk/foundry.pdk.yaml, corner: statistical}
    twin: twins/chip_0042              # written by TwinBuilder
    assembly: assembly/machine.yaml    # §12.6.8
drivers: lab.yaml                      # instruments: driver, address, channels
safety: safety.yaml                    # may tighten, never widen, the design ranges
reference: {chen2024_chip_unitary: reference/chen2024.yaml}
```

**[中]** 規則：(1) 內建的 `standin` 資料包是替代資料：MUST 在介面、BOM 與 manifest（`data_pack` 欄位）標示，且不得使 `twin_level` 升到 V2；(2) 選用順序為環境變數 `QCSOPE_DATAPACK`、`qcsope data use <名稱>`、`standin`；(3) 真實資料包缺少儀器設定時 MUST 報錯（HW-E010），不得退回模擬器；`QCSOPE_DATAPACK_STRICT=1` 或 `fallback: error` 時，任何缺少的資料都報錯；(4) 使用者的資料包放在 `datapacks/`，不進版本控制；(5) 已儲存的 run bundle 在 QHDL 的 `data_pack` 區塊保留當時的數值與來源，不受切換影響，`name: null` 表示存檔時沒有綁定資料包，重新載入時 MUST NOT 再綁定；(6) `qcsope data check` MUST 列出仍待真實資料的項目。

**[EN]** Rules: (1) the built-in `standin` pack is placeholder data: it MUST be labelled in the UI, the BOM and the manifest (`data_pack` field) and never raises `twin_level` to V2; (2) the active pack is the environment variable `QCSOPE_DATAPACK`, else `qcsope data use <name>`, else `standin`; (3) a real pack without instrument settings MUST raise HW-E010 and never falls back to simulators; with `QCSOPE_DATAPACK_STRICT=1` or `fallback: error` any missing data is an error; (4) user packs live in `datapacks/`, outside version control; (5) saved run bundles keep the values they were made with and their origin in the `data_pack` block of their QHDL, whatever pack is active later; `name: null` says that nothing was bound when it was saved, and reloading MUST NOT bind a pack; (6) `qcsope data check` MUST list what still waits for real data.

#### 12.6.8 整機 3D 組裝 · Whole-Machine 3D Assembly

**[中]** 由 QHDL 自動排出整台機器：機架、冷凍機、光源、光學桌、晶片模組、光纖與電纜。零件檔的 `mechanical` 給尺寸與 CAD（STEP／STL／GLB）；沒有時使用標明「非廠商 CAD」的替代外型。零件重疊、放不進容器、光纖太短或 CAD 單位錯誤 MUST 以 HW-E007 回報相關零件與差多少 mm，不得自動移動使用者固定的位置，也不得強行組裝。

**[EN]** The whole machine is laid out from the QHDL file: racks, cryostats, sources, optical table, chip module, fibres and cables. A part's `mechanical` block states its size and CAD file (STEP / STL / GLB); without one a stand-in shape labelled "not vendor CAD" is used. Overlaps, parts that do not fit their container, fibres that are too short and wrong CAD units MUST be reported as HW-E007 with the parts and the amount in mm; places fixed by the user are never moved and an assembly is never forced.

---

## 13. 量測與結果處理 · Measurement and Result Processing (`qcsope.results`)

### 13.1 事件串流 · Event Stream

```python
@dataclass(frozen=True)
class EventBatch:
    shot: np.ndarray          # int64[N]
    detector: np.ndarray      # int32[N]   index into detector table
    t_click_s: np.ndarray     # float64[N] incl. jitter
    true_cause: np.ndarray    # int8[N]   0 photon, 1 dark, 2 afterpulse, 3 multi-photon (simulation-only ground truth);
                              #           -1 unknown (read through lab drivers, MockLab included)
    detector_table: tuple[str, ...]
```

**[中]** `true_cause` 只供分析與儀表板使用；結果解碼 MUST NOT 讀取它（真實機器沒有這個資訊）。測試以 AST 檢查 `qcsope.results.decode` 不引用 `true_cause`。

**[EN]** `true_cause` is for analysis and the dashboard only; result decoding MUST NOT read it (a real machine has no such information). A test checks via AST that `qcsope.results.decode` never references `true_cause`.

### 13.2 解碼 · Decoding

**[中]** Dual-rail：rail0 單獨點擊 → 0；rail1 單獨點擊 → 1；皆無 → erased；皆有 → invalid。邏輯位元 = 原始位元 ⊕ Pauli frame。shot 級分類：`accepted`（所有需要的位元有效且所有 herald 成功）、`aborted_herald`（資源態或 fusion 多工全部失敗）、`erased`（輸出光子遺失）、`invalid`。

**[EN]** Dual-rail: rail0 only → 0; rail1 only → 1; neither → erased; both → invalid. Logical bit = raw bit ⊕ Pauli frame. Shot classification: `accepted` (all needed bits valid and all heralds succeeded), `aborted_herald` (all multiplexed attempts of a resource state or fusion failed), `erased` (output photon lost), `invalid`.

### 13.3 Result 物件 · Result Object

```python
class Result:
    counts: Mapping[str, int]                  # accepted shots only, bitstring → count
    shot_classes: Mapping[str, int]            # accepted / aborted_herald / erased / invalid
    accepted_fraction: float
    probabilities(self, include_rejected: bool = False) -> Mapping[str, float]
    success_probability(self, predicate: Callable[[str], bool]) -> Estimate     # with Wilson 95 % CI
    fidelity_to(self, reference: Mapping[str, float]) -> Estimate                # classical (Bhattacharyya) fidelity
    tvd_to(self, reference: Mapping[str, float]) -> Estimate
    tomography(self, kind: Literal["state", "process"] = "state") -> TomographyResult   # MLE (Hradil)
    noise_budget(self, method: str = "ablation") -> NoiseBudget                  # §17
    trace(self, op_index: int) -> ProvenanceTrace                                # §9.5
    trace_summary(self) -> ProvenanceSummary                                     # components, effects, discarded info per tier
    model_uncertainty(self, n_ensemble: int = 32, metric=None, metric_name="metric") -> ModelUncertainty   # §7.17,
                                               # band of one metric, separate from the statistical error
    resources: HardwareResourceReport
    timing: TimingReport                        # wall time, simulated machine time, FF latencies
    manifest: RunManifest
    def save(self, path: str | Path) -> Path: ...
    @staticmethod
    def load(path: str | Path) -> "Result": ...
```

**[中]** 層析：在模擬的 T0 直接路線上，層析本身的製備或量測基底由另一組已校正的相同光學元件完成，因此結果描述的是電路的閘；結果的 `optics` 說明是哪一部分（`analysis`、`preparation`）。真實機器與 T1 把兩者一起編譯（`merged`）。加權結果的信賴區間以有效樣本數計算 Wilson 區間。

**[EN]** Tomography: on the simulated T0 direct path the tomography's own preparation or measurement basis is done by a second, calibrated set of the same optics, so the result describes the circuit's gate; `optics` in the result says which part (`analysis`, `preparation`). Real machines and T1 compile both together (`merged`). Confidence intervals of weighted results are Wilson intervals at the effective sample size.

---

## 14. 量子錯誤更正 · Quantum Error Correction (`qcsope.qec`)

### 14.1 方案 · Scheme

**[中]** 採 fusion-based 表面碼（Bartolucci et al., Nat. Commun. 14, 912 (2023)）：6-ring 資源態排成立方晶格（foliated / RHG 型 3D 叢集），每個 fusion 量測兩個穩定子元素（XX 與 ZZ），分別貢獻到 primal 與 dual 兩個 syndrome 圖。Fusion 失敗 = 其中一個結果 erasure；光子遺失 = 兩個結果都 erasure；Pauli 錯誤 = 結果翻轉。Code distance d = 3（主要）與 d = 5（用於確認趨勢）。

**[EN]** Fusion-based surface code (Bartolucci et al., Nat. Commun. 14, 912 (2023)): 6-ring resource states on a cubic lattice (foliated / RHG-type 3D cluster); each fusion measures two stabilizer elements (XX and ZZ) contributing to the primal and dual syndrome graphs. Fusion failure = one outcome erased; photon loss = both outcomes erased; Pauli error = outcome flipped. Code distance d = 3 (primary) and d = 5 (to confirm the trend).

**[中]** 重要的現實限制（P8）：未編碼的 boosted fusion 失敗率 25 % 遠高於 6-ring 網路的 erasure 閾值（約 10–12 %，`[verify]`）。因此 QEC 模式 MUST 支援「編碼 fusion」：每個資源態 qubit 以 (2,2) Shor 碼（4 光子）編碼，編碼 fusion 由 4 個物理 fusion 組成，其等效 erasure/錯誤率由物理 fusion instrument 組合推導（§9.4 `encoded_fusion_22`）。若以文獻參數仍高於閾值，系統須如實回報。`resource="rhg"` 以立方晶格的鍵滲流閾值判定：edge erasure 24.9 %（Barrett & Stace 2010）。

**[EN]** An important real-world limit (P8): unencoded boosted fusion fails 25 % of the time, far above the 6-ring network's erasure threshold (~10–12 %, `[verify]`). QEC mode MUST therefore support encoded fusion: each resource-state qubit is encoded in a (2,2) Shor code (4 photons); an encoded fusion consists of 4 physical fusions, and its effective erasure/error rates are derived by composing physical fusion instruments (§9.4 `encoded_fusion_22`). If literature parameters are still above threshold, the system MUST report so. `resource="rhg"` is judged against the bond-percolation threshold of the cubic lattice, 24.9 % edge erasure (Barrett & Stace 2010).

### 14.2 物理 → syndrome 圖錯誤模型 · Physics → Syndrome-Graph Error Model

```
For each fusion f with derived instrument I_f (from §9):
  p_erase_primal(f), p_erase_dual(f), p_flip_primal(f), p_flip_dual(f), correlation c(f)
  = twirl_to_syndrome_model(I_f, resource-state preparation errors, delay-line loss of both photons)
Delay-line loss uses the scheduled delay of each photon, which depends on decoder latency (§14.6).
```

```python
@dataclass(frozen=True)
class SyndromeGraph:
    n_nodes: int; edges: np.ndarray            # int64[E, 2]; boundary node = n_nodes
    edge_fusion: np.ndarray                    # int64[E] fusion id per edge
    logical_cut: np.ndarray                    # bool[E] edges crossing the logical membrane
@dataclass(frozen=True)
class EdgeErrorModel:
    p_erase: np.ndarray; p_flip: np.ndarray    # float64[E] marginal probabilities
    correlated_groups: tuple["CorrelatedErrorGroup", ...]   # §7.16: shared-cause events (e.g. one photon lost
                                                            # erases several edges; common drift flips a region)
    trace: tuple[ApproximationStep, ...]       # §9.5
@dataclass(frozen=True)
class CorrelatedErrorGroup:
    edges: np.ndarray                          # int64[k]
    p_event: float                             # probability the shared cause fires in a shot
    effect: Literal["erase", "flip", "erase_or_flip"]
    cause: str                                 # e.g. "photon_loss:ring6#17.q3", "env:chip_temp"
def build_fbqc_lattice(d: int, rounds: int, resource: Literal["ring6", "ring6_encoded22"]) -> FBQCLattice: ...
def syndrome_error_model(lattice: FBQCLattice, fusion_instr: Instrument, prep: PreparationInstrument,
                         photon_delays_s: np.ndarray, fiber_loss_per_m: float) -> tuple[EdgeErrorModel, EdgeErrorModel]: ...
```

**[中]** 相關錯誤：同一個光子的遺失會同時抹除數個 syndrome 邊；共同環境漂移會讓一整區的翻轉機率同時上升。這些 MUST 以 `CorrelatedErrorGroup` 表示，frame 模擬器按群組抽樣，而不是把邊視為獨立；邊際機率 `p_erase`/`p_flip` 只用於解碼器權重。MUST 測試：相關模型下的邊錯誤共變異數與直接 T1 抽樣一致。

**[EN]** Correlated errors: losing one photon erases several syndrome edges at once; a common environmental drift raises flip probabilities over a whole region. These MUST be represented as `CorrelatedErrorGroup`s and sampled per group by the frame simulator instead of treating edges as independent; marginals `p_erase`/`p_flip` are used only for decoder weights. MUST test: edge-error covariances under the correlated model match direct T1 sampling.

### 14.3 電路層交叉驗證 · Circuit-Level Cross-Check

**[中]** 對 d = 2、3 小晶格，以 T2 tableau 完整模擬 6-ring 資源態製備 + fusion（Pauli + erasure 注入），其邏輯錯誤率與 syndrome 圖模型在 3σ 內一致（MUST 測試）。

**[EN]** For small lattices (d = 2, 3), fully simulate 6-ring preparation + fusions with the T2 tableau (Pauli + erasure injection); logical error rates MUST agree with the syndrome-graph model within 3σ (MUST test).

### 14.4 解碼器 · Decoders

```python
class Decoder(ABC):
    def decode(self, graph: SyndromeGraph, syndrome: np.ndarray, erased: np.ndarray) -> np.ndarray: ...   # correction bool[E]
    def decode_shots(self, graph: SyndromeGraph, syndromes: np.ndarray, erased: np.ndarray, shots: int,    # uint64[·, ceil(shots/64)]
                     weights=None, cuts=None) -> tuple[np.ndarray, BatchStats]: ...                        # parity bool[shots, cuts]
    def hardware_latency_model(self) -> DecoderLatencyModel: ...
class UnionFindDecoder(Decoder): ...          # Delfosse & Nickerson 2021; erasure-first peeling (Delfosse & Zémor 2020)
class MWPMDecoder(Decoder): ...               # PyMatching on the syndrome graph (§23.6); erased edges weight 0
class LookupDecoder(Decoder): ...             # exact lookup for d=2 tests only
```

**[中]** MUST 測試：(1) 純 erasure 下 peeling 解碼器在 erasure 數 < d 時永不失敗；(2) UF 與 MWPM 在小錯誤率時邏輯錯誤率相近（比值 0.5–2）；(3) MWPM 的總權重與 Fusion Blossom（選配參考）一致，差 ≤ 1e-12；(4) 單一錯誤必被修正。

**[中]** MWPM 由 PyMatching（Apache-2.0）求解。它的匹配圖是固定的，所以每條邊 u–v（權重 w）的中間放一個節點 x，兩段各重 w/2；被抹除的邊讓 x 成為 defect 並翻轉 u 的 syndrome，用或不用這條邊的花費因此相同，等於權重 0，而同一張圖適用於所有 shot。Fusion Blossom（MIT）只作為交叉驗證。`UnionFindDecoder` MUST 維持真正的 union-find 演算法，不得改由 MWPM 代算：它的延遲模型是 union-find 的 FPGA 時序，配上 MWPM 的錯誤率會描述一台不存在的機器（P2、P8）。軟體解碼時間 MUST NOT 當成硬體延遲（§14.6）。總權重相同的多組匹配都是正確答案，測試不得比對逐邊結果。`MWPMDecoder.decode_shots` 整批解碼：先解只靠抹除叢集就能修正的 shot，再解奇叢集能與相鄰者配對的 shot，其餘交給 PyMatching；每個 shot 的總權重 MUST 仍為最小，測試以整數規劃核對。

**[EN]** MUST test: (1) with pure erasure, peeling never fails when fewer than d erasures occur; (2) UF and MWPM logical error rates are similar at low error (ratio 0.5–2); (3) MWPM's total weight agrees with Fusion Blossom (optional reference) to ≤ 1e-12; (4) any single error is corrected.

**[EN]** PyMatching (Apache-2.0) solves the MWPM. Its matching graph is fixed, so a node x splits every edge u–v of weight w into two halves of weight w/2. An erased edge makes x a defect and toggles the syndrome of u: using the edge then costs the same as leaving it out, which is weight 0, and one graph serves every shot. Fusion Blossom (MIT) serves as the cross-check only. `UnionFindDecoder` MUST stay a real union-find decoder and never delegate to MWPM: its latency model is the FPGA timing of union-find, and pairing that with MWPM's error rate would describe a machine that does not exist (P2, P8). Software decoding time MUST NOT be used as hardware latency (§14.6). Several matchings of equal total weight are all correct, so tests must not compare them edge by edge. `MWPMDecoder.decode_shots` decodes whole batches: first the shots that the erased clusters alone can correct, then those whose odd clusters pair up with neighbours, and PyMatching takes the rest. Every shot MUST still get a correction of minimum total weight, which tests check by integer programming.

### 14.5 實驗 · Experiments

```python
def memory_experiment(device: RealizedDevice, d: int, rounds: int, shots: int, decoder: Decoder,
                      sweep: Mapping[str, Sequence[float]] | None = None) -> QECResult: ...
class QECResult:
    p_logical: Estimate; p_logical_per_round: Estimate
    physical_summary: Mapping[str, float]       # mean p_erase, p_flip, photon loss, ...
    decoder_latency: LatencyStats; backlog_ok: bool
    threshold_estimate: Estimate | None         # from d=3 vs d=5 crossing when one parameter is swept
    threshold_estimates: Mapping[str, Estimate | None]   # the same per swept parameter
    warnings: tuple[str, ...]                   # QEC-W001, assembly not simulated (§15), …
```

### 14.6 解碼延遲與 feed-forward · Decoder Latency and Feed-Forward

**[中]** 真實機器在每一層 fusion 結果出來後，必須在下一個邏輯相關的適應性量測之前完成解碼（至少是 Pauli frame 更新）。模型：

**[EN]** A real machine must finish decoding (at least the Pauli-frame update) after each fusion layer before the next logically dependent adaptive measurement. Model:

```
t_decode(layer) = t_fixed + n_cycles(syndrome) / f_clk_decoder
n_cycles (UF on FPGA)   = c0 + c1 · (number of growth steps) + c2 · (cluster count)      [parameters, verify vs Liyanage 2023]
t_ff = t_detector_readout + t_tagger + t_decode + t_dac + t_eo
Required photon buffering for dependent photons: Δt = t_ff − (natural schedule slack)
Extra loss: η_buffer = 10^(−α_fiber · c · Δt / (n_g · 10))      → fed back into the syndrome error model
Backlog check (Terhal 2015): mean decoder throughput ≥ syndrome generation rate, else QECResult.backlog_ok = False
```

**[中]** 系統另記錄軟體實際解碼時間（wall-clock），但只作資訊；決定物理效應的是 FPGA 時序模型。MUST 測試：把 `f_clk_decoder` 降低 10 倍時，延遲線損耗增加、邏輯錯誤率上升（單調性測試）。

**[EN]** The software's actual decode wall-clock is also recorded, for information only; the physical effect is governed by the FPGA timing model. MUST test: reducing `f_clk_decoder` by 10× increases delay-line loss and raises the logical error rate (monotonicity test).

---

## 15. 邏輯層 · Logical Layer (`qcsope.logical`)

**[中]** 有 QEC 的演算法在 T3 執行。邏輯操作與其錯誤模型：

**[EN]** Algorithms with QEC run on T3. Logical operations and their error models:

| 邏輯操作 Logical op | 實作方式 Implementation | 錯誤率來源 Error-rate source |
|---|---|---|
| Idle / memory per logical cycle | d 層 fusion · d fusion layers | §14 memory experiment `p_logical_per_round` × d |
| Logical H, S | 晶格變形 / 量測基底改變（FBQC 中為 fusion 圖樣改變）· lattice deformation / measurement-basis change | T2 模擬該圖樣 · T2 simulation of that pattern |
| Logical CNOT | Lattice surgery（2d 層）| T2 模擬 lattice surgery · T2 simulation of lattice surgery |
| Logical T | Magic-state 注入（ρ_inj 由物理 `dr_rotate` / 資源態誤差導出）+ 可選 15-to-1 蒸餾 · magic-state injection (+ optional 15-to-1 distillation) | p_inj from §9；蒸餾公式 35 p³ · distillation 35 p³ |
| Logical measure | 橫向量測 + 解碼 · transversal measurement + decoding | T2 |

```python
@dataclass(frozen=True)
class LogicalErrorModel:
    per_op: Mapping[str, PauliChannel]          # "idle", "h", "s", "cnot", "t", "measure"
    distillation: Literal["none", "15to1"]
    time_per_op_s: Mapping[str, float]
    derived_from: tuple[str, ...]               # run-bundle ids of the QEC experiments used
    def total_resources(self, circuit: LogicalIR) -> HardwareResourceReport: ...
def build_logical_error_model(device: RealizedDevice, d: int, decoder: Decoder, shots: int) -> LogicalErrorModel: ...
```

**[中]** 若 `LogicalErrorModel` 是由高於閾值的參數得到，`Result.manifest.warnings` MUST 包含 `QEC-W001: above threshold`。

**[EN]** If the `LogicalErrorModel` was derived from above-threshold parameters, `Result.manifest.warnings` MUST include `QEC-W001: above threshold`.

**[中]** 資源數包含由 GHZ-3 態組裝資源態的部分（每次 GHZ-3 嘗試用 6 個光子，每個 type-II 組裝 fusion 計一次）。組裝 fusion 的失敗、損耗與翻轉沒有模擬；報告、manifest 與 trace MUST 說明這一點。

**[EN]** Resource counts include the assembly of the resource states from GHZ-3 states (each GHZ-3 attempt takes 6 photons, each type-II assembly fusion counts once). Failure, loss and flips of the assembly fusions are not simulated; the report, the manifest and the trace MUST say so.

---

## 16. 演算法 · Algorithms (`qcsope.algorithms`)

### 16.1 Grover

```python
def grover_circuit(n_qubits: Literal[2, 3], marked: int, iterations: int | None = None) -> QuantumCircuit: ...
```

**[中]** Oracle 為相位 oracle（多控制 Z，n = 3 時使用 CCZ 分解），diffuser 為標準 H–X–(C^{n−1}Z)–X–H。預設迭代數 ⌊π/4·√N⌋：n = 2 → 1 次（理想成功率 1.0）；n = 3 → 2 次（理想成功率 sin²(5θ) = 0.9453，sin θ = 1/√8）。

**[EN]** Oracle is a phase oracle (multi-controlled Z; CCZ decomposition for n = 3); diffuser is the standard H–X–(C^{n−1}Z)–X–H. Default iterations ⌊π/4·√N⌋: n = 2 → 1 (ideal success 1.0); n = 3 → 2 (ideal success sin²(5θ) = 0.9453 with sin θ = 1/√8).

### 16.2 Shor 分解 15 · Shor Factoring 15

```python
def shor_circuit(N: int = 15, a: int = 7, variant: Literal["iterative", "textbook", "compiled"] = "iterative",
                 n_count: int = 3) -> QuantumCircuit: ...
def shor_postprocess(measured: Sequence[int], n_count: int, N: int, a: int) -> ShorOutcome: ...   # continued fractions
def shor_factor(backend: QuantumBackend, N: int = 15, a: int | None = None, max_runs: int = 20, shots_per_run: int = 1
                ) -> FactorReport: ...
```

**[中]** 三種變體：
- `textbook`：3 個計數 qubit + 4 個工作 qubit（共 7 個），受控模乘 C-U^{2^k}，其中 U|y⟩ = |a·y mod 15⟩。受控模乘電路由「可逆合成」產生：先以古典方式計算排列 y ↦ a^{2^k}·y mod N（只需要 a、N，不需要知道週期 r），再用 transformation-based synthesis（Miller, Maslov & Dueck, DAC 2003）合成為 X/CX/CCX 網路，加上控制後成為 CCX/CCCX 網路並分解為 Clifford + T。
- `iterative`（預設，較貼近光量子硬體）：Kitaev 迭代相位估計，只用 1 個控制 qubit（每輪換新光子）+ 4 個工作 qubit，各輪之間以量測結果做古典相位修正 feed-forward（半古典 QFT，Griffiths & Niu 1996；光子實驗參考 Martín-López et al., Nat. Photon. 6, 773 (2012)）。
- `compiled`：利用已知週期簡化的電路，只作對照，結果 MUST 標示 `compiled_with_known_answer = True`（Smolin, Smith & Vargo, Nature 499, 163 (2013)）。

**[EN]** Three variants:
- `textbook`: 3 counting + 4 work qubits (7 total), controlled modular multiplication C-U^{2^k} with U|y⟩ = |a·y mod 15⟩. Circuits come from reversible synthesis: classically compute the permutation y ↦ a^{2^k}·y mod N (needs only a and N, not the period r), synthesize with transformation-based synthesis (Miller, Maslov & Dueck, DAC 2003) into X/CX/CCX, add the control to get CCX/CCCX, then decompose into Clifford + T.
- `iterative` (default, closer to photonic hardware): Kitaev iterative phase estimation with a single control qubit (a fresh photon each round) + 4 work qubits, with classical phase-correction feed-forward between rounds (semiclassical QFT, Griffiths & Niu 1996; photonic precedent Martín-López et al., Nat. Photon. 6, 773 (2012)).
- `compiled`: circuit simplified using the known period, comparison only; results MUST be labelled `compiled_with_known_answer = True` (Smolin, Smith & Vargo, Nature 499, 163 (2013)).

**[中]** 理想基準（a = 7，r = 4，n_count = 3）：計數結果 x ∈ {0, 2, 4, 6} 各 1/4；x ∈ {2, 6} 得到 r = 4，故每個 shot 的理想成功率 P(r 正確) = 0.5；gcd(7² ± 1, 15) = {3, 5}。支援的 a：{2, 4, 7, 8, 11, 13}（與 15 互質且非平凡）。

**[EN]** Ideal baseline (a = 7, r = 4, n_count = 3): counting outcomes x ∈ {0, 2, 4, 6} with 1/4 each; x ∈ {2, 6} give r = 4, so the ideal per-shot success P(correct r) = 0.5; gcd(7² ± 1, 15) = {3, 5}. Supported a: {2, 4, 7, 8, 11, 13}.

**[中]** 兩種執行方式（D9）：
- 無 QEC：`VirtualBackend(tier="T1")`，完整物理雜訊，回報 accepted_fraction、P(r 正確 | accepted)、及與理想的 TVD。
- 有 QEC：`VirtualBackend(tier="T3", qec=QECOptions(d=3))`，使用 §15 的邏輯錯誤模型，回報同樣指標與硬體資源估計（光子數、光源數、執行時間）。

**[EN]** Two execution modes (D9):
- Without QEC: `VirtualBackend(tier="T1")`, full physical noise; report accepted_fraction, P(correct r | accepted), and TVD to ideal.
- With QEC: `VirtualBackend(tier="T3", qec=QECOptions(d=3))`, using §15's logical error model; report the same metrics plus hardware resource estimates (photons, sources, wall-clock machine time).

---

## 17. Noise Budget 與敏感度分析 · Noise Budget and Sensitivity (`qcsope.analysis`)

**[中]** 使用者不應只看到「成功率 62 %」，而應看到誤差來源。三種方法：

**[EN]** Users should not see only "62 % success" but where the error comes from. Three methods:

| 方法 Method | 定義 Definition | 成本 Cost |
|---|---|---|
| `ablation` | 對每個誤差群組 g，把 g 設為理想（其他不變）重新模擬：Δ_g = metric(g ideal) − metric(full) · set group g ideal, keep others | (G+1) 次模擬 · runs |
| `inclusion` | 從全理想出發，只開啟 g：Δ_g = metric(ideal) − metric(only g) · start ideal, enable only g | (G+1) |
| `sensitivity` | 局部導數 ∂metric/∂ln(param) 以中央差分 · local derivative by central differences | 2P |
| `shapley`（選配 optional）| Monte Carlo Shapley 值，加總等於總誤差 · sums exactly to total error | ~G·k |

**[中]** 誤差群組（預設）：`source_efficiency`、`source_multiphoton`、`distinguishability`、`waveguide_loss`、`coupler_error`、`phase_error`、`switch_loss`、`delay_loss`、`detector_efficiency`、`dark_counts`、`jitter_and_deadtime`、`fusion_failure`（固有）、`environment_drift`。儀表板以瀑布圖顯示，並 MUST 附註「各項不可直接相加為 fidelity 分解（Shapley 除外）」。

**[EN]** Default error groups: `source_efficiency`, `source_multiphoton`, `distinguishability`, `waveguide_loss`, `coupler_error`, `phase_error`, `switch_loss`, `delay_loss`, `detector_efficiency`, `dark_counts`, `jitter_and_deadtime`, `fusion_failure` (intrinsic), `environment_drift`. The dashboard shows a waterfall and MUST note "contributions do not add up to a fidelity decomposition (except Shapley)".

```python
@dataclass(frozen=True)
class NoiseBudget:
    metric: str; total: Estimate; ideal: Estimate
    contributions: Mapping[str, Estimate]; method: str
    what_if: Mapping[str, Estimate]          # e.g. "detector_efficiency→0.99": metric
def noise_budget(backend: VirtualBackend, circuit: QuantumCircuit, metric: Callable[[Result], float],
                 method: str = "ablation", shots: int = 10_000, groups: Sequence[str] | None = None) -> NoiseBudget: ...
```

**[中]** MUST 測試：所有群組設為理想時 metric = 理想值（統計容差內）；把某群組參數變差時，該群組貢獻單調增加。

**[EN]** MUST test: with all groups ideal, metric = ideal value (within statistical tolerance); degrading a group's parameter increases that group's contribution monotonically.

---

## 18. 故障注入與實驗模式 · Fault Injection and Experiment Mode (`qcsope.experiment`)

**[中]** `inject` 修改的是元件的物理參數或故障模型，絕不直接改動輸出結果。

**[EN]** `inject` modifies component physical parameters or fault models, never the output directly.

**[中]** 注入契約：`Experiment` 透過 `RealizedDevice.with_injections(params, environment)` 建立帶 `experiment` 層（§6.3）的新實體，原實體不變；`without_injections()` 移除全部注入。注入只存在於記憶體，MUST NOT 寫入 QHDL 檔案。`qcsope.experiment` 的程式 MUST NOT 寫入 `Result` 的計數或機率欄位（以 AST 測試檢查）。除 `tests/experiment/` 與 `tests/dashboard/` 外，任何測試 MUST NOT 呼叫 `with_injections()`（CI 靜態稽核）。每個結果的 manifest 記錄注入：

**[EN]** Injection contract: `Experiment` builds a new instance carrying the `experiment` layer (§6.3) through `RealizedDevice.with_injections(params, environment)`, leaving the original unchanged; `without_injections()` drops every injection. Injections live in memory only and MUST NOT be written to QHDL files. Code in `qcsope.experiment` MUST NOT write `Result` count or probability fields (checked by an AST test). Apart from `tests/experiment/` and `tests/dashboard/`, no test may call `with_injections()` (static CI audit). Each result's manifest records the injections:

```json
"device": {"injections": {"params": {"<component>.<param>": <SI value>}, "environment": {"<key>": <SI value>}}},
"experiment": {"injections": [{"component": "...", "effect": "...", "value": 0.0, "mode": "set|add|scale"}],
               "param_changes": [{"path": "...", "before": 0.0, "after": 0.0, "unit": "..."}],
               "base_realized_hash": "sha256:…"}
```

```python
class Experiment:
    def set_temperature(self, kelvin: float, where: Literal["room", "chip", "cryo_epsilon"] = "room") -> "Experiment": ...
    def inject(self, component: str, effect: str, value: float, unit: str | None = None,
               mode: Literal["set", "add", "scale"] = "add") -> "Experiment": ...
    def sweep(self, component: str, effect: str, values: Sequence[float]) -> "Experiment": ...
    def run(self, circuit: QuantumCircuit, shots: int) -> Result | SweepResult: ...
    def reset(self) -> None: ...
```

| 效果 Effect | 對應物理參數 Physical parameter affected |
|---|---|
| `angular_misalignment` | 波片/旋轉台 θ offset · waveplate θ offset |
| `phase_drift` | 熱光相移器 Δφ（等效 ΔT）· thermo-optic Δφ via ΔT |
| `coupler_split_error` | 定向耦合器 gap · coupler gap |
| `waveguide_loss` | α (dB/cm) |
| `absorption` | 材料吸收係數 · material absorption coefficient |
| `source_efficiency` | η_fiber / β |
| `source_g2` | 脈寬（L2）或 g2（L1）· pulse width (L2) or g2 (L1) |
| `source_dephasing` | γ* |
| `spectral_mismatch` | 量子點中心頻率差 · QD centre-frequency offset |
| `photon_bandwidth` | 波包頻寬 · wavepacket bandwidth |
| `timing_offset` | 光子到達時間差 · photon arrival-time offset |
| `detector_efficiency`, `dark_count`, `dead_time`, `jitter` | §7.12 對應參數 · corresponding §7.12 parameters |
| `switch_extinction` | EO 開關耦合器失衡 · EO-switch coupler imbalance |
| `delay_line_loss` | 光纖 α · fiber α |
| `decoder_latency` | 解碼器 f_clk / c 係數 · decoder f_clk / cycle coefficients |
| `vibration_amplitude` | 環境振動 rms · environment vibration rms |

**[中]** 在元件所用的精度層級沒有作用的注入 MUST 以 EXP-E001 拒絕，不得默默無效；被校正值或 S 參數檔（§7.18）取代的參數為 EXP-E004。溫度設定先於其他注入套用，因此呼叫順序不影響結果。

**[EN]** An injection that has no effect at the fidelity level of the component MUST be refused with EXP-E001, never silently ignored; a parameter that a calibrated value or an S-parameter file (§7.18) replaces is EXP-E004. Temperature steps are applied before all other injections, so the order of the calls does not matter.

**[中]** 預設實驗（草稿 E1–E6）以 `qcsope.experiment.presets` 提供，每個都有自動測試驗證趨勢方向。全部預設實驗 E1–E8 MUST 經由 `Experiment` → `VirtualBackend` → 模擬引擎（T0/T1/T2/T3）計算指標，不得以手寫公式或繞過引擎的捷徑得出（AST 與執行期測試檢查）。兩種情形明列：(1) 校正台上的量測（HOM，E6/E7）以 `VirtualBackend` 執行其 PIR；記憶實驗（E8）在 T2 上執行，輸入為 `VirtualBackend` 的模組 instrument；(2) 元件模型的性質（E7 的 M）不是引擎輸出，MUST 列於 `PresetResult.model_properties` 並在儀表板標明。趨勢判定需要至少 1e-4 的相對變化；抽樣得到的指標另需 3 倍合併標準誤：

**[EN]** Preset experiments (draft E1–E6) are in `qcsope.experiment.presets`, each with an automated test of the trend direction. Every preset E1–E8 MUST compute its metric through `Experiment` → `VirtualBackend` → the simulation engines (T0/T1/T2/T3), never through hand-written formulas or shortcuts that bypass the engines (AST and runtime tests). Two cases are stated: (1) a measurement on the calibration bench (HOM, E6/E7) runs its PIR on `VirtualBackend`, and the memory experiment (E8) runs on T2 with the module instruments of `VirtualBackend`; (2) a metric that is a property of a component model and no engine output (the M of E7) MUST be listed in `PresetResult.model_properties` and labelled in the dashboard. A trend requires a relative change of at least 1e-4 and, for sampled metrics, 3 combined standard errors:

| ID | 修改 Change | 指標 Metric | 預期趨勢 Expected trend |
|---|---|---|---|
| E1 | 晶片溫度偏離 TEC 設定 · chip temperature off TEC set-point | MZI 相位誤差、門保真度 · phase error, gate fidelity | 偏離越大保真度越低 · fidelity falls |
| E2 | 波片角度誤差 · waveplate angle error | 單 qubit 過程保真度 · process fidelity | ≈ 1 − c·δθ²（小角度）|
| E3 | 材料吸收 · absorption | 光子存活率 · survival | 指數下降 · exponential decay |
| E4 | 光子頻寬 · photon bandwidth | 偏振相干 \|ρ_HV\| · polarization coherence | 下降 · decreases |
| E5 | 暗計數 · dark counts | 量測錯誤率 · readout error | 線性上升（低值）· linear rise |
| E6 | 兩光子時間差 · two-photon delay | HOM 可見度 · visibility | 依波包重疊下降（Lorentzian 波包為雙邊指數）· follows wavepacket overlap |
| E7 | 低溫 ε · cryo ε | M、HOM、Grover 成功率 · M, HOM, Grover success | 下降 · decreases |
| E8 | 解碼延遲 · decoder latency | 邏輯錯誤率 · logical error | 上升 · increases |

---

## 19. 使用者 API 與 CLI · User API and CLI

### 19.1 Python API

```python
import qcsope as qs
from qcsope.compiler import CompileOptions, QECOptions

dev = qs.load_device("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026")
backend = qs.VirtualBackend(dev, seed=42)

qc = qs.QuantumCircuit(2, name="bell")
qc.h(0).cx(0, 1).measure_all()                    # fluent API; each method returns the circuit

prog = backend.compile(qc, CompileOptions(min_success_probability=1e-5))   # inspect every IR
res = backend.run(prog, shots=20_000).result()
print(res.accepted_fraction)                      # 1.04e-05  (predicted success per shot)
print(res.counts)                                 # {'00': 9677, '01': 290, '10': 305, '11': 9728}  (accepted branch)
print(res.fidelity_to({"00": 0.5, "11": 0.5}))    # Estimate(value=0.970, low=0.968, high=0.973, ...)
res.noise_budget().show()                         # opens the dashboard page for this result
res.save("runs/bell_001")

prog.pattern.draw()                               # MBQC graph
prog.physical_ir.to_json("bell.pir.json")

exp = backend.experiment().inject("fz_d1a", "dark_count", 1000, "Hz")
exp.run(prog, shots=10_000)

shor = qs.algorithms.shor_factor(backend, N=15, a=7, options=CompileOptions(qec=QECOptions(d=3)))
print(shor.factors, shor.p_success_per_shot)      # (3, 5) 0.5  (the second run found the factors)
```

**[中]** 範例使用 FBQC 裝置 `p2_fbqc_small`（`p1_small` 只有一個 qubit、沒有 `fbqc:` 區塊，無法執行雙 qubit 電路）。在 `literature_2026` 下，自動多工能達到的最高預估成功率約 4×10⁻⁵，低於預設門檻 0.5（§10.5），因此範例明確以 `min_success_probability` 降低門檻；結果的 `accepted_fraction` 誠實回報每 shot 的成功率，`counts` 描述被接受的分支。Shor 以 `CompileOptions.qec` 走邏輯層路徑（T3，§15），物理層直接執行的預估成功率實際上為零（遠低於 10⁻¹⁰⁰）；`p_success_per_shot` 是「找到因數之前各次執行」的經驗比例（`shots_per_run=1`），第一次就成功時為 1.0，第二次才成功時為 0.5，是雜訊很大的估計。註解中的數值是以此程式（seed 42）實際執行的輸出。

**[EN]** The example uses the FBQC device `p2_fbqc_small` (`p1_small` has one qubit and no `fbqc:` block, so it cannot run a two-qubit circuit). Under `literature_2026` the best predicted success that automatic multiplexing reaches is about 4×10⁻⁵, below the default target of 0.5 (§10.5), so the example lowers the target explicitly with `min_success_probability`; the result's `accepted_fraction` reports the honest per-shot success and `counts` describe the accepted branch. Shor goes through the logical route (T3, §15) via `CompileOptions.qec`; run directly at the physical layer its predicted success is zero for all practical purposes (far below 10⁻¹⁰⁰). `p_success_per_shot` is the empirical fraction over the runs up to the first success (`shots_per_run=1`), so it is 1.0 when the first run succeeds and 0.5 when the second does: a very noisy estimate. The numbers in the comments are the real output of this program (seed 42).

**[中]** 直觀性要求：(1) 最常見的工作流程 ≤ 5 行；(2) 所有錯誤訊息中英並列並附錯誤碼與修正建議；(3) `QuantumCircuit` 方法名稱與 Qiskit 慣例一致（h、cx、measure_all），降低學習成本，但不依賴 Qiskit。

**[EN]** Intuitiveness requirements: (1) the most common workflow fits in ≤ 5 lines; (2) every error message is bilingual with an error code and a fix hint; (3) `QuantumCircuit` method names follow Qiskit conventions (h, cx, measure_all) to lower the learning curve, without depending on Qiskit.

**[中]** 命令列用法錯誤（路徑、選項語法）指出選項與應給的值，§27.B 有適用的代碼時使用它。以純文字傳遞的警告（編譯診斷、manifest）寫成 `代碼: 中文 / English (修正建議 Hint: 中文 / English)`。

**[EN]** Command-line usage errors (paths, option syntax) name the option and what to give, and use a §27.B code where one fits. Warnings handed on as text (compiler diagnostics, manifest) read `code: zh / en (修正建議 Hint: zh / en)`.

### 19.2 OpenQASM 3（選配 optional）

**[中]** `qs.from_qasm3(text)` 支援子集：`qubit`、`bit`、標準閘庫（stdgates.inc）、`measure`、`reset`、`if`／`else`、自訂 `gate`、`for` 與 `const`（`int`、`uint`、`float`）。其餘語法拋出 `QASMUnsupported`（CIRC-E002）並附行號。AST 來自官方 `openqasm3` 解析器（§23.6），用到時才載入，不使用 `eval`。展開 MUST 有上限（10⁶ 步、巢狀 64 層）；除以零、非有限角度、OpenQASM 3 中除不盡的整數除法（`1/2` 依標準為 0）與未宣告就使用的暫存器 MUST 拒絕。

**[EN]** `qs.from_qasm3(text)` supports a subset: `qubit`, `bit`, stdgates.inc, `measure`, `reset`, `if` / `else`, user-defined `gate`, `for` and `const` (`int`, `uint`, `float`). Anything else raises `QASMUnsupported` (CIRC-E002) with the line number. The AST comes from the official `openqasm3` parser (§23.6), which is loaded on first use; `eval` is not used. Expansion MUST be limited (10⁶ steps, 64 levels of nesting); division by zero, non-finite angles, inexact integer division in OpenQASM 3 (`1/2` is 0 by the standard) and registers used before their declaration MUST be refused.

### 19.3 CLI

```
qcsope validate <file.qhdl.yaml>                       # QHDL diagnostics
qcsope compile  <circuit.py|.qasm> --device D --out prog.pir.json
qcsope run      <circuit.py|.qasm> --device D --shots N --preset P --tier auto --seed S --out runs/X
qcsope resume   runs/X
qcsope qec      --device D --d 3 --rounds 3 --shots 1e6 --decoder uf --out runs/qec_d3
                [--curve [x,…]] [--curve-shots N]      # p_L against p at d = 3 and 5
qcsope budget   runs/X --method ablation
qcsope dashboard [--port 8765] [--runs runs/]           # opens http://127.0.0.1:8765
qcsope calibrate --device D [--dry-run] [--save-data DIR] --routines all   # on the data pack's instruments (§12.6.7)
qcsope calibrate --device D --mocklab --routines all
qcsope data     list|status|use|check|verify|init [name]   # data packs (§12.6.7)
qcsope parts|bom|suggest|assemble …                    # §12.6.2, §12.6.8
qcsope layout   export|check --device D --gds F [--engine gdstk|gdsfactory]   # §12.6.3
qcsope lab      check|drivers                          # §12.6.4
qcsope twin     fit --device D --data DIR --out DIR    # §12.6.5
qcsope loop     run|status|rollback --device D         # §12.6.6
qcsope bench                                           # performance benchmarks (§24.6)
```

**[中]** `run`、`resume` 與 `qec` 印出接受率（或 p_L）與 manifest 的警告，逐項紀錄（`[verify]`、`[calibration]`、`[override]`）除外。

**[EN]** `run`, `resume` and `qec` print the accepted fraction (or p_L) and the manifest's warnings except the per-item records (`[verify]`, `[calibration]`, `[override]`).

---

## 20. 儀表板與視覺化 · Dashboard and Visualization (`qcsope.dashboard`, `web/`)

### 20.1 技術選擇 · Technology Choice

**[中]** 評估 Unity、Unreal、Godot 與網頁 3D 後，選擇「本機網頁」：Python 端以 FastAPI + Uvicorn 提供 JSON API 與靜態檔；前端為不需建置步驟的原生 ES modules，使用 Three.js（3D 光路）與 Plotly.js（圖表），版本固定並隨套件附帶（vendored），可離線使用。理由：(1) 只需瀏覽器，Windows 上 Edge/Chrome 皆可；(2) WebGL 在入門級 NVIDIA GPU 上綽綽有餘；(3) 無需另外安裝遊戲引擎，CI 可做 headless 測試（Playwright）；(4) 與 Python 資料格式直接相容。

**[EN]** After evaluating Unity, Unreal, Godot and web 3D, the choice is a local web app: FastAPI + Uvicorn serve a JSON API and static files; the front end is build-free native ES modules using Three.js (3D optical layout) and Plotly.js (charts), with pinned, vendored versions so it works offline. Reasons: (1) only a browser is needed (Edge/Chrome on Windows); (2) WebGL is ample for an entry-level NVIDIA GPU; (3) no game-engine install, and CI can test headlessly (Playwright); (4) directly compatible with the Python data formats.

**[中]** 效能需求：在 GTX 1650 等級 GPU、1080p 下，3D 場景（≤ 2,000 元件、≤ 50,000 個光子事件以 instanced mesh 顯示）≥ 30 fps。

**[EN]** Performance requirement: on a GTX 1650-class GPU at 1080p, the 3D scene (≤ 2,000 components, ≤ 50,000 photon events as instanced meshes) runs at ≥ 30 fps.

### 20.2 頁面 · Pages

| 頁面 Page | 內容 Content |
|---|---|
| Device | QHDL 3D 佈局（晶片、光纖、低溫區）；點選元件顯示參數、精度層級、文獻 · 3D layout; click a component to see parameters, fidelity level, references |
| Run | 電路 → 圖樣 → fusion 網路 → PIR 的各層檢視；光子事件時間軸；偵測點擊 · per-IR views, photon-event timeline, detector clicks |
| Results | 計數直方圖 vs 理想；accepted / aborted / erased 比例；信賴區間 · counts vs ideal; shot classes; CIs；manifest 的警告（同 §19.3）· the manifest's warnings (as in §19.3) |
| Noise budget | 瀑布圖、what-if 滑桿（例如探測器效率 0.90→0.99）· waterfall, what-if sliders |
| Failure rates | 各基元成功率、fusion 失敗率、herald 機率、abort 率 · per-primitive success, fusion failure, herald probability, abort rate |
| Provenance | 選一個邏輯操作或 shot，展開 §9.5 trace：元件、效應、參數來源層、instrument、近似鏈與丟棄的資訊 · expand the §9.5 trace for a chosen op or shot |
| Twin | V1/V2/V3 狀態、零件綁定、BOM、校正歷史與過期警告 · twin level, part bindings, BOM, calibration history and staleness |
| QEC | syndrome 圖 3D、erasure 與錯誤、解碼器 cluster 動畫、p_L vs p 曲線（d=3、5）、解碼延遲分布 · syndrome graph, decoder clusters, p_L vs p, decoder latency；警告 · warnings |
| Experiments | 故障注入掃描結果；ε 旋鈕；溫度旋鈕 · fault-injection sweeps; ε knob; temperature knob |
| Calibration | MockLab 校正前後比較 · MockLab before/after calibration |
| Machine | 整機 3D（§12.6.8）、零件資料與組裝衝突 · the whole machine in 3D, part data and assembly conflicts |

```
REST API (all JSON):
GET  /api/runs                         → [{id, name, created, kind, status}]
GET  /api/runs/{id}/manifest           → RunManifest
GET  /api/runs/{id}/results            → results.json
GET  /api/runs/{id}/events?offset&limit→ paged EventBatch (columnar JSON)
GET  /api/runs/{id}/noise_budget       → NoiseBudget
GET  /api/devices/{hash}/layout        → {components:[{id,type,geometry,ports}], connections:[…]}
POST /api/experiments                  → start an experiment job (body: device, circuit, injections, shots)
GET  /api/devices/{hash}/twin?run={id}  → twin level, bindings, BOM, calibration history + the run's own calibration
GET  /api/jobs/{id}                    → {status, progress}   # progress 0 until the job ends, then 1
```

**[中]** MUST 測試：API 合約測試（pytest + httpx）；前端以 Playwright 進行 headless 煙霧測試（每頁載入無 console error、圖表數量正確）；伺服器只綁定 127.0.0.1。

**[EN]** MUST test: API contract tests (pytest + httpx); headless Playwright smoke tests for the front end (each page loads with no console errors, expected chart count); the server binds to 127.0.0.1 only.

---

## 21. 資料格式 · Data Formats

### 21.1 Run Bundle

```
runs/<id>/
├── manifest.json          # RunManifest (below)
├── device.qhdl.yaml       # exact device copy (after preset/overrides)
├── realized_device.json   # sampled fabrication instance
├── circuit.json           # LogicalIR
├── program.pir.json       # Physical IR
├── channels/              # extracted instruments (npz) + index.json
├── events/part-0000.npz   # EventBatch columns (compressed)
├── results.json           # counts, shot classes, estimates
├── noise_budget.json      # optional
├── qec/                   # optional: syndrome stats, decoder latency histograms
├── provenance.jsonl       # one ProvenanceTrace per logical op (§9.5)
├── progress.json          # resumable state
└── log.jsonl              # structured logs
```

```json
{
  "schema": "qcsope.run_manifest/0.1",
  "qcsope_version": "0.1.0", "git_commit": "…", "python": "3.12.x", "numpy": "2.x", "stim": "1.x", "platform": "win_amd64",
  "seed": 42, "seed_sequence_spawn_key": [], "device_hash": "sha256:…", "preset": "literature_2026",
  "tier": "T1", "abstraction_level": "physical", "fidelity_levels": {"mzi": "L2", "qd": "L1"},
  "twin_level": "V1", "source": "simulation", "independence_assumptions": [], "environment_assumptions": [], "model_validity_warnings": [],
  "compile_options": {}, "shots_requested": 20000, "shots_completed": 20000,
  "wall_time_s": 812.4, "simulated_machine_time_s": 2.5e-4,
  "warnings": [], "compiled_with_known_answer": false,
  "files": {"results.json": "<sha256>", "…": "…"}
}
```

**[中]** 規則：只用 JSON、YAML、NPZ（`allow_pickle=False`）；不得使用 pickle；所有 JSON 有 `schema` 欄位與版本；不相容變更 MUST 升版並提供遷移函式。真實或模擬實驗室的 manifest 另有 `lab`（儀器身分），有唯讀儀器時還有 `lab_readings`（§12.3）。`files` 記錄 QCSOPE 寫進資料夾的每個檔案與其 SHA-256。把另一次執行存進同一個資料夾時，只可刪除或取代有記錄且之後沒有改過的檔案；會被當成新執行文件的其他檔案、不屬於 QCSOPE 執行的 `manifest.json`，或尚未完成的可續跑工作，MUST 在寫入任何東西之前以 BACK-E003 拒絕。

**[EN]** Rules: only JSON, YAML and NPZ (`allow_pickle=False`); no pickle; every JSON has a versioned `schema` field; incompatible changes MUST bump the version and provide a migration function. The manifest of a lab, real or simulated, also holds `lab` (the identity of the instruments) and, with read-only instruments, `lab_readings` (§12.3). `files` records every file QCSOPE wrote into the folder, with its SHA-256. Saving another run into the folder MUST delete or replace only files on record and unchanged since; any other file that would pass for a document of the new run, a `manifest.json` that is not of a QCSOPE run, or a resumable job that has not finished MUST be refused with BACK-E003 before anything is written.

---

## 22. 文獻校準 · Calibration Against Literature (`data/literature/`, `tests/calibration/`)

**[中]** 每筆文獻數據存成 YAML：`{key, doi, quantity, value, uncertainty, conditions, verified: bool, verified_by, verified_on}`。校準測試以文獻報告的條件建立對應的模擬設定，要求模擬結果落在「文獻不確定度 ⊕ 模擬統計誤差」的 2σ 內，或在註明的容差內。`verified: false` 的數據只能產生警告測試（xfail），不得作為 CI 閘門。

**[EN]** Each literature datum is stored as YAML: `{key, doi, quantity, value, uncertainty, conditions, verified: bool, verified_by, verified_on}`. Calibration tests reproduce the reported conditions and require the simulated value within 2σ of "literature uncertainty ⊕ simulation statistical error", or within the stated tolerance. Data with `verified: false` may only drive warning tests (xfail), never CI gates.

| # | 觀測量 Observable | 文獻值 Literature value | 文獻 Reference | 容差 Tolerance | CP |
|---|---|---|---|---|---|
| C1 | HOM 可見度，同一量子點 · HOM visibility, same QD | 0.975 | Tomm et al., Nat. Nanotechnol. 16, 399 (2021) `[verify]` | ±0.01 | CP4–5 |
| C2 | g2(0) | 0.021 | 同上 same `[verify]` | ±0.005 | CP4 |
| C3 | 光纖端效率 · fiber-coupled efficiency | 0.57 | 同上 same `[verify]` | ±0.02 | CP4 |
| C4 | 不可區分性（高值範例）· indistinguishability (high-end) | 0.9956, g2 0.0028 | Somaschi et al., Nat. Photon. 10, 340 (2016) `[verify]` | ±0.003 | CP4 |
| C5 | 遠端量子點 HOM · remote-QD HOM | ≈ 0.93 | Zhai et al., Nat. Nanotechnol. 17, 829 (2022) `[verify]` | ±0.03 | CP5 |
| C6 | SNSPD 系統效率 · system efficiency | 0.98 @1550 nm | Reddy et al., Optica 7, 1649 (2020) `[verify]` | ±0.01 | CP4 |
| C7 | SNSPD 時間抖動 · jitter | < 3 ps | Korzh et al., Nat. Photon. 14, 250 (2020) `[verify]` | 模型可重現 · model reproduces | CP4 |
| C8 | Type-II fusion 成功率（理論）· success (theory) | 0.5 | Browne & Rudolph, PRL 95, 010501 (2005) | ±1e-9 (L0) | CP6 |
| C9 | Boosted fusion（理論）| 0.75 | Grice, PRA 84, 042331 (2011); Ewert & van Loock, PRL 113, 140403 (2014) | ±1e-9 (L0) | CP6 |
| C10 | Boosted Bell 量測（實驗，兩顆輔助單光子；理論 0.625）· experiment (two ancillary single photons; theory 0.625) | 0.579 ± 0.014 | Bayerbach et al., Sci. Adv. 9, eadf4080 (2023) | ±0.03 | CP6 |
| C11 | Heralded GHZ-3 理論機率 · theory herald probability | 1/32 | Varnava, Browne & Rudolph, PRL 100, 060502 (2008) `[verify]` | ±1e-9 (L0) | CP6 |
| C12 | Heralded GHZ-3 實驗保真度 · experimental fidelity | 依論文 · per paper | Chen et al. / Cao et al., PRL 132 (2024) `[verify]` | ±0.05 | CP6 |
| C13 | Postselected CZ 成功率 · success | 1/9 | Ralph et al., PRA 65, 062324 (2002); O'Brien et al., Nature 426, 264 (2003) | ±1e-9 (L0) | CP6 |
| C14 | 6-ring FBQC erasure 閾值 · erasure threshold | ≈ 12 % `[verify]` | Bartolucci et al., Nat. Commun. 14, 912 (2023) | ±1.5 % | CP11 |
| C15 | 表面碼 erasure 閾值（2D 鍵滲流）· surface-code erasure threshold | 0.5 | Stace, Barrett & Doherty, PRL 102, 200501 (2009) | ±0.02 | CP11 |
| C16 | 表面碼電路層閾值量級 · circuit-level threshold scale | ≈ 1 % | Fowler et al., PRA 86, 032324 (2012) | 量級 · order of magnitude | CP11 |
| C17 | Feed-forward 光子實驗延遲 · photonic feed-forward delays | 145 ± 3 ns（含各級拆解 · with per-stage breakdown） | Prevedel et al., Nature 445, 65 (2007) | 量級 · order | CP8 |

---

## 23. 專案結構與程式規範 · Repository Layout and Coding Standards

### 23.1 目錄 · Directory Tree

```
QCSOPE/
├── spec.md                      # this document
├── README.md  LICENSE  CHANGELOG.md  CONTRIBUTING.md
├── bug.md  bug-2.md  bug-3.md   # bug lists of the audits        defects/  # external compliance audits
├── pyproject.toml               # hatchling; extras (§23.2); import contracts (§23.4)
├── qcsope/
│   ├── __init__.py              # public API re-exports
│   ├── units.py  errors.py  jsontypes.py  resources.py   # resources.py: data files, also from a wheel
│   ├── rng.py                   # SeedSequence management
│   ├── frontend/                # circuit.py, ir.py (gate names only), conditions.py, prepare.py, qasm3.py
│   ├── gatedefs/                # IDEAL matrices — restricted imports (§23.4)
│   ├── hardware/                # qhdl_parser.py, schema/, registry/, model.py, device.py, overlays.py, binding.py, environment.py,
│   │                            #   s_parameters.py (§7.18)
│   ├── physics/
│   │   ├── materials/           # sellmeier.py, data/*.yaml
│   │   ├── em/                  # geometry.py, waveguide.py, slab.py, mode_solver_fd.py, coupler.py, s_parameters.py
│   │   ├── components/          # mzi.py, phase_shifter.py, eo.py, waveplate.py, pbs.py, fiber.py, free_space.py, demux.py, file_parts.py
│   │   ├── sources/             # qd.py, qd_master.py, spdc.py, spin_cluster.py, laser.py
│   │   ├── detectors/           # snspd.py, spad.py, threshold.py, dynamics.py
│   │   ├── environment.py  env_model.py  stages.py
│   │   └── electronics.py       # LatencyModel, FPGA, time tagger
│   ├── engines/                 # t0/, lindblad.py, t1/, t2/, t3/
│   ├── kernels/                 # pure kernels (§8.6) + registry.py (numpy | thewalrus | mojo)
│   ├── channels/                # extraction.py, primitives.py, extractors.py, generators.py
│   ├── compiler/                # entry.py, passes.py, native.py, pattern.py, fusion.py, plan.py, schedule.py, mbqc.py, control.py, pir.py, schema/
│   ├── backends/                # base.py, virtual.py, fbqc.py, t3.py, longrun.py, real.py, drivers.py, lab.py, mocklab.py
│   ├── provenance/              # manifest.py, trace.py, vocabulary.py (§9.5, §27.H)
│   ├── integration/             # outside the Mojo core (§12.6): profiles/, catalog.py, bom.py, pdk.py, layout_io.py, gdsfactory_layout.py,
│   │                            #   touchstone.py, datapack.py, datapacks/, drivers/ (plug-in loader, transports, safety, mock_scpi.py,
│   │                            #   qcodes_adapter.py), twin.py, closed_loop.py, assembly.py
│   ├── results/                 # events.py, decode.py, result.py, bundle.py, resources.py
│   ├── qec/                     # lattice.py, graph.py, errors.py, decoders.py, blocks.py, experiment.py, latency.py
│   ├── logical/                 # model.py, lowering.py
│   ├── algorithms/              # grover.py, shor.py, revsynth.py
│   ├── analysis/                # noise_budget.py, part_sensitivity.py, tomography.py, comparison.py, what_if.py, qec_report.py
│   ├── experiment/
│   │   ├── core/                # experiment.py, effects.py（注入核心 / injection core, §23.4）
│   │   └── presets.py           # E1–E8（使用 algorithms / analysis，位於上層 / upper layer, §23.4）
│   ├── calibration/             # routines.py, fitting.py, session.py, calset.py
│   ├── validation/              # ideal.py, pattern.py
│   ├── testing/                 # plugin_suite.py (§5.5)
│   ├── dashboard/               # server.py, api.py, guard.py, jobs.py, bundle.py
│   ├── bench.py                 # performance benchmarks (§24.6)
│   └── cli.py  cli_hardware.py
├── plugins/                     # qcsope-superconducting/, qcsope-trapped-ion/ (CP15), importlinter.toml
├── web/                         # index.html, *.js, style.css, vendor/ (pinned three and plotly)
├── devices/
│   ├── photonic/                # b1_polarization, p1_single_qubit, p1_small, p1_primitives, p1_postselected_cz, p2_fbqc_small (also QEC), …
│   │                            #   and presets/, fab/, inst/, cal/ (overlays)
│   ├── superconducting/         # sc_minimal.qhdl.yaml (CP15)
│   └── trapped_ion/             # ion_minimal.qhdl.yaml (CP15)
├── datapacks/                   # the user's data packs, not in version control (§12.6.7)
├── data/literature/             # calibration data YAML (§22)
├── data/journal/                # raw journal data and its comparison (manifest.yaml, results.json)
├── docs/                        # api.md (generated), hardware.md, s-parameters.md, chip-layout.md
├── examples/                    # 01_single_photon_h.py … 12_shor15_qec.py
├── tools/                       # generators and checks run by CI
├── tests/
│   ├── unit/  frontend/  hardware/  physics/  engines/  channels/  compiler/  backends/  results/  qec/  logical/
│   ├── analysis/  experiment/  provenance/  dashboard/  integration/  architectures/  bench/  docs/  smoke/
│   ├── invariants/              # unitarity, CP-TNI/TP instruments, normalization, hypothesis property tests
│   ├── sensitivity/             # Test A
│   ├── ideal_comparison/        # Test B
│   ├── calibration/             # §22 and Test C (MockLab)
│   ├── comparison/              # CP14
│   ├── conformance/             # kernel vectors (*.npz) + runner
│   ├── no_ideal_leak/  import_contracts/   # §24.3, §23.4
│   ├── golden/                  # outputs frozen before the replacements (§23.6)
│   └── reference/               # optional cross-checks (Fusion Blossom)
└── .github/workflows/           # ci.yml, nightly.yml, bench.yml
```

### 23.2 相依套件 · Dependencies

| 類別 Category | 套件 Packages | 規則 Rule |
|---|---|---|
| 核心 Core | numpy ≥ 2.0, scipy ≥ 1.13, pyyaml, jsonschema；pymatching ≥ 2.2.2、stim ≥ 1.16、openqasm3[parser] ≥ 1.0.2、qutip ≥ 5.0.3 | 必要；後四者只能由指定的配接模組匯入（§23.4）· required; the last four are imported only by their adapter modules (§23.4) |
| Dashboard | fastapi, uvicorn | extra `[dashboard]` |
| Reference | networkx, fusion-blossom | extra `[reference]`；只在 `tests/` 使用，核心不得匯入 · tests only; core MUST NOT import |
| 選配 Optional | thewalrus ≥ 0.22（extra `[fast-optics]`）、scikit-rf ≥ 1.8（`[photonics]`）、qcodes ≥ 0.57（`[lab]`）| 非必要；缺少 scikit-rf 或 qcodes 時該功能報錯並說明如何安裝，The Walrus 只用於核對（§8.6）· not required; without scikit-rf or qcodes the feature is refused with instructions to install it, and The Walrus is only a check (§8.6) |
| 非預設 Non-default | gdsfactory ≥ 9.45（`[layout-gdsfactory]`；依賴 GPL 的 klayout · depends on GPL klayout）| 不得由核心、`[dev]` 或其他 extra 帶入 · never pulled in by the core, `[dev]` or another extra |
| Hardware | gdstk（版圖）、cascadio（STEP）、pyserial／pyvisa（儀器）· layout, CAD, instruments | extras `[layout]`、`[cad]`、`[lab]`；只在 `qcsope.integration` 使用 · only in `qcsope.integration` |
| Dev | pytest, pytest-xdist, hypothesis, ruff, mypy, import-linter, playwright, httpx, pytest-benchmark | extra `[dev]` |

**[中]** 授權與安裝規則：(1) 核心與預設 extras 的直接與傳遞相依 MUST 只有寬鬆授權（MIT、BSD、Apache-2.0、PSF、ISC、BSL-1.0、MPL-2.0 等），由 `tools/check_licenses.py` 在 CI 檢查；GPL、AGPL、LGPL 與非商用授權 MUST NOT 進入；(2) 核心相依 MUST 在 PyPI 有 Windows 與 Linux、Python 3.11 與 3.12 可用的 wheel，安裝不需要編譯器；(3) femwell（GPL-3.0，依賴 AGPL 的 gmsh）與 exqalibur（CC BY-NC-ND 4.0，禁止商用與改作）不使用，也不列為 extra；sax 依賴 LGPL 的 klujax，同樣不使用。這些軟體的使用者可自行匯出 `.sNp` 再匯入（§7.18）。

**[EN]** Licence and installation rules: (1) the direct and transitive dependencies of the core and of the default extras MUST carry permissive licences only (MIT, BSD, Apache-2.0, PSF, ISC, BSL-1.0, MPL-2.0 and the like), checked in CI by `tools/check_licenses.py`; GPL, AGPL, LGPL and non-commercial licences MUST NOT enter; (2) core dependencies MUST have wheels on PyPI for Windows and Linux on Python 3.11 and 3.12, so that installing needs no compiler; (3) femwell (GPL-3.0, depends on the AGPL gmsh) and exqalibur (CC BY-NC-ND 4.0: no commercial use, no derivatives) are neither used nor offered as extras, and nor is sax, which depends on the LGPL klujax; their users can export `.sNp` files and import those (§7.18).

**[中]** Python 3.11 與 3.12。自己的程式只有 Python（儀表板另有 JavaScript），不使用 numba、cython 或 C++，以免阻礙 Mojo 移植；安裝與執行都不需要編譯器。

**[EN]** Python 3.11 and 3.12. Our own code is Python only (plus the JavaScript of the dashboard), without numba, cython or C++, to keep the Mojo path clear; neither installing nor running needs a compiler.

### 23.3 程式風格與雙語註解 · Style and Bilingual Comments

**[中]** ruff（format + lint）、mypy `--strict`（`qcsope/` 全部）。公開 API 的 docstring 格式：

**[EN]** ruff (format + lint), mypy `--strict` on all of `qcsope/`. Public API docstring format:

```python
def mzi_transfer(theta: float, phi: float, couplers: CouplerPair) -> np.ndarray:
    """計算 MZI 的模式轉換矩陣。
    Compute the MZI mode-transfer matrix.

    Args:
        theta: 內部相位（rad）/ internal phase (rad).
        phi: 外部相位（rad）/ external phase (rad).
        couplers: 兩個定向耦合器 / the two directional couplers.
    Returns:
        complex128[2, 2] 有損轉換矩陣 / lossy transfer matrix.
    """
```

**[中]** 行內註解：短註解可中英擇一並在同一行附另一語言；物理公式旁 MUST 註明出處（文獻 key 或 spec 章節）。

**[EN]** Inline comments: short comments in one language with the other on the same line; every physics formula MUST cite its source (bibliography key or spec section).

### 23.4 架構約束（import-linter）· Architectural Contracts

```ini
[importlinter:contract:ideal-isolation]
name = Ideal gate matrices only in validation and abstract tiers
type = forbidden
source_modules = qcsope.physics, qcsope.engines.t0, qcsope.engines.t1, qcsope.engines.t2, qcsope.engines.lindblad,
                 qcsope.channels, qcsope.compiler, qcsope.backends, qcsope.results, qcsope.qec, qcsope.logical
forbidden_modules = qcsope.gatedefs, qcsope.validation

[importlinter:contract:plugin-ideal-isolation]          # plugins/importlinter.toml
name = Architecture plug-ins never import ideal gate matrices
type = forbidden
source_modules = qcsope_superconducting, qcsope_trapped_ion
forbidden_modules = qcsope.gatedefs, qcsope.validation

[importlinter:contract:real-backend-isolation]
name = RealBackend and calibration never import MockLab (hidden truth)
type = forbidden
source_modules = qcsope.backends.real, qcsope.calibration
forbidden_modules = qcsope.backends.mocklab

[importlinter:contract:layers]
name = Layered architecture
type = layers
layers = qcsope.cli
         qcsope.dashboard
         qcsope.experiment.presets
         qcsope.algorithms | qcsope.analysis
         qcsope.integration
         qcsope.backends
         qcsope.experiment.core
         qcsope.logical
         qcsope.qec
         qcsope.compiler
         qcsope.channels
         qcsope.engines
         qcsope.physics
         qcsope.hardware
         qcsope.kernels | qcsope.units | qcsope.rng

[importlinter:contract:no-reference-deps]
name = Core never imports reference-only packages
type = forbidden
source_modules = qcsope
forbidden_modules = qiskit, networkx, fusion_blossom

[importlinter:contract:oss-backend-scoping]
name = External solver packages stay in their adapter layer
type = forbidden
allow_indirect_imports = True
source_modules = qcsope.physics, qcsope.hardware, qcsope.channels, qcsope.provenance, qcsope.analysis
forbidden_modules = stim, pymatching, qutip, openqasm3, thewalrus, qcodes, skrf, gdsfactory, kfactory, klayout
```

**[中]** `oss-backend-scoping` 只看直接匯入：`qcsope.analysis` 使用 `qcsope.qec`，後者再使用解碼套件，這是允許的。其餘模組由測試以明確清單限制：pymatching 只在 `qcsope.qec.decoders`；stim 只在 `qcsope.engines.t2`、`qcsope.compiler.stabilizer` 與 `qcsope.qec.experiment`；openqasm3 只在 `qcsope.frontend.qasm3`；qutip 只在 `qcsope.engines.lindblad`；thewalrus 只在 `qcsope.kernels.walrus`；qcodes 只在 `qcsope.integration.drivers.qcodes_adapter`；skrf 只在 `qcsope.integration.touchstone`；gdsfactory 與 kfactory 只在 `qcsope.integration.gdsfactory_layout`。任何模組都不得直接匯入 klayout 與 fusion_blossom。

**[EN]** `oss-backend-scoping` looks at direct imports only: `qcsope.analysis` uses `qcsope.qec`, which uses the decoding package, and that is allowed. All other modules are limited by a test with an explicit list: pymatching only in `qcsope.qec.decoders`; stim only in `qcsope.engines.t2`, `qcsope.compiler.stabilizer` and `qcsope.qec.experiment`; openqasm3 only in `qcsope.frontend.qasm3`; qutip only in `qcsope.engines.lindblad`; thewalrus only in `qcsope.kernels.walrus`; qcodes only in `qcsope.integration.drivers.qcodes_adapter`; skrf only in `qcsope.integration.touchstone`; gdsfactory and kfactory only in `qcsope.integration.gdsfactory_layout`. No module may import klayout or fusion_blossom directly.

**[中]** 注意：`channels.extraction` 的 L0 對照測試在 `tests/` 中進行（測試可匯入 validation），不在核心內。`qcsope.experiment.core`（`Experiment`、效果表、注入）只透過傳入的後端物件的公開方法回呼後端，不匯入 `qcsope.backends`，因此 `VirtualBackend.experiment()`（§19.1）可直接匯入它；需要演算法與分析的預設實驗放在上層的 `qcsope.experiment.presets`。契約 MUST 不帶任何 `ignore_imports` 豁免。

**[EN]** Note: the L0 comparison for `channels.extraction` lives in `tests/` (tests may import validation), not in the core. `qcsope.experiment.core` (`Experiment`, the effect table, injection) calls back into a backend only through the public methods of the backend object it is given and never imports `qcsope.backends`, so `VirtualBackend.experiment()` (§19.1) may import it; presets that need algorithms and analysis live in the upper-layer `qcsope.experiment.presets`. The contracts MUST NOT carry any `ignore_imports` exemption.

### 23.5 Mojo / C++ 移植準備 · Mojo / C++ Readiness

**[中]** 核心規則：
1. 熱點只在 `qcsope/kernels/`，簽名符合 §8.6（固定 dtype、無 Python 物件）。
2. 資料結構使用 `@dataclass(frozen=True, slots=True)`，欄位型別明確（int、float、np.ndarray、tuple、Mapping[str, float]），可直接對應 Mojo struct / C++ struct。
3. 繼承最多一層（ABC → 實作）；不使用 metaclass、monkeypatch、`eval/exec`、動態 `getattr` 派發（registry 以明確字典實作；plugin 的 entry-point 探索只發生在邊界，結果填入明確字典）。
4. 不使用 Python 特有的序列化（pickle）；跨語言交換只用 JSON / NPZ。
5. 所有亂數由呼叫端傳入 `Generator` 或預先產生的亂數陣列（kernel 不自己產生亂數），使不同語言可重現。
6. `kernels/registry.py`：`get_kernel(name, backend="numpy"|"thewalrus"|"mojo")`；conformance 測試對所有已安裝後端執行同一組向量。
7. 每個 kernel 的 spec（輸入範圍、邊界條件、數值容差）寫在 `qcsope/kernels/SPEC.md`。

**[EN]** Core rules:
1. Hot paths only in `qcsope/kernels/`, with §8.6 signatures (fixed dtypes, no Python objects).
2. Data structures use `@dataclass(frozen=True, slots=True)` with explicit field types (int, float, np.ndarray, tuple, Mapping[str, float]) that map to Mojo/C++ structs.
3. At most one level of inheritance (ABC → implementation); no metaclasses, monkeypatching, `eval/exec`, or dynamic `getattr` dispatch (registries are explicit dicts; plug-in entry-point discovery happens only at the boundary and fills those dicts).
4. No Python-specific serialization (pickle); cross-language exchange via JSON / NPZ only.
5. All randomness is passed in as a `Generator` or pre-drawn random arrays (kernels never draw their own), so other languages reproduce results.
6. `kernels/registry.py`: `get_kernel(name, backend="numpy"|"thewalrus"|"mojo")`; conformance tests run the same vectors on every installed backend.
7. Each kernel's spec (input ranges, edge cases, tolerances) lives in `qcsope/kernels/SPEC.md`.

**[中]** 交給外部套件的計算（§23.6）不是 kernel，規則 1、5、6 對它們改為：配接模組的公開介面維持固定 dtype；種子由呼叫端的 `Generator` 衍生；移植到 Mojo 時可換成另一個同介面的求解器。

**[EN]** Work handed to external packages (§23.6) is not a kernel. For it rules 1, 5 and 6 become: the adapter module's public interface keeps fixed dtypes; seeds are derived from the caller's `Generator`; a Mojo port may swap in another solver behind the same interface.

### 23.6 以開源套件替換自製模組 · Replacing In-House Modules by Open-Source Packages

**[中]** 依使用者的替換規格 SPEC-OSS-001，每一列是一個 PR。九個 PR 都已合併，過渡期結束：其他章節描述的就是程式的現況，兩者不一致即為錯誤。

**[EN]** From the user's replacement specification SPEC-OSS-001; each row is one PR. All nine have merged and the transition is over: the other sections describe the code as it is, and a difference between the two is a bug.

| PR | 替換 Replaced | 套件 Package | 刪除 Deleted | 狀態 Status |
|---|---|---|---|---|
| PR-0 | — | — | 無 · nothing（規格、基準輸出、授權檢查 · specification, frozen outputs, licence check）| 完成 · done |
| PR-1 | MWPM 解碼核 · MWPM core | pymatching；fusion-blossom 為參考 · as reference | `qec/blossom.py`、`kernels/unionfind.py` | 完成 · done |
| PR-2 | T2 穩定子與 frame · stabilizers and frames | stim | `kernels/tableau.py`、`kernels/frame.py` | 完成 · done |
| PR-3 | OpenQASM 3 解析器 · parser | openqasm3 | 手寫解析段 · hand-written parsing | 完成 · done |
| PR-4 | 主方程式積分 · master-equation integration | qutip | `kernels/lindblad.py` | 完成 · done |
| PR-5 | C++ kernels | thewalrus（選配 · optional）| `cpp/` | 完成 · done |
| PR-6 | 內建文字 SCPI 驅動 · built-in text-SCPI drivers | qcodes（選配 · optional）| 正式 entry points `scpi-*` | 完成 · done |
| PR-7 | 晶片 S 參數 · S-parameters of parts | scikit-rf（選配 · optional）；femwell（GPL）與 sax（需要 LGPL 套件）因授權不使用，模式求解與線路組合仍為自有程式（§23.2）· femwell (GPL) and sax (needs an LGPL package) are not used because of their licences, so mode solving and the composition of circuits stay in-house (§23.2) | 無 · nothing | 完成 · done |
| PR-8 | 版圖產生 · layout generation | gdsfactory、kfactory（非預設 · non-default）| 無；gdstk 版面保留 · nothing; the gdstk layout stays | 完成 · done |

**[中]** 規則：(1) 一個 PR 只做一項替換；(2) 刪除舊程式之前，新舊實作 MUST 並存並通過差分測試；(3) 基準輸出 `tests/golden/be0f5ff.json` 在替換期間 MUST NOT 為了通過測試而改寫；位元結果必然改變的項目（MWPM 的等權重匹配、Stim 的亂數）改以統計檢定 |z| < 3 比對，並在 PR 說明；(4) 期刊比對結果 `data/journal/results.json` 在 PR-1、2、3、5 MUST 不變，PR-4 允許 ≤ 1e-6；(5) 不得調鬆既有容差，也不得新增 `xfail` 或 `skip` 來通過；(6) 物理雜訊、抹除與相關錯誤在替換後仍由物理模型推導並寫入 provenance trace（P4、P9、P10）；(7) 違反任何 invariant、差分容差無法解釋，或套件缺 Windows wheel 時，退回該 PR；(8) 實作 PR 只可對本規格做本節已寫明的機械式更新：本表的狀態、§8.6 中被刪除 kernel 的列、§23.1 中被刪除的檔名，其他修改仍須使用者審核（§24.5）。

**[EN]** Rules: (1) one replacement per PR; (2) before old code is deleted, both implementations MUST exist side by side and pass differential tests; (3) the frozen outputs `tests/golden/be0f5ff.json` MUST NOT be rewritten to make a test pass during the replacements; where bits must change (equal-weight matchings of MWPM, Stim's random numbers) the comparison becomes a statistical test, |z| < 3, explained in the PR; (4) the journal comparison `data/journal/results.json` MUST not change in PR-1, 2, 3 and 5; PR-4 may move it by ≤ 1e-6; (5) no existing tolerance is loosened and no `xfail` or `skip` is added to pass; (6) noise, erasures and correlated errors are still derived from the physical models and recorded in the provenance trace (P4, P9, P10); (7) a broken invariant, an unexplained difference or a missing Windows wheel reverts the PR; (8) an implementation PR may make only the mechanical updates this section already spells out: the status column, the §8.6 rows of deleted kernels and the names of deleted files in §23.1. Any other change still needs the user's review (§24.5).

**[中]** 規模目標（PR-2 驗收）：在 CI 的 Linux runner 上，以物理推導的錯誤率執行 d = 3、5、7、11、15 的記憶實驗，每點 10⁵ shots，目標 < 30 s、< 1 GB，且低於閾值時 p_L 隨 d 遞減。PR-2 MUST 回報實測的錯誤率、時間與記憶體；做不到的點如實列出，不得以降低錯誤率或手填錯誤率代替。實測（抹除率 9.3 %，2027-01-02 在 CI 執行 17 次，取最慢的一次）：依序為 0.5、1.0、1.8、6.1、17.0 秒，記憶體最多 418 MB，p_L = 0.175、0.064、0.021、0.0017、9 × 10⁻⁵，五點都達標；CI 每次都重測（`tools/qec_scale.py --check`）。

**[EN]** Scale target (accepted with PR-2): on the CI Linux runner, memory experiments at d = 3, 5, 7, 11, 15 with physically derived error rates, 10⁵ shots per point, target < 30 s and < 1 GB, and p_L falling with d below threshold. PR-2 MUST report the measured error rates, times and memory; points that miss the target are listed as they are, never met by lowering or hand-typing error rates. Measured (9.3 % erasure, the slowest of 17 CI runs on 2027-01-02): 0.5, 1.0, 1.8, 6.1 and 17.0 s in this order, at most 418 MB, p_L = 0.175, 0.064, 0.021, 0.0017 and 9 × 10⁻⁵, so all five points meet the target; the CI measures them again every time (`tools/qec_scale.py --check`).

---

## 24. 驗證與測試策略 · Verification and Test Strategy

### 24.1 測試類別 · Test Categories

| 類別 Category | 內容 Content | 何時跑 When |
|---|---|---|
| unit | 函式層級 · function level | 每次 push · every push |
| invariants | 么正性、instrument CP-TNI/TP、歸一化、能量守恆（hypothesis 隨機輸入）· unitarity, instrument CP-TNI/TP, normalization, energy conservation (hypothesis) | 每次 push |
| sensitivity (Test A) | 改變物理參數必改變結果；與解析導數一致 · parameter changes must change results consistently with analytic derivatives | 每次 push |
| ideal_comparison (Test B) | L0 物理模擬 = 理想參考；L1/L2 在校正後接近 · L0 physics = ideal reference; L1/L2 close after calibration | 每次 push |
| virtual_vs_lab (Test C) | MockLab 校正流程 · MockLab calibration loop | 每次 push（小）/ nightly（大）|
| no_ideal_leak | §24.3 | 每次 push |
| calibration | §22 | 每次 push（快速子集）/ nightly |
| golden | 編譯輸出、圖樣節點數、PIR 金樣本 · compiler output, pattern sizes, PIR goldens | 每次 push |
| statistical | 以固定 seed 與二項式信賴區間判定 · fixed seeds + binomial CI | 每次 push |
| slow (`@pytest.mark.slow`) | Grover-3、Shor、QEC 大量 shots | nightly |
| e2e | 範例腳本全部執行；dashboard Playwright | 每次 push（縮小 shots）|
| bench | 效能 · performance | 每週 / 手動 · weekly / manual |
| provenance | trace 完整性與近似鏈連續性（§9.5）· trace completeness and contiguity | 每次 push |
| correlation | 共享環境過程造成的相關性（§7.16）· correlations from shared environment processes | 每次 push（小）/ nightly |
| platform markers | `platform_b1` / `platform_p1`；P1 結論不得只由 B1 測試支持 · P1 claims never rest on B1 tests alone | 每次 push（稽核）|
| hardware (`@pytest.mark.hardware`) | 連接真實設備的 driver / 閉環測試 · real-device driver and loop tests | 手動，在連接設備的電腦上 · manual, on a machine with devices |

### 24.2 統計測試規則 · Statistical Test Rules

**[中]** 任何隨機結果的斷言 MUST 使用固定 seed，並以理論標準差設容差：|x̂ − x| ≤ 5σ（σ = √(p(1−p)/N)），以避免偶發失敗；驗收條件自訂容差（例如 3σ）時依該條件。一個測試如需 > 30 秒，必須標為 `slow`。

**[EN]** Any assertion on random output MUST use a fixed seed and a tolerance from the theoretical standard deviation: |x̂ − x| ≤ 5σ (σ = √(p(1−p)/N)), to avoid flaky failures; where an acceptance criterion states its own tolerance (e.g. 3σ), that one applies. Any test needing > 30 s MUST be marked `slow`.

### 24.3 「沒有偷用理想閘」的證明 · Proof of "No Hidden Ideal Gates"

**[中]**
1. 靜態：import-linter 合約（§23.4）。
2. 動態：環境變數 `QCSOPE_FORBID_IDEAL=1` 時，`qcsope.gatedefs` 的所有函式在被呼叫時檢查呼叫堆疊，若來自 T0/T1/physics/compiler/backends 則拋出 `IdealLeakError`；CI 中所有物理層測試在此模式下執行。架構 plugin 與 `engines.lindblad` 也算物理層；`qcsope.validation` 的理想結果受同一個守衛保護；看不到呼叫者的工作執行緒或行程一律拒絕。
3. 擾動：測試 A —— 對每個物理基元，任一**有作用且不可忽略**的物理參數改變 1 %，輸出 instrument 必須改變（‖ΔChoi‖ > 1e-6），且方向與有限差分預測一致。沒有作用或可忽略的參數（例如 1 ns 視窗中 1 Hz 的暗計數）必須列在測試的豁免表並附理由，豁免過期時測試失敗。
4. 反例：把 dn/dT 設為 0 後 MZI 不再隨加熱功率改變相位，H 閘無法實現（編譯器回報 COMP-E050）。

**[EN]**
1. Static: import-linter contracts (§23.4).
2. Dynamic: with `QCSOPE_FORBID_IDEAL=1`, every function in `qcsope.gatedefs` inspects the call stack and raises `IdealLeakError` if called from T0/T1/physics/compiler/backends; all physical-tier tests run in this mode in CI. Architecture plug-ins and `engines.lindblad` count as physical tiers; the ideal results of `qcsope.validation` are behind the same guard; a worker thread or process whose caller is unknown is refused.
3. Perturbation: Test A — for each physical primitive, changing any physical parameter **that is active and not negligible** by 1 % MUST change the output instrument (‖ΔChoi‖ > 1e-6), in the direction predicted by finite differences. A parameter without effect, or with a negligible one (e.g. a 1 Hz dark count in a 1 ns window), MUST be in the test's exemption list with its reason; a stale exemption fails the test.
4. Counter-example: with dn/dT = 0 the MZI no longer responds to heater power, so H cannot be realized and the compiler reports COMP-E050.

### 24.4 CI

```yaml
# .github/workflows/ci.yml (outline)
on: [push, pull_request]
jobs:
  lint:   {runs-on: ubuntu-latest, steps: [ruff check, ruff format --check, mypy --strict qcsope, lint-imports]}
  test:
    strategy: {matrix: {os: [ubuntu-latest, windows-latest], python: ["3.11", "3.12"]}}
    steps: [checkout, setup-python, pip install -e .[dev,dashboard],
            "pytest -m 'not slow' -n auto --timeout=600",
            "QCSOPE_FORBID_IDEAL=1 pytest tests/no_ideal_leak tests/physics tests/engines -m 'not slow'"]
  wheel:       {strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}, steps: [install the wheel, run outside the repository]}
  no-compiler: {container: python:3.12-slim, steps: [install from wheels only, validate a device, smoke and conformance tests]}
  gdsfactory:  {strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}, steps: [layouts of the gdsfactory engine (§12.6.3)]}
  bench:       {runs-on: ubuntu-latest, steps: [qcsope bench --mode quick, memory experiments at d = 3 to 15 (§23.6)]}
  e2e:    {runs-on: ubuntu-latest, steps: [run examples with QCSOPE_SMOKE=1, playwright dashboard smoke]}
# nightly.yml: schedule cron "0 18 * * *" (02:00 Asia/Taipei) → pytest -m slow on both OSes; uploads run bundles as artifacts
```

**[中]** 每次 push 的 CI 時間目標：lint、wheel、e2e 與 bench job 各 ≤ 15 分鐘；完整測試 job 在 Linux 與 Windows 一般 ≤ 60 分鐘（job 時限 120 分鐘，因為雲端 runner 的速度相差近一倍），不分片。

**[EN]** Per-push CI time targets: the lint, wheel, e2e and bench jobs ≤ 15 minutes each; the full test job normally ≤ 60 minutes on Linux and Windows (job limit 120 minutes, because the speed of cloud runners varies by almost a factor of two), not sharded.

### 24.5 合併規則 · Merge Policy

**[中]** 實作 PR（本 spec PR 除外）：當 (1) CI 在 Windows 與 Linux 全部通過；(2) 該 checkpoint 的驗收測試全部存在且通過；(3) PR 描述列出「本次更新了什麼、對應哪個 checkpoint 條目、新增了哪些測試」；(4) 沒有降低既有測試覆蓋率（line coverage 不低於前一版 −1 %），Claude 可以自行 merge。修改本 spec 的 PR 需使用者審核。

**[EN]** Implementation PRs (not this spec PR): Claude MAY self-merge when (1) CI passes on Windows and Linux; (2) all acceptance tests of the checkpoint exist and pass; (3) the PR description states what changed, which checkpoint items it covers, and which tests were added; (4) line coverage does not drop by more than 1 % from the previous version. PRs that modify this spec require the user's review.

### 24.6 參考機器與效能預算 · Reference Machine and Performance Budgets

**[中]** 參考機器：4 核 8 執行緒 x86-64、16 GB RAM、Windows 11、入門級 NVIDIA GPU（核心模擬不使用 GPU；只供儀表板）。

**[EN]** Reference machine: 4-core / 8-thread x86-64, 16 GB RAM, Windows 11, entry-level NVIDIA GPU (core simulation does not use the GPU; dashboard only).

| 工作 Workload | 預算 Budget |
|---|---|
| H 閘 MVP，10⁴ shots（T0）| ≤ 10 s |
| HOM 掃描 50 點 × 10⁴ shots | ≤ 1 min |
| GHZ-3 產生器通道萃取（6 光子、L1）· channel extraction | ≤ 5 min（快取後 ≤ 1 s）|
| Bell（FBQC）10⁴ shots（T1）| ≤ 2 min |
| Grover-2，10⁴ shots（T1）| ≤ 10 min |
| Grover-3，10⁴ shots（T1）| ≤ 1 h |
| Shor-15 iterative，10³ accepted shots（T1）| ≤ 10 h |
| QEC d=3 memory，10⁶ shots（T2，syndrome 圖）| ≤ 1 h |
| QEC d=5 memory，10⁶ shots | ≤ 6 h |
| Shor-15 with QEC，10⁴ shots（T3）| ≤ 1 h（不含 QEC 錯誤模型建立 · excluding error-model build）|

---

## 25. Checkpoint 表 · Checkpoint Table

### 25.1 總覽 · Overview

**[中]** 每個 checkpoint 是一個（或多個）可獨立 merge 的 PR 群組，完成時打 git tag `cpNN`。後一個 checkpoint 不得破壞前面任何驗收測試。驗收條件編號 `AC-NN.k` 對應到測試函式名稱 `test_ac_NN_k_*`，可由 `pytest -k ac_NN` 一次跑完。

**[EN]** Each checkpoint is one or more independently mergeable PRs, tagged `cpNN` on completion. No later checkpoint may break an earlier acceptance test. Acceptance criteria `AC-NN.k` map to test functions `test_ac_NN_k_*`, runnable with `pytest -k ac_NN`.

| CP | 名稱 Name | 主要成果 Main outcome | 精度 Fidelity | 依賴 Depends |
|---|---|---|---|---|
| CP0 | 基礎建設 Foundations | repo、CI、units、rng、kernel registry | — | — |
| CP1 | QHDL v0.1 | 解析、驗證、realize、presets、calibration overlay | — | CP0 |
| CP2 | 線性光學物理 Linear-optics physics | 材料、波導、耦合器、相移器、MZI、EO、光纖、波片、PBS | L0–L2 (+L3 mode solver) | CP1 |
| CP3 | 單 qubit MVP Single-qubit MVP | `h(0)` → PIR → 物理求解 → 偵測統計（dual-rail + 偏振）| L0–L2 | CP2 |
| CP4 | 光源與探測器 Sources & detectors | QD（L1/L2）、SPDC、SNSPD/SPAD、事件串流 | L1–L2 | CP2 |
| CP5 | 多光子引擎 Multi-photon engine | T0、部分可區分性、HOM 校準 | L1–L2 | CP4 |
| CP6 | 糾纏基元與通道萃取 Entangling primitives & channel extraction | fusion、boosted fusion、GHZ-3、Bell 對、postselected CZ、instrument 萃取 | L1–L2 | CP5 |
| CP7 | 後端與 MockLab Backends & MockLab | 後端 ABC、MockLab、校正流程、測試 C | — | CP3, CP6 |
| CP8 | MBQC 編譯器 + T1 | P1–P6、T1 引擎、feed-forward 排程；Bell / GHZ 端到端 | T1 | CP6, CP7 |
| CP9 | Grover（無 QEC）+ noise budget + 儀表板 v1 | Grover-2/3、ablation、Results/Noise/Failure 頁 | T1 | CP8 |
| CP10 | Shor-15（無 QEC）| iterative / textbook / compiled；overnight 執行與續跑 | T1 | CP9 |
| CP11 | FBQC 表面碼 FBQC surface code | T2、6-ring、編碼 fusion、UF/MWPM、解碼延遲、d=3/5 | T2 | CP6, CP8 |
| CP12 | 邏輯層 + 有 QEC 的演算法 Logical layer | LogicalErrorModel、magic state、Shor/Grover with QEC | T3 | CP10, CP11 |
| CP13 | 實驗模式 + 儀表板 v2 Experiments + dashboard v2 | 故障注入、E1–E8、3D 裝置/QEC 視覺化、旋鈕 | — | CP12 |
| CP14 | 對照與延伸 Comparisons & extensions | SPDC vs QD、postselected CZ vs FBQC、（選配）QD 自旋 cluster 源 | T0–T1 | CP13 |
| CP15 | 跨架構 Cross-architecture | transmon、離子阱最小模型，同一電路 → 不同 PIR | L1–L2 | CP8 |
| CP16 | 效能與 v1.0 Performance & v1.0 | C++ kernels（已由 §23.6 移除 · removed by §23.6）、Mojo 準備度稽核、效能預算、文件 | — | CP0–CP15 |
| CP17 | 對應現實元件（V2）Real-component mapping (V2) | capability profiles、零件目錄、BOM、PDK adapter、版圖匯入匯出、LVS 檢查 | V2 | CP16 |
| CP18 | 真實 Driver 與資料孿生（V3）Real drivers & data twin (V3) | driver plugin 框架、協定模擬器、安全限制、由量測資料建立 Digital Twin | V3 | CP17 |
| CP19 | 閉環校正 Closed-loop calibration | 真實 ↔ 虛擬閉環、漂移追蹤、人工確認 | V3 | CP18 |

### 25.2 各 Checkpoint 細節 · Checkpoint Details

#### CP0 — 基礎建設 · Foundations

**[中]** 建立套件骨架、CI、單位與亂數模組、kernel registry、import-linter 合約、雙語 docstring 範本、README。

**[EN]** Package skeleton, CI, units and RNG modules, kernel registry, import-linter contracts, bilingual docstring template, README.

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-00.1 | `pip install -e .[dev]` 在 Windows 與 Linux（3.11、3.12）成功；`import qcsope` 成功 · install and import succeed on Windows/Linux, 3.11/3.12 |
| AC-00.2 | CI 跑 ruff、mypy --strict、lint-imports、pytest，全部通過 · CI runs ruff, mypy --strict, lint-imports, pytest, all green |
| AC-00.3 | `parse_quantity` 正確轉換 §6.2 全部單位（≥ 40 個測試案例），維度錯誤拋 QHDL-E010 · converts all §6.2 units (≥ 40 cases); dimension errors raise QHDL-E010 |
| AC-00.4 | `qcsope.rng`：同 seed 重現；`spawn` 子串流互不相關（相關係數 \|r\| < 0.01，10⁶ 樣本）· reproducible; spawned streams uncorrelated |
| AC-00.5 | 故意違反 import 合約的測試模組會使 `lint-imports` 失敗（以 fixture 驗證）· a deliberately violating module makes lint-imports fail |

#### CP1 — QHDL v0.1

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-01.1 | `devices/photonic/*.qhdl.yaml` 全部通過 schema 與語意驗證 · all example devices validate |
| AC-01.2 | §6.6 每個錯誤碼至少一個觸發測試 · each §6.6 error code has a triggering test |
| AC-01.3 | `Device.hash()` 對鍵順序與等價單位寫法（1000 nm vs 1 um）不變 · hash invariant to key order and equivalent units |
| AC-01.4 | `realize(seed)` 可重現；1,000 次抽樣的 gap 標準差與設定值相差 < 5 % · reproducible; sampled σ within 5 % |
| AC-01.5 | presets 與 overrides 正確疊加；calibration overlay 改變 digital-twin 參數 · presets/overrides/calibration apply correctly |
| AC-01.6 | Component registry 中每個 type 都有 principle_zh、principle_en、references、limitations（自動檢查非空）· every type has non-empty docs and references |
| AC-01.7 | 五層狀態解析：runtime ≻ calibration ≻ instance ≻ design 的優先序；`ResolvedParam.source_layer` 正確；QHDL-E013、E014、W003 各有觸發測試 · five-layer resolution precedence, source layers, E013/E014/W003 |
| AC-01.8 | 同一 design 疊加兩份不同 instance overlay 得到兩個不同 RealizedDevice，design hash 相同 · one design, two instances |
| AC-01.9 | 每個 run manifest 記錄 `twin_level`；只有 design 層時為 V1 · twin_level recorded (V1 for design-only) |

#### CP2 — 線性光學物理 · Linear-Optics Physics

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-02.1 | §7.1 Sellmeier 數值測試（SiO₂ @1550 nm）與 n_g > n · Sellmeier checks |
| AC-02.2 | L3 slab 模式求解器與解析解相差 < 1e-4，網格收斂 · mode solver accuracy and convergence |
| AC-02.3 | 所有無損元件 S 么正（< 1e-12）；有損元件 σ_max ≤ 1；擴張 U 么正 · unitarity / contractivity / dilation |
| AC-02.4 | 測試 A：MZI 與 HWP 的參數敏感度（§7.5、§7.8 列出的全部案例）· Test A for MZI and HWP (all §7.5, §7.8 cases) |
| AC-02.5 | 熱串擾：單一加熱器改變鄰居相位，符合 R_th 矩陣 · thermal crosstalk follows R_th |
| AC-02.6 | MZI 消光比與解析式 ER = 1/tan²(2δθ) 一致（< 1 %）· extinction ratio formula |
| AC-02.7 | 波片 Jones 矩陣的頻譜相依：寬頻光子的偏振相干與 ∫\|f\|² e^{iΔφ} 數值積分一致 · spectral polarization coherence |
| AC-02.8 | 每個元件模型的每個精度層級都有 `ValidityDomain` 與 `effects_included()`；超出範圍觸發 QHDL-W004 · validity domains and effect lists |

#### CP3 — 單 qubit MVP · Single-Qubit MVP (draft "PBQCS v0.1")

**[中]** 草稿的第一個里程碑，兩種編碼都要完成：

**[EN]** The draft's first milestone, for both encodings:

```python
qc = QuantumCircuit(1); qc.h(0); qc.measure(0)
VirtualBackend("devices/photonic/p1_single_qubit.qhdl.yaml").run(qc, shots=10_000)   # dual-rail
VirtualBackend("devices/photonic/b1_polarization.qhdl.yaml").run(qc, shots=10_000)   # polarization
```

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-03.1 | `compile` 產生的 PIR 只含元件控制量（加熱功率或波片角度），不含矩陣（schema + AST 檢查）· PIR has only controls |
| AC-03.2 | L0 裝置：P(0) = P(1) = 0.5 在 5σ 內；萃取 instrument 與理想參考差 < 1e-10（測試 B）· L0 matches ideal (Test B) |
| AC-03.3 | L2 `literature_2026`：結果偏離理想且偏離量與 noise budget 一致；erased 比例 = 1 − η_total（5σ 內）· realistic deviation consistent with budget |
| AC-03.4 | 修改波片角度 20°/25°、厚度、折射率、加熱功率，結果依模型改變（測試 A 全表）· Test A full table end-to-end |
| AC-03.5 | 單 qubit 狀態與過程 tomography（MLE）輸出；L0 下過程保真度 > 0.9999 · tomography works |
| AC-03.6 | 任意 U3(θ,φ,λ) 隨機 100 組：L0 結果與理想一致；L1 經控制合成後保真度 > 0.99 · random single-qubit gates |
| AC-03.7 | 偵測事件串流含時間標記，dark count 事件出現頻率 = R_dc × 視窗（5σ）· event stream statistics |
| AC-03.8 | B1 測試標為 `platform_b1`，結果與報告帶「驗證平台，非目標架構」標籤；P1 的驗收條件不得只由 B1 測試滿足（以 marker 稽核）· B1/P1 separation (§5.3.1) |

#### CP4 — 光源與探測器 · Sources and Detectors

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-04.1 | QD L1：§7.10 測試 (1)–(4) · QD L1 tests |
| AC-04.2 | QD L2 主方程式：trace、正定、與 L1 弱 γ* 極限一致；g2 隨脈寬上升 · Lindblad checks |
| AC-04.3 | 校準 C1–C4、C6（verified 項目）· calibration C1–C4, C6 |
| AC-04.4 | SPDC：Schmidt 分解、purity、熱分布多對事件、heralded g2 線性 · SPDC checks |
| AC-04.5 | 探測器：§7.12 全部測試；SNSPD 與 SPAD 的飽和曲線與解析模型一致（< 2 %）· detector checks |
| AC-04.6 | ε 旋鈕：ε 從 0.01 K 到 20 K，M 單調下降，B² 單調下降 · cryo knob monotonicity |
| AC-04.7 | §7.16 的光源/探測器相關過程：頻譜擴散（測試 b）、閃爍、泵浦漂移、dead-time 記憶效應皆以共享過程實作並通過解析比對 · correlated source/detector processes |

#### CP5 — 多光子引擎 · Multi-Photon Engine (T0)

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-05.1 | §8.1 測試 (1)–(4) · §8.1 tests |
| AC-05.2 | HOM 延遲掃描曲線形狀：Lorentzian 波包（指數衰減）得雙邊指數 dip，寬度 = τ_rad（< 2 %）· HOM dip shape |
| AC-05.3 | 校準 C1、C5：同一量子點與遠端量子點 HOM 可見度 · calibration C1, C5 |
| AC-05.4 | 3 光子 Sorkin/三光子干涉測試：與文獻解析式（Menssen et al., PRL 118, 153603 (2017) `[verify]`）一致 · three-photon interference vs analytic |
| AC-05.5 | 效能：6 光子 12 模式完整輸出分布 ≤ 30 s · performance |

#### CP6 — 糾纏基元與通道萃取 · Entangling Primitives and Channel Extraction

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-06.1 | L0：fusion 成功率 0.5、boosted 0.75、GHZ-3 herald 1/32、postselected CZ 1/9（< 1e-9）· theory values (C8, C9, C11, C13) |
| AC-06.2 | L0：成功 fusion 的 instrument 等於理想 Bell 量測投影（< 1e-10）· ideal fusion instrument |
| AC-06.3 | 損耗 η：fusion 成功率 = p_s·η²（< 1e-9，無暗計數時）· loss scaling |
| AC-06.4 | 可區分性 M：fusion 錯誤率隨 1 − M 線性上升（小 1 − M），斜率與解析一階展開一致 · distinguishability scaling |
| AC-06.5 | 每個 outcome 為 CP-TNI、整體 instrument 為 TP（§9.3 測試 (2)）；成功/失敗/erasure 機率與 T0 直接計算一致；快取位元相同；provenance 完整 · per-outcome CP-TNI, whole-instrument TP, outcome probabilities match T0, cache, provenance |
| AC-06.6 | `literature_2026` 下 GHZ-3 heralded 保真度與 C12（若已 verified）一致 · calibration C12 |
| AC-06.7 | `twirl_to_pauli_erasure` 回報的 twirl_infidelity 正確（與直接計算一致）· twirl reporting |
| AC-06.8 | 每個萃取 instrument 可產生 provenance trace（元件、效應、參數來源層、T0→T1 近似步驟與丟棄資訊）· provenance for primitives (§9.5) |
| AC-06.9 | `InstrumentFamily`：在網格點與內插點都滿足 per-outcome CP-TNI 與整體 TP；內插誤差寫入 trace · environment-conditioned extraction (§9.6) |

#### CP7 — 後端與 MockLab · Backends and MockLab

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-07.1 | 同一份 PIR（位元相同）可交給 VirtualBackend 與 RealBackend(MockLab) 執行 · same PIR on both |
| AC-07.2 | 測試 C：校正前 TVD > 0.05，校正後 < 0.01（§12.5）· Test C |
| AC-07.3 | §12.5 每個校正流程在 MockLab 上回收隱藏參數，誤差在擬合不確定度 3σ 內 · each routine recovers hidden parameters |
| AC-07.4 | RealBackend 無法讀取 MockLab 隱藏參數（API 層級測試）· hidden parameters inaccessible |
| AC-07.5 | MockLab 結果的 manifest 為 `twin_level = "V3-mock"` · MockLab labelled V3-mock |

#### CP8 — MBQC 編譯器與 T1 · MBQC Compiler and T1

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-08.1 | P2、P3 驗證測試（§10.3、§10.4）· P2/P3 validation |
| AC-08.2 | §10.9 每個錯誤碼有觸發測試 · each compiler error code triggered |
| AC-08.3 | T1：§8.3 測試；軌跡平均 = 密度矩陣（小系統）· T1 tests |
| AC-08.4 | Bell 態（FBQC 路線，L0）：counts 只有 00、11，各 0.5（5σ），且 shot 成功率 = 理論多工值 · Bell L0 |
| AC-08.5 | Bell 與 GHZ-3（`literature_2026`）：回報 accepted_fraction、保真度、noise budget；保真度下降方向與 CP6 instrument 一致 · realistic Bell/GHZ |
| AC-08.6 | Feed-forward：把延遲鏈加長 → 所需延遲線變長 → 損耗增加 → 保真度下降（單調）；違反截止時間時 COMP-E041 · feed-forward coupling |
| AC-08.7 | `multiplexing="auto"` 求得的 M 使預估成功率 ≥ 目標，並與模擬的 accepted_fraction 一致（5σ）· multiplexing solver |
| AC-08.8 | §10.6 成本模型測試 (a)–(f)；`PhysicalPlan.explain` 與 Pareto front 可輸出 · cost model and path search |
| AC-08.9 | §7.16 測試 (a)：晶片溫度漂移使 Bell 電路中兩個 MZI 的相位誤差相關，T1 每條軌跡共用同一 EnvironmentSample · correlated noise end-to-end |

#### CP9 — Grover（無 QEC）· Grover without QEC

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-09.1 | L0：Grover-2 所有 4 個 marked 值成功率 1.0（5σ）；Grover-3 所有 8 個 marked 值 0.9453（5σ）· ideal baselines |
| AC-09.2 | `literature_2026`：回報 accepted_fraction、P(success \| accepted)、與理想 TVD、所需硬體資源 · realistic report |
| AC-09.3 | Noise budget（ablation）：所有群組設為理想時回到理想值；每個群組貢獻 ≥ 0 或在統計誤差內 · noise budget |
| AC-09.4 | 儀表板 v1：Results、Noise budget、Failure rates 頁通過 Playwright 煙霧測試 · dashboard v1 |
| AC-09.5 | 效能預算（§24.6）· performance budgets |
| AC-09.6 | `Result.model_uncertainty()` 回報模型不確定度區間，與統計誤差分開顯示 · model uncertainty bands (§7.17) |

#### CP10 — Shor-15（無 QEC）· Shor-15 without QEC

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-10.1 | 可逆合成：對 a ∈ {2,4,7,8,11,13}、k ∈ {0,1,2}，合成電路在 validation 下等於排列 y ↦ a^{2^k} y mod 15 · reversible synthesis correct |
| AC-10.2 | L0：textbook 與 iterative 的計數分布等於理想（x ∈ {0,2,4,6} 各 0.25，a=7），P(r 正確) = 0.5（5σ）· ideal baselines |
| AC-10.3 | `shor_postprocess` 對所有 a 正確求出 {3,5} 或回報失敗 · post-processing |
| AC-10.4 | compiled 變體的結果帶 `compiled_with_known_answer = True`，儀表板顯示警示 · compiled labelling |
| AC-10.5 | `literature_2026` 與 `projected_10x` 的完整報告（accepted_fraction、P(r 正確 \| accepted)、資源、noise budget）· realistic reports |
| AC-10.6 | 中斷續跑：在 50 % 時中斷並 resume，最終統計與一次跑完一致（同 seed 時位元相同）· resume |
| AC-10.7 | iterative 版的 feed-forward 相位修正由 PIR 的 `feedforward` 規則執行，而非後處理 · feed-forward in PIR |

#### CP11 — FBQC 表面碼 · FBQC Surface Code

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-11.1 | T2 tableau / frame 測試（§8.4）· T2 tests |
| AC-11.2 | 解碼器測試（§14.4）· decoder tests |
| AC-11.3 | 純 erasure 2D 表面碼閾值 ≈ 0.5（C15）· erasure threshold |
| AC-11.4 | 6-ring 網路 fusion erasure 閾值與 C14 一致 · 6-ring threshold |
| AC-11.5 | 電路層交叉驗證（§14.3）· circuit-level cross-check |
| AC-11.6 | 低於閾值的參數點：p_L(d=5) < p_L(d=3) < p_L(未編碼)；高於閾值時順序相反——兩者都必須被測試 · below/above-threshold ordering |
| AC-11.7 | 解碼延遲單調性（§14.6）；backlog 檢查在吞吐量不足時為 False · latency coupling, backlog |
| AC-11.8 | `literature_2026` 報告：明確指出是否低於閾值，並列出達到閾值所需的最小參數改善（對每個主要參數做一維掃描求交點）· honest threshold report |
| AC-11.9 | `CorrelatedErrorGroup` 共變異數測試（§14.2）；§7.16 測試 (c)：相關 vs i.i.d. 模型的差異被偵測並寫入報告 · correlated QEC errors |

#### CP12 — 邏輯層與有 QEC 的演算法 · Logical Layer and Algorithms with QEC

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-12.1 | `LogicalErrorModel` 的每個條目可追溯到 run bundle（derived_from 非空且存在）· traceability |
| AC-12.2 | 邏輯錯誤率為 0 時 T3 的 Shor/Grover = 理想（5σ）· T3 ideal limit |
| AC-12.3 | 在低於閾值的參數點，Shor-15 with QEC 的 P(r 正確) 高於同參數下 without QEC 的 P(r 正確 \| accepted) × accepted_fraction（即每次嘗試的整體成功率）· QEC improves end-to-end success below threshold |
| AC-12.4 | 高於閾值時回報 QEC-W001 · above-threshold warning |
| AC-12.5 | 資源報告：光子數、光源數、fusion 數、執行時間；15-to-1 蒸餾開/關兩種 · resource reports |
| AC-12.6 | T3 結果的 provenance trace 可展開到 T0 元件與參數，approximation chain 為 T0→T1→T2→T3 · full trace from T3 (§9.5) |

#### CP13 — 實驗模式與儀表板 v2 · Experiment Mode and Dashboard v2

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-13.1 | §18 每個 effect 都修改物理參數（以 provenance 差異驗證），不修改結果 · effects change physics only |
| AC-13.2 | E1–E8 的趨勢方向測試 · E1–E8 trends |
| AC-13.3 | 儀表板 Device 3D、QEC、Experiments、Calibration 頁通過 Playwright；ε 與溫度旋鈕觸發重算 · dashboard v2 |
| AC-13.4 | 3D 效能（§20.1）以 headless 量測 frame time（CI 只檢查不報錯；效能於 bench 中記錄）· 3D performance recorded |
| AC-13.5 | 儀表板 Provenance 與 Twin 頁通過 Playwright；Provenance 頁對 T2/T3 結果顯示「已丟棄的資訊」清單 · provenance and twin pages |

#### CP14 — 對照與延伸 · Comparisons and Extensions

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-14.1 | SPDC 對照：以 SPDC 源取代 QD 跑 Bell、Grover-2，報告多對事件造成的差異 · SPDC comparison report |
| AC-14.2 | Postselected CZ 路線跑 Bell、Grover-2，與 FBQC 比較成功率與資源 · route comparison |
| AC-14.3 | （選配）QD 自旋 cluster 源（Lindner–Rudolph）作為資源態產生器插件，L0 產生理想線性 cluster · optional spin-photon source |

#### CP15 — 跨架構 · Cross-Architecture

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-15.1 | `devices/superconducting/sc_minimal.qhdl.yaml`：transmon（Duffing 振子，含漏到 \|2⟩）、DRAG 脈衝單 qubit 閘、flux-pulse CZ，由 Lindblad（T1、Tφ）求解 · transmon model |
| AC-15.2 | `devices/trapped_ion/ion_minimal.qhdl.yaml`：兩個 ⁴⁰Ca⁺ 或 ¹⁷¹Yb⁺、Raman/雷射單 qubit 閘、Mølmer–Sørensen 閘（含聲子模），由 Hamiltonian 求解 · ion model |
| AC-15.3 | 同一個 Bell 電路在三種架構產生三種不同 PIR，皆通過各自 schema；L0 結果皆為理想 Bell · same circuit, three PIRs |
| AC-15.4 | 共用介面（§6.5、§12.1）未出現光量子專屬欄位（以 lint 規則檢查）· no photonic leakage into shared interfaces |
| AC-15.5 | 超導與離子阱模型以 plugin 套件實作（§5.5 entry points），不修改核心，並通過 `qcsope.testing.plugin_suite` · architectures as plug-ins |

#### CP16 — 效能與 v1.0 · Performance and v1.0

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-16.1 | NumPy 參考 kernel 通過全部 conformance 向量，且不含編譯器的環境可安裝並執行（C++ 版本曾通過同一組向量，已由 §23.6 移除）· the NumPy reference kernels pass all conformance vectors, and the package installs and runs without a compiler (the C++ version passed the same vectors before §23.6 removed it) |
| AC-16.2 | §24.6 所有預算在參考機器上達成（bench 報告）· all budgets met |
| AC-16.3 | Mojo 準備度稽核：自動檢查 §23.5 規則 1–7（AST lint），零違規 · Mojo readiness audit |
| AC-16.4 | 文件：README、教學範例 01–12、中英 API 文件完整 · docs complete |

#### CP17 — 對應現實元件（V2）· Real-Component Mapping (V2)

**[中]** 讓任何元件能綁定真實型號與製程，並保持對新元件標準的彈性（§12.6.1–12.6.3）。

**[EN]** Let any component bind to real parts and processes, while staying flexible for new component standards (§12.6.1–12.6.3).

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-17.1 | 每個 photonic component type 至少一個 capability profile；profile 版本遷移函式有測試（major 版升級）· profiles and migrations |
| AC-17.2 | 新增一個新型號只需新增一個 `.part.yaml`：測試以一個未見過的範例零件檔驗證，不改任何程式碼即可綁定、模擬並出現在 BOM · new part with data only |
| AC-17.3 | `binding` 的 typ/min/max/distribution 四種 spec_point 正確轉為 design/fabrication 值；provenance 記錄零件版本與 sha256 · binding semantics |
| AC-17.4 | `qcsope bom` 輸出 CSV/JSON，數量與 QHDL 一致；obsolete 零件發出警告 · BOM export |
| AC-17.5 | PDKAdapter 範例 plugin（開放的示範製程參數）：layer stack → 材料模型；process corners → fabrication 層 · PDK adapter |
| AC-17.6 | GDS 匯出再匯入往返後拓樸不變；`check_layout_vs_qhdl` 能偵測故意斷開的連線 · layout round trip and LVS check |
| AC-17.7 | V2 run 的 manifest 為 `twin_level = "V2"`，`suggest_parts` 依 §17 敏感度提出替換建議 · V2 runs and part suggestions |
| AC-17.8 | 一鍵切換：同一個 QHDL 檔與同一組指令，切換資料包後零件、PDK、分身、儀器與 BOM 全部改用新資料，切回後裝置雜湊不變；替代資料一律標示 · one-step switch to real data and back, with stand-in data always labelled |
| AC-17.9 | 整機 3D：由 QHDL 組出整台機器；放不下、重疊、光纖太短時回報 HW-E007 與差多少 mm · whole machine in 3D with strict conflict reports |

#### CP18 — 真實 Driver 與資料孿生（V3）· Real Drivers and Data Twin (V3)

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-18.1 | Driver plugin 框架：entry point 載入、`driver_api` 版本檢查、transport 抽象（VISA/SCPI、serial、TCP）· driver framework |
| AC-18.2 | 六類 driver（雷射、EO 調變器、加熱器、旋轉台、探測器/時間標記器、FPGA 時序）各有一個參考 plugin 與協定模擬器，conformance 測試在 CI 通過 · reference drivers with protocol simulators |
| AC-18.3 | `SafetyLimits` 擋下超出 design 範圍的寫入（HW-E001）；`dry_run` 不送出任何指令 · safety and dry run |
| AC-18.4 | `TwinBuilder` 從 hardware 格式的量測資料集（以 MockLab 匯出模擬，或使用者提供的真實資料）回收參數並寫成 instance/calibration overlay，含不確定度 · twin from measurement data |
| AC-18.5 | 刻意移除一個物理效應後擬合，`model_discrepancy` 超過門檻並在報告中標示「模型可能缺少物理效應」· missing-physics detection |
| AC-18.6 | 真實硬體測試以 `@pytest.mark.hardware` 標記，CI 預設跳過，可在連接設備的電腦上手動執行 · hardware-marked tests |

#### CP19 — 閉環校正 · Closed-Loop Calibration

| AC | 驗收條件 Acceptance criterion |
|---|---|
| AC-19.1 | MockLab 上 `ClosedLoopCalibrator` 自動執行：注入漂移後，數個循環內 TVD 回到門檻以下 · loop converges under drift |
| AC-19.2 | 真實後端預設 `require_human_approval=True`，沒有確認時不寫入新控制量（以 mock transport 驗證）· human approval gate |
| AC-19.3 | 每次循環的 calibration overlay 有版本與時間戳，可回溯到任一循環的狀態 · versioned calibration history |
| AC-19.4 | 漂移追蹤依校正過期時間（QHDL-W003）與量測到的漂移率排程下一次校正 · drift-driven scheduling |

---

## 26. 風險與開放問題 · Risks and Open Issues

| # | 風險 Risk | 影響 Impact | 對策 Mitigation |
|---|---|---|---|
| R1 | 以文獻參數，FBQC 遠高於閾值，QEC 無法展示改善 · above threshold with literature parameters | 無法以「今日參數」展示 QEC 效益 · cannot show benefit with today's parameters | 依 P8 如實回報，`projected_10x` 也仍高於閾值（平均 edge erasure 0.997）；低於閾值時的改善以參數掃描與近理想裝置展示（AC-11.6、AC-11.8）· report honestly; `projected_10x` is still above threshold (mean edge erasure 0.997); improvement below threshold is shown by parameter sweeps and a near-ideal device |
| R2 | 無 QEC 的 MBQC 電路因 fusion 失敗而 abort 率極高 · very high abort rate without QEC | Grover-3、Shor 的 accepted shots 太少 · too few accepted shots | 多工（§10.5）；必要時把 `min_success_probability` 調低並延長執行；回報硬體成本 · multiplexing; longer runs; report cost |
| R3 | T1 live qubits 超過 24 · live width > 24 | 記憶體不足 · memory | 排程器以「最小 live width」為次要目標；Shor 用 iterative 變體（5 個邏輯 qubit）· scheduler minimizes width; iterative Shor |
| R4 | 文獻數值記錯 · mis-remembered literature values | 校準錯誤 · wrong calibration | `[verify]` 流程（§0、§22）；未核對者不得作為 CI 閘門 · verify process; unverified data never gates CI |
| R5 | Windows 上 multiprocessing 與長時間執行的穩定性 · Windows multiprocessing stability | overnight 執行失敗 · overnight failure | spawn-safe 設計、定期 checkpoint、resume（AC-10.6）· spawn-safe, checkpoints, resume |
| R6 | 6-ring / 編碼 fusion 的晶格建構細節複雜 · lattice construction complexity | CP11 延誤 · delay | 先做 2D 鍵滲流與 RHG 電路層模型，再做 6-ring；以 C14 驗證 · stage via simpler models first |
| R7 | 模型層級之間不一致 · inconsistency across tiers | 結論錯誤 · wrong conclusions | P5 的交叉驗證測試（T0↔T1、T1↔T2、T2↔T3）· cross-tier tests |
| R8 | 真實元件與標準快速迭代 · real components and standards iterate quickly | 零件與 driver 過時 · parts and drivers go stale | capability profile 版本化、零件為資料檔、driver 為 plugin、lifecycle 欄位（§12.6）· versioned profiles, data-only parts, plug-in drivers, lifecycle field |
| R9 | 使用者誤以為 T2/T3 保留全部物理細節 · users assume T2/T3 keep all physics | 過度解讀結果 · over-interpreted results | Provenance trace 與「已丟棄資訊」顯示（P9、§9.5）· provenance trace and discarded-information display |
| R10 | 相關雜訊使參數化萃取成本上升 · correlated noise raises extraction cost | 執行時間超出預算 · budgets exceeded | 只對慢變數做網格、快變數逐軌跡抽樣；必要時宣告 independence_assumption（§9.6）· grid slow variables only; declared approximations |

**[中]** 開放問題（實作時決定並以 PR 更新本 spec）：
- O1：GHZ-3 產生器採用 Varnava 方案或 Gubarev et al. 2020 的改良方案（成功率較高）——預設前者，CP6 評估後者。
- O2：QD 中心波長是否加入頻率轉換到 1550 nm（Weber et al., Nat. Nanotechnol. 14, 23 (2019) `[verify]`）以降低光纖延遲損耗——作為 preset 選項於 CP11 評估。
- O3（已決定，0.3.1）：MWPM 使用外部套件 PyMatching（§14.4、§23.6）。

**[EN]** Open questions (decide during implementation and update this spec by PR):
- O1: GHZ-3 generator: Varnava scheme or the improved Gubarev et al. 2020 scheme (higher success) — default the former; evaluate the latter in CP6.
- O2: Whether to add QD frequency conversion to 1550 nm (Weber et al., Nat. Nanotechnol. 14, 23 (2019) `[verify]`) to reduce fiber-delay loss — evaluate as a preset option in CP11.
- O3 (decided, 0.3.1): MWPM uses the external package PyMatching (§14.4, §23.6).

---

## 27. 附錄 · Appendices

### A. 方程式速查 · Equation Reference

```
Retardance            Γ = 2π (n_e − n_o) d / λ
Waveplate Jones       J(θ,Γ) = R(−θ) diag(e^{−iΓ/2}, e^{iΓ/2}) R(θ)
Coupler               S = [[cos κL, i sin κL], [i sin κL, cos κL]]
Thermo-optic          Δφ = (2π/λ)(dn/dT) ΔT L
Pockels               Δφ = π V / V_π
Loss                  η = 10^{−α_dB L / 10}
Boson amplitude       ⟨t|U|s⟩ = Perm(U[t,s]) / √(Π s_i! Π t_j!)
HOM                   P(1,1) = (1 − |⟨ξ_a|ξ_b⟩|²) / 2
QD indistinguish.     M = γ / (γ + 2γ*)
Debye–Waller          B² = exp(−∫ J(ω)/ω² coth(ħω / 2k_BT) dω)
Threshold POVM        Π_off = (1−p_d) Σ_n (1−η)^n |n⟩⟨n|
Lindblad              dρ/dt = −(i/ħ)[H,ρ] + Σ_k γ_k (L_k ρ L_k† − ½{L_k†L_k, ρ})
MBQC step             J(α) = H Rz(α);  measure at (−1)^{s_X} α + s_Z π
Multiplexing          p_eff = 1 − (1 − p)^M,  switch-tree transmission η_sw^{⌈log₂M⌉}
Grover success        sin²((2k+1)θ),  sin θ = 1/√N
Distillation 15→1     p_out ≈ 35 p_in³
Fiber delay           L = c Δt / n_g
```

### B. 錯誤碼總表 · Error Code Index

| 前綴 Prefix | 範圍 Scope | 定義位置 Defined in |
|---|---|---|
| QHDL-E/W | 硬體描述 · hardware description | §6.6 |
| COMP-E | 編譯器 · compiler | §10.9 |
| COMP-E071 | 未知的 PIR 方言，或沒有該架構的路徑產生器 plugin · unknown PIR dialect, or no path-generator plug-in for the architecture | §5.5 |
| COMP-W050 | 目標只能近似達到（控制合成殘差）· target only approximately reachable (control-synthesis residual) | §10.9 |
| COMP-W060 | postselected CZ 在已知模型下的殘餘不保真度 · known-model residual infidelity of a post-selected CZ | §10.9 |
| COMP-W061 | 分光比合成殘差 · split-ratio synthesis residual | §10.9 |
| COMP-W062 | 串接 postselected CZ：符合計數不再保證前面的閘成功 · cascaded post-selected CZ: a coincidence no longer guarantees the earlier gates succeeded | §10.9 |
| COMP-W070 | plugin 架構的單一閘或整個電路在已知模型下的殘餘不保真度 > 1e-4 · known-model residual infidelity of a plug-in architecture gate or of the whole circuit above 1e-4 | §5.5 |
| CIRC-E001 | 電路的 qubit／clbit 索引或數量不合法 · invalid qubit or clbit index or count | §10.1 |
| CIRC-E002 | 未知或不支援的電路操作或參數 · unknown or unsupported circuit operation or argument | §10.1 |
| PHYS-E001 | 物理模型缺少所需參數 · physics model is missing a required parameter | §6.5 |
| PHYS-E002 | 未知或尚未實作的物理模型 · unknown or not yet implemented physics model | §6.5 |
| PHYS-E003 | 模式求解失敗（找不到導模）· mode solving failed (no guided mode) | §7.2 |
| PHYS-E004 | 物理作用的形狀或數值不一致，或 S 參數檔在該波長不能使用 · inconsistent shape or value of a physical action, or an S-parameter file that cannot be used at the wavelength | §6.5、§7.18 |
| KERNEL-E001 | kernel 後端不可用或 ABI 不符 · kernel backend unavailable or ABI mismatch | §8.6 |
| SIM-E001 | T0 光子數或模式數超出上限 · T0 photon/mode limit exceeded | §8.1 |
| SIM-E002 | 主方程式積分失敗 · master-equation integration failed | §8.2 |
| SIM-E003 | T1 live qubits 或 T3 邏輯 qubit 超出上限 · T1 live-qubit or T3 logical-qubit limit exceeded | §8.3、§8.5 |
| SIM-E004 | Instrument 違反 CP、單一 outcome TNI 或整體 TP 條件 · instrument violates CP, per-outcome TNI or whole-instrument TP | §9 |
| SIM-E010 | 沒有該架構的通道萃取 plugin · no channel-extractor plug-in for the architecture | §5.5 |
| SIM-E011 | 萃取的機率總和不為 1 · extracted probabilities do not sum to 1 | §9 |
| BACK-E002 | 光路無法組裝（迴圈、缺元件）· optical network cannot be assembled (loop, missing component) | §12.2 |
| BACK-E003 | 後端收到不合法的請求（shots、seed、程式種類、tier），或不能覆寫的結果資料夾 · invalid backend request (shots, seed, program kind, tier) or a result folder that may not be overwritten | §12.1、§21.1 |
| BACK-E004 | 驅動不支援的控制或通道 · control or channel not supported by the drivers | §12.3 |
| BACK-E005 | 序列器尚未設定序列 · the sequencer has no sequence configured | §12.3 |
| BACK-E006 | 致動器逾時（旋轉台等）· actuator timeout (rotation mount etc.) | §12.3 |
| CAL-E001 | 校正擬合失敗或參數不可辨識 · calibration fit failed or parameters unidentifiable | §12.5 |
| CAL-E002 | 未知的校正流程，或裝置缺少流程所需的元件 · unknown calibration routine, or the device lacks a component it needs | §12.5 |
| PIR-E001..E005 | PIR schema / 目標不存在 / 範圍 / 版本 / 雜湊不符 · schema / target / range / version / hash mismatch | §11 |
| QEC-W001 | 高於閾值 · above threshold | §15 |
| QEC-W002 | 閾值判定不確定（d 與 d+2 的差異不顯著）· threshold verdict inconclusive (d vs d+2 not significant) | §15 |
| EXP-E001 | 實驗模式：未知的效果、溫度位置或 mode，或效果對該元件型別或其精度層級沒有作用 · experiment mode: unknown effect, temperature location or mode, or effect without influence on the component type or at its fidelity level | §18 |
| EXP-E002 | 實驗模式：元件缺少效果所需的參數，無法求得目前值 · experiment mode: the component lacks the parameter the effect needs | §18 |
| EXP-E003 | 實驗模式：注入值超出物理範圍（例如負溫度、非正頻寬、負 g2）· experiment mode: injected value outside the physical range | §18 |
| EXP-E004 | 實驗模式：注入路徑由 runtime 層、校正值或 S 參數檔決定，注入不會有作用 · experiment mode: the path is set by the runtime layer, a calibrated value or an S-parameter file, so the injection would have no effect | §18 |
| HW-E001..E010 | E001 安全限制、E002 driver 版本、E003 transport、E004 零件綁定、E005 profile 不符、E006 零件檔與 S 參數檔、E007 PDK／版圖／組裝、E008 量測資料集、E009 未經人工確認、E010 資料包 · safety limit, driver version, transport, part binding, profile mismatch, part file or S-parameter file, PDK / layout / assembly, measurement dataset, missing approval, data pack | §12.6 |
| IdealLeakError | 物理層呼叫理想閘 · ideal gate called from a physical tier | §24.3 |

### C. 名詞對照 · Glossary

| 中文 | English | 說明 Note |
|---|---|---|
| 雙軌編碼 | dual-rail encoding | 一個光子在兩個空間模式之一 · one photon in one of two modes |
| 偏振編碼 | polarization encoding | \|H⟩、\|V⟩ |
| 融合 | fusion | 兩光子 Bell 量測，用於連接資源態 · two-photon Bell measurement joining resource states |
| 資源態 | resource state | GHZ-3、6-ring 等小型糾纏態 · small entangled states |
| 預告 | heralding | 以輔助偵測確認事件成功 · confirming success via ancilla detection |
| 前饋 | feed-forward | 依量測結果即時調整後續操作 · adapting later operations to outcomes |
| 抹除 | erasure | 已知位置的錯誤（如光子遺失）· error at a known location |
| 不可區分性 | indistinguishability | 光子內部態的重疊 · internal-state overlap |
| 數位孿生 | digital twin | 名義參數 + 校正參數 · nominal + calibration parameters |
| 多工 | multiplexing | 平行嘗試 + 開關選擇成功者 · parallel attempts + switching |
| 量測式量子計算 | MBQC | measurement-based quantum computing |
| 魔術態 | magic state | 用於邏輯 T 閘 · for logical T gates |

### D. Mojo / C++ 準備度檢查表 · Mojo / C++ Readiness Checklist

- [ ] 所有 kernel 在 `kernels/` 且符合 §8.6 簽名 · all kernels in `kernels/` with §8.6 signatures
- [ ] 無 pickle、eval、exec、metaclass、monkeypatch · none of these
- [ ] 所有 dataclass frozen + slots，欄位型別明確 · frozen+slots dataclasses with explicit types
- [ ] Kernel 不自行產生亂數 · kernels draw no randomness
- [ ] conformance 向量覆蓋邊界情況（n=0、n=1、最大尺寸）· conformance vectors cover edge cases
- [ ] JSON / NPZ 交換格式有 schema 與版本 · versioned schemas

### E. 預設參數表（literature_2026）· Default Parameters

**[中]** 見 §5.2 元件表；`devices/photonic/presets/literature_2026.yaml` 列出 preset 覆寫的值，各附文獻 key 與 verified 狀態；其餘預設值在裝置檔與 §5.2。

**[EN]** See the §5.2 component table; `devices/photonic/presets/literature_2026.yaml` lists the values the preset overrides, each with a bibliography key and verified status; the other defaults are in the device files and §5.2.

| 參數 Parameter | 預設 Default | 來源 Source |
|---|---|---|
| `environment.chip_temperature.correlation_time` | 60 s | §7.14 規則 1 · rule 1（§7.16 s–min） |
| `environment.room_temperature.correlation_time` | 600 s | §7.14 規則 1 · rule 1（§7.16 s–min） |

### F. 參考文獻 · Bibliography

**[中]** 標示 `[verify]` 的條目必須在首次使用前核對（§0）。

**[EN]** Entries tagged `[verify]` must be checked before first use (§0).

1. Aaronson, S. & Gottesman, D. Improved simulation of stabilizer circuits. *Phys. Rev. A* 70, 052328 (2004).
2. Arbabi, A. & Goddard, L. L. Measurements of the refractive indices and thermo-optic coefficients of Si₃N₄ and SiOₓ using microring resonances. *Opt. Lett.* 38, 3878 (2013). `[verify]`
3. Bartolucci, S. et al. Fusion-based quantum computation. *Nat. Commun.* 14, 912 (2023).
4. Bayerbach, M. J., D'Aurelio, S. E., van Loock, P. & Barz, S. Bell-state measurement exceeding 50% success probability with linear optics. *Sci. Adv.* 9, eadf4080 (2023).
5. Browne, D. E. & Rudolph, T. Resource-efficient linear optical quantum computation. *Phys. Rev. Lett.* 95, 010501 (2005).
6. Ciddor, P. E. Refractive index of air: new equations for the visible and near infrared. *Appl. Opt.* 35, 1566 (1996).
7. Cogan, D. et al. Deterministic generation of indistinguishable photons in a cluster state. *Nat. Photon.* 17, 324 (2023). `[verify]`
8. Danos, V., Kashefi, E. & Panangaden, P. The measurement calculus. *J. ACM* 54, 8 (2007).
9. Delfosse, N. & Nickerson, N. H. Almost-linear time decoding algorithm for topological codes. *Quantum* 5, 595 (2021).
10. Delfosse, N. & Zémor, G. Linear-time maximum likelihood decoding of surface codes over the quantum erasure channel. *Phys. Rev. Research* 2, 033042 (2020).
11. Ewert, F. & van Loock, P. 3/4-efficient Bell measurement with passive linear optics and unentangled ancillae. *Phys. Rev. Lett.* 113, 140403 (2014).
12. Fowler, A. G., Mariantoni, M., Martinis, J. M. & Cleland, A. N. Surface codes: towards practical large-scale quantum computation. *Phys. Rev. A* 86, 032324 (2012).
13. Ghosh, G. Dispersion-equation coefficients for the refractive index and birefringence of calcite and quartz crystals. *Opt. Commun.* 163, 95 (1999). `[verify]`
14. Graffitti, F. et al. Independent high-purity photons created in domain-engineered crystals. *Optica* 5, 514 (2018). `[verify]`
15. Grice, W. P. Arbitrarily complete Bell-state measurement using only linear optical elements. *Phys. Rev. A* 84, 042331 (2011).
16. Griffiths, R. B. & Niu, C.-S. Semiclassical Fourier transform for quantum computation. *Phys. Rev. Lett.* 76, 3228 (1996).
17. Gubarev, F. V. et al. Improved heralded schemes to generate entangled states from single photons. *Phys. Rev. A* 102, 012604 (2020). `[verify]`
18. Hong, C. K., Ou, Z. Y. & Mandel, L. Measurement of subpicosecond time intervals between two photons by interference. *Phys. Rev. Lett.* 59, 2044 (1987).
19. Kiraz, A., Atatüre, M. & Imamoğlu, A. Quantum-dot single-photon sources: prospects for applications in linear optics quantum-information processing. *Phys. Rev. A* 69, 032305 (2004).
20. Knill, E., Laflamme, R. & Milburn, G. J. A scheme for efficient quantum computation with linear optics. *Nature* 409, 46 (2001).
21. Korzh, B. et al. Demonstration of sub-3 ps temporal resolution with a superconducting nanowire single-photon detector. *Nat. Photon.* 14, 250 (2020). `[verify]`
22. Lindner, N. H. & Rudolph, T. Proposal for pulsed on-demand sources of photonic cluster state strings. *Phys. Rev. Lett.* 103, 113602 (2009).
23. Liyanage, N., Wu, Y., Deters, A. & Zhong, L. Scalable quantum error correction for surface codes using FPGA. *IEEE QCE* (2023). `[verify]`
24. Luke, K. et al. Broadband mid-infrared frequency comb generation in a Si₃N₄ microresonator. *Opt. Lett.* 40, 4823 (2015). `[verify]`
25. Malitson, I. H. Interspecimen comparison of the refractive index of fused silica. *J. Opt. Soc. Am.* 55, 1205 (1965).
26. Martín-López, E. et al. Experimental realization of Shor's quantum factoring algorithm using qubit recycling. *Nat. Photon.* 6, 773 (2012).
27. Menssen, A. J. et al. Distinguishability and many-particle interference. *Phys. Rev. Lett.* 118, 153603 (2017). `[verify]`
28. Miller, D. M., Maslov, D. & Dueck, G. W. A transformation based algorithm for reversible logic synthesis. *Proc. DAC* (2003).
29. Nazir, A. & McCutcheon, D. P. S. Modelling exciton–phonon interactions in optically driven quantum dots. *J. Phys.: Condens. Matter* 28, 103002 (2016). `[verify]`
30. O'Brien, J. L. et al. Demonstration of an all-optical quantum controlled-NOT gate. *Nature* 426, 264 (2003).
31. Prevedel, R. et al. High-speed linear optics quantum computing using active feed-forward. *Nature* 445, 65 (2007).
32. Ralph, T. C., Langford, N. K., Bell, T. B. & White, A. G. Linear optical controlled-NOT gate in the coincidence basis. *Phys. Rev. A* 65, 062324 (2002).
33. Raussendorf, R., Harrington, J. & Goyal, K. A fault-tolerant one-way quantum computer. *Ann. Phys.* 321, 2242 (2006).
34. Reddy, D. V., Nerem, R. R., Nam, S. W., Mirin, R. P. & Verma, V. B. Superconducting nanowire single-photon detectors with 98% system detection efficiency at 1550 nm. *Optica* 7, 1649 (2020). `[verify]`
35. Schwartz, I. et al. Deterministic generation of a cluster state of entangled photons. *Science* 354, 434 (2016).
36. Smolin, J. A., Smith, G. & Vargo, A. Oversimplifying quantum factoring. *Nature* 499, 163 (2013).
37. Somaschi, N. et al. Near-optimal single-photon sources in the solid state. *Nat. Photon.* 10, 340 (2016).
38. Stace, T. M., Barrett, S. D. & Doherty, A. C. Thresholds for topological codes in the presence of loss. *Phys. Rev. Lett.* 102, 200501 (2009).
39. Terhal, B. M. Quantum error correction for quantum memories. *Rev. Mod. Phys.* 87, 307 (2015).
40. Tomm, N. et al. A bright and fast source of coherent single photons. *Nat. Nanotechnol.* 16, 399 (2021).
41. Varnava, M., Browne, D. E. & Rudolph, T. How good must single photon sources and detectors be for efficient linear optical quantum computation? *Phys. Rev. Lett.* 100, 060502 (2008). `[verify]`
42. Wang, C. et al. Integrated lithium niobate electro-optic modulators operating at CMOS-compatible voltages. *Nature* 562, 101 (2018). `[verify]`
43. Wang, H. et al. High-efficiency multiphoton boson sampling. *Nat. Photon.* 11, 361 (2017). `[verify]`
44. Weber, J. H. et al. Two-photon interference in the telecom C-band after frequency conversion of photons from remote quantum emitters. *Nat. Nanotechnol.* 14, 23 (2019). `[verify]`
45. Zelmon, D. E., Small, D. L. & Jundt, D. Infrared corrected Sellmeier coefficients for congruently grown lithium niobate and 5 mol.% magnesium oxide–doped lithium niobate. *J. Opt. Soc. Am. B* 14, 3319 (1997). `[verify]`
46. Zhai, L. et al. Quantum interference of identical photons from remote GaAs quantum dots. *Nat. Nanotechnol.* 17, 829 (2022). `[verify]`
47. Kato, K. & Takaoka, E. Sellmeier and thermo-optic dispersion formulas for KTP. *Appl. Opt.* 41, 5040 (2002). `[verify]`
48. Politi, A., Cryan, M. J., Rarity, J. G., Yu, S. & O'Brien, J. L. Silica-on-silicon waveguide quantum circuits. *Science* 320, 646 (2008).
49. Raghuram, A. P., Mortlock, J. M., Bromley, S. L. & Cornish, S. L. A motorized rotation mount for the switching of an optical beam path in under 20 ms using polarization control. *Rev. Sci. Instrum.* 94, 063201 (2023).
50. Barrett, S. D. & Stace, T. M. Fault tolerant quantum computation with very high threshold for loss errors. *Phys. Rev. Lett.* 105, 200502 (2010).
51. Yong, Z. et al. Power-efficient silicon nitride thermo-optic phase shifters for visible light. *Opt. Express* 30, 7225 (2022).

### G. 修訂紀錄 · Revision History

| 版本 Version | 日期 Date | 變更 Changes |
|---|---|---|
| 0.1.0 | 2026-11-28 | 初版 · initial draft |
| 0.2.0 | 2026-11-28 | 依審核意見 1 修訂 · revised per review 1: 真實硬體路線圖 CP17–CP19 與整合層（§1.2、§12.6）；V1/V2/V3 Digital Twin（§4.5）；QHDL 五層狀態（§6.1、§6.3）；Physical Provenance Trace（P9、§4.3、§9.5）；環境相關性與記憶效應（P10、§7.16、§9.6、§14.2）；Instrument CP-TNI/TP 條件修正（§9.2、§9.3）；硬體感知成本模型（§10.6）；B1/P1 角色（§5.3.1）；模型適用範圍與不確定度（P11、§7.17）；跨架構 plugin（§5.5） · real-hardware roadmap and integration layer, digital-twin levels, five-layer QHDL state, provenance trace, correlated noise, instrument CP-TNI/TP fix, cost model, B1/P1 roles, validity domains, cross-architecture plug-ins |
| 0.2.1 | 2026-12-04 | 工程缺失書 EDR-2026-001 第 5 章修憲 · EDR-2026-001 ch. 5 amendment: 第 6 層暫態 `experiment` 狀態層（D23、§6.3 規則 7、§18 注入契約與 manifest、E1–E8 必經模擬引擎、§23.1、§23.4 拆分 `experiment.core` / `experiment.presets` 且無 `ignore_imports`、§27.B EXP-E001–E004）；plugin 命名空間效應詞彙（§5.5、§27.H）；量子點自旋源詞彙 `spin_dephasing`、`spin_rotation_jitter`、`selection_rule_error`（§27.H） · transient experiment layer, plug-in namespaced vocabulary, QD spin-source terms |
| 0.2.2 | 2026-12-05 | 環境溫度 OU 相關時間 QHDL 鍵 `correlation_time`（§6.1 範例、§6.6 QHDL-E006、§7.14 規則 1–4、§21.1 `environment_assumptions`、§27.E；預設 晶片 60 s、室溫 600 s） · QHDL key `correlation_time` for the chip/room temperature OU processes: parse-time validation (QHDL-E010 / QHDL-E006), defaults 60 s / 600 s recorded in the new RunManifest field `environment_assumptions`, constant temperature when σ = 0, tabletop chip follows the room trajectory |
| 0.2.3 | 2026-12-05 | 元件對環境的作用 `EnvironmentAction`（§6.5 第六種 `ComponentAction` 與規則 1–3、§7.13）：低溫平台與馬達旋轉台成為完整的 `PhysicalComponent`；§27.H 新增物理效應詞彙 `stage_positioning_error`（旋轉台量化殘差、校正偏移與重複性誤差）· component environment action `EnvironmentAction` (§6.5 sixth `ComponentAction` kind and rules 1–3, §7.13): the cryostat stage and the motorized rotation stage become full `PhysicalComponent`s; new §27.H physical-effect term `stage_positioning_error` (rotation-stage quantization residual, calibration offset and repeatability error) (audit SPEC-QHDL-004) |
| 0.2.4 | 2026-12-12 | 文獻校正 · literature correction: §22 C10 由 ≈ 0.69 改為論文實驗值 0.579 ± 0.014（Bayerbach 2023 以兩顆輔助單光子，理論 0.625；舊值不在論文中）；C17 填入 Prevedel 2007 的 145 ± 3 ns；兩篇文獻已對照原文核對，移除 §22 與 §27.F 的 `[verify]`；更正 §27.F Bayerbach 2023 的作者（D'Aurelio、van Loock）· C10 corrected from ≈ 0.69 to the paper's measured 0.579 ± 0.014 (theory 0.625 with two ancillary single photons; the old value is not in the paper); C17 filled with Prevedel 2007's 145 ± 3 ns; both papers checked against the full text, `[verify]` removed in §22 and §27.F; §27.F author list of Bayerbach 2023 corrected (D'Aurelio, van Loock) (audit SPEC-ENV-010) |
| 0.2.5 | 2026-12-18 | 錯誤碼總表補齊 · error-code index completed: §27.B 登記程式已使用但未列出的 23 個碼（BACK-E002–E006、CAL-E001–E002、CIRC-E001–E002、COMP-E071、COMP-W050、COMP-W060–W062、COMP-W070、KERNEL-E001、PHYS-E001–E004、QEC-W002、SIM-E010–E011），意義不變；新增 invariant 測試要求程式碼用到的每個碼都在 §27.B · registers in §27.B the 23 codes the code already raised but the index did not list, with unchanged meanings; a new invariant test requires every code used in the code to be in §27.B (audit SPEC-API-013) |
| 0.2.6 | 2026-12-18 | §19.1 範例改寫為可原樣執行 · §19.1 example made runnable as written: 改用 `p2_fbqc_small`、以 `min_success_probability` 明確降低成功率門檻、Shor 走 `CompileOptions.qec` 邏輯路徑、注入目標改為 p2 的探測器 `fz_d1a`、註解改為實際輸出並說明原因；行為規則不變 · uses `p2_fbqc_small`, lowers the success target explicitly, runs Shor on the logical route, injects into p2's detector `fz_d1a`, and shows real outputs with the reasons; no rule changes (audit SPEC-API-002) |
| 0.2.7 | 2026-12-22 | Plugin override 通道 · plug-in override channel（§5.5）：noise budget 的理想化與單次執行的參數覆寫經 `simulate(program, rd, env, overrides)`、`model(rd, env, overrides)` 與 `component_params(..., overrides=)` 作用在 plugin 架構，不再被拒絕；plugin 可登錄命名空間 noise budget 群組 `ComponentPlugin.noise_groups`；§19.1 Shor 註解改為實際輸出 `(3, 5) 1.0` 並說明 `p_success_per_shot` 是經驗估計 · noise-budget idealizations and per-run parameter overrides reach plug-in architectures through the extractor/model signatures and `component_params(..., overrides=)` instead of being refused; plug-ins may register namespaced noise-budget groups; §19.1 Shor comment shows the real output `(3, 5) 1.0` and explains that `p_success_per_shot` is an empirical estimate (audit SPEC-EXP-006, SPEC-API-002) |
| 0.2.8 | 2026-12-24 | 真實硬體整合層的補充 · additions to the real-hardware layer：資料包與一鍵切換（§12.6.7）、整機 3D 組裝（§12.6.8）、閉環校正的確認／版本／排程規則（§12.6.6）、overlay `attestation`（§6.3 規則 8）、HW-E001..E010 逐項定義（§27.B）、CLI（§19.3）、Machine 頁（§20.2）、選用套件（§23.2）、AC-17.8 與 17.9 · data packs and the one-step switch, whole-machine assembly, approval / history / scheduling rules of the closed loop, overlay `attestation`, HW error codes one by one, CLI, Machine page, extras, AC-17.8 and 17.9 |
| 0.2.9 | 2026-12-25 | 一個光學輸出 port 只能接一個輸入 · one optical output port feeds one input：QHDL-E005 補上輸出端的條件（§6.6），與程式現有的檢查一致（bug.md HW-03）· QHDL-E005 now states the output side too, as the code already checks |
| 0.2.10 | 2026-12-26 | 第二輪審查的更正 · corrections from the round-2 audit (bug-2.md): 介面與目錄改成程式的實際樣子（§7.16、§9.3、§10.1–§10.7、§12.1–§12.2、§13.3、§14.5、§23.1、§23.4）；補上未寫明的規則（§4.4–§4.5、§5.4–§5.5、§6.1–§6.3、§7.3、§7.10、§7.16、§10.5、§10.8、§11、§12.4–§12.6.7、§13.1、§14.1、§15、§18–§21.1、§24.2–§24.4、§27.B）；更正數字（§5.2 與 §6.1 的 R_th 1.2e4 → 3.2e3 K/W，使算出的 P_π 與原本的 ≈ 30 mW 一致；§19.1 範例輸出；§26 R1）· interfaces and the directory tree as they are in the code, rules that were not written down, corrected numbers (§5.2 and §6.1 R_th 1.2e4 → 3.2e3 K/W, so that the computed P_π agrees with the stated ≈ 30 mW; §19.1 example output; §26 R1) |
| 0.3.0 | 2027-01-01 | 以開源套件替換自製模組 · in-house modules replaced by open-source packages（SPEC-OSS-001）：新增 §23.6 替換表、規則與過渡期；§8.2、§8.4、§8.6、§12.6.3、§12.6.4、§14.4、§19.2、§23.2、§23.4、§23.5、AC-16.1、O3 改為替換後的目標；新增授權規則與 CI 檢查；§23.1 補上 `data/journal/`、`tests/golden/` 與 `bug-3.md` · new §23.6 with the replacement table, rules and transition; the listed sections now state the target; licence rules with a CI check; §23.1 gains `data/journal/`, `tests/golden/` and `bug-3.md` |
| 0.3.1 | 2027-01-01 | 依使用者決定 · by the user's decision：MWPM 的核心套件由 Fusion Blossom 改為 PyMatching，Fusion Blossom 改為只供比對（§14.4、§23.2、§23.4、§23.6、O3）；0.3.0 寫「PyMatching 每個 shot 都要重建匹配圖」是錯的，已刪除；校正擬合改為收斂到捨入誤差，因此基準檔中四個「校正後 TVD」重新凍結（變化 ≤ 8e-10）· PyMatching replaces Fusion Blossom as the core MWPM package and Fusion Blossom becomes the reference; the statement in 0.3.0 that PyMatching's graph has to be rebuilt for every shot was wrong and is gone; the calibration fits now converge to rounding error, so the four "TVD after calibration" numbers of the baseline were frozen again (changes ≤ 8e-10) |
| 0.3.2 | 2027-01-02 | §23.6 的替換完成後，規格改為程式的現況 · the specification describes the code after the replacements of §23.6：新增 §7.18（S 參數檔與 `photonic_subcircuit`）；§12.3 補上 EO、調諧、延遲台、雷射與唯讀儀器的介面及三條規則；§12.6.3 改寫版圖規則（兩種引擎、任何彎曲半徑、直角轉彎）；§12.6.4 規則 6–10（離線驅動、QCoDeS、廠商 SDK、預設人工確認、讀回）；§8.4 與 §21.1 的 Stim 版本；§14.4 的整批解碼；§19.2 的 QASM 子集與拒絕條件；D3、§8、§23.1、§23.2、§23.4–§23.6、§24.4、§25（CP16、AC-16.1）移除過渡期文字並補上新檔案、extras 與 CI 工作；§18 與 §27.B 的 EXP-E004、HW-E006、PHYS-E004 · new §7.18 (S-parameter files and `photonic_subcircuit`); §12.3 gains the EO, tuning, delay, laser and read-only interfaces and three rules; §12.6.3 rewrites the layout rules (two engines, any bend radius, square corners); §12.6.4 rules 6–10 (offline drivers, QCoDeS, vendor SDKs, approval by default, read-back); the Stim version in §8.4 and §21.1; batch decoding in §14.4; the QASM subset and what it refuses in §19.2; D3, §8, §23.1, §23.2, §23.4–§23.6, §24.4 and §25 (CP16, AC-16.1) lose the wording of the transition and gain the new files, extras and CI jobs; EXP-E004, HW-E006 and PHYS-E004 in §18 and §27.B |

### H. Provenance 受控詞彙 · Provenance Controlled Vocabulary

**[中]** `effects_included`、`effects_excluded` 與 `ApproximationStep.discarded` 只能使用 `qcsope/provenance/vocabulary.py` 中定義的詞彙，新增詞彙需同時更新本表。

**[EN]** `effects_included`, `effects_excluded` and `ApproximationStep.discarded` may only use terms defined in `qcsope/provenance/vocabulary.py`; adding a term requires updating this table.

**[中]** 例外：跨架構 plugin 的物理效應使用 §5.5 的命名空間詞彙 `<namespace>:<term>`，由 plugin 登錄，不列於本表。

**[EN]** Exception: physical effects of cross-architecture plug-ins use the namespaced terms `<namespace>:<term>` of §5.5, registered by the plug-in and not listed in this table.

| 類別 Category | 詞彙 Terms |
|---|---|
| 物理效應 Physical effects | `material_dispersion`, `waveguide_loss`, `material_absorption`, `surface_scattering`, `coupler_imbalance`, `thermal_crosstalk`, `temperature_drift`, `vibration_phase_noise`, `fab_variation`, `source_inefficiency`, `multiphoton_emission`, `phonon_dephasing`, `spectral_diffusion`, `blinking`, `remote_source_mismatch`, `detector_inefficiency`, `dark_counts`, `dead_time_memory`, `timing_jitter`, `switch_loss`, `switch_crosstalk`, `delay_line_loss`, `feedforward_latency`, `decoder_latency`, `spin_dephasing`, `spin_rotation_jitter`, `selection_rule_error`, `stage_positioning_error` |
| 丟棄的資訊 Discarded information | `spatial_field_profile`, `internal_thermal_field`, `internal_spectral_modes`, `fine_grained_timing_correlations`, `inter_primitive_mode_entanglement`, `coherent_error_components`, `non_clifford_detail`, `syndrome_history`, `logical_error_temporal_correlation`, `environment_fast_fluctuations_averaged`, `none` |

---

*本文件結束 · End of document*
