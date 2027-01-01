# QCSOPE

**以物理為基礎的量子電腦模擬器 · Physics-Based Quantum Computer Simulator (PBQCS)**

**[中]** QCSOPE 是一台在傳統電腦上執行的「虛擬量子電腦」。量子電路先被編譯成真實可製造的硬體操作（加熱器功率、電光開關、波片角度、觸發時序），再由自寫的物理引擎算出光子偵測事件。第一版以光量子（dual-rail、fusion-based）為核心，目標是在真實雜訊下展示 Grover 與 Shor 分解 15，並以 d=3 表面碼展示錯誤更正。

**[EN]** QCSOPE is a "virtual quantum computer" that runs on a classical PC. Quantum circuits are first compiled into manufacturable hardware operations (heater powers, electro-optic switches, waveplate angles, trigger timing); a home-grown physics engine then computes the photon detection events. The first version is photonic (dual-rail, fusion-based), aiming to demonstrate Grover and Shor-15 under realistic noise and error correction with a d=3 surface code.

## 狀態 · Status

**[中]** 實作中，依 [spec.md](spec.md) 的 checkpoint 表（§25）分階段進行。CP0–CP16 已完成（套件版本 0.16.0；checkpoint 的 git tag `cpNN` 由 [`tools/tag_checkpoints.sh`](tools/tag_checkpoints.sh) 建立）；CP17–CP19（真實硬體整合）實作中：目前以標示清楚的替代資料執行，取得真實資料後以 `qcsope data use <資料包>` 一次切換。各 checkpoint 的內容見下表與 [CHANGELOG.md](CHANGELOG.md)。

**[EN]** Under implementation, checkpoint by checkpoint per [spec.md](spec.md) §25. CP0–CP16 are done (package version 0.16.0; the checkpoint git tags `cpNN` are created by [`tools/tag_checkpoints.sh`](tools/tag_checkpoints.sh)); CP17–CP19 (real-hardware integration) are in progress: they run on clearly labelled stand-in data, and `qcsope data use <pack>` switches everything to real data once it is available. See the table below and [CHANGELOG.md](CHANGELOG.md).

| CP | 狀態 Status |
|---|---|
| CP0 基礎建設 Foundations | ✅ |
| CP1 QHDL v0.1 | ✅ |
| CP2 線性光學物理 Linear-optics physics | ✅ |
| CP3 單 qubit MVP Single-qubit MVP | ✅ |
| CP4 光源與探測器 Sources & detectors | ✅ |
| CP5 多光子引擎 Multi-photon engine | ✅ |
| CP6 糾纏基元與通道萃取 Entangling primitives & channel extraction | ✅ |
| CP7 後端與 MockLab Backends & MockLab | ✅ |
| CP8 MBQC 編譯器 + T1 MBQC compiler + T1 | ✅ |
| CP9 Grover（無 QEC）+ noise budget + 儀表板 v1 · Grover, noise budget, dashboard v1 | ✅ |
| CP10 Shor-15（無 QEC，含續跑）· Shor-15 without QEC, resumable runs | ✅ |
| CP11 FBQC 表面碼（T2、6-ring、編碼 fusion、UF/MWPM、解碼延遲）· FBQC surface code | ✅ |
| CP12 邏輯層與有 QEC 的演算法（T3、LogicalErrorModel、magic state、資源報告）· logical layer with QEC | ✅ |
| CP13 實驗模式（故障注入、E1–E8）與儀表板 v2（3D、QEC、校正、provenance、twin）· experiment mode & dashboard v2 | ✅ |
| CP14 光源與糾纏路線比較（SPDC vs 量子點、postselected CZ vs FBQC、自旋 cluster 插件）· source & route comparisons | ✅ |
| CP15 多架構 plugin（超導 transmon、離子阱，entry points + conformance suite）· cross-architecture plug-ins | ✅ |
| CP16 效能、kernel、Mojo 準備度、文件 · performance, kernels, Mojo readiness, docs | ✅ |

## 安裝 · Install

```bash
pip install -e ".[dev]"          # Python 3.11 / 3.12, Windows or Linux
python -c "import qcsope; print(qcsope.__version__)"
```

