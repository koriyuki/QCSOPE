// Run 頁與 noise budget 的 what-if 滑桿（spec §20.2）/ the Run page and noise-budget what-if sliders.
import { $, CAUSES, RUNS, getDoc, getJSON, layout, plot, empty, fmt, cards, css, esc, table, postJSON, waitJob } from "./core.js";

// 不是執行電路的 run：說明是什麼、該看哪一頁 / runs that execute no circuit: what they are and which page shows them
const NO_CIRCUIT = {
  qec: ["QEC 模擬", "a QEC simulation", "QEC"], calibration: ["校正", "a calibration", "Calibration"],
  experiment: ["預設實驗", "a set of preset experiments", "Experiments"], device: ["裝置資料", "a device record", "Device"],
};

// ---------------------------------------------------------------------------------------- Run
export async function renderRun(run) {
  const [circ, pir, ir, man] = await Promise.all([
    getDoc(run, "circuit"), getDoc(run, "program"), getDoc(run, "ir"), getDoc(run, "manifest"),
  ]);
  const info = RUNS.get(decodeURIComponent(run));
  const what = NO_CIRCUIT[man && man.tier === "T2" ? "qec" : info && info.kind];
  const other = what && !circ ? `這是${what[0]}，沒有執行電路；請看 ${what[2]} 頁 / this is ${what[1]}, no circuit was run; see the ${what[2]} page` : null;
  const tier = man ? man.tier : null;
  cards("#run-summary", [
    ["tier", man ? man.tier : "—"],
    ["電路 circuit", circ ? `${circ.name} · ${circ.n_qubits} qubits · ${circ.ops.length} ops` : "—"],
    ["PIR", pir ? `${pir.instructions.length} instructions · ${pir.static_settings.length} settings` : "—"],
    ["git_commit", man && man.git_commit ? man.git_commit.slice(0, 12) : "—"],
  ]);
  // 1. 電路 / circuit
  if (circ) {
    table("run-circuit", ["#", "op", "qubits", "params", "clbits"],
      circ.ops.map((o, i) => [i, o.name, o.qubits.join(","), o.params.map((p) => fmt(p, 3)).join(","), o.clbits.join(",")]));
  } else {
    $("#run-circuit").innerHTML = `<caption>${esc(other || "此 run 沒有 circuit.json / no circuit.json")}</caption>`;
  }
  // 2. 圖樣與 fusion 網路（MBQC）/ pattern and fusion network (MBQC)
  const box = $("#run-pattern");
  if (ir) {
    // 以圖片顯示：SVG 裡的腳本不會執行 / shown as an image: scripts inside the SVG never run
    const img = document.createElement("img");
    img.alt = "MBQC 圖樣 / pattern";
    img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(ir.pattern_svg)}`;
    box.replaceChildren(img);
    const fn = ir.fusion_network;
    cards("#run-network", [
      ["圖樣節點 pattern nodes", String(ir.pattern.nodes)], ["圖樣邊 edges", String(ir.pattern.edges)],
      ["資源態 resource states", String(fn.resource_states)], ["fusion", String(fn.fusions)],
      ["量測 measurements", String(fn.measurements)], ["串流寬度 stream width", String(fn.stream_width)],
    ]);
  } else {
    // T1 執行的一定是 MBQC 程式：沒有 ir.json 只表示沒有存 / T1 always runs an MBQC program, so a missing ir.json
    // only means that it was not stored
    const why = other || (tier === "T1" ? "這個 bundle 沒有存 MBQC 圖樣（ir.json）/ the MBQC pattern (ir.json) is not stored in this bundle"
      : tier === "T3" ? "T3 執行邏輯電路，沒有 MBQC 圖樣 / T3 runs the logical circuit; there is no MBQC pattern"
        : "此程式沒有 MBQC 圖樣（單 qubit 或 postselected 路線）/ no MBQC pattern for this route");
    box.innerHTML = `<div class="empty">${esc(why)}</div>`;
    $("#run-network").innerHTML = "";
  }
  // 3. PIR 時序 / PIR timing
  if (pir && pir.instructions.length) {
    const ins = pir.instructions;
    const t = ins.map((x) => (x.slot ?? 0) * (pir.clock.slot_s || 0) + (x.offset_s ?? 0));
    plot("chart-pir", [{
      type: "scatter", mode: "markers", x: t, y: ins.map((x) => x.target), text: ins.map((x) => x.op),
      marker: { color: css("--accent"), size: 9 }, hovertemplate: "%{text} → %{y}<br>t = %{x:.3e} s<extra></extra>",
    }], layout("Physical IR 指令 · instructions", { xaxis: { type: "linear", title: { text: "t (s)" } }, yaxis: { type: "category" } }));
  } else {
    empty("chart-pir", other || (tier === "T3" ? "沒有 PIR（T3 執行邏輯電路）/ no PIR (T3 runs the logical circuit)"
      : pir ? "PIR 沒有任何指令 / the PIR holds no instruction" : "這個 bundle 沒有存 PIR / the PIR is not stored in this bundle"));
  }
  // 4. 光子事件時間軸與偵測點擊 / photon-event timeline and detector clicks
  const ev = info && info.has.includes("events") ? await getJSON(`/api/runs/${run}/events?offset=0&limit=2000`) : null;
  if (!ev || !ev.total) {
    empty("chart-events", other || (["T1", "T3"].includes(tier) ? "此 run 沒有事件（T1／T3 只存解碼結果）/ no events (T1/T3 keep decoded shots only)"
      : ev ? "沒有任何探測器事件 / no detector clicked" : "這個 bundle 沒有存事件 / the events are not stored in this bundle"));
    empty("chart-clicks", "—");
    $("#run-events-note").textContent = "";
    return;
  }
  const c = ev.columns;
  const tIn = c.t_click_s.map((t, i) => t - c.shot[i] * ev.slot_s);
  const traces = Object.entries(CAUSES).map(([k, name]) => {
    const idx = c.true_cause.map((v, i) => (v === Number(k) ? i : -1)).filter((i) => i >= 0);
    return { type: "scattergl", mode: "markers", name, x: idx.map((i) => c.shot[i]), y: idx.map((i) => tIn[i] * 1e9),
      text: idx.map((i) => c.detector[i]), marker: { size: 5 }, hovertemplate: "shot %{x} · %{text}<br>%{y:.3f} ns<extra></extra>" };
  }).filter((tr) => tr.x.length);
  plot("chart-events", traces, layout(`光子事件時間軸（前 ${c.shot.length} / ${ev.total} 個）· event timeline`,
    { xaxis: { type: "linear", title: { text: "shot" } }, yaxis: { title: { text: "t − shot·T (ns)" } } }));
  const dets = Object.keys(ev.clicks_per_detector);
  plot("chart-clicks", [{ type: "bar", x: dets, y: dets.map((d) => ev.clicks_per_detector[d]), marker: { color: css("--good") } }],
    layout("偵測點擊 · detector clicks (all events)"));
  $("#run-events-note").textContent = `${ev.total} 個事件、${ev.n_shots} shots；true_cause 只有模擬可得，解碼不使用 / ` +
    `${ev.total} events over ${ev.n_shots} shots; true_cause exists only in simulation and is never used for decoding.`;
}

// -------------------------------------------------------------------------- what-if sliders
export async function renderWhatIf(run) {
  const box = $("#whatif");
  const info = await getJSON(`/api/runs/${run}/what_if`).catch(() => null);
  if (!info || (!info.knobs.length && info.reason && (info.supported || !info.tier))) {
    box.innerHTML = `<p class="note">what-if 滑桿無法使用 / the what-if sliders are not available: ${esc(info ? info.reason : "—")}</p>`;
    return;
  }
  if (!info.supported) {
    box.innerHTML = `<p class="note">what-if 只支援 T0／T1 run（此 run 為 ${esc(info.tier)}）/ what-if supports T0 and T1 runs only</p>`;
    return;
  }
  const how = info.exact
    ? ["精確機率", "exact probabilities"]
    : [`同 seed 重新抽樣 ${info.shots} shots（T1，含 ± 標準誤）`, `re-sampling ${info.shots} shots with the same seed (T1, ± standard error)`];
  box.innerHTML = `<p class="note">拖動滑桿後以物理引擎重跑（${how[0]}，指標 P(${esc(info.metric_key)})，分母含被拒絕的 shot）。
    Moving a slider re-runs the physics engines (${how[1]}, metric P(${esc(info.metric_key)}) over all shots).</p>` +
    info.knobs.map((k) => `<label class="knob">${esc(k.label_zh)} · ${esc(k.label_en)}${k.unit ? ` (${esc(k.unit)})` : ""}
      <input type="range" data-knob="${esc(k.key)}" min="${esc(k.min)}" max="${esc(k.max)}" step="${esc(k.step)}" value="${esc(k.value)}">
      <output data-out="${esc(k.key)}">${fmt(k.value, 3)}</output></label>`).join("") +
    `<div id="whatif-result" class="cards"></div>`;
  // 換 run 會重畫這一頁，再拖一次會有新的工作：較早的結果一律不寫 / choosing another run redraws the page and
  // another move starts a new job; results of earlier jobs are never written
  const res = box.querySelector("#whatif-result");
  let turn = 0;
  box.querySelectorAll("input[type=range]").forEach((input) => {
    const out = box.querySelector(`output[data-out="${input.dataset.knob}"]`);
    input.addEventListener("input", () => { out.textContent = fmt(Number(input.value), 3); });
    input.addEventListener("change", async () => {
      turn += 1;
      const mine = turn;
      const current = () => mine === turn && res.isConnected;
      const value = Number(input.value);
      res.dataset.busy = "1";
      $("#status").textContent = `重算中 / recomputing ${input.dataset.knob} = ${value}…`;
      try {
        const job = await postJSON("/api/experiments", {
          run: decodeURIComponent(run), what_if: { [input.dataset.knob]: value }, shots: info.exact ? null : info.shots,
        });
        const r = await waitJob(job);
        if (!current()) return;
        cards(res, [
          [`${r.metric} 基準 baseline`, fmt(r.baseline.value)],
          [`${r.metric} @ ${input.dataset.knob} = ${fmt(value, 3)}`, fmt(r.what_if.value)],
          ["Δ", info.exact ? fmt(r.delta) : `${fmt(r.delta)} ± ${fmt(r.delta_std_error)}`],
        ]);
        res.dataset.done = `${input.dataset.knob}:${value}`;
        $("#status").textContent = "";
      } catch (e) {
        console.warn(e);
        if (current()) $("#status").textContent = `錯誤 / error: ${e.message}`;
      } finally {
        if (mine === turn) delete res.dataset.busy;
      }
    });
  });
}
