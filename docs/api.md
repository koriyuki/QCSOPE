# QCSOPE API 參考 / API reference

> 本檔由 `python tools/gen_api_docs.py` 從原始碼的雙語 docstring 產生，請勿手動編輯。
> Generated from the bilingual docstrings by `python tools/gen_api_docs.py`; do not edit by hand.

**[中]** 每個公開套件列出其模組說明與 `__all__` 中的名稱（種類、簽名與 docstring 摘要）。完整說明請見
各物件的 docstring（`help(obj)`）與 `spec.md` 對應章節。

**[EN]** Each public package lists its module description and the names in its `__all__` (kind, signature
and docstring summary). See each object's docstring (`help(obj)`) and the matching `spec.md` section for
the full contract.

## 目錄 / Contents

- [`qcsope.frontend`](#qcsopefrontend)
- [`qcsope.algorithms`](#qcsopealgorithms)
- [`qcsope.backends`](#qcsopebackends)
- [`qcsope.compiler`](#qcsopecompiler)
- [`qcsope.hardware`](#qcsopehardware)
- [`qcsope.integration`](#qcsopeintegration)
- [`qcsope.integration.closed_loop`](#qcsopeintegrationclosed_loop)
- [`qcsope.integration.dataset`](#qcsopeintegrationdataset)
- [`qcsope.integration.drift`](#qcsopeintegrationdrift)
- [`qcsope.integration.drivers`](#qcsopeintegrationdrivers)
- [`qcsope.integration.history`](#qcsopeintegrationhistory)
- [`qcsope.integration.twin`](#qcsopeintegrationtwin)
- [`qcsope.physics`](#qcsopephysics)
- [`qcsope.engines`](#qcsopeengines)
- [`qcsope.channels`](#qcsopechannels)
- [`qcsope.kernels`](#qcsopekernels)
- [`qcsope.calibration`](#qcsopecalibration)
- [`qcsope.experiment`](#qcsopeexperiment)
- [`qcsope.analysis`](#qcsopeanalysis)
- [`qcsope.qec`](#qcsopeqec)
- [`qcsope.logical`](#qcsopelogical)
- [`qcsope.results`](#qcsoperesults)
- [`qcsope.validation`](#qcsopevalidation)
- [`qcsope.provenance`](#qcsopeprovenance)
- [`qcsope.testing`](#qcsopetesting)
- [`qcsope.bench`](#qcsopebench)
- [`qcsope.errors`](#qcsopeerrors)
- [`qcsope.units`](#qcsopeunits)
- [`qcsope.rng`](#qcsoperng)

## `qcsope.frontend`

使用者電路介面 QuantumCircuit 與 Logical IR（spec §10.2、§19）。

User circuit front end, ``QuantumCircuit``, and the Logical IR (spec §10.2, §19).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `ClassicalCondition(clbit: 'int', value: 'int' = 1) -> None` | class | 古典條件（spec §10.2）：只有 clbit 等於 ``value`` 時才執行操作 / classical condition: the op runs only when the clbit equals ``value``. |
| `LogicalIR(…)` | class | 邏輯電路 / logical circuit. |
| `LogicalOp(…)` | class | 一個邏輯操作 / one logical operation. |
| `QASMUnsupported(…)` | exception | OpenQASM 3 子集以外的語法（spec §19.2；錯誤碼 CIRC-E002）。 OpenQASM 3 syntax outside the supported subset (spec §19.2; code CIRC-E002). |
| `QuantumCircuit(n_qubits: 'int', n_clbits: 'int \| None' = None, name: 'str' = 'circuit') -> 'None'` | class | 量子電路 / quantum circuit. |
| `from_qasm3(text: 'str', name: 'str' = 'qasm') -> 'QuantumCircuit'` | function | 把 OpenQASM 3 子集轉成 :class:`QuantumCircuit`（spec §19.2）。 Convert an OpenQASM 3 subset to a :class:`QuantumCircuit` (spec §19.2). |
| `has_conditions(ir: 'LogicalIR') -> 'bool'` | function |  |
| `lower_conditions(ir: 'LogicalIR') -> 'LogicalIR'` | function | 把帶 ``condition`` 的操作降為無條件閘 + ``rz_if`` / lower conditioned ops to unconditional gates plus ``rz_if``. |
| `lower_conditions_with_origin(ir: 'LogicalIR') -> 'tuple[LogicalIR, tuple[int, ...]]'` | function | 同 :func:`lower_conditions`，並回傳每個降階操作來自第幾個原始操作（一個條件閘會展開成數個）。 As :func:`lower_conditions`, plus the index of the original op each lowered op came from (one conditioned gate expands into several ops). |
| `prepare_circuit(circuit: 'QuantumCircuit \| LogicalIR') -> 'LogicalIR'` | function | P1：轉為 :class:`LogicalIR`、驗證每個操作，並補上缺少的量測 / to a :class:`LogicalIR`, every op validated, missing measurements added. |
| `with_measurements(ir: 'LogicalIR') -> 'LogicalIR'` | function | 沒有任何量測的電路在末端量測每個 qubit（qubit q → clbit q）；其他電路原樣回傳。 A circuit without any measurement gets one per qubit at the end (qubit q → clbit q); any other circuit is returned unchanged. |

子模組 / submodules:

- `qcsope.frontend.circuit` — ``QuantumCircuit``：Qiskit 風格的流暢 API，不依賴 Qiskit（spec §19.1）。
- `qcsope.frontend.conditions` — 古典條件的降階（spec §10.2 ``ClassicalCondition``）：帶條件的單 qubit 閘 → 無條件的 H、S、S† 與 ``rz_if``（feed-forward 相位），只用角度，不用矩陣。
- `qcsope.frontend.ir` — Logical IR（spec §10.2）：電路的邏輯操作序列，只含閘名、qubit 與角度。
- `qcsope.frontend.prepare` — 編譯前端 P1 的共用步驟（spec §10.1）：所有路線都先經過這裡，行為才會一致。
- `qcsope.frontend.qasm3` — OpenQASM 3 子集讀取器 ``from_qasm3``（spec §19.2，選配）。

## `qcsope.algorithms`

Grover 與 Shor-15（spec §16，CP9–CP10）。

Grover and Shor-15 (spec §16, CP9-CP10).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `MCT(controls: 'tuple[int, ...]', target: 'int') -> None` | class | 多控制 Toffoli：所有 ``controls`` 為 1 時翻轉 ``target``（位元索引）/ flips ``target`` when every control bit is 1 (bit indices). |
| `SUPPORTED_A` | constant | `tuple` |
| `FactorReport(…)` | class | ``shor_factor`` 的結果（spec §16.2）/ result of ``shor_factor``. |
| `ShorOutcome(…)` | class | 後處理結果 / post-processing result. |
| `append_mct(qc: 'QuantumCircuit', controls: 'Sequence[int]', target: 'int') -> 'None'` | function | 多控制 X / multi-controlled X. |
| `append_mcz(qc: 'QuantumCircuit', qubits: 'Sequence[int]') -> 'None'` | function | 多控制 Z（全部為 1 時相位 −1），以相位多項式實作（至多差一個全域相位）。 Multi-controlled Z via its phase polynomial (up to a global phase). |
| `apply_mcts(gates: 'Sequence[MCT]', x: 'int') -> 'int'` | function | 依序套用 / apply in order. |
| `bits_to_int(key: 'str') -> 'int'` | function | 位元串（clbit 0 在左）→ x = Σ_j bit_j 2^j / bitstring (clbit 0 first) → integer. |
| `grover(n_qubits: 'int', marked: 'str', iterations: 'int \| None' = None) -> 'QuantumCircuit'` | function | n = 2 或 3 的 Grover 電路 / Grover circuit for n = 2 or 3. |
| `grover_circuit(n_qubits: 'int', marked: 'int', iterations: 'int \| None' = None) -> 'QuantumCircuit'` | function | spec §16.1 的介面：``marked`` 為整數，位元 i 是 qubit i / spec §16.1 signature with an integer ``marked`` whose bit i is qubit i (``marked = Σ b_i 2^i``). |
| `modmul_permutation(a: 'int', n_mod: 'int', n_bits: 'int') -> 'list[int]'` | function | y ↦ a·y mod N（y < N），其餘 y 不變 / y ↦ a·y mod N for y < N; other y are fixed. |
| `optimal_iterations(n_qubits: 'int') -> 'int'` | function | 最佳迭代次數 ⌊π/(4θ)⌋（θ = asin(2^(−n/2))）/ optimal number of iterations. |
| `shor_circuit(…)` | function | Shor 相位估計電路 / the Shor phase-estimation circuit. |
| `shor_factor(…)` | function | 反覆執行直到找到因數，並回報每 shot 的經驗成功率與其 95 % 區間（spec §16.2）。 Run until factors are found; report the empirical per-shot success and its 95 % interval. |
| `shor_postprocess(measured: 'Sequence[int]', n_count: 'int', N: 'int', a: 'int') -> 'ShorOutcome'` | function | 連分數求週期並驗證 a^r ≡ 1，再以 gcd(a^{r/2} ± 1, N) 求因數；每個量測值獨立嘗試。 Continued fractions for the period, verified by a^r ≡ 1, then gcd(a^{r/2} ± 1, N); each measured value is tried on its own. |
| `shor_success_keys(n_count: 'int' = 3, N: 'int' = 15, a: 'int' = 7) -> 'tuple[str, ...]'` | function | 單一量測值就能求出正確因數的位元串（「r 正確」的事件）/ keys whose single measurement already gives the correct factors (the "r correct" event). |
| `tbs(perm: 'Sequence[int]') -> 'list[MCT]'` | function | Transformation-based synthesis（基本單向版）/ basic unidirectional TBS. |
| `theoretical_success(n_qubits: 'int', iterations: 'int \| None' = None) -> 'float'` | function | 單一標記值的理想成功機率 sin²((2k + 1)θ) / ideal success probability for one marked value. |

子模組 / submodules:

- `qcsope.algorithms.grover` — Grover 搜尋電路（spec §16，CP9）。
- `qcsope.algorithms.revsynth` — 可逆合成：transformation-based synthesis（Miller, Maslov & Dueck, DAC 2003）。
- `qcsope.algorithms.shor` — Shor 分解 15（spec §16.2，CP10）。

## `qcsope.backends`

後端（spec §12）：T0 虛擬後端、經由驅動的真實（抽象）後端、模擬實驗室與 MockLab。

Backends (spec §12): the T0 virtual backend, the real (abstract) backend operating through drivers, the simulated lab and MockLab (a lab with hidden true parameters, CP7). 物理層合約：不得匯入理想閘 / must not import ideal gates.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `BackendCapabilities(…)` | class | 後端能力 / backend capabilities. |
| `BatchPhysics(…)` | class | 一個環境樣本下的物理結果 / physics for one environment sample. |
| `DriverSet(…)` | class | 一組實驗室驅動 / the drivers of one lab. |
| `ExecutionSettings(…)` | class | 執行選項 / execution options. |
| `HiddenSpec(…)` | class | 隱藏擾動的大小 / size of the hidden perturbations. |
| `Job(result: 'Result') -> 'None'` | class | 一次執行（同步完成）/ one run (completes synchronously). |
| `MockLab(…)` | class | 模擬的真實實驗室 / a simulated real lab. |
| `RealBackend(…)` | class | 經由驅動操作的量子電腦 / a quantum computer operated through drivers. |
| `SimulatedLab(…)` | class | 模擬的實驗室 / a simulated lab. |
| `VirtualBackend(…)` | class | 虛擬（模擬）量子電腦 / the virtual (simulated) quantum computer. |
| `apply_control(drivers: 'DriverSet', path: 'str', value: 'float') -> 'None'` | function | 把一個靜態控制量（``元件.欄位``，SI 值）交給對應的驅動 / route one static control to its driver. |
| `apply_pir(drivers: 'DriverSet', pir: 'PhysicalIR') -> 'None'` | function | 把 PIR 交給實驗室：靜態設定 → 慢速驅動；開關時序 → SwitchDriver；整份 → 序列器。整份檢查過 （:func:`check_pir`）才開始寫入，所以被拒絕的 PIR 什麼都不會送出。 Hand a PIR to the lab: static settings → slow drivers; switch timing → SwitchDriver; the whole program → the sequencer. All of it is checked (:func:`check_pir`) before the first write, so nothing of a refused PIR is sent. |
| `batch_physics(…)` | function | 在一個環境樣本下計算探測器光子數分布 / detector photon-number distribution for one sample. |
| `exact_outcomes(…)` | function | 精確的結果機率（點擊樣式 → 解碼）/ exact outcome probabilities. |
| `resume(…)` | function | 從 ``bundle`` 的 job.json 與 progress.json 續跑（``qcsope resume``）/ resume a run. |
| `run_resumable(…)` | function | 在 T1 上以可續跑的方式執行，進度寫入 ``bundle/progress.json`` / run resumably on T1. |

子模組 / submodules:

- `qcsope.backends.architecture` — plugin 架構（超導、離子阱…）的編譯、精確結果與執行（spec §5.5、§12.1；CP15）。
- `qcsope.backends.base` — 共用的後端介面（spec §12.1）：所有架構與真實／虛擬後端共用。
- `qcsope.backends.drivers` — 儀器驅動介面（spec §12.3）/ instrument driver interfaces (spec §12.3).
- `qcsope.backends.executor` — PIR 執行器（T0）：控制設定 → 光路 → 光子數分布 → 探測器事件（spec §8.1、§12.2、§13.1）。
- `qcsope.backends.fbqc` — FBQC 程式在 T1 引擎上的執行（spec §8.3、§10.5，CP8）/ running FBQC programs on the T1 engine.
- `qcsope.backends.lab` — 以模擬裝置實作驅動介面的實驗室（spec §12.4）/ a lab that implements the driver interfaces on a simulated device.
- `qcsope.backends.longrun` — 可中斷與續跑的長時間執行（spec §12.2、§21.1 ``progress.json``，CP10 AC-10.6）。
- `qcsope.backends.mocklab` — MockLab：模擬的真實實驗室（spec §12.4）/ MockLab: a simulated real lab (spec §12.4).
- `qcsope.backends.real` — 真實（抽象）後端（spec §12.3，CP7）/ the real (abstract) backend (spec §12.3, CP7).
- `qcsope.backends.t3` — 有 QEC 的執行：T3 邏輯引擎（spec §8.5、§15、§16.2；CP12）/ runs with QEC on the T3 logical engine.
- `qcsope.backends.virtual` — 虛擬後端（spec §12.1、§12.2 的 CP3 版本）/ the virtual backend (CP3 version of spec §12.1, §12.2).

## `qcsope.compiler`

編譯器（spec §10）：電路 → Physical IR。單 qubit 電路走直接路線（CP3）；多 qubit 電路走 MBQC/FBQC 路線（CP8：P2 原生分解 → P3 量測圖樣 → P4 fusion 網路 → 路徑選擇 → P6 排程）。

Compiler (spec §10): circuit → Physical IR. Single-qubit circuits take the direct route (CP3); multi-qubit circuits take the MBQC/FBQC route (CP8: P2 native decomposition → P3 measurement pattern → P4 fusion network → path selection → P6 scheduling). 物理層合約：不得匯入理想閘 / must not import ideal gates.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `COMPILER_VERSION` | constant | `str` |
| `CliffordTProgram(…)` | class | P2 的 Clifford+T 輸出 / P2's Clifford+T output. |
| `CompileContext(…)` | class | 編譯上下文（spec §10.1）/ compile context. |
| `CompileOptions(…)` | class | 編譯選項（spec §10.1 的子集）/ compile options (subset of spec §10.1). |
| `CompiledProgram(…)` | class | 保留所有中間表示供檢視 / holds every intermediate representation for inspection. |
| `CompilerPass()` | class | 一個編譯 pass（spec §10.1）/ one compiler pass. |
| `LogicalProgram(…)` | class | 有 QEC 執行的編譯結果 / the compiled program of a run with QEC. |
| `MBQCProgram(…)` | class | MBQC/FBQC 編譯結果 / an MBQC/FBQC compilation. |
| `PhysicalIR(…)` | class | Physical IR 程式 / a Physical IR program. |
| `PostselectedProgram(…)` | class | 編譯後的 postselected CZ 程式 / a compiled post-selected CZ program. |
| `QECOptions(…)` | class | 有 QEC 執行（T3）的選項（spec §10.1、§15；CP12）/ options for runs with QEC (T3). |
| `compile(…)` | function | 編譯電路（只用 ``device`` 的已知模型）/ compile a circuit with the device's known model. |
| `compile_circuit(…)` | function | 編譯單 qubit 電路（依序執行 :data:`DIRECT_PASSES`）/ compile a single-qubit circuit. |
| `compile_logical(…)` | function | ``options.qec`` 路線 / the ``options.qec`` route. |
| `compile_mbqc(…)` | function | 以 FBQC 路線編譯 / compile via the FBQC route. |
| `compile_measurement(…)` | function | 量測基元 dr_measure / pol_measure(θ, φ)：bit 0 對應輸入態 \|ψ(θ, φ)⟩（spec §9.4）。 Measurement primitive: bit 0 corresponds to the input state \|ψ(θ, φ)⟩. |
| `compile_postselected(…)` | function | 編譯到 postselected CZ 晶片（只用控制系統的已知模型）/ compile onto the post-selected CZ chip. |
| `compile_readout(…)` | function | 編譯單 qubit 電路，使結果機率對「任何」輸入態都正確：bit 0 對應輸入態 R†\|0⟩。 Compile a single-qubit circuit so that its outcome probabilities are right for *any* input state: bit 0 corresponds to the input state R†\|0⟩. |
| `decompose_clifford_t(circuit: 'QuantumCircuit \| LogicalIR', epsilon: 'float' = 0.001) -> 'CliffordTProgram'` | function | P2：分解為 Clifford+T / decompose to Clifford+T (spec §10.1). |
| `predicted_success(prog: 'AnyProgram') -> 'float'` | function | 已知模型預測的 shot 成功率 / shot success predicted by the known model. |
| `route_cost(prog: 'AnyProgram') -> 'CostVector \| None'` | function | 路線的 CostVector：直接路徑（P6 由已知模型算出）或 FBQC 的程式成本 / a route's CostVector (direct, post-selected or FBQC). |
| `run_passes(…)` | function | 依序執行 ``passes`` / run ``passes`` in order. |
| `select_single_qubit_route(…)` | function | P4.5 單 qubit 路徑搜尋（spec §10.6 的路徑 A 與 B）：靜態 MZI／波片直接路徑、MBQC J-gadget 路徑 （裝置有 fbqc 區塊時）與閘模型晶片（有 gate_model 區塊時）都編譯，以 ``optimization_objective`` 選擇；比較結果寫入程式的 diagnostics。 P4.5 for single-qubit circuits (paths A and B of spec §10.6): the static MZI/waveplate direct path the MBQC J-gadget path (when the device has an fbqc block) and the gate-model chip (when it has a gate_model block) are all compiled and the ``optimization_objective`` picks one; the comparison goes into the program's diagnostics. |
| `validate_pir_against_device(pir: 'PhysicalIR', device: 'Device') -> 'None'` | function | 檢查每個 target 存在、每個值在致動器範圍內、device hash 相符。 Check that every target exists, every value is within actuator range and the device hash matches. |

子模組 / submodules:

- `qcsope.compiler.analytic_cost` — P4.5 成本的 L1 解析層（spec §10.6 ``cost_model_tier="analytic"``，§4.1 L1 列）。
- `qcsope.compiler.angles` — 單 qubit 旋轉的角度代數（四元數），供 P2 分解使用（spec §10.3）。
- `qcsope.compiler.clifford_t` — P2 的 Clifford+T 目標（spec §10.1「{J(α), CZ, Z-measure, X-measure} 或 {Clifford + T}」）。
- `qcsope.compiler.compile` — 編譯管線（spec §10.1）的 CP3 版本：單 qubit 電路 → Physical IR。
- `qcsope.compiler.control` — P5 控制合成的輸出 ``ControlProgram``（spec §4.2、§10.1、§10.7）。
- `qcsope.compiler.dialects` — PIR 方言與架構專屬路徑產生器（spec §5.5、§10.6、§11；CP15）。
- `qcsope.compiler.entry` — 頂層 ``compile()``（spec §10.1）：依 ``CompileOptions`` 與裝置選擇路線，回傳保留所有中間 IR 的程式。
- `qcsope.compiler.fusion` — P4：fusion 網路——以 GHZ-3 資源態與 type-II fusion 建構 MBQC 圖態（spec §10.5）。
- `qcsope.compiler.gate_model` — 閘模型降階（架構中立）：旋轉段 + CZ 序列 + 末端量測。
- `qcsope.compiler.layout` — 找出裝置上單一 qubit 的物理實作（P4.5 的 CP3 子集）。
- `qcsope.compiler.linear_optics` — 閘模型線性光學路線：Ralph postselected CZ（spec §10.1 ``entangling_route = "postselected_cz"``，CP14）。
- `qcsope.compiler.logical_route` — ``CompileOptions.qec`` 路線：邏輯程式（spec §10.1、§15）。
- `qcsope.compiler.mbqc` — MBQC/FBQC 編譯管線（spec §10.1，CP8）/ the MBQC/FBQC compile pipeline (spec §10.1, CP8).
- `qcsope.compiler.modules` — FBQC 模組清單與模組 instrument（spec §10.5–§10.8）/ FBQC module inventory and module instruments.
- `qcsope.compiler.native` — P2 分解：LogicalIR → MBQC 原生指令集 {J(α), CZ, Z 量測}（spec §10.3）。
- `qcsope.compiler.passes` — 編譯 pass 的共同介面（spec §10.1）/ the common compiler-pass interface (spec §10.1).
- `qcsope.compiler.paths` — 架構中立的路徑搜尋介面（spec §10.6）：成本向量、候選路徑、路徑產生器與硬限制。
- `qcsope.compiler.pattern` — P3：MBQC 量測圖樣（Danos–Kashefi–Panangaden measurement calculus，spec §10.4）。
- `qcsope.compiler.pir` — Physical IR（spec §11）：虛擬與真實後端共用的低階程式。
- `qcsope.compiler.plan` — P4.5：物理路徑搜尋與成本模型（spec §10.6）/ P4.5: physical path search and cost model.
- `qcsope.compiler.provenance` — 編譯後程式的 Physical Provenance Trace（spec P9、§9.5；SPEC-PROV-003）。
- `qcsope.compiler.schedule` — P6：排程與 feed-forward（spec §10.8）/ P6: scheduling and feed-forward (spec §10.8).
- `qcsope.compiler.stabilizer` — 符號 stabilizer 表：P4 用來推導 fusion 網路的 Pauli 副產物；計算由 Stim 進行（spec §23.6 PR-2）。
- `qcsope.compiler.synthesis` — 控制合成 P5（spec §10.7）：以控制系統所知的模型反解元件控制量。

## `qcsope.hardware`

QHDL 硬體描述：解析、驗證、五層狀態解析（spec §6，CP1）。

QHDL hardware description: parsing, validation, five-layer state resolution (spec §6, CP1).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DEFAULT_PRESET` | constant | `str` |
| `ENVIRONMENT_INJECTION_KEYS` | constant | `tuple` |
| `REGISTRY` | constant | `dict` |
| `CalibrationOverlay(…)` | class | 一份 overlay 檔 / one overlay file. |
| `Device(…)` | class | 一份 QHDL 裝置（design + fabrication）/ a QHDL device (design + fabrication). |
| `Diagnostic(…)` | class | 一則診斷 / one diagnostic. |
| `DiagnosticList() -> 'None'` | class | 收集診斷的容器 / collector of diagnostics. |
| `FabricationOverlay(…)` | class | 一份 overlay 檔 / one overlay file. |
| `InstanceOverlay(…)` | class | 一份 overlay 檔 / one overlay file. |
| `Overlay(…)` | class | 一份 overlay 檔 / one overlay file. |
| `QHDLValidationError(diagnostics: 'tuple[Diagnostic, ...]') -> 'None'` | exception | QHDL 驗證失敗；``diagnostics`` 含全部診斷（錯誤碼取第一個錯誤）。 QHDL validation failed; ``diagnostics`` holds all of them (code = first error's code). |
| `RealizedDevice(…)` | class | design + fabrication + instance（+ calibration）的具體裝置實體。 A concrete device instance: design + fabrication + instance (+ calibration). |
| `ResolvedParam(…)` | class | 一個參數的有效值與其來源層（spec §6.3）。 Effective value of one parameter and the layer it came from (spec §6.3). |
| `RuntimeState(initial: 'Mapping[str, float] \| None' = None) -> 'None'` | class | 執行期狀態（spec §6.3 規則 4）：目前溫度、馬達位置、控制設定等。 Runtime state (spec §6.3 rule 4): current temperatures, motor positions, control settings. |
| `SourceLayer` | constant | 型別別名 / type alias |
| `TwinLevel` | constant | 型別別名 / type alias |
| `device_from_mapping(…)` | function | 由記憶體中的 QHDL 文件建立裝置（測試與程式產生的裝置用）。 Build a device from an in-memory QHDL document (for tests and generated devices). |
| `get_spec(type_name: 'str') -> 'ComponentSpec \| None'` | function | 依 type 名稱取得規格；未知時先載入 plugin，仍未知則回傳 None。 Spec by type name; on a miss the plug-ins are loaded once, then None if still unknown. |
| `load_device(…)` | function | 載入並驗證 QHDL 裝置（spec §6.6）。有錯誤時拋出 QHDLValidationError；警告存於 ``device.diagnostics``。 Load and validate a QHDL device (spec §6.6). Raises QHDLValidationError on errors; warnings are kept in ``device.diagnostics``. |
| `load_overlay(path: 'str \| Path') -> 'Overlay'` | function | 載入 overlay 檔；格式錯誤時拋出 QHDLValidationError。 Load an overlay file; raises QHDLValidationError on malformed input. |
| `validate_qhdl(path: 'str \| Path', *, now: '_dt.datetime \| None' = None) -> 'list[Diagnostic]'` | function | 回傳 QHDL 檔的全部診斷（不拋出例外），包含 overlay、realize(0) 與每個 preset 的檢查（preset 只列錯誤， 位置以 ``presets[<名稱>]`` 開頭）。 Return every diagnostic of a QHDL file (never raises), including overlay and realize(0) checks and every preset (errors only, their location starts with ``presets[<name>]``). |

子模組 / submodules:

- `qcsope.hardware.binding` — 零件綁定與資料包的掛鉤（spec §6.1 ``binding``、§12.6.2）。
- `qcsope.hardware.canonical` — QHDL 的 canonical JSON 與雜湊（spec §6.6 ``Device.hash``）。
- `qcsope.hardware.device` — ``Device``、``RealizedDevice`` 與五層狀態解析（spec §6.3、§6.6、§4.5）。
- `qcsope.hardware.diagnostics` — QHDL 診斷訊息（spec §6.6）。
- `qcsope.hardware.environment` — QHDL ``environment`` 溫度漂移設定（spec §7.14 規則 1–4、§27.E）。
- `qcsope.hardware.fieldparse` — 把 YAML 欄位解析為 ``FieldValue``（spec §6.2–§6.3）。
- `qcsope.hardware.model` — 已解析的 QHDL 資料結構（spec §6.3–§6.6）。
- `qcsope.hardware.overlays` — 狀態層 overlay 檔（spec §6.1、§6.3）：``*.fab.yaml``、``*.instance.yaml``、``*.cal.yaml``。
- `qcsope.hardware.qhdl_parser` — QHDL 載入與驗證（spec §6.1、§6.6）。
- `qcsope.hardware.registry` — 元件型別註冊表（spec §6.4）。以明確字典實作；plugin 於邊界登錄（spec §5.5、§23.5）。
- `qcsope.hardware.s_parameters` — S 參數檔：QHDL 欄位 ``s_parameters`` 的內容（spec §23.6 PR-7）。
- `qcsope.hardware.thermal` — 晶片熱串擾網路的資料（spec §7.4）：由 QHDL ``thermal`` 區塊與加熱功率求鄰近相移器的溫升。
- `qcsope.hardware.yamlio` — QHDL 的 YAML 讀取：YAML 1.2 數字與布林規則、不接受重複 key 的 safe loader。

## `qcsope.integration`

真實硬體整合層（spec §12.6，CP17–CP19）。

Real-hardware integration layer (spec §12.6, CP17-CP19).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `Assembly(…)` | class | 整台機器 / the whole machine. |
| `BomLine(…)` | class | BOM 的一列 / one BOM line. |
| `CapabilityProfile(…)` | class | 一個版本化的能力描述 / one versioned capability profile. |
| `DataPack(…)` | class | 一個已載入的資料包 / one loaded data pack. |
| `LayoutGraph(…)` | class | 由 GDS 重建的元件與連線 / components and connections rebuilt from a GDS file. |
| `LayoutIO()` | class | GDS 匯出與匯入（spec §12.6.3）/ GDS export and import (spec §12.6.3). |
| `PDKAdapter()` | class | 一個晶圓廠製程（spec §12.6.3）/ one foundry process (spec §12.6.3). |
| `PartBinding(…)` | class | QHDL 的 ``binding``：``{part: "Vendor:PN@Rev", spec_point: typ}``。 |
| `PartCatalog(profiles: 'ProfileRegistry \| None' = None) -> 'None'` | class | 已載入的零件（spec §12.6.2）/ loaded parts (spec §12.6.2). |
| `PartDefinition(…)` | class | 一個零件檔 / one part file. |
| `PartSubstitution(…)` | class | 一項替換建議 / one suggested substitution. |
| `ProfileRegistry(profiles: 'dict[tuple[str, int, int], CapabilityProfile]' = <factory>) -> None` | class | 已載入的 profile；每個型別取最新版 / loaded profiles; the newest version per type is used. |
| `YamlPDK(doc: 'Any', source: 'str', *, origin: 'str' = 'real', sha256: 'str' = '') -> 'None'` | class | 由 ``*.pdk.yaml`` 建立的 PDK / a PDK read from a ``*.pdk.yaml``. |
| `activate(name: 'str', *, persist: 'bool' = True) -> 'DataPack'` | function | 切換資料包：立即對本行程（與之後的子行程）生效，並記住選擇。 Switch packs: takes effect at once in this process (and its later child processes) and is remembered. |
| `active_pack() -> 'DataPack'` | function | 目前作用中的資料包（預設為內建的替代資料）/ the active pack (the built-in stand-ins by default). |
| `assemble(device: 'Device', pack: 'DataPack \| None' = None) -> 'Assembly'` | function | 把裝置組成整台機器（預覽：衝突列在 ``conflicts``；嚴格模式呼叫 ``raise_if_invalid``）。 |
| `bom_lines(…)` | function | 依零件彙總（預設數量 = QHDL 中的元件數）/ one line per part (quantity = components in the QHDL). |
| `bom_warnings(lines: 'list[BomLine]') -> 'list[str]'` | function | 停產、不建議採用、替代或未綁定的零件 / obsolete, NRND, stand-in or unbound parts. |
| `check_design_rules(layout: 'LayoutGraph', pdk: 'PDKAdapter') -> 'list[Diagnostic]'` | function | 檢查線寬、間隙、彎曲半徑，以及不同波導之間的重疊與間距 / check width, gap and bend radius against the PDK's design rules, and overlaps and spacing between separate waveguides. |
| `check_layout_vs_qhdl(layout: 'LayoutGraph', device: 'Device', *, tol_m: 'float' = 2e-09) -> 'list[Diagnostic]'` | function | 版圖與 QHDL 的一致性檢查（類似 LVS）：元件、元件內部、連線與尺寸 / LVS-like check of a layout against the QHDL: components, what is drawn inside them, connections and dimensions. |
| `discover() -> 'dict[str, Path]'` | function | 名稱 → 資料夾；以資料夾名稱為資料包名稱。內建名稱一定指內建資料包，其次是以路徑選用的資料包。 Name → folder, keyed by the folder name. A built-in name always means the built-in pack; a pack chosen by its path comes next. |
| `export_bom(…)` | function | 匯出 BOM（spec §12.6.2）/ export the BOM (spec §12.6.2). Raises: ValueError 未知格式. |
| `export_gdsfactory(device: 'Device', pdk: 'PDKAdapter', path: 'str \| Path') -> 'None'` | function | 以 gdsfactory 把裝置晶片上的部分寫成 GDS；相同輸入產生相同檔案。 Write the on-chip part of a device as GDS with gdsfactory; the same input gives the same file. |
| `export_s_parameters(…)` | function | 把一個線性光學元件目前的模型寫成 Touchstone 檔（293.15 K、e^{+jωt}、無反射、互易）/ write the present model of one linear-optical component as a Touchstone file (293.15 K, e^{+jωt}, reflection-free, reciprocal). |
| `fabrication_overlay(…)` | function | 把製程變異展開成某裝置的 fabrication overlay；S 參數檔描述的是做出來的元件，沒有製程變異 / expand process variation into a device's fabrication overlay; a part described by an S-parameter file is the part as made and has none. |
| `gdsfactory_component(device: 'Device', pdk: 'PDKAdapter') -> 'Any'` | function | 裝置晶片上的部分，為可以接著設計的 ``gdsfactory.Component``。 The on-chip part of a device, as a ``gdsfactory.Component`` that can be developed further. |
| `gdsfactory_pdk(pdk: 'PDKAdapter') -> 'Any'` | function | 製程的 ``gdsfactory.Pdk``：有 GDS 編號的圖層、它們的厚度與高度，以及截面 ``strip``（寬度與最小彎曲半徑）。 The process as a ``gdsfactory.Pdk``: the layers that have a GDS number, their thickness and height, and the cross-section ``strip`` (width and smallest bend radius). |
| `load_pdk(ref: 'str \| Path', *, origin: 'str' = 'real') -> 'PDKAdapter'` | function | 載入 ``*.pdk.yaml``，或以名稱載入 ``qcsope.pdks`` 外掛 / load a ``*.pdk.yaml``, or a ``qcsope.pdks`` plug-in by name. Raises: HardwareError (HW-E007). |
| `open_pack(name: 'str') -> 'DataPack'` | function | 以名稱或路徑載入 / load by name or path. Raises: HardwareError (HW-E010). |
| `register_migration(component_type: 'str', from_major: 'int', to_major: 'int', fn: 'Migration') -> 'None'` | function | 登錄一個 major 版遷移函式（spec §12.6.1：major 變更 MUST 附遷移函式）。 Register a major-version migration (spec §12.6.1: a major change MUST ship one). |
| `resolve_document(…)` | function | 把綁定與資料包轉成 ``data_pack`` 區塊（:mod:`qcsope.hardware.binding` 的解析函式）。 Turn bindings and the active pack into a ``data_pack`` block (the resolver of :mod:`qcsope.hardware.binding`). |
| `suggest_parts(device: 'Device', catalog: 'PartCatalog', objective: 'str') -> 'list[PartSubstitution]'` | function | 對每個元件型別比較目錄中的其他零件，依預測效果排序（只列出會改善者；停產零件不列入）。 Compare the catalog's other parts for every component type and rank them by predicted effect (only improvements; obsolete parts are left out). |

子模組 / submodules:

- `qcsope.integration.assembly` — 整機 3D 組裝：由 QHDL、零件外型與晶片版圖排出整台機器，並嚴格檢查裝得起來（spec §12.6）。
- `qcsope.integration.bom` — 物料清單（BOM）匯出（spec §12.6.2 規則 4、``qcsope bom``）/ bill-of-materials export.
- `qcsope.integration.catalog` — 零件目錄（spec §12.6.2）：讀取 ``*.part.yaml``、依條件搜尋、把 ``binding`` 解析成 QHDL 欄位值。
- `qcsope.integration.closed_loop` — 閉環校正（spec §12.6.6，CP19）/ closed-loop calibration (spec §12.6.6, CP19).
- `qcsope.integration.datapack` — 資料包：把「替代資料」一次換成「真實資料」的開關（spec §12.6）。
- `qcsope.integration.dataset` — 量測資料集（spec §12.6.5）：校正掃描、暗計數與元件量測，存成一個資料夾。
- `qcsope.integration.drift` — 漂移追蹤與下一次校正的時間（spec §12.6.6，AC-19.4）/ drift tracking and the time of the next calibration.
- `qcsope.integration.drivers` — 真實儀器驅動（spec §12.6.4，CP18）/ real instrument drivers (spec §12.6.4, CP18).
- `qcsope.integration.gdsfactory_layout` — 以 gdsfactory 產生晶片版圖（spec §12.6.3）。需要非預設的選配套件 ``[layout-gdsfactory]``。
- `qcsope.integration.history` — 閉環校正的版本紀錄（spec §12.6.6，AC-19.3）/ versioned calibration history (spec §12.6.6, AC-19.3).
- `qcsope.integration.importers` — 內建的零件匯入器（entry point ``qcsope.part_importers``，spec §12.6.2 規則 3）：CSV 與 JSON。
- `qcsope.integration.layout_io` — 晶片版圖的 GDS 匯出、匯入與一致性檢查（spec §12.6.3）。需要選配套件 ``gdstk``。
- `qcsope.integration.mechanical` — 零件的機械外型：尺寸、安裝方式、接點與 CAD 模型（spec §12.6）。
- `qcsope.integration.pdk` — 晶圓廠製程資料（PDK）的轉接（spec §12.6.3）。
- `qcsope.integration.profiles` — 能力描述（capability profile）的載入、檢查與版本遷移（spec §12.6.1）。
- `qcsope.integration.readiness` — 資料包的檢查、待補清單與範本（``qcsope data check``、``qcsope data init``）。
- `qcsope.integration.reference` — 只有外部資料才能做的驗證（``qcsope data verify``）/ checks that only external data make possible.
- `qcsope.integration.suggest` — 零件替換建議（spec §12.6.2 ``suggest_parts``）：以 §17 的敏感度預測換零件後的效果。
- `qcsope.integration.touchstone` — Touchstone（``.sNp``、``.ts``）S 參數檔的讀取與匯出，建立在 scikit-rf 上（spec §23.6 PR-7）。
- `qcsope.integration.twin` — 由量測資料建立數位分身（spec §12.6.5）/ a digital twin from measurement data (spec §12.6.5).

## `qcsope.integration.closed_loop`

閉環校正（spec §12.6.6，CP19）/ closed-loop calibration (spec §12.6.6, CP19).

一次循環 / one loop::

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `ApprovalRequest(…)` | class | 請人確認的內容 / what a person is asked to approve. |
| `ClosedLoopCalibrator(…)` | class | 真實 ↔ 虛擬的閉環校正 / closed-loop calibration between the real and the virtual machine. |
| `ControlChange(control: 'str', circuit: 'str', old: 'float \| None', new: 'float') -> None` | class | 一個控制量的改變（SI）/ the change of one control (SI). |
| `LoopReport(…)` | class | 一次循環的報告 / the report of one loop. |

## `qcsope.integration.dataset`

量測資料集（spec §12.6.5）：校正掃描、暗計數與元件量測，存成一個資料夾。

Measurement datasets (spec §12.6.5): calibration scans, dark counts and component metrology in one folder.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DATASET_SCHEMA` | constant | `str` |
| `DarkCounts(routine: 'str', target: 'str', duration_s: 'float', counts: 'Mapping[str, int]') -> None` | class | 光源關閉時的計數 / counts with the sources off. |
| `MeasurementDataset(…)` | class | 一份量測資料 / one measurement dataset. |
| `Metrology(…)` | class | 一個元件量測值 / one component measurement. |
| `Recorder(drivers: 'DriverSet') -> 'None'` | class | 把校正流程量到的每一點錄成資料集 / records every point the calibration routines measure. |
| `Scan(…)` | class | 一次掃描 / one scan. |

## `qcsope.integration.drift`

漂移追蹤與下一次校正的時間（spec §12.6.6，AC-19.4）/ drift tracking and the time of the next calibration.

下一次校正取兩者中較早的 / the next calibration is due at the earlier of:

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DriftRate(parameter: 'str', rate: 'float', sigma: 'float', tolerance: 'float') -> None` | class | 一個參數的漂移率（SI/s）/ the drift rate of one parameter (SI/s). |
| `DriftTracker(validity_s: 'float', tvd_threshold: 'float', window: 'int' = 6) -> 'None'` | class | 由校正紀錄排程 / schedules from the calibration history. |
| `Schedule(…)` | class | 下一次校正 / the next calibration. |

## `qcsope.integration.drivers`

真實儀器驅動（spec §12.6.4，CP18）/ real instrument drivers (spec §12.6.4, CP18).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DRIVER_API` | constant | `str` |
| `DriverPlugin()` | class | 一種儀器的驅動 / the driver of one kind of instrument. |
| `GuardedInstrument(guard: 'Guard') -> 'None'` | class | ``open_lab`` 交出的每個驅動：只有 spec §12.3 介面的方法，每個寫入都經過同一個 :class:`Guard`。 Every driver that ``open_lab`` hands out: it has only the methods of its spec §12.3 interface, and each write goes through the same :class:`Guard`. |
| `LabConnection(…)` | class | 已開啟的實驗室；離開 ``with`` 時關閉連線 / an open lab; connections close when leaving ``with``. |
| `Limit(lo: 'float', hi: 'float', source: 'str') -> None` | class | 允許範圍（SI）與來源 / the allowed range (SI) and where it comes from. |
| `SafetyLimits(limits: 'Mapping[str, Limit]') -> 'None'` | class | 每個可寫入欄位的限制 / the limit of every writable field. |
| `SdkSimulator()` | class | 廠商 SDK 的替身 / the stand-in for a vendor's SDK. |
| `SdkTransport(address: 'str', target: 'str') -> 'None'` | class | 廠商 SDK 自己管理的連線：不傳送位元組，只保管 SDK 的物件 / a connection that a vendor's SDK manages: it carries no bytes and only holds the object of the SDK. |
| `Simulator()` | class | 儀器端的協定模擬器 / the instrument side of a protocol. |
| `Transport()` | class | 送出與接收位元組 / sends and receives bytes. |
| `ask_at_terminal(text: 'str') -> 'bool'` | function | 在終端機請人確認；沒有輸入時視為不同意 / ask a person at the terminal; no input means no. |
| `check_plugin(plugin: 'DriverPlugin') -> 'list[str]'` | function | 檢查一個外掛；回傳問題清單，空清單表示通過 / check one plug-in; an empty list means it passes. |
| `driver_plugins() -> 'dict[str, EntryPoint]'` | function | 已安裝的驅動（名稱 → entry point，不載入）/ installed drivers (name → entry point, not loaded). |
| `find_plugin(name: 'str \| None' = None, part: 'str \| None' = None) -> 'DriverPlugin'` | function | 依名稱或零件找驅動；依零件時必須恰好一個符合 / find a driver by name or part (exactly one match). |
| `open_lab(…)` | function | 開啟裝置的實驗室；資料包決定是模擬器還是真實儀器 / open a device's lab; the data pack decides whether it is made of simulators or real instruments. |
| `open_transport(address: 'str', timeout_s: 'float' = 5.0) -> 'Transport'` | function | 開啟真實儀器的連線（``sim://`` 由 :func:`~qcsope.integration.drivers.lab.open_lab` 處理）。 Open a connection to a real instrument (``sim://`` is handled by ``open_lab``). |

子模組 / submodules:

- `qcsope.integration.drivers.conformance` — 驅動外掛的符合性測試：不需要硬體 / conformance checks of driver plug-ins, without hardware.
- `qcsope.integration.drivers.guard` — 受保護的驅動：每次寫入先檢查安全限制，再記錄儀器回報的狀態（spec §12.6.4 規則 3、4）。
- `qcsope.integration.drivers.lab` — 由實驗室檔開啟一組儀器（spec §12.6.4）/ open a set of instruments from a lab file (spec §12.6.4).
- `qcsope.integration.drivers.memory` — 只記住寫入值的實驗室：驅動符合性測試的儀器端 / a lab that only remembers what was written: the instrument side of the driver conformance tests.
- `qcsope.integration.drivers.mock_scpi` — 模擬儀器的驅動 ``mock-scpi-*``：僅供離線模擬測試，不是任何廠商的協定（spec §12.6.4 規則 6，AC-18.2）。
- `qcsope.integration.drivers.plugin` — 驅動外掛（spec §12.6.4）/ driver plug-ins (spec §12.6.4).
- `qcsope.integration.drivers.qcodes_adapter` — QCoDeS 轉接外掛：真實的雷射、電源、加熱器、溫控器與光功率計（spec §12.6.4 規則 6；extra ``[lab]``）。
- `qcsope.integration.drivers.safety` — 寫入前的安全限制（spec §12.6.4 規則 3）/ safety limits checked before every write (spec §12.6.4 rule 3).
- `qcsope.integration.drivers.transport` — 儀器連線（spec §12.6.4）/ instrument connections (spec §12.6.4).

## `qcsope.integration.history`

閉環校正的版本紀錄（spec §12.6.6，AC-19.3）/ versioned calibration history (spec §12.6.6, AC-19.3).

一份紀錄只屬於一顆晶片與一種資料來源；晶片之間的差異不是漂移 / a history belongs to one chip and one kind of lab: a difference between chips is not a drift.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `HISTORY_FILE` | constant | `str` |
| `UNKNOWN_CHIP` | constant | `str` |
| `CalibrationHistory(folder: 'str \| Path \| None' = None) -> 'None'` | class | 校正版本與回復 / calibration versions and rollback. |
| `HistoryEntry(…)` | class | 一個版本 / one version. |
| `as_utc(when: '_dt.datetime \| str') -> '_dt.datetime'` | function | 有時區的時間；沒寫時區的視為 UTC，與 QHDL 相同 / a time with its zone; without one it is UTC, as in QHDL. |
| `chip_folder(root: 'str \| Path', instance_id: 'str') -> 'Path'` | function | ``root`` 下屬於這顆晶片的資料夾；編號含檔名不能用的字元時加上雜湊 / the folder of one chip under ``root``; an id with characters that file names cannot hold gets a hash added. |
| `utc_text(when: '_dt.datetime') -> 'str'` | function | ISO 8601（UTC，含微秒以下捨去）/ ISO 8601 in UTC, whole seconds. |

## `qcsope.integration.twin`

由量測資料建立數位分身（spec §12.6.5）/ a digital twin from measurement data (spec §12.6.5).

:class:`TwinBuilder` 以 §12.5 的校正流程分析資料集（與在儀器上校正是同一份程式），結果寫成： :class:`TwinBuilder` analyses a dataset with the §12.5 calibration routines, the same code that calibrates on instruments, and writes:

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DISCREPANCY_THRESHOLD` | constant | `float` |
| `Estimate(…)` | class | 一個擬合參數 / one fitted parameter. |
| `FitReport(…)` | class | 擬合報告 / the fit report. |
| `TwinBuilder(threshold: 'float' = 0.03, check_points: 'int' = 16) -> 'None'` | class | 由資料集擬合分身 / fits a twin to a dataset. |
| `attestation(report: 'FitReport') -> 'dict[str, Any]'` | function | overlay 的量測證明 / an overlay's attestation of measurement. |
| `overlay_text(ov: 'Overlay', attestation: 'Mapping[str, Any] \| None' = None) -> 'str'` | function | overlay 檔的內容 / the content of an overlay file. |
| `write_twin(…)` | function | 寫出資料包可用的分身資料夾 / write a twin folder a data pack can use. |

## `qcsope.physics`

物理模型：材料、波導、元件、光源、探測器、環境（spec §7，CP2–CP4）。

Physics models: materials, waveguides, components, sources, detectors, environment (spec §7, CP2-CP4).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `MODEL_REGISTRY` | constant | `dict` |
| `NOMINAL_ENVIRONMENT` | constant | `EnvironmentSample` 實例 / instance — 一次聯合環境抽樣（spec §7.16）/ one joint environment draw (spec §7.16). |
| `ComponentAction` | constant | 型別別名 / type alias |
| `EnvironmentSample(…)` | class | 一次聯合環境抽樣（spec §7.16）/ one joint environment draw (spec §7.16). |
| `ModeTransfer(…)` | class | 線性光學作用（spec §6.5）/ linear-optical action (spec §6.5). |
| `PhysicalComponent(…)` | class | 所有元件模型的基底類別 / base class of all component models. |
| `build_component(rd: 'RealizedDevice', component_id: 'str') -> 'PhysicalComponent'` | function | 依型別與精度層級建立物理模型 / build the physics model for a component. |
| `component_params(…)` | function | 元件的全部有效數值參數（spec §6.3 優先序）/ all effective numeric parameters of a component. |
| `component_settings(rd: 'RealizedDevice', component_id: 'str') -> 'dict[str, str]'` | function | 非數值設定（enum、string、bool）含 template / non-numeric settings including templates. |
| `dilate(s: 'ComplexArray', tol: 'float' = 1e-12) -> 'ComplexArray'` | function | Sz.-Nagy 么正擴張 / Sz.-Nagy unitary dilation. |
| `max_singular_value(s: 'ComplexArray') -> 'float'` | function | 最大奇異值 / largest singular value. |
| `survival_probabilities(s: 'ComplexArray') -> 'NDArray[np.float64]'` | function | 單光子由輸入模式 i 存活的機率 ‖S e_i‖² / single-photon survival from input mode i. |
| `unitarity_error(u: 'ComplexArray') -> 'float'` | function | ‖U†U − I‖₂ / spectral-norm deviation from unitarity. |

子模組 / submodules:

- `qcsope.physics.base` — 元件模型的共同介面（spec §6.5）與 ``ModeTransfer``。
- `qcsope.physics.components` — 線性光學元件模型（spec §7.4–§7.8）/ linear-optics component models (spec §7.4–§7.8).
- `qcsope.physics.detectors` — 探測器模型（spec §7.12）/ detector models.
- `qcsope.physics.electronics` — 古典時序電子學（spec §7.15、§5.4）：時間標記器、FPGA 控制器、即時解碼器與 feed-forward 鏈。
- `qcsope.physics.em` — 電磁：slab 解析解、有限差分模式求解、有效折射率法、波導與耦合器（spec §7.2、§7.3）。
- `qcsope.physics.env_model` — 裝置環境模型（spec §7.14、§7.16）：由 QHDL ``environment`` 區塊產生環境樣本。
- `qcsope.physics.environment` — 環境樣本與共享隨機過程（spec §7.13、§7.14、§7.16）。
- `qcsope.physics.linear` — 線性光學的共用運算：損耗擴張與么正性檢查（spec §7.9）。
- `qcsope.physics.literature` — 文獻預設值與未查證常數（spec §0 ``[verify]``、§5.2、§22、§27.E/F）。
- `qcsope.physics.master` — 主方程式傳播子的入口（spec §8.2）：物理模型經由這裡使用 :mod:`qcsope.engines.lindblad` 的求解器。
- `qcsope.physics.materials` — 材料色散（spec §7.1）/ material dispersion (spec §7.1).
- `qcsope.physics.models` — 元件型別 → 物理模型的明確註冊表，以及由 ``RealizedDevice`` 建立模型（spec §6.4、§23.5）。
- `qcsope.physics.sources` — 光源模型：量子點、SPDC（spec §7.10、§7.11）/ source models: quantum dot, SPDC.
- `qcsope.physics.stages` — 沒有光學埠、經由共享環境作用的元件（spec §6.5 規則 1–3）：低溫平台與馬達旋轉台。

## `qcsope.engines`

量子態與數值引擎 T0–T3（spec §8）。

Quantum-state and numerical engines T0-T3 (spec §8).


子模組 / submodules:

- `qcsope.engines.lindblad` — 物質系統的主方程式積分（spec §5.5、§6.5 ``Hamiltonian``；CP15），由 QuTiP 5 計算（§23.6）。
- `qcsope.engines.t0` — T0 多光子 Fock 引擎（spec §8.1，CP5）。物理層：不得匯入理想閘。
- `qcsope.engines.t1` — T1 qubit 軌跡引擎（spec §8.3，CP8）。物理層：不得匯入理想閘。
- `qcsope.engines.t2` — T2 stabilizer / Pauli-frame 引擎（spec §8.4，CP11）。抽象層：只有 Clifford 記帳。
- `qcsope.engines.t3` — T3 邏輯引擎（spec §8.5，CP12）。抽象層：理想邏輯動作 ∘ 邏輯錯誤通道。

## `qcsope.channels`

通道萃取：物理 → 雜訊 instrument（spec §9）。CP3：單光子量測基元；CP6：多光子糾纏基元、 twirl 與環境條件化的 instrument family。

Channel extraction: physics -> noise instruments (spec §9). CP3: single-photon measurement primitives; CP6: multi-photon entangling primitives, twirling and environment-conditioned families.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `MEASUREMENT_OUTCOMES` | constant | `tuple` |
| `P1_PRIMITIVES` | constant | `dict` |
| `ROTATION_OUTCOMES` | constant | `tuple` |
| `Instrument(…)` | class | 量子 instrument：outcome → Kraus 算符（spec §9.2）/ quantum instrument: outcome → Kraus ops. |
| `InstrumentFamily(…)` | class | 環境條件化的 instrument（spec §9.6）/ environment-conditioned instrument. |
| `PauliErasureModel(…)` | class | T2 近似：Pauli ⊕ erasure（spec §9.2）/ T2 approximation of an instrument. |
| `PreparationFamily(…)` | class | 環境條件化的預告製備（spec §9.6）：網格上的製備以聯合量內插 / environment-conditioned heralded preparation, interpolated in the joint quantities. |
| `PreparationInstrument(…)` | class | 預告態製備（spec §9.2）/ heralded state preparation. |
| `PrimitiveRef(…)` | class | 一個基元在裝置上的位置與語意 / where a primitive sits on the device and what it means. |
| `Provenance(…)` | class | 萃取來源（spec §9.2）/ extraction provenance. |
| `choi_to_kraus(…)` | function | J = Σ λ v v† → K = √λ reshape(v, (d_out, d_in))（列優先）/ Kraus operators from a Choi matrix. |
| `effects_from_probabilities(…)` | function | 由 \|0⟩、\|1⟩、\|+⟩、\|+i⟩ 的機率線性反演 effect / linear inversion from the four input states. |
| `extract_instrument(…)` | function | 萃取多光子基元的 instrument（spec §9.3）/ extract a multi-photon primitive's instrument. |
| `extract_instrument_family(…)` | function | 在環境網格上萃取並估計內插誤差（spec §9.6）/ extract on an environment grid. |
| `extract_measurement(…)` | function | 萃取單光子量測 instrument（dr_measure / pol_measure）/ extract a single-photon measurement. |
| `extract_preparation(…)` | function | 萃取預告態製備（spec §9.3）/ extract a heralded state preparation. |
| `extract_rotation(…)` | function | 萃取 ``dr_rotate(θ, φ)``：靜態光路（例如 MZI）對 dual-rail qubit 的 instrument(1→1)（spec §9.4）。 Extract ``dr_rotate(θ, φ)``: the instrument(1→1) of a static circuit (e.g. an MZI) on a dual-rail qubit. |
| `kraus_from_effect(effect: 'ComplexArray', tol: 'float' = 1e-15) -> 'tuple[ComplexArray, ...]'` | function | 1→0 instrument 的 Kraus 算符 K = √λ ⟨v\|（形狀 1×2）/ Kraus operators of a 1→0 outcome. |
| `twirl_to_pauli_erasure(instr: 'Instrument', ideal_label_map: 'Mapping[str, str]') -> 'PauliErasureModel'` | function | 把量測 instrument（n_out = 0）投影為 Pauli ⊕ erasure 模型 / Pauli-erasure twirl of a measurement. |

子模組 / submodules:

- `qcsope.channels.extraction` — 通道萃取（spec §9.2–§9.4 的 CP3 子集）：由 T0 物理模擬重建量測 instrument。物理層：不得匯入理想閘。
- `qcsope.channels.extractors` — 架構專屬的結果萃取（spec §5.5 ``qcsope.channel_extractors``；CP15）。
- `qcsope.channels.generators` — 可插拔的資源態產生器（spec §5.1 選配、CP14 AC-14.3）。
- `qcsope.channels.primitives` — 多光子糾纏基元的通道萃取（spec §9.2–§9.6，CP6）。物理層：不得匯入理想閘。

## `qcsope.kernels`

核心數值 kernel：固定 dtype 的純函式（spec §8.6、§23.5）。

Core numerical kernels: pure functions over fixed-dtype arrays (spec §8.6, §23.5).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `BACKENDS` | constant | `tuple` |
| `NUMPY_KERNELS` | constant | `dict` |
| `KernelRegistry() -> 'None'` | class | Kernel 實作的明確登錄表。 Explicit table of kernel implementations. |
| `available_backends(name: 'str \| None' = None) -> 'tuple[Backend, ...]'` | function | 已安裝（至少有一個 kernel）的後端；給定 ``name`` 時只列出有這個 kernel 的。 Installed backends (with at least one kernel); with ``name`` only those that have this kernel. |
| `default_registry` | constant | `KernelRegistry` 實例 / instance — Kernel 實作的明確登錄表。 Explicit table of kernel implementations. |
| `dilate_lossy(s: 'NDArray[np.complex128]') -> 'NDArray[np.complex128]'` | function | 收縮 S（m × m，σ_max ≤ 1）的 Sz.-Nagy 么正擴張 U（2m × 2m）： U = [[S, W D W†], [V D V†, −S†]]，S = W Σ V†，D = √(1 − Σ²)。 Sz.-Nagy unitary dilation of a contraction; built from the SVD so a nearly unitary S still gives a unitary U to machine precision. 有增益的 S（σ_max > 1 + 1e-12）不是收縮，拒絕 / an S with gain (σ_max > 1 + 1e-12) is no contraction and is refused. |
| `fock_amplitudes(…)` | function | ⟨t\|U\|s⟩ = Perm(U[t, s]) / √(Π s_i! Π t_j!)，對 ``outs`` 的每一列 t（spec §8.1）。 Amplitude from input occupation s to each output occupation t (column = input mode). |
| `get_kernel(name: 'str', backend: 'Backend' = 'numpy') -> 'Kernel'` | function | 從預設註冊表取得 kernel（spec §23.5 規則 6）。 Fetch a kernel from the default registry (spec §23.5 rule 6). |
| `kernel(name: 'str') -> 'Kernel'` | function | 引擎呼叫 kernel 的唯一入口（spec §8.6、§23.5 規則 6）：一律用 NumPy，裝了 The Walrus 也一樣。引擎整批計算 小矩陣，這比逐一呼叫 The Walrus 快；它只在單一矩陣 n ≥ 10 時快約 2 倍。 |
| `permanent_glynn(a: 'NDArray[np.complex128]') -> 'complex'` | function | Glynn 公式的永久式 / the permanent by Glynn's formula. |
| `permanent_glynn_batch(a: 'NDArray[np.complex128]') -> 'NDArray[np.complex128]'` | function | 一批矩陣 (N, n, n) 的永久式，Glynn 公式：perm(A) = 2^{1−n} Σ_δ (Π_k δ_k) Π_j Σ_i δ_i a_ij，δ_1 = +1。 Permanents of a batch of matrices (N, n, n) by Glynn's formula with δ_1 = +1. |
| `permanent_ryser(a: 'NDArray[np.complex128]') -> 'complex'` | function | Ryser 公式（參考實作，O(2^n n²)）/ Ryser formula (reference). |
| `sellmeier_n(…)` | function | n(λ) = √(1 + Σ_i B_i λ² / (λ² − C_i))，λ 以 µm、C_i 以 µm² 表示 / λ in µm, C_i in µm². |
| `sv_apply_1q(psi: 'C128', q: 'int', k: 'C128') -> 'C128'` | function | ψ' = (K)_q ψ，K 為任意 2×2（不必是么正）/ apply an arbitrary 2×2 operator on qubit q. |
| `sv_apply_2q(psi: 'C128', q0: 'int', q1: 'int', k: 'C128') -> 'C128'` | function | ψ' = (K)_{q0 q1} ψ；K 的基底為 \|b_{q0} b_{q1}⟩（q0 為高位）/ K acts on \|b_q0 b_q1⟩ with q0 the high bit. |
| `sv_measure_project(psi: 'C128', q: 'int', p: 'C128') -> 'tuple[C128, float]'` | function | 以秩 1 的量測算符 K（2×2）作用在 qubit q 並移除該 qubit；回傳 (正規化後的 ψ', 機率)。 |

子模組 / submodules:

- `qcsope.kernels.optics` — 光學 kernel：Sellmeier 色散、有損轉換的么正擴張、Fock 振幅（spec §8.6）。
- `qcsope.kernels.permanent` — 永久式 kernel：Glynn（向量化，O(n 2^n)）與 Ryser 交叉驗證（spec §8.1）。
- `qcsope.kernels.registry` — Kernel 註冊表：以明確字典把 (名稱, 後端) 對應到實作（spec §23.5 規則 3、6）。
- `qcsope.kernels.statevector` — 狀態向量 kernel（spec §8.6）：單／雙 qubit 算符與單 qubit 投影量測。
- `qcsope.kernels.walrus` — The Walrus 的永久式：選配的後端 ``thewalrus``，獨立於 NumPy 參考實作（spec §8.6、extra ``fast-optics``）。

## `qcsope.calibration`

校正流程（spec §12.5，CP7）與文獻校準資料（spec §22）。

Calibration routines (spec §12.5, CP7) and literature calibration data (spec §22).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DEFAULT_ORDER` | constant | `tuple` |
| `ROUTINES` | constant | `dict` |
| `CalibrationError(…)` | exception | 校正流程無法執行（CAL-E002）/ a calibration routine cannot run (CAL-E002). |
| `CalibrationSet(…)` | class | 一組校正結果 / a set of calibration results. |
| `CountFit(…)` | class | 擬合結果 / fit result. |
| `Counts(…)` | class | 一次量測的點擊統計 / click statistics of one measurement. |
| `FitError(…)` | exception | 擬合失敗（CAL-E001）/ a fit failed (CAL-E001). |
| `LabSession(drivers: 'DriverSet', model: 'RealizedDevice', window_s: 'float' = 2e-09) -> 'None'` | class | 校正量測 / calibration measurements. |
| `Parameter(value: 'float', sigma: 'float', unit: 'str \| None' = None) -> None` | class | 擬合參數 / a fitted parameter. |
| `RoutineResult(…)` | class | 一次校正流程的結果 / the result of one routine run. |
| `fit_counts(…)` | function | 以二項計數擬合 p(θ)（每列獨立）/ fit p(θ) to independent binomial counts. |
| `multinomial_fit(…)` | function | 多項分布格子計數的擬合（含所有格子）/ fit multinomial cell counts (all cells included). |
| `overlay_from_entries(…)` | function | 由參數建立 calibration overlay / build a calibration overlay from parameters. |
| `routine_names(routines: "Sequence[str] \| Literal['all']") -> 'tuple[str, ...]'` | function | 要執行的流程，``"all"`` 展開為 :data:`DEFAULT_ORDER` / the routines to run, ``"all"`` expanded. |
| `run_calibration(…)` | function | 依序執行校正流程；每個流程的結果立即進入模型，供後續流程使用。 Run routines in order; each routine's results enter the model at once for the following ones. |

子模組 / submodules:

- `qcsope.calibration.calset` — 校正結果集合與 calibration overlay（spec §6.3、§12.5）/ calibration sets and overlays.
- `qcsope.calibration.fitting` — 計數資料的擬合（最小 Pearson χ²）/ fitting of count data (minimum Pearson χ²).
- `qcsope.calibration.literature` — 文獻校準資料（spec §22，``data/literature/``）/ literature calibration data.
- `qcsope.calibration.routines` — §12.5 的校正流程 / the §12.5 calibration routines.
- `qcsope.calibration.session` — 校正量測的工作階段：以控制系統的模型產生 PIR，透過驅動執行並取回點擊樣式。

## `qcsope.experiment`

故障注入與實驗模式（spec §18，CP13）。

Fault injection and experiment mode (spec §18, CP13).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `EFFECTS` | constant | `dict` |
| `ENVIRONMENT` | constant | `str` |
| `Effect(…)` | class | 一個 §18 效果 / one §18 effect. |
| `Experiment(backend: 'B') -> 'None'` | class | 實驗：一串注入 + 可選的一個掃描 / an experiment: injections plus an optional sweep. |
| `ExperimentError(…)` | exception | EXP-E001…：實驗設定錯誤 / experiment configuration error. |
| `InjectableBackend(*args, **kwargs)` | class | ``Experiment`` 需要的後端公開方法（spec §19.1：核心不匯入 ``qcsope.backends``）。 |
| `Injection(component: 'str', effect: 'str', value: 'float', mode: 'Mode' = 'add') -> None` | class | 一次注入（值為效果空間的 SI 值）/ one injection (effect-space SI value). |
| `ParamChange(…)` | class | 注入前後的一個物理參數（provenance 差異）/ one physical parameter before and after injection. |
| `SweepResult(…)` | class | 掃描的每一點結果 / results of every sweep point. |
| `Target(…)` | class | 一個效果在一種元件型別上的目標參數 / the target parameter of an effect on one component type. |
| `effect_names() -> 'tuple[str, ...]'` | function | §18 的全部效果 / all §18 effects. |

子模組 / submodules:

- `qcsope.experiment.core` — 實驗模式核心：``Experiment``、§18 效果表與注入（spec §18、§19.1）。
- `qcsope.experiment.presets` — 預設實驗 E1–E8（spec §18）：每個都只經由注入修改物理參數，再以物理引擎計算指標。

## `qcsope.analysis`

分析：斷層掃描、noise budget 與敏感度（spec §13.3、§17）。

Analysis: tomography, noise budget and sensitivity (spec §13.3, §17); CP14 route/source comparisons.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `DEFAULT_GROUPS` | constant | `tuple` |
| `METHODS` | constant | `tuple` |
| `FBQCReport(…)` | class | FBQC 執行報告（AC-09.2）/ FBQC run report. |
| `GroupScan(…)` | class | 一個群組的一維掃描 / one group's 1D scan. |
| `NoiseBudget(…)` | class | Noise budget 結果（spec §17）/ noise-budget result. |
| `ProcessTomographyResult(…)` | class | 過程斷層掃描結果 / process tomography result. |
| `QECThresholdReport(…)` | class | 閾值報告 / threshold report. |
| `RouteComparison(runs: 'tuple[RouteRun, ...]') -> None` | class | FBQC 與 postselected CZ 的比較（AC-14.2）/ FBQC vs post-selected CZ (AC-14.2). |
| `SourceComparison(…)` | class | 量子點 vs SPDC（AC-14.1）/ quantum dot vs SPDC (AC-14.1). |
| `StateTomographyResult(…)` | class | 態斷層掃描結果 / state tomography result. |
| `applicable_groups(…)` | function | 對此裝置（路線）有作用的群組 / groups that act on this device (route). |
| `compare_routes(…)` | function | AC-14.2：每個電路在兩條路線上執行 / run every circuit on both routes. |
| `compare_sources(…)` | function | AC-14.1：同一晶片上的量子點與 SPDC 光源 / QD vs SPDC sources on the same chip. |
| `device_sensitivity(device: 'Device', objective: 'str') -> 'Mapping[str, float]'` | function | ``型別.參數`` → ∂metric/∂ln(參數)（精確機率）/ ``type.param`` → ∂metric/∂ln(param), from exact probabilities. |
| `excluded_groups(…)` | function | 對此裝置（路線）沒有作用的群組與原因；不會被靜默略過 / groups with no effect on this device (route) and why; they are reported, never dropped silently. |
| `fbqc_noise_budget(…)` | function | FBQC 路線的 noise budget，指標為 P(success \| accepted)（AC-09.3、spec §17）。 Noise budget on the FBQC route; the metric is P(success \| accepted). |
| `fbqc_report(…)` | function | 編譯（MBQC 路線）、在 T1 上執行並產生報告 / compile (MBQC route), run on T1 and report. |
| `group_overrides(rd: 'RealizedDevice', group: 'str') -> 'dict[str, dict[str, float]]'` | function | 群組理想化的參數覆蓋 / parameter overrides that idealize a group. |
| `ideal_settings(…)` | function | 把多個群組設為理想的執行設定 / execution settings with several groups idealized. |
| `noise_budget(…)` | function | 計算 noise budget（spec §17）/ compute a noise budget. |
| `probability_metric(fn: 'Callable[[Mapping[str, float]], float]') -> 'Metric'` | function | 把「機率（含被拒絕分類，分母為全部 shot）→ 數值」包成 ``Result`` 指標 / wrap a metric on the probabilities incl. rejected classes as a ``Result`` metric. |
| `process_fidelity(choi: 'ComplexArray', unitary: 'ComplexArray') -> 'float'` | function | 與么正 U 的過程 fidelity F = ⟨⟨U\|J\|U⟩⟩ / d²（J 的跡為 d）/ process fidelity with a unitary. |
| `process_tomography(…)` | function | 單 qubit 過程斷層掃描（4 準備 × 3 基底；光學見模組說明，``settings`` 同 :func:`state_tomography`）/ single-qubit process tomography (4 preparations × 3 bases; optics: module docstring, ``settings`` as for :func:`state_tomography`). |
| `qec_threshold_report(…)` | function | 產生閾值報告（時空體積 d × d × d）/ build the threshold report (spacetime volume d × d × d). |
| `sensitivity_parameters(…)` | function | 敏感度分析的參數（``元件型別.參數``，裝置上存在且非零；ln 需要正值）/ parameters for the sensitivity method (``type.param`` present on the device and non-zero, since ln needs > 0). |
| `state_fidelity(rho: 'ComplexArray', psi: 'ComplexArray') -> 'float'` | function | ⟨ψ\|ρ\|ψ⟩. |
| `state_tomography(…)` | function | 單 qubit 態斷層掃描（光學見模組說明）/ single-qubit state tomography (optics: module docstring). |

子模組 / submodules:

- `qcsope.analysis.comparison` — 架構對照報告（spec §5.1、CP14 AC-14.1／AC-14.2）。
- `qcsope.analysis.fbqc` — FBQC 路線的報告與 noise budget（spec §17，CP9）。
- `qcsope.analysis.noise_budget` — Noise budget（spec §17）：以 ablation / inclusion / sensitivity 把誤差歸因到物理誤差群組。
- `qcsope.analysis.part_sensitivity` — 零件選型用的敏感度（spec §12.6.2、§17）/ sensitivities for part selection (spec §12.6.2, §17).
- `qcsope.analysis.qec_report` — FBQC 閾值報告（spec AC-11.8、P8）：如實指出是否低於閾值，並對每個主要參數做一維掃描。
- `qcsope.analysis.tomography` — 單 qubit 態與過程斷層掃描（MLE）/ single-qubit state and process tomography with MLE.
- `qcsope.analysis.what_if` — Noise budget 的 what-if 滑桿（spec §17、§20.2）：由 run bundle 重建後端，改變參數後以物理引擎重跑。

## `qcsope.qec`

量子錯誤更正：FBQC 表面碼（spec §14）/ quantum error correction: the FBQC surface code (spec §14).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `CorrelatedErrorGroup(…)` | class | 共同原因事件（§7.16）/ a shared-cause event. |
| `DecodeStats(growth_steps: 'int', clusters: 'int', defects: 'int', work: 'int' = 0) -> None` | class | 一次解碼的統計（FPGA 延遲模型的輸入）/ per-decode statistics (inputs to the latency model). |
| `Decoder() -> 'None'` | class | 解碼器介面 / decoder interface. |
| `DecoderLatencyModel(…)` | class | FPGA 解碼器的時序模型 / FPGA timing model of the decoder. |
| `DeviceQECModel(…)` | class | 由裝置推導、與晶格無關的 QEC 物理輸入 / lattice-independent physics inputs from a device. |
| `EdgeErrorModel(…)` | class | 一個 syndrome 圖的邊際錯誤率（解碼器權重）與相關群組 / marginals and groups of one graph. |
| `FBQCLattice(…)` | class | FBQC 晶格 / an FBQC lattice. |
| `FeedForwardChain(…)` | class | feed-forward 鏈（不含解碼）；預設值為 spec §5.4 / the feed-forward chain except decoding, defaults from spec §5.4. |
| `FusionOutcomeModel(…)` | class | 一個 fusion 兩個結果的聯合分佈 / joint distribution of one fusion's two outcomes. |
| `LatencyStats(…)` | class | 記憶實驗的解碼延遲統計 / decoder-latency statistics of a memory experiment. |
| `LatticeErrorModel(…)` | class | 整個晶格的錯誤模型：每個 fusion 的聯合分佈 + 相關群組（抽樣用）/ lattice-wide sampling model. |
| `LookupDecoder() -> 'None'` | class | 窮舉查表（E ≤ 16）：在與 syndrome 一致的修正中取非抹除邊最少者 / exhaustive table decoder. |
| `MWPMDecoder() -> 'None'` | class | 最小權重完美匹配解碼器 / minimum-weight perfect-matching decoder. |
| `QECResult(…)` | class | 記憶實驗的結果（spec §14.5）/ memory-experiment result. |
| `SyndromeGraph(…)` | class | Syndrome 圖 / a syndrome graph. |
| `UnionFindDecoder() -> 'None'` | class | Union-find 解碼器（erasure 優先 + peeling）/ union-find decoder with erasure-first peeling. |
| `build_fbqc_lattice(d: 'int', rounds: 'int', resource: 'Resource' = 'ring6') -> 'FBQCLattice'` | function | 建立 d × d × rounds 的週期 FBQC 晶格 / build a periodic d × d × rounds FBQC lattice. |
| `crossing_threshold(…)` | function | 兩個碼距的 p_L 曲線交點（線性內插 p_large − p_small 的變號）；以參數 bootstrap 求不確定度。 Crossing of two p_L curves (linear interpolation of the sign change of the difference), with a parametric-bootstrap uncertainty. |
| `cubic_graph(l: 'int', t: 'int \| None' = None) -> 'SyndromeGraph'` | function | RHG 叢集態的週期立方 syndrome 圖（L × L × T）/ periodic cubic (RHG) syndrome graph. |
| `decode_batch(…)` | function | 解碼多個 shot：回傳每個 shot、每個切面的邏輯翻轉 bool[S, K] 與統計 / decode many shots. |
| `device_qec_model(…)` | function | 由裝置推導 QEC 物理輸入 / derive the QEC physics inputs from a device. |
| `encoded22(phys: 'FusionOutcomeModel') -> 'FusionOutcomeModel'` | function | (2,2) Shor 編碼 fusion（Bartolucci et al. 2023 附錄 B2）的精確列舉 / exact encoded fusion. |
| `erasure_only_threshold(…)` | function | 純 erasure（被抹除邊以 1/2 翻轉）的閾值：最小與最大尺寸曲線的交點 / pure-erasure threshold. |
| `fusion_outcome_model(instr: 'Instrument', *, randomize_failure_basis: 'bool' = True) -> 'FusionOutcomeModel'` | function | 由 type-II（boosted）fusion instrument 推導聯合分佈 / joint outcome model of a fusion instrument. |
| `lattice_error_model(…)` | function | 組出晶格錯誤模型 / assemble the lattice error model. |
| `lattice_model(…)` | function | 晶格錯誤模型（含泵浦漂移的相關群組）/ lattice model including the pump-drift group. |
| `memory_experiment(…)` | function | FBQC 記憶實驗（spec §14.5）/ FBQC memory experiment. |
| `planar_code_graph(d: 'int') -> 'SyndromeGraph'` | function | 距離 d 的未旋轉平面表面碼（一種錯誤類型的 syndrome 圖）/ distance-d planar code graph. |
| `ring6_graph(l: 'int', t: 'int \| None' = None) -> 'SyndromeGraph'` | function | 6-ring fusion 網路的 syndrome 圖（FCC，週期 L × L × T）/ 6-ring network syndrome graph. |
| `syndrome_error_model(…)` | function | spec §14.2 的介面：回傳 (primal, dual) 邊模型 / the spec's interface, (primal, dual) models. |

子模組 / submodules:

- `qcsope.qec.batch` — 一次處理一整批 shot 的最小權重匹配（spec §14.4、§23.6）：不需要求解器的 shot 在這裡精確解完。
- `qcsope.qec.blocks` — FBQC 邏輯區塊（spec §15）：由 6-ring fusion 網路的明確圖樣推導 syndrome 圖與邏輯 membrane，再以 T2 抽樣與解碼求邏輯操作的 Pauli 通道。
- `qcsope.qec.circuit` — 電路層交叉驗證（spec §14.3）：以 T2 完整模擬 6-ring 資源態製備 + fusion 網路（及 RHG 叢集）。
- `qcsope.qec.decoders` — 解碼器（spec §14.4）：union-find（erasure 優先 + peeling）、MWPM（PyMatching）、查表。
- `qcsope.qec.errors` — 物理 → syndrome 圖錯誤模型（spec §14.2）/ physics → syndrome-graph error model (spec §14.2).
- `qcsope.qec.experiment` — 記憶實驗、閾值估計與裝置 → syndrome 模型（spec §14.5、§14.6）。
- `qcsope.qec.graph` — Syndrome 圖（spec §14.2）：節點 = 穩定子檢查，邊 = 一個 fusion 量測結果（或一個資料 qubit）。
- `qcsope.qec.latency` — 解碼延遲與 feed-forward（spec §14.6、§5.4、§7.16）/ decoder latency and feed-forward.
- `qcsope.qec.lattice` — FBQC 晶格（spec §14.1–14.2）/ FBQC lattices (spec §14.1–14.2).

## `qcsope.logical`

邏輯錯誤模型與 magic state（spec §15，CP12）。

Logical error models and magic states (spec §15, CP12).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `FACTORY_15TO1_CYCLES` | constant | `float` |
| `FACTORY_15TO1_PATCHES` | constant | `int` |
| `OP_KEYS` | constant | `tuple` |
| `LogicalErrorModel(…)` | class | 邏輯錯誤模型（spec §15）/ the logical error model. |
| `LogicalResourceReport(…)` | class | 有 QEC 執行的硬體資源（spec §16.2、AC-12.5）/ hardware resources of a run with QEC. |
| `OpCost(…)` | class | 一個降階後操作的錯誤來源 / what a lowered op costs. |
| `PatchCost(…)` | class | 一個邏輯 patch 在一個週期（d 層）內的硬體用量 / hardware use of one patch for one cycle. |
| `PauliChannel(n_qubits: 'int', probs: 'NDArray[np.float64]') -> None` | class | n qubit Pauli 通道 / an n-qubit Pauli channel. |
| `build_logical_error_model(…)` | function | 由裝置推導邏輯錯誤模型（spec §15）/ derive the logical error model from a device. |
| `distill_15to1(p_in: 'float') -> 'tuple[float, float]'` | function | 15-to-1 蒸餾（Bravyi & Kitaev, PRA 71, 022316 (2005)）→ (p_out, 接受率) / (p_out, acceptance). |
| `lower_ir(ir: 'LogicalIR') -> 'tuple[LogicalIR, tuple[int, ...]]'` | function | 降階 / lower a circuit. |
| `op_cost(op: 'LogicalOp', synthesis_epsilon: 'float' = 0.0001) -> 'OpCost'` | function | 降階後操作的錯誤來源 / the error source of a lowered op. |
| `synthesis_t_count(epsilon: 'float') -> 'int'` | function | Ross–Selinger 單 qubit 合成的 T 數 ≈ 3 log₂(1/ε)（Ross & Selinger, QIC 16, 901 (2016)）。 T count of Ross–Selinger single-qubit synthesis. |

子模組 / submodules:

- `qcsope.logical.lowering` — 邏輯電路 → 容錯閘集合 {Pauli, H, S, T, CNOT, 量測}（spec §15）/ lowering to the fault-tolerant set.
- `qcsope.logical.model` — 邏輯錯誤模型（spec §15）：由 FBQC 記憶實驗推導每個邏輯操作的 Pauli 通道。

## `qcsope.results`

事件串流、解碼與 Result 物件（spec §13）。

Event stream, decoding and the Result object (spec §13).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `B1_LABEL_EN` | constant | `str` |
| `B1_LABEL_ZH` | constant | `str` |
| `CAUSE_AFTERPULSE` | constant | `int` |
| `CAUSE_DARK` | constant | `int` |
| `CAUSE_MULTI` | constant | `int` |
| `CAUSE_PHOTON` | constant | `int` |
| `CAUSE_UNKNOWN` | constant | `int` |
| `SHOT_CLASSES` | constant | `tuple` |
| `DecodedShots(shot_class: 'NDArray[np.int8]', bits: 'NDArray[np.int8]') -> None` | class | 每個 shot 的分類與位元串 / per-shot class and bitstring. |
| `Estimate(…)` | class | 點估計與 95 % 區間 / point estimate with a 95 % interval. |
| `EventBatch(…)` | class | 欄式事件表 / columnar event table. |
| `ModelUncertainty(…)` | class | 模型不確定度區間（spec §7.17 規則 3），與統計誤差分開 / model-uncertainty band, kept apart from the statistical error. |
| `Result(…)` | class | 一次執行的結果 / the result of one run. |
| `classical_fidelity(p: 'Mapping[str, float]', q: 'Mapping[str, float]') -> 'float'` | function | (Σ √(p q))²（Bhattacharyya）. |
| `classify_clicks(…)` | function | 由點擊樣式分類 / classify from click patterns. |
| `decode_events(…)` | function | 解碼事件 / decode events. |
| `platform_label_for(device_platform: 'str \| None') -> 'str \| None'` | function | 裝置平台的結果標示：B1 為驗證平台（spec §5.3.1），其他平台 None。 The label results on a device platform carry: B1 is the validation bench (spec §5.3.1). |
| `total_variation(p: 'Mapping[str, float]', q: 'Mapping[str, float]') -> 'float'` | function | ½ Σ \|p − q\|. |
| `wilson_interval(k: 'int', n: 'int', z: 'float' = 1.959963984540054) -> 'tuple[float, float]'` | function | Wilson 分數區間 / Wilson score interval. |

子模組 / submodules:

- `qcsope.results.bundle` — Run bundle 檔案配置（spec §21.1）：``Result.save``／``Result.load`` 的實作。
- `qcsope.results.decode` — 結果解碼（spec §13.2）：只使用探測器 id 與點擊時間，不讀取模擬的真實成因。
- `qcsope.results.events` — 偵測事件串流（spec §13.1）/ detection event stream.
- `qcsope.results.resources` — 有 QEC 執行的資源報告（spec §15、§16.2）；放在 results 層，``Result.resources`` 可直接讀回。
- `qcsope.results.result` — Result 物件與統計估計（spec §13.3）/ the Result object and statistical estimates (spec §13.3).

## `qcsope.validation`

驗證層：可使用理想閘矩陣，僅供測試比對（spec §3 P1）。

Validation layer: may use ideal gate matrices, for comparison only (spec §3 P1).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `basis_state(bits: 'str') -> 'NDArray[np.complex128]'` | function | 計算基底態 \|bits⟩ / computational basis state. |
| `circuit_unitary(ir: 'LogicalIR') -> 'ComplexMatrix'` | function | 量測與 barrier 之外所有閘的乘積（qubit 0 為最高位）/ product of all gates (qubit 0 = MSB). |
| `ideal_distribution(ir: 'LogicalIR') -> 'dict[str, float]'` | function | 量測位元串的理想分布（clbit 0 在左）/ ideal bitstring distribution (clbit 0 on the left). |
| `ideal_measurement_effects(theta: 'float', phi: 'float') -> 'dict[str, ComplexMatrix]'` | function | 在 Bloch 方向 (θ, φ) 的理想投影量測：E_0 = \|ψ⟩⟨ψ\|、E_1 = I − E_0、erasure 與 invalid 為 0。 Ideal projective measurement along Bloch direction (θ, φ); erasure and invalid effects vanish. |
| `ideal_output_state(ir: 'LogicalIR') -> 'NDArray[np.complex128]'` | function | U\|0…0⟩. |

子模組 / submodules:

- `qcsope.validation.ideal` — 理想參考：電路么正矩陣、理想輸出分布與理想 instrument（spec §9.3 MUST 測試 (1)）。
- `qcsope.validation.pattern` — 驗證層：原生指令與 MBQC 圖樣的理想模擬（spec §10.3、§10.4 MUST 測試）。

## `qcsope.provenance`

Physical Provenance Trace 與受控詞彙（spec §9.5、§27.H）。

Physical Provenance Trace and controlled vocabulary (spec §9.5, §27.H).


子模組 / submodules:

- `qcsope.provenance.manifest` — RunManifest（spec §21.1）：每個 run 的版本化 manifest 與執行環境欄位。
- `qcsope.provenance.trace` — Physical provenance trace（spec §9.5）：由邏輯操作追溯到元件、效應、參數來源層與近似步驟。
- `qcsope.provenance.version` — 套件版本（不經頂層套件匯入，避免層級循環）/ package version without importing the top-level package.
- `qcsope.provenance.vocabulary` — Provenance 受控詞彙（spec §27.H）。

## `qcsope.testing`

給 plugin 作者的測試工具（spec §5.5）/ testing helpers for plug-in authors (spec §5.5).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `PluginReport(…)` | class | 套件結果：每項檢查的失敗訊息；``skipped`` 為沒有執行的檢查 / suite results: failure messages per check; ``skipped`` lists the checks that did not run. |
| `check_plugin(…)` | function | 對一個架構 plugin 執行全部檢查 / run every check on one architecture plug-in. |
| `run_plugin_suite(architecture: 'str', device: 'str \| Path', **kwargs: 'Any') -> 'PluginReport'` | function | 執行並在失敗時拋出 AssertionError / run and raise AssertionError on failure. |

子模組 / submodules:

- `qcsope.testing.plugin_suite` — 跨架構 plugin 的共用 conformance 測試套件（spec §5.5、AC-15.5）。

## `qcsope.bench`

效能預算 bench（spec §24.6、AC-16.2）：``qcsope bench``。

Performance-budget benchmarks (spec §24.6, AC-16.2): ``qcsope bench``.

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `WORKLOADS` | constant | `tuple` |
| `BenchResult(…)` | class | 一個工作負載的結果 / the result of one workload. |
| `Workload(…)` | class | §24.6 的一列 / one row of §24.6. |
| `run_bench(…)` | function | 執行工作負載 / run the workloads. |
| `write_report(results: 'list[BenchResult]', path: 'str \| Path', mode: 'Mode') -> 'Path'` | function | 寫入 JSON 報告（``qcsope.bench/0.1``）/ write the JSON report. |

## `qcsope.errors`

QCSOPE 例外類別：每個錯誤都有錯誤碼、中英訊息與修正建議（spec §19.1、§27.B）。

QCSOPE exception classes: every error carries an error code, a bilingual message and a fix hint (spec §19.1, §27.B).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `CRITICAL` | constant | `str` |
| `BackendError(…)` | exception | 後端執行錯誤（BACK-E0xx）/ backend execution error. |
| `CircuitError(…)` | exception | 電路建構錯誤（qubit 索引、參數數目）/ circuit construction error (CIRC-E0xx). |
| `CompileError(…)` | exception | 編譯錯誤（spec §10.9 的 COMP-E0xx）/ compile error (spec §10.9 COMP-E0xx codes). |
| `HardwareError(…)` | exception | 真實硬體整合層的錯誤（HW-E0xx，spec §12.6）/ real-hardware integration error (spec §12.6). |
| `IdealLeakError(message_zh: 'str', message_en: 'str', hint_zh: 'str' = '', hint_en: 'str' = '') -> 'None'` | exception | 物理層呼叫了理想閘（spec §24.3）。 An ideal gate was called from a physical tier (spec §24.3). |
| `KernelNotFoundError(message_zh: 'str', message_en: 'str', hint_zh: 'str' = '', hint_en: 'str' = '') -> 'None'` | exception | 要求的 kernel 或後端不存在（spec §8.6、§23.5）。 The requested kernel or kernel backend does not exist (spec §8.6, §23.5). |
| `PIRError(…)` | exception | Physical IR 錯誤（spec §11、附錄 B）/ Physical IR error. |
| `PhysicsError(…)` | exception | 物理模型無法求值：缺少參數、材料資料或模式（PHYS-E0xx，spec §7）。 A physics model cannot be evaluated: missing parameter, material data or mode (PHYS-E0xx, spec §7). |
| `QASMUnsupported(…)` | exception | OpenQASM 3 子集以外的語法（spec §19.2；錯誤碼 CIRC-E002）。 OpenQASM 3 syntax outside the supported subset (spec §19.2; code CIRC-E002). |
| `QCSOPEError(…)` | exception | 所有 QCSOPE 錯誤的基底類別。 Base class of all QCSOPE errors. |
| `QHDLError(…)` | exception | QHDL 解析或驗證錯誤（spec §6.6）。 QHDL parse or validation error (spec §6.6). |
| `QHDLUnitError(message_zh: 'str', message_en: 'str', hint_zh: 'str' = '', hint_en: 'str' = '') -> 'None'` | exception | 單位錯誤：維度不符或無法解析（QHDL-E010，spec §6.2）。 Unit error: dimension mismatch or unparseable unit (QHDL-E010, spec §6.2). |
| `SimulationError(…)` | exception | 模擬引擎錯誤（SIM-E0xx，附錄 B）/ simulation-engine error. |
| `choices(options: 'Iterable[object]', wanted: 'object' = '', limit: 'int' = 8) -> 'str'` | function | 修正建議中的可用名稱：最接近 ``wanted`` 的在前，最多 ``limit`` 個；沒有時為 ``-``。 The available names, for a fix hint: the closest to ``wanted`` first, at most ``limit``; ``-`` for none. |
| `coded_warning(…)` | function | 以純文字傳遞的警告（編譯診斷、manifest），格式為 ``代碼: 中文 / English (修正建議 Hint: …)``。 A warning handed on as plain text (compiler diagnostics, manifests), as ``code: zh / en (Hint: …)``. |
| `critical_first(warnings: 'Iterable[str]') -> 'tuple[str, ...]'` | function | 去除重複，嚴重警告排在最前面 / without repeats, the critical ones first. |
| `is_critical(warning: 'str') -> 'bool'` | function | 是否為嚴重警告 / whether a warning is critical. |

## `qcsope.units`

單位邊界：把 QHDL 數量轉為 SI float64，或反向格式化（spec §3 P3、§6.2）。

Unit boundary: convert QHDL quantities to SI float64 and back (spec §3 P3, §6.2).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `format_quantity(value_si: 'float', unit: 'str') -> 'dict[str, Any]'` | function | 把 SI 值格式化為指定單位的 QHDL 數量。 Format an SI value as a QHDL quantity in the given unit. |
| `parse_quantity(obj: 'Any', expected_dimension: 'str') -> 'float'` | function | 把 QHDL 數量轉為 SI float64。 Convert a QHDL quantity to an SI float64. |
| `si_unit(expected_dimension: 'str') -> 'str'` | function | 維度（具名維度或單位運算式）的 SI 單位字串，例如 ``length`` → ``m``、``dimensionless`` → ``1``。 The SI unit string of a dimension, e.g. ``length`` → ``m``, ``dimensionless`` → ``1``. |
| `unit_example(expected_dimension: 'str') -> 'str'` | function | 可以寫進 QHDL 的單位，例如 ``length`` → ``m``；單位運算式原樣回傳 / a unit that QHDL accepts for the dimension, e.g. ``length`` → ``m``; a unit expression is returned as it is. |

## `qcsope.rng`

亂數串流管理：所有隨機性都由單一 ``SeedSequence`` 衍生（spec §3 P7、§23.5 規則 5）。

Random-stream management: all randomness derives from one ``SeedSequence`` (spec §3 P7, §23.5 rule 5).

| 名稱 / name | 種類 / kind | 摘要 / summary |
|---|---|---|
| `RandomStreams(…)` | class | 一個可序列化、可衍生子串流的亂數節點。 A serializable random-stream node that can spawn child streams. |
| `check_seed(seed: 'int') -> 'int'` | function | 非負整數的 seed；不強制轉型，否則 1.7 與 1 會得到相同的亂數 / a non-negative integer seed, never coerced: otherwise 1.7 and 1 would give the same random numbers. |
| `child_seed(seed: 'int', *key: 'int') -> 'int'` | function | 由 ``seed`` 與 ``key`` 決定的獨立 seed，給一次執行中的各個子執行使用。``seed + k`` 會讓相鄰的 seed 共用子執行 （seed 2 的第 2 次就是 seed 3 的第 1 次），對多個 seed 取平均時不獨立。 An independent seed determined by ``seed`` and ``key``, for the sub-runs of one run. With ``seed + k`` neighbouring seeds share sub-runs (the 2nd of seed 2 is the 1st of seed 3), and averages over seeds are not independent. |
| `make_generator(seed: 'int', spawn_key: 'tuple[int, ...]' = ()) -> 'np.random.Generator'` | function | 由 seed 與 spawn key 建立 PCG64 ``Generator``。 Build a PCG64 ``Generator`` from a seed and a spawn key. |