**[中]** 只想使用、不修改程式時，可以改裝 wheel：`python -m build` 後 `pip install dist/qcsope-*.whl`。裝置檔隨套件安裝，在任何資料夾都能用 `qcsope.resources.data_dir("devices")` 找到；以下範例的 `devices/…` 假設在 QCSOPE 資料夾內執行。
**[EN]** To use QCSOPE without changing it, install a wheel instead: `python -m build`, then `pip install dist/qcsope-*.whl`. The device files come with the package; `qcsope.resources.data_dir("devices")` finds them from any folder. The examples below write `devices/…` and assume the QCSOPE folder.

### 儀表板 · Dashboard

```bash
pip install -e ".[dashboard]"     # 在 QCSOPE 資料夾內執行 / run inside the QCSOPE folder
qcsope dashboard --demo           # 先產生示範 run，再開 http://127.0.0.1:8765（只綁定本機 / localhost only）
qcsope dashboard --runs runs/     # 之後只開儀表板 / afterwards just open the dashboard
```

**[中]** `--demo` 會在 `runs/` 寫入 6 個由物理引擎實際計算的示範 run（約 1 分鐘），讓每一頁都有內容。裝置資料夾預設為目前資料夾的 `devices/`，否則為隨套件安裝的裝置檔；啟動時會印出兩個資料夾與數量，資料缺少時頁面頂端也會顯示搜尋的路徑與要執行的指令。
**[EN]** `--demo` writes six demo runs computed by the physics engines (about a minute) so every page has content. The device folder defaults to `./devices`, else the device files installed with the package; startup prints both folders and counts, and the page shows the searched path and the command to run when data is missing.

```python
from qcsope.algorithms import grover
from qcsope.analysis import fbqc_report
from qcsope.analysis.fbqc import fbqc_failure_rates
from qcsope.backends import VirtualBackend
from qcsope.compiler.compile import CompileOptions
from qcsope.dashboard import write_run_bundle

vb = VirtualBackend("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T1")
# 預設的 multiplexing="auto" 要求每個 shot 50 % 成功率，這組參數達不到（COMP-E030），所以固定 M
# the default multiplexing="auto" asks for a 50 % shot success, out of reach here (COMP-E030), so M is fixed
prog = vb.compile(grover(2, "11"), CompileOptions(multiplexing=64))
rep = fbqc_report(vb, grover(2, "11"), shots=1000, program=prog)
print(rep.show())                  # accepted_fraction、P(success | accepted)、TVD、資源 / resources
# program 與 failure_rates 供 Run 與 Failures 頁使用 / for the Run and Failures pages
write_run_bundle("runs", rep.result, ideal=rep.ideal, success_keys=rep.success_keys, program=prog,
                 failure_rates=fbqc_failure_rates(prog, vb.realized))
```

### 實驗模式 · Experiment mode

```python
from qcsope.backends import VirtualBackend
from qcsope.experiment.presets import run_preset
from qcsope.frontend import QuantumCircuit

vb = VirtualBackend("devices/photonic/p1_single_qubit.qhdl.yaml", preset="literature_2026")
exp = vb.experiment()
exp.inject("qd0", "source_dephasing", 2.0, mode="scale")      # 元件 id、型別或 "*" / id, type or "*"
exp.set_temperature(4.0, "cryo_epsilon")                       # 低溫 ε 旋鈕 / cryo ε knob
exp.sweep("waveguide", "waveguide_loss", [0.0, 1.0, 3.0], unit="dB/cm")
qc = QuantumCircuit(1, 1)
qc.h(0)
qc.measure_all()
sw = exp.run(qc, 2000, seed=1)   # SweepResult：每點一個 Result / one Result per point
print(sw.values, [r.accepted_fraction for r in sw.results])
print(exp.changes())   # 每個參數的前後值與來源層 / before/after values and source layers
print(run_preset("E3").trend_ok("photon_survival"))  # E1–E8 預設實驗 / presets E1–E8
```

**[中]** 注入寫在新的 `experiment` 來源層（runtime ≻ experiment ≻ calibration ≻ instance ≻ design），控制器的 `known()` 看不到；結果由物理引擎重算，manifest 記錄注入與參數變更。儀表板 v2 新增 Device（Three.js 3D，點選看參數）、QEC、Experiments（ε／晶片溫度旋鈕觸發後端重算）、Calibration、Provenance、Twin 頁；`qcsope dashboard --runs runs/ --devices devices/`。
**[EN]** Injections live in a new `experiment` source layer that the controller's `known()` never sees; physics engines recompute the results and the manifest records the injections and parameter changes. Dashboard v2 adds Device (Three.js 3D with picking), QEC, Experiments (ε / chip-temperature knobs trigger a backend recompute), Calibration, Provenance and Twin pages.

### Shor-15

```python
from qcsope.algorithms import shor_circuit, shor_factor, shor_success_keys
from qcsope.backends import VirtualBackend, run_resumable
from qcsope.compiler.compile import CompileOptions

vb = VirtualBackend("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T1")
opts = CompileOptions(multiplexing=64)   # 見上方儀表板範例 / see the dashboard example above
rep = shor_factor(vb, N=15, a=7, variant="iterative", options=opts)   # textbook / iterative / compiled
print(rep.factors, rep.success, rep.conditional_success, rep.log10_p_success_per_shot)
# 一整晚的執行：可中斷，之後 `qcsope resume runs/shor` 繼續 / overnight run, resumable
res = run_resumable(vb, shor_circuit(15, 7, "iterative"), 2000, "runs/shor", seed=1, options=opts)
```

**[中]** 沒有 QEC 時每個 fusion 都必須成功（shot 成功率極小），所以計數是「所有 fusion 成功」條件下的重要性抽樣，報告會明確標示；`compiled` 變體使用已知答案，只供對照。
**[EN]** Without QEC every fusion must succeed (a vanishing shot success rate), so counts are importance-sampled conditional on fusion success and the report says so; the `compiled` variant uses the known answer and is for comparison only.

### FBQC 表面碼 · FBQC surface code

```python
from qcsope.analysis import qec_threshold_report
from qcsope.hardware import load_device
from qcsope.qec import memory_experiment

rd = load_device("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026").realize(seed=1)
res = memory_experiment(rd, d=3, rounds=3, shots=2000, resource="ring6_encoded22")
print(res.p_logical, res.p_unencoded, res.backlog_ok, res.physical_summary["mean_p_erase"])
rep = qec_threshold_report(rd, name="literature_2026")      # 是否低於閾值 + 逐群組一維掃描
print(rep.to_markdown())                                    # below threshold? + per-group 1D scans
```

**[中]** 6-ring fusion 網路的 syndrome 圖以 FCC 晶格實作（鍵滲流閾值 0.1202 與論文的 11.98 % 一致）；每個 fusion 的 XX／ZZ 結果由 fusion instrument 推導，(2,2) Shor 編碼 fusion 以 4 個物理 fusion 精確列舉。以 `literature_2026` 參數，單一物理 fusion 的每個結果約有 90 % 被 erase，編碼 fusion 更高，約 99.95 %（上面印出的 `mean_p_erase`），遠高於閾值，報告會如實說明。
**[EN]** The 6-ring network's syndrome graph is realized as an FCC lattice (bond-percolation threshold 0.1202, matching the paper's 11.98 %); each fusion's XX/ZZ outcomes come from the fusion instrument, and the (2,2)-Shor encoded fusion is an exact enumeration over 4 physical fusions. With `literature_2026` parameters each outcome of one physical fusion is erased about 90 % of the time and each outcome of the encoded fusion even more often, about 99.95 % (the `mean_p_erase` printed above), far above threshold, and the report says so.

### 有 QEC 的演算法 · Algorithms with QEC (T3)

```python
from qcsope.algorithms import shor_circuit, shor_success_keys
from qcsope.backends import VirtualBackend
from qcsope.compiler import QECOptions

vb = VirtualBackend("devices/photonic/p2_fbqc_small.qhdl.yaml", preset="literature_2026", tier="T3",
                    qec=QECOptions(d=3, distillation="15to1", run_dir="runs"))
res = vb.run(shor_circuit(15, 7, "iterative"), 2000).result()
keys = set(shor_success_keys(3, 15, 7))
print(res.success_probability(lambda k: k in keys), res.manifest["warnings"])   # QEC-W001 高於閾值時
print(res.manifest["resources"])        # 光子、光源、fusion、機器時間 / photons, sources, fusions, time
print(res.trace(5).render())            # T0 → T1 → T2 → T3 的 provenance trace
```

**[中]** `LogicalErrorModel` 由同一個模擬裝置的 FBQC 記憶實驗推導（d 與 d+2，run bundle 寫入 `run_dir`，`derived_from` 記錄其 id）：primal／dual 空間切面失敗 → 邏輯 X／Z，時間切面失敗 → lattice surgery 的 parity 量測錯誤；T 閘以 π/4 基底量測 instrument 注入 magic state，可選 15-to-1 蒸餾（35 p³）。電路先降階到 Clifford + T（任意角度以 Ross–Selinger 合成計 T 數），T3 以理想邏輯動作 ∘ 邏輯錯誤通道執行（`abstraction_level = "logical"`）。
**[EN]** The `LogicalErrorModel` is derived from FBQC memory experiments on the same simulated device (d and d+2; run bundles under `run_dir`, ids in `derived_from`): primal/dual spatial-cut failures → logical X/Z, time-cut failures → lattice-surgery parity errors; T gates inject magic states through the π/4-basis measurement instrument, optionally with 15-to-1 distillation (35 p³). Circuits are lowered to Clifford + T (arbitrary angles counted by Ross–Selinger T counts) and T3 runs ideal logical action ∘ logical error channel (`abstraction_level = "logical"`).

### 光源與路線比較 · Source and route comparisons (CP14)

```python
from qcsope.algorithms import grover
from qcsope.analysis import compare_routes, compare_sources
from qcsope.backends import VirtualBackend

ps = VirtualBackend("devices/photonic/p1_postselected_cz.qhdl.yaml", tier="T0", fabrication="known")
spdc = VirtualBackend("devices/photonic/p1_postselected_cz_spdc.qhdl.yaml", tier="T0", fabrication="known")
fb = VirtualBackend("devices/photonic/p2_fbqc_small.qhdl.yaml", tier="T0")
circs = {"grover2": grover(2, "11")}
print(compare_sources(circs, ps, spdc, pump_powers_w=(5e-3, 20e-3, 80e-3)).show())  # 多光子差異 / multi-photon Δ
print(compare_routes(circs, fb, ps).show())    # 接受率、P(success | acc)、資源 / acceptance, success, resources
```

**[中]** `p1_postselected_cz` 是閘模型 2-qubit 晶片（Ralph 1/3 耦合器 CZ，符合計數後選）；編譯器只用已知模型合成旋轉並把 CZ 的局部相位併入下一層。兩個串接的 postselected CZ 會洩漏（前一個 CZ 的聚束事件可在後一個 CZ 回到符合子空間），編譯器以 COMP-W062 警告；理想晶片上 Grover-2 的 P(11 | 接受) ≈ 0.64。`qd_spin_cluster` 產生器插件（`fbqc.generators.<名稱>: {plugin: qd_spin_cluster, count, config}`）產生 Lindner–Rudolph 線性 cluster，L0 為理想態。
**[EN]** `p1_postselected_cz` is a gate-model 2-qubit chip (Ralph 1/3-coupler CZ, coincidence post-selection); the compiler synthesises rotations from the known model only and folds each CZ's local phases into the next layer. Two cascaded post-selected CZs leak (bunching in the first CZ can re-enter the coincidence subspace at the second), flagged as COMP-W062; on the ideal chip Grover-2 gives P(11 | accepted) ≈ 0.64. The `qd_spin_cluster` generator plugin (`fbqc.generators.<name>: {plugin: qd_spin_cluster, count, config}`) produces Lindner–Rudolph linear clusters, ideal at L0.

### 多架構 plugin · Cross-architecture plug-ins (CP15)

```bash
pip install -e plugins/qcsope-superconducting -e plugins/qcsope-trapped-ion
```

```python
from qcsope.backends import VirtualBackend
from qcsope.frontend import QuantumCircuit
from qcsope.testing import run_plugin_suite

bell = QuantumCircuit(2, 2, name="bell")
bell.h(0); bell.cx(0, 1); bell.measure(0, 0); bell.measure(1, 1)
sc = VirtualBackend("devices/superconducting/sc_minimal.qhdl.yaml", fabrication="known")
ion = VirtualBackend("devices/trapped_ion/ion_minimal.qhdl.yaml", fabrication="known")
prog = ion.compile(bell)                 # PIR 方言 qcsope.pir.trapped_ion/0.2：raman_pulse、ms_gate、detect
print(ion.exact(prog))                   # Lindblad（自旋去相位、聲子加熱、Raman 散射）+ 泊松偵測
print(run_plugin_suite("superconducting", "devices/superconducting/sc_minimal.qhdl.yaml").summary())
```

**[中]** 新架構以 plugin 套件加入，不修改核心（spec §5.5）：五個 entry-point 群組 `qcsope.components`、`qcsope.physics_models`、`qcsope.path_generators`、`qcsope.channel_extractors`、`qcsope.pir_dialects`。元件模型回傳共用的 `Hamiltonian` 動作（rad/s、控制項、Lindblad 算符），由 `qcsope.engines.lindblad` 積分。超導 plugin：3 能階 transmon（|2⟩ 洩漏）、DRAG 脈衝、磁通調到 |11⟩↔|20⟩ 共振 + 高斯耦合器脈衝的 CZ、虛擬 Z、色散讀出。離子阱 plugin：兩個 ¹⁷¹Yb⁺ + 質心聲子模、Raman 載波、Mølmer–Sørensen（L1 含 Debye–Waller）、螢光偵測。脈衝校正只用已知模型；L0 Bell 為理想（誤差 < 1e-4）。`tools/lint_shared_interfaces.py` 檢查共用介面不含光子專屬名稱（AC-15.4）。
**[EN]** New architectures are plug-in packages with no core changes (spec §5.5), registered through five entry-point groups. Component models return the shared `Hamiltonian` action, integrated by `qcsope.engines.lindblad`. Superconducting: 3-level transmons (|2⟩ leakage), DRAG pulses, a flux-to-|11⟩↔|20⟩ CZ with a Gaussian coupler pulse, virtual Z, dispersive readout. Trapped ion: two ¹⁷¹Yb⁺ ions plus the centre-of-mass mode, Raman carrier, Mølmer–Sørensen (Debye–Waller at L1), fluorescence detection. Pulses are calibrated on the known model only; L0 Bell states are ideal (< 1e-4). `tools/lint_shared_interfaces.py` keeps the shared interfaces free of photonic-only names (AC-15.4).

### 效能、kernel 與文件 · Performance, kernels and docs (CP16)

```bash
qcsope bench --mode quick --out bench.json   # spec §24.6 的 10 個效能預算 / the ten §24.6 budgets
python tools/mojo_audit.py                # §23.5 規則 1–7 的 AST 稽核（應為 0 違規）/ Mojo readiness audit
python tools/gen_conformance.py           # 由 NumPy 參考實作重建 tests/conformance/*.npz
python tools/run_examples.py              # 以 QCSOPE_SMOKE=1 執行 examples/01–12
python tools/gen_api_docs.py              # 產生雙語 API 參考 docs/api.md
```

**[中]** 熱點 kernel（`permanent_glynn`、`sv_apply_1q/2q`、`sv_measure_project` 等）都是固定 dtype 的純函式，規格在 [`qcsope/kernels/SPEC.md`](qcsope/kernels/SPEC.md)，語言中立的 conformance 向量在 `tests/conformance/`。全部以 NumPy 實作，安裝不需要編譯器。選配的 The Walrus（`pip install -e ".[fast-optics]"`）提供另一份獨立的永久式，供 `get_kernel(name, "thewalrus")` 對照；引擎一律用 NumPy。T1／T3 的狀態向量作用與量測走 `sv_apply_1q/2q`、`sv_measure_project`。T2 的穩定子與 Pauli frame 由 Stim 計算，MWPM 解碼使用 PyMatching，主方程式由 QuTiP 積分。`qcsope bench` 在 quick 模式只跑部分 shot 並線性外推，報告含機器資訊與 kernel 後端。範例 `examples/01–12` 從單光子 H 閘到有 QEC 的 Shor-15；完整 API 見 [docs/api.md](docs/api.md)。
**[EN]** Hot kernels are pure fixed-dtype functions specified in [`qcsope/kernels/SPEC.md`](qcsope/kernels/SPEC.md) with language-neutral conformance vectors in `tests/conformance/`. All are written in NumPy, so installing needs no compiler. The optional The Walrus (`pip install -e ".[fast-optics]"`) adds an independent implementation of the permanents to compare with, `get_kernel(name, "thewalrus")`; the engines always use NumPy. T1 / T3 state-vector updates and measurements run through `sv_apply_1q/2q` and `sv_measure_project`. Stim computes the T2 stabilizers and Pauli frames, MWPM decoding uses PyMatching, and QuTiP integrates the master equations. `qcsope bench` quick mode runs a fraction of the shots and extrapolates linearly; the report records the machine and kernel backends. Examples `examples/01–12` go from a single-photon H gate to Shor-15 with QEC; the full API is in [docs/api.md](docs/api.md).

```python
import qcsope as qs
qs.parse_quantity({"value": 0.5, "unit": "dB/cm"}, "attenuation")   # → 11.51 (1/m, SI)
rng = qs.RandomStreams(seed=42).generator()
```

```bash
qcsope validate devices/photonic/p1_small.qhdl.yaml   # QHDL 診斷與雜湊 / diagnostics and hashes
D=devices/photonic/p1_single_qubit.qhdl.yaml
qcsope compile h.qasm --device $D --out h.pir.json                       # Physical IR
qcsope run h.qasm --device $D --shots 2000 --preset literature_2026 --tier auto --seed 3 --out runs/h
qcsope run bell.py --device devices/photonic/p2_fbqc_small.qhdl.yaml --multiplexing 64 --shots 1000 --out runs/bell   # FBQC 多 qubit 電路 / multi-qubit circuit on FBQC
qcsope budget runs/h --method ablation                                    # → runs/h/noise_budget.json
qcsope qec --device devices/photonic/p2_fbqc_small.qhdl.yaml --d 3 --rounds 3 --shots 1e4 --decoder uf --out runs/qec_d3
qcsope calibrate --device devices/photonic/b1_polarization.qhdl.yaml --mocklab --routines all --out runs/cal
```

**[中]** 電路檔可以是 `.qasm`（OpenQASM 3 子集：`qubit`、`bit`、stdgates.inc、`gate`、`const`、`for`、`measure`、`reset`、`if`／`else`，其餘拋出 `QASMUnsupported`）或 `.py`（模組層級的 `QuantumCircuit`，名為 `circuit`／`qc` 者優先）。`run` 的 bundle 含 `circuit.json` 與套用 preset 後的 `device.qhdl.yaml`，`budget` 由它們重跑。`--out` 可以重複使用：前一次執行的檔案會被取代，你自己加入或改過的檔案不會；它們會被當成新執行的文件時，指令以 BACK-E003 結束，不寫入任何東西。
**[EN]** Circuit files are `.qasm` (OpenQASM 3 subset: `qubit`, `bit`, stdgates.inc, `gate`, `const`, `for`, `measure`, `reset`, `if` / `else`; anything else raises `QASMUnsupported`) or `.py` (a module-level `QuantumCircuit`, `circuit` / `qc` first). A `run` bundle holds `circuit.json` and the preset-applied `device.qhdl.yaml`, from which `budget` re-runs. `--out` may be used again: the files of the earlier run are replaced, files that you added or changed are not; when one of them would pass for a document of the new run, the command stops with BACK-E003 and writes nothing.

```python
from qcsope.hardware import load_device
dev = load_device("devices/photonic/p1_small.qhdl.yaml")       # design + fab/instance/cal overlays
rd = dev.realize(seed=7)                                       # 一個實體晶片 / one physical chip
rd.resolve("wg_003.loss")       # ResolvedParam(value_si=11.97…, source_layer="calibration", …)
rd.manifest_fields()["twin_level"]                             # "V2"（overlay 檔最高 V2；V3 需量測來源 / overlay files give at most V2）
```

### 真實零件與一鍵切換 · Real parts and the one-step switch (CP17–CP19)

```bash
qcsope data use standin                      # 內建的替代資料（預設），附模擬的儀器 / built-in stand-in data (the default) with simulated instruments
qcsope calibrate --device devices/photonic/p1_lab_bench.qhdl.yaml --dry-run   # 儀器與數位分身見 docs/hardware.md / instruments and digital twins: docs/hardware.md
qcsope loop run --device devices/photonic/p1_single_qubit.qhdl.yaml   # 閉環校正，寫入前由人確認 / closed loop with human approval
qcsope assemble --device devices/photonic/p1_lab_bench.qhdl.yaml   # 整機裝不裝得起來（3D 見儀表板「整機 Machine」頁）/ assembly check; 3D view on the Machine page
qcsope layout export --device devices/photonic/p1_lab_bench.qhdl.yaml --gds chip.gds   # 需要 / needs qcsope[layout]
qcsope data use public                       # 內建的公開真實資料：19 種零件，附來源 / built-in public data: 19 part types with sources
qcsope bom --device devices/photonic/p1_lab_bench.qhdl.yaml --out bom.csv
qcsope parts snspd --where 'reset_time<=30ns'
qcsope data init my_lab                      # 建立資料包範本 datapacks/my_lab（不進 git）/ create a pack template
qcsope data check my_lab                     # 檢查，並列出仍缺的真實資料 / check it, list what is still missing
qcsope data use my_lab                       # 一次切換；或用儀表板右上角的選單 / switch, or use the dashboard menu
```

**[中]** 一個資料包放一台機器的全部外部資料：零件資料表（`*.part.yaml`）、PDK、量測、安全限制與驗證參考資料。切換後，`load_device` 載入的每個裝置都改用它，程式與 QHDL 檔不用改；沒有涵蓋的元件沿用替代值並逐一標示（`fallback: error` 則直接報錯）。優先順序：QHDL／文獻值 ≺ 資料表與 PDK ≺ 實體量測 ≺ 明確的 overrides。內建的 `standin` 不是任何廠商的規格，使用它的結果標為替代資料，`twin_level` 維持 V1。
**[EN]** A data pack holds all external data of one machine: datasheets (`*.part.yaml`), PDK, measurements, safety limits and validation references. After a switch every device `load_device` loads uses it, with no change to code or QHDL files; components it does not cover keep stand-in values and are labelled (`fallback: error` refuses instead). Precedence: QHDL / literature ≺ datasheet and PDK ≺ measurements of the chip ≺ explicit overrides. The built-in `standin` pack specifies no vendor's product; results using it are labelled and stay at twin level V1.

**[中]** 連接真實儀器時用 QCoDeS 驅動：`pip install -e ".[lab]"`。安全關卡與設定方法見 [docs/hardware.md](docs/hardware.md)。
**[EN]** Real instruments are reached through QCoDeS drivers: `pip install -e ".[lab]"`. The safety gates and the setup are in [docs/hardware.md](docs/hardware.md).

**[中]** 波導、耦合器、MZI 與任何被動光路也可以直接用模擬軟體或網路分析儀匯出的 S 參數檔（`.sNp`）描述：`pip install -e ".[photonics]"`，用法與檢查見 [docs/s-parameters.md](docs/s-parameters.md)。
**[EN]** Waveguides, couplers, MZIs and any passive circuit can also be described by an S-parameter file (`.sNp`) from a simulator or a network analyser: `pip install -e ".[photonics]"`; usage and checks are in [docs/s-parameters.md](docs/s-parameters.md).

**[中]** 晶片版圖可以改由 gdsfactory 產生，再接著加光柵耦合器、金屬走線與晶圓廠的元件：`pip install -e ".[layout-gdsfactory]"`（會安裝 GPL-3.0 授權的 KLayout），見 [docs/chip-layout.md](docs/chip-layout.md)。
**[EN]** Chip layouts can also be made with gdsfactory and then extended by grating couplers, metal routes and foundry cells: `pip install -e ".[layout-gdsfactory]"` (this installs KLayout, licensed under the GPL-3.0); see [docs/chip-layout.md](docs/chip-layout.md).

**[中]** 內建的 `public` 資料包收錄廠商公開型錄、產品頁與論文中的零件規格，每個零件檔的 `datasheet.url` 是來源；`derived:` 標出不是原文、而是推算的值（`qcsope data check public` 會列出）。定向耦合器、MZI 與熱光相移器沒有公開的廠商資料，仍是替代值。它不含儀器設定，所以不能用來連接儀器。
**[EN]** The built-in `public` pack holds part specs from public vendor catalogues, product pages and papers; each part file's `datasheet.url` names the source, and `derived:` marks values that were computed rather than stated (`qcsope data check public` lists them). Directional couplers, MZIs and thermo-optic phase shifters have no public vendor data and stay stand-in. It has no instrument settings, so it cannot be used to connect to instruments.

## 開發 · Development

```bash
ruff check . && ruff format --check .   # 風格 style
mypy                                    # --strict on qcsope/
lint-imports                            # 架構合約 architecture contracts (spec §23.4)
lint-imports plugins/importlinter.toml  # 同上，架構 plug-ins（需先安裝）/ same for the architecture plug-ins (installed)
pytest -m "not slow" -n auto            # 測試 tests；pytest -k ac_01 只跑 CP1 驗收 / CP1 acceptance only
```

**[中]** 貢獻規則（雙語註解、測試命名、合併規則）見 [CONTRIBUTING.md](CONTRIBUTING.md)。
**[EN]** Contribution rules (bilingual comments, test naming, merge policy) are in [CONTRIBUTING.md](CONTRIBUTING.md).

## 授權 · License

MIT — see [LICENSE](LICENSE).
