// 儀表板 v2 的頁面（CP13）：Device 3D、QEC、Experiments、Calibration、Provenance、Twin。
// Dashboard v2 pages (CP13).
import { $, CAUSES, pageError, platformBanner, showWarnings, getDoc, getJSON, postJSON, waitJob, layout, plot, empty, estimate, fmt, fmtTime, cards, css, esc, fileLines, table } from "./core.js";
import { Scene3D, webglAvailable } from "./scene.js";

export const DEVICES = new Map(); // hash → {id, file, preset, …}
export const SETUP = {}; // /api/status（搜尋的資料夾 / searched folders）
const ZONE_COLOR = { cryo: "#6ea8ec", chip: "#5dbb87", room: "#d9a441" };
let deviceScene = null;
let qecScene = null;
let qecTurn = 0; // 換場景或按下另一個按鈕時加一：較早的動畫就此停止 / bumped by a new scene or button; older animations stop
const knobHistory = { eps: [], temp: [] };
let knobRound = 0; // 換資料包後加一：之前送出的旋鈕工作不再畫出 / bumped by a pack switch; older jobs draw nothing

// 測試與 bench 用的掛鉤 / hooks for tests and the bench
window.qcsope = {
  get deviceScene() { return deviceScene; },
  get qecScene() { return qecScene; },
  async bench(opts) {
    if (!deviceScene) throw new Error("open the Device page first / 請先開啟 Device 頁");
    const r = await deviceScene.benchmark(opts);
    deviceScene.render();
    return r;
  },
};

function no3d(el, msg) {
  el.innerHTML = `<div class="empty">${esc(msg)}</div>`;
}

/** 改選裝置後重畫；失敗時以說明取代前一個裝置 / draw the chosen device; on failure the reason replaces the previous one. */
export function redraw(draw) {
  const page = $("section.page:not([hidden])");
  $("#status").textContent = "";
  pageError(null);
  draw().catch((e) => { if (!page.hidden) pageError(e); report(e); });
}

export function report(e) {
  $("#status").textContent = `錯誤 / error: ${e.message}`;
  console.error(e);
}

/** 裝置選單；保留原來選的裝置（換資料包後雜湊會變，改以檔名與 preset 認）/ fills a device menu and keeps the
    choice; a data-pack switch changes the hashes, so the file and preset identify the device then. */
export function fillDevices(sel) {
  const prev = sel.value; const name = sel.selectedOptions[0]?.textContent;
  sel.innerHTML = [...DEVICES.values()]
    .map((d) => `<option value="${esc(d.hash)}">${esc(d.file)} · ${esc(d.preset ?? "—")}</option>`).join("");
  const opts = [...sel.options];
  const same = opts.find((o) => o.value === prev) || opts.find((o) => o.textContent === name);
  if (same) sel.value = same.value;
}

async function manifestOf(run) {
  return run ? getDoc(run, "manifest") : null;
}

// ------------------------------------------------------------------------------------------ Device
export async function renderDevice(run) {
  const sel = $("#device-select");
  fillDevices(sel);
  sel.onchange = () => redraw(() => showDevice(sel.value));
  const man = await manifestOf(run);
  if (man && DEVICES.has(man.device_hash) && sel.dataset.fromRun !== run) {
    sel.value = man.device_hash;
    sel.dataset.fromRun = run;
  }
  if (!sel.value) {
    const dir = SETUP.devices?.dir ?? "devices/";
    $("#device-note").textContent = `${dir} 中沒有裝置 / no devices — ${SETUP.hints?.devices ?? "qcsope dashboard --devices <repo>/devices"}`;
    return;
  }
  await showDevice(sel.value);
}

async function showDevice(hash) {
  platformBanner((DEVICES.get(hash) || {}).platform_label);
  const panel = $("#device-params"); // 前一個裝置的元件 / a component of the previous device
  panel.innerHTML = '<p class="muted">點選元件以顯示參數 / click a component to see its parameters</p>';
  delete panel.dataset.selected;
  const lay = await getJSON(`/api/devices/${hash}/layout`);
  if ($("#device-select").value !== hash) return; // 已改選別的裝置 / another device has been chosen meanwhile
  if (!lay) throw new Error("裝置檔已改變，請重新載入頁面 / the device files have changed; reload the page");
  $("#device-note").textContent = lay.auto_layout
    ? "佈局由光路拓樸自動產生（QHDL 尚無幾何；CP17 加入版圖）/ auto layout from the optical topology"
    : "";
  const byId = new Map(lay.components.map((c) => [c.id, c]));
  $("#device-components").innerHTML = lay.components
    .map((c) => `<li><button type="button" data-cid="${esc(c.id)}" style="border-left:6px solid ${ZONE_COLOR[c.zone] || "#888"}">${esc(c.id)} <span class="muted">${esc(c.type)} · ${esc(c.fidelity)}</span></button></li>`)
    .join("");
  $("#device-components").onclick = (ev) => {
    const b = ev.target.closest("button[data-cid]");
    if (b) selectComponent(hash, b.dataset.cid).catch(report);
  };
  const el = $("#device-3d");
  if (deviceScene) { deviceScene.dispose(); deviceScene = null; }
  if (!webglAvailable()) { no3d(el, "此瀏覽器沒有 WebGL / WebGL unavailable"); return; }
  deviceScene = new Scene3D(el);
  deviceScene.setBoxes("components", lay.components.map((c) => ({
    id: c.id, zone: c.zone, position: c.geometry.position, size: c.geometry.size, color: ZONE_COLOR[c.zone] || "#888",
  })));
  const segs = [];
  for (const e of lay.connections) {
    const a = byId.get(e.from.split(".")[0]);
    const b = byId.get(e.to.split(".")[0]);
    if (a && b) segs.push([a.geometry.position, b.geometry.position, e.medium === "fiber" ? "#d9a441" : "#8a8a85"]);
  }
  deviceScene.setLines("connections", segs);
  deviceScene.frame(lay.components.map((c) => c.geometry.position));
  deviceScene.renderer.domElement.addEventListener("click", (ev) => {
    const id = deviceScene.pick(ev.clientX, ev.clientY);
    if (id) selectComponent(hash, id).catch(report);
  });
}

async function selectComponent(hash, cid) {
  const info = await getJSON(`/api/devices/${hash}/components/${encodeURIComponent(cid)}`);
  if (!info || $("#device-select").value !== hash) return;
  const panel = $("#device-params");
  if (deviceScene) {
    deviceScene.recolor("components", (it) => (it.id === cid ? "#c0504d" : ZONE_COLOR[it.zone] || "#888"));
  }
  const rows = info.params.map((p) => `<tr><td>${esc(p.name)}</td><td>${fmt(p.value_si)}</td><td>${p.uncertainty_si == null ? "—" : fmt(p.uncertainty_si)}</td><td><span class="layer layer-${esc(p.source_layer)}">${esc(p.source_layer)}</span></td></tr>`).join("");
  panel.innerHTML = `<h2>${esc(info.id)} <span class="muted">${esc(info.type)} · 精度 fidelity ${esc(info.fidelity)} (${info.fidelity_levels.map(esc).join(" / ")})</span></h2>
    <p>${esc(info.principle_zh)}<br><span class="muted">${esc(info.principle_en)}</span></p>${fileLines(info)}
    <table><thead><tr><th>參數 param</th><th>SI</th><th>±</th><th>狀態層 layer</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="muted">文獻 references: ${info.references.map(esc).join(", ") || "—"}</p>`;
  panel.dataset.selected = cid;
}

// --------------------------------------------------------------------------------------------- QEC
export async function renderQEC(run) {
  const [q, man] = await Promise.all([getDoc(run, "qec"), manifestOf(run)]);
  showWarnings("#qec-warnings", q ? man : null);
  if (!q) {
    cards("#qec-summary", []);
    noSyndrome("此 run 沒有 QEC 資料 / this run has no QEC data");
    $("#qec-note").textContent = "";
    empty("chart-pl", "—"); empty("chart-latency", "—");
    return;
  }
  const r = q.result;
  const lat = r.decoder_latency;
  const items = [
    ["d × rounds", `${q.d} × ${q.rounds}`],
    ["p_L", estimate(r.p_logical)],
    ["資源態 resource", q.resource],
  ];
  if (q.experiment) items.unshift(["模擬 simulation", q.experiment]);
  if (r.p_unencoded_per_round != null) items.push(["未編碼 unencoded / round", fmt(r.p_unencoded_per_round)]);
  if (lat) {
    // 模擬採用的延遲（每層，含排隊）/ the latency the simulation used (per layer, with queueing)
    items.push(["平均解碼延遲 mean decode latency / layer", fmtTime(lat.t_decode_mean_s)], ["p99", fmtTime(lat.t_decode_p99_s)],
      ["吞吐量 backlog ok", String(lat.backlog_ok)]);
  }
  for (const k of ["p_x", "p_y", "p_z"]) if (r[k] != null) items.push([`輸出錯誤 output ${k}`, fmt(r[k])]);
  for (const [k, v] of Object.entries(r.output_pauli_errors || {})) items.push([`輸出錯誤 output ${k}`, fmt(v)]);
  cards("#qec-summary", items);
  if (q.graph) drawSyndrome(q);
  else noSyndrome("這個 bundle 沒有存 syndrome 圖；qcsope qec 寫出的有 / no syndrome graph is stored in this bundle; those of qcsope qec have one");
  const notes = drawCurve(q.curve || []);
  $("#qec-note").textContent = notes.join(" ");
  drawLatency(q.latency_s);
}

// p_L 對 p（每個碼距一條曲線）；回傳要說明的事 / p_L against p, one curve per distance; returns remarks
function drawCurve(curve) {
  if (!curve.length) {
    empty("chart-pl", "這個 run 沒有 p_L 對 p 的曲線；以 qcsope qec --curve 產生 / this run has no p_L against p curve; qcsope qec --curve makes one");
    return [];
  }
  const notes = [];
  // 對數軸畫不出 0：零失敗的點畫在 95% 上限；p = 0 的點只能用文字說明 / a log axis cannot show 0: points without a
  // failure are drawn at their 95% upper limit, points at p = 0 are named in the text
  const none = (pt) => !(pt.p_logical.value > 0);
  if (curve.some((pt) => pt.p > 0 && none(pt))) notes.push("▽ 沒有任何失敗的點，畫的是 95% 上限 / no failure seen: the 95% upper limit is drawn.");
  const off = curve.filter((pt) => !(pt.p > 0));
  if (off.length) notes.push(`p = 0，不在圖上 / p = 0, not in the chart: ${off.map((pt) => `d = ${pt.d} (${pt.label}) p_L = ${estimate(pt.p_logical)}`).join("; ")}.`);
  const byD = new Map();
  for (const pt of curve.filter((q) => q.p > 0)) {
    if (!byD.has(pt.d)) byD.set(pt.d, []);
    byD.get(pt.d).push(pt);
  }
  const traces = [...byD.entries()].map(([d, pts]) => {
    pts.sort((a, b) => a.p - b.p);
    return { type: "scatter", mode: "lines+markers", name: `d = ${d}`, x: pts.map((p) => p.p),
      y: pts.map((p) => (none(p) ? p.p_logical.high : p.p_logical.value)),
      text: pts.map((p) => (none(p) ? `${p.label}: 0 次失敗 failures, 95% 上限 upper limit` : p.label)),
      marker: { size: 9, symbol: pts.map((p) => (none(p) ? "triangle-down-open" : "circle")) },
      error_y: { type: "data", visible: true, array: pts.map((p) => (none(p) ? 0 : p.p_logical.high - p.p_logical.value)),
        arrayminus: pts.map((p) => (none(p) ? 0 : p.p_logical.value - p.p_logical.low)) } };
  });
  // 只有一個 p 值時自動範圍會退化，所以自己留邊 / with a single p the automatic range collapses, so add a margin here
  const lp = curve.filter((pt) => pt.p > 0).map((pt) => Math.log10(pt.p));
  const lo = Math.min(...lp); const hi = Math.max(...lp); const pad = Math.max(0.1 * (hi - lo), 0.2);
  const range = lp.length ? { range: [lo - pad, hi + pad] } : {};
  plot("chart-pl", traces, layout("p_L vs p（未編碼每層錯誤率）· p_L vs unencoded p", {
    xaxis: { type: "log", title: { text: "p" }, ...range }, yaxis: { type: "log", title: { text: "p_L" } } }));
  return notes;
}

// 延遲分布（直方圖以 bar 繪製）；latency_s 是 [shot][層] / latency distribution as bars; latency_s is [shot][layer]
function drawLatency(latency) {
  const lat = latency || [];
  if (!lat.length) {
    empty("chart-latency", "這個 bundle 沒有逐層的解碼延遲 / no per-layer decode latencies are stored in this bundle");
    return;
  }
  if (!Array.isArray(lat[0])) {
    empty("chart-latency", "舊版 QCSOPE 寫出的逐層延遲不正確，請重新執行 qcsope qec / per-layer latencies written by an earlier QCSOPE are wrong; run qcsope qec again");
    return;
  }
  const ns = lat.flat().map((x) => x * 1e9);
  const hi = ns.reduce((a, b) => Math.max(a, b), 1); const lo = 0;
  const nb = 30; const w = (hi - lo) / nb;
  const counts = new Array(nb).fill(0);
  ns.forEach((x) => { counts[Math.min(nb - 1, Math.floor((x - lo) / w))] += 1; });
  plot("chart-latency", [{ type: "bar", x: counts.map((_, i) => lo + (i + 0.5) * w), y: counts, marker: { color: css("--accent") } }],
    layout("每層解碼延遲分布 · per-layer decode latency (ns)", { xaxis: { type: "linear" }, bargap: 0.02, showlegend: false }));
}

function noSyndrome(msg) {
  qecTurn += 1;
  if (qecScene) { qecScene.dispose(); qecScene = null; }
  $("#qec-stages").onclick = null;
  document.querySelectorAll("#qec-stages button").forEach((b) => { b.disabled = true; });
  no3d($("#qec-3d"), msg);
}

function drawSyndrome(q) {
  const el = $("#qec-3d");
  qecTurn += 1;
  if (qecScene) { qecScene.dispose(); qecScene = null; }
  document.querySelectorAll("#qec-stages button").forEach((b) => { b.disabled = false; });
  if (!webglAvailable()) { no3d(el, "此瀏覽器沒有 WebGL / WebGL unavailable"); return; }
  qecScene = new Scene3D(el);
  const g = q.graph;
  const P = (i) => g.nodes[i].map((v) => 1.6 * v);
  const nodes = g.nodes.map((_, i) => ({ id: i, position: P(i), color: "#8a8a85" }));
  qecScene.setSpheres("nodes", nodes, 0.16);
  const edges = g.edges.filter(([a, b]) => a < g.n_nodes && b < g.n_nodes);
  const idx = g.edges.map((e, i) => i).filter((i) => g.edges[i][0] < g.n_nodes && g.edges[i][1] < g.n_nodes);
  qecScene.frame(g.nodes.map((_, i) => P(i)));
  const s = q.sample || { erased: [], flipped: [], syndrome: [], correction: [] };
  const er = new Set(s.erased); const fl = new Set(s.flipped);
  const sy = new Set(s.syndrome); const co = new Set(s.correction);
  const stage = (k) => {
    const segs = idx.map((ei, j) => {
      const [a, b] = edges[j];
      let c = "#c9c8c2";
      if (k >= 1 && er.has(ei)) c = "#d9a441";
      if (k >= 1 && fl.has(ei)) c = "#c0504d";
      if (k >= 3 && co.has(ei)) c = "#2e8b57";
      return [P(a), P(b), c];
    });
    qecScene.setLines("edges", segs);
    qecScene.recolor("nodes", (it) => (k >= 2 && sy.has(it.id) ? "#c0504d" : "#8a8a85"));
    el.dataset.stage = String(k);
  };
  // union-find 叢集成長：每輪一幀，長滿的邊為藍、長一半的邊為淺藍（syndrome 節點保持紅色）
  // union-find cluster growth: one frame per round, full edges blue, half-grown edges light blue
  const frames = s.growth || [];
  const growFrame = (f) => {
    const fr = frames[f]; const full = new Set(fr.full); const half = new Set(fr.half);
    const segs = idx.map((ei, j) => {
      const [a, b] = edges[j];
      let c = er.has(ei) ? "#d9a441" : "#c9c8c2";
      if (half.has(ei)) c = "#9ec5e8";
      if (full.has(ei)) c = "#3b6fb6";
      return [P(a), P(b), c];
    });
    qecScene.setLines("edges", segs);
    qecScene.recolor("nodes", (it) => (sy.has(it.id) ? "#c0504d" : "#8a8a85"));
    el.dataset.stage = "growth";
    el.dataset.growthFrame = `${f + 1}/${frames.length}`;
  };
  // 依序畫出每一步；畫面換了或按了別的按鈕就停 / draws the steps one by one; stops once the scene or the button changed
  const play = async (steps) => {
    const mine = qecTurn;
    for (const [draw, ms] of steps) {
      if (mine !== qecTurn) return;
      draw();
      await new Promise((r) => setTimeout(r, ms));
    }
  };
  const growth = frames.map((_, f) => [() => growFrame(f), 500]);
  stage(0);
  $("#qec-stages").onclick = (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    qecTurn += 1;
    if (b.id === "qec-play") play([...[0, 1, 2].map((k) => [() => stage(k), 600]), ...growth, [() => stage(3), 0]]);
    else if (b.id === "qec-grow") play(growth);
    else stage(Number(b.dataset.stage));
  };
}

// ------------------------------------------------------------------------------------- Experiments
export async function renderExperiments(run) {
  const doc = run ? await getDoc(run, "experiments") : null;
  const presets = doc ? doc.presets : [];
  const sel = $("#preset-select");
  sel.innerHTML = presets.map((p, i) => `<option value="${i}">${esc(p.id)} · ${esc(p.title_zh)} / ${esc(p.title_en)}</option>`).join("");
  const drawPreset = () => {
    const p = presets[Number(sel.value)];
    if (!p) { empty("chart-preset", "此 run 沒有預設實驗結果 / no preset results in this run"); $("#preset-trend").textContent = ""; return; }
    // 元件模型的閉式性質不是模擬結果，要標明 / a closed-form property of a component model is no simulation result
    const label = (m) => (p.model_properties || []).includes(m) ? `${m} (元件模型 model)` : m;
    const traces = Object.entries(p.metrics).map(([m, ys], k) => ({
      type: "scatter", mode: "lines+markers", name: label(m), x: p.values, y: ys, yaxis: k ? "y2" : "y",
      error_y: { type: "data", array: p.errors[m] || [], visible: true },
    }));
    plot("chart-preset", traces, layout(`${p.id}: ${p.title_en}`, {
      xaxis: { type: "linear", title: { text: `${p.parameter} (${p.unit})` } },
      yaxis2: { overlaying: "y", side: "right", automargin: true } }));
    $("#preset-trend").textContent = Object.entries(p.trend_ok)
      .map(([m, ok]) => `${label(m)}: ${p.expected[m]} ${ok ? "✓" : "✗"}`).join(" · ");
  };
  sel.onchange = drawPreset;
  drawPreset();
  drawKnobChart();
  bindKnob("#knob-eps", "#knob-eps-value", "cryo_epsilon", "eps", 2);
  bindKnob("#knob-temp", "#knob-temp-value", "chip_temperature", "temp", 1);
}

// 旋鈕結果屬於某一個資料包，換了就清掉 / knob results belong to one data pack and go when it is switched
export function resetKnobs() {
  knobRound += 1;
  knobHistory.eps.length = 0;
  knobHistory.temp.length = 0;
  $("#knob-results").innerHTML = "";
  delete $("#knob-results").dataset.done;
}

function drawKnobChart() {
  const e = knobHistory.eps; const t = knobHistory.temp;
  // 還沒有點時，座標軸也是旋鈕與指標的真實範圍 / before the first point the axes already span what knobs and metrics can take
  const span = (sel) => [Number($(sel).min), Number($(sel).max)];
  const yaxis = e.length || t.length ? {} : { range: [0, 1.05] };
  plot("chart-knob", [
    { type: "scatter", mode: "markers", name: "M (ε) 元件模型 model", x: e.map((p) => p.value), y: e.map((p) => p.metrics.indistinguishability_M) },
    { type: "scatter", mode: "markers", name: "HOM V (ε)", x: e.map((p) => p.value), y: e.map((p) => p.metrics.hom_visibility) },
    { type: "scatter", mode: "markers", name: "F_pro (ΔT)", x: t.map((p) => p.value), y: t.map((p) => p.metrics.process_fidelity), xaxis: "x2" },
  ], layout("旋鈕重算 · knob recomputations", {
    xaxis: { type: "linear", title: { text: "ε (K)" }, domain: [0, 0.48], range: span("#knob-eps") },
    xaxis2: { type: "linear", title: { text: "ΔT (K)" }, domain: [0.52, 1], anchor: "y", range: span("#knob-temp") }, yaxis }), null);
}

function bindKnob(inputSel, outSel, knob, key, digits) {
  const input = $(inputSel);
  const out = $(outSel);
  if (input.dataset.bound) return;
  input.dataset.bound = "1";
  input.addEventListener("input", () => { out.textContent = Number(input.value).toFixed(digits); });
  input.addEventListener("change", async () => {
    const value = Number(input.value);
    const box = $("#knob-results");
    const round = knobRound;
    box.dataset.busy = knob;
    $("#status").textContent = `重算中 / recomputing ${knob} = ${value}…`;
    try {
      const job = await postJSON("/api/experiments", { knob, value });
      const res = await waitJob(job);
      $("#status").textContent = "";
      if (round !== knobRound) return;
      knobHistory[key].push(res);
      const items = Object.entries(res.metrics).map(([m, v]) => [`${m} @ ${knob} = ${value}`, fmt(v)]);
      const prev = [...box.querySelectorAll(".card")].filter((c) => c.dataset.knob !== knob).map((c) => c.outerHTML).join("");
      box.innerHTML = prev + items.map(([l, v]) => `<div class="card" data-knob="${knob}"><div class="label">${esc(l)}</div><div class="value">${esc(v)}</div></div>`).join("");
      box.dataset.done = `${knob}:${value}`;
      drawKnobChart();
    } catch (e) {
      $("#status").textContent = `錯誤 / error: ${e.message}`;
      console.warn(e);
    } finally {
      delete box.dataset.busy;
    }
  });
}

// ------------------------------------------------------------------------------------- Calibration
export async function renderCalibration(run) {
  const c = await getDoc(run, "calibration");
  if (!c) {
    $("#cal-note").textContent = "此 run 沒有校正報告 / this run has no calibration report";
    cards("#cal-summary", []); empty("chart-cal-error", "—"); empty("chart-cal-z", "—");
    $("#cal-table").innerHTML = "";
    return;
  }
  const rows = c.entries;
  // 有效參數吸收了其他未知量，沒有同名的真值可以比較 / effective parameters absorb other unknowns; no hidden value of
  // that name is the same quantity
  $("#cal-note").textContent = `${c.note_zh} ${c.note_en}` + (rows.some((r) => r.effective)
    ? " 「有效參數」包含其他未知量（例如光源耦合、傳播相位），不與單一真值比較。Parameters marked effective include other unknowns (source coupling, propagation phases) and are not compared with a single hidden value." : "");
  const zs = rows.filter((r) => r.z_after != null).map((r) => Math.abs(r.z_after));
  cards("#cal-summary", [
    ["流程 routines", c.routines.join(", ")],
    ["shots", String(c.shots)],
    ["參數 parameters", String(rows.length)],
    ["max |z|（校正後 after）", zs.length ? fmt(Math.max(...zs), 2) : "—"],
  ]);
  const none = rows.length ? "真實儀器沒有隱藏真值可以比較 / real instruments have no hidden truth to compare with"
    : "這次校正沒有擬合任何參數 / this calibration fitted no parameter";
  const withTruth = rows.filter((r) => r.truth != null);
  const rel = (e, r) => (e == null ? null : e / Math.max(Math.abs(r.truth), 1e-300));
  plot("chart-cal-error", [
    { type: "bar", name: "校正前 before", x: withTruth.map((r) => r.path), y: withTruth.map((r) => rel(r.error_before, r)), marker: { color: css("--bad") } },
    { type: "bar", name: "校正後 after", x: withTruth.map((r) => r.path), y: withTruth.map((r) => rel(r.error_after, r)), marker: { color: css("--good") } },
  ], layout("相對誤差 |x − 真值| / |真值| · relative error vs hidden truth", { barmode: "group", yaxis: { type: "log" }, xaxis: { tickangle: -40 } }), none);
  plot("chart-cal-z", [{ type: "bar", x: withTruth.map((r) => r.path), y: withTruth.map((r) => r.z_after), marker: { color: css("--accent") } }],
    layout("校正後 z = (擬合 − 真值)/σ · after-calibration z-score", { showlegend: false, xaxis: { tickangle: -40 } }), none);
  table("cal-table", ["參數 path", "流程 routine", "單位 unit (SI)", "校正前 before", "校正後 after", "σ", "真值 truth (MockLab)", "z"],
    rows.map((r) => [r.path, r.routine, r.unit || "1", fmt(r.before), fmt(r.after), fmt(r.sigma), r.effective ? "有效參數 effective" : fmt(r.truth), fmt(r.z_after, 2)]));
}

// -------------------------------------------------------------------------------------- Provenance
export async function renderProvenance(run) {
  const p = await getDoc(run, "provenance");
  const sel = $("#prov-op");
  const disc = $("#prov-discarded");
  if (!p) {
    sel.innerHTML = "";
    $("#prov-tier").textContent = "此 run 沒有 provenance（T0/T1 結果的 trace 見 manifest）/ no provenance document";
    disc.innerHTML = "";
    $("#prov-detail").innerHTML = "";
    empty("chart-prov-layers", "—");
    return;
  }
  $("#prov-tier").textContent = `tier ${p.tier}`;
  disc.innerHTML = Object.entries(p.summary.discarded)
    .map(([step, items]) => `<li data-step="${esc(step)}"><strong>${esc(step)}</strong>：${items.map((x) => `<code>${esc(x)}</code>`).join(" ")}</li>`).join("")
    || "<li>none</li>";
  const traces = p.traces || [];
  sel.innerHTML = traces.length
    ? traces.map((t, i) => `<option value="${i}">#${esc(t.logical_op_index)} ${esc(t.logical_op)}</option>`).join("")
    : `<option value="-1">${esc(p.tier)} 記憶實驗 / memory experiment</option>`;
  const draw = () => {
    const t = traces[Number(sel.value)];
    const steps = t ? t.approximations : p.approximations.map((a) => ({ from_tier: a.from, to_tier: a.to, method: a.method, discarded: a.discarded }));
    const chain = steps.map((a) => `<tr><td>${esc(a.from_tier)} → ${esc(a.to_tier)}</td><td>${esc(a.method)}</td><td>${(a.discarded || []).map(esc).join(", ")}</td></tr>`).join("");
    let html = `<h2>近似鏈 · approximation chain</h2><table><thead><tr><th>步驟 step</th><th>方法 method</th><th>丟棄 discarded</th></tr></thead><tbody>${chain}</tbody></table>`;
    if (t) {
      html = `<h2>#${esc(t.logical_op_index)} ${esc(t.logical_op)}</h2>
        <p><strong>元件 components</strong>：${t.components.map(esc).join(", ")}</p>
        <p><strong>效應 effects</strong>：${t.effects_included.map(esc).join(", ")}</p>
        <p><strong>instrument</strong>：${t.instrument_hashes.map((h) => `<code>${esc(h.slice(0, 19))}…</code>`).join(" ")}</p>` + html
        + `<h2>參數 · parameters</h2><table><thead><tr><th>path</th><th>SI</th><th>狀態層 layer</th></tr></thead><tbody>${t.params.slice(0, 60).map((q) => `<tr><td>${esc(q.path)}</td><td>${fmt(q.value_si)}</td><td>${esc(q.source_layer)}</td></tr>`).join("")}</tbody></table>`;
    }
    $("#prov-detail").innerHTML = html;
    const counts = {};
    for (const q of t ? t.params : []) counts[q.source_layer] = (counts[q.source_layer] || 0) + 1;
    const keys = Object.keys(counts);
    plot("chart-prov-layers", [{ type: "bar", x: keys, y: keys.map((k) => counts[k]), marker: { color: css("--accent") } }],
      layout("參數來源層 · parameter source layers", { showlegend: false }),
      "沒有逐一記錄參數的來源層 / the source layers of single parameters are not recorded here");
  };
  sel.onchange = draw;
  draw();
  bindShot(run, p.n_shots);
}

// 選一個 shot：分類、解碼位元、該 shot 的探測器事件與決定它的邏輯操作（spec §20.2）
// choose a shot: its class, decoded bits, detector events and the logical ops behind it
async function bindShot(run, nShots) {
  const input = $("#prov-shot");
  const box = $("#prov-shot-detail");
  if (!nShots) { box.hidden = true; input.disabled = true; return; }
  input.max = String(nShots - 1);
  const chosen = () => Math.min(nShots - 1, Math.max(0, Math.floor(Number(input.value) || 0)));
  const show = async () => {
    const k = chosen();
    const s = await getJSON(`/api/runs/${run}/shots/${k}`).catch(() => null);
    if (input.onchange !== show || k !== chosen()) return; // 已換 run 或 shot / another run or shot by now
    if (!s) { box.hidden = true; input.disabled = true; return; }
    input.disabled = false;
    input.max = String(s.n_shots - 1);
    box.hidden = false;
    const ev = s.events.map((e) => `<tr><td>${esc(e.detector)}</td><td>${fmt(e.t_in_slot_s * 1e9, 3)}</td><td>${esc(CAUSES[e.true_cause] ?? e.true_cause)}</td></tr>`).join("");
    const ops = s.ops.map((o) => `<tr><td>#${esc(o.index ?? "—")} ${esc(o.op)}</td><td>${esc(o.tier)}</td><td>${o.discarded.map(esc).join(", ")}</td></tr>`).join("");
    box.innerHTML = `<h2>Shot ${esc(s.shot)} / ${esc(s.n_shots)}</h2>
      <p><strong>分類 class</strong>：${esc(s.shot_class)}${s.bits !== null ? ` · <strong>位元 bits</strong>：<code>${esc(s.bits)}</code>` : ""}</p>
      <h2>事件 · events（true_cause 只有模擬可得 / simulation only）</h2>
      <table><thead><tr><th>探測器 detector</th><th>t (ns, in slot)</th><th>true_cause</th></tr></thead><tbody>${ev || "<tr><td colspan=3>—</td></tr>"}</tbody></table>
      <h2>決定此 shot 的操作 · ops behind this shot</h2>
      <table><thead><tr><th>op</th><th>tier</th><th>丟棄 discarded</th></tr></thead><tbody>${ops || "<tr><td colspan=3>—</td></tr>"}</tbody></table>`;
    box.dataset.shot = String(s.shot);
  };
  input.onchange = show;
  await show();
}

// -------------------------------------------------------------------------------------------- Twin
export async function renderTwin(run) {
  const man = await manifestOf(run);
  const hash = man && man.device_hash;
  // 切換資料包後雜湊會變：改用同一個裝置的目前版本並說明 / switching the data pack changes the hash:
  // show the same device under the current pack, and say so
  const same = [...DEVICES.values()].find((d) => man && d.id === man.device_id);
  const use = hash && DEVICES.has(hash) ? hash : same && same.hash;
  const tw = use ? await getJSON(`/api/devices/${use}/twin?run=${run}`) : null;
  const level = (man && man.twin_level) || (tw && tw.twin_level) || "—";
  cards("#twin-summary", [
    ["twin_level", level],
    ["裝置 device", (man && man.device_id) || (tw && tw.device_id) || "—"],
    ["實體 instance", (man && man.instance_id) || (tw && tw.instance_id) || "—"],
    ["校正來源 calibration sources", man && man.calibration_sources ? String(man.calibration_sources.length) : "—"],
  ]);
  const warn = [];
  if (tw && use !== hash) warn.push("⚠ 此 run 用的是另一份裝置資料；下表是目前資料包的內容 / this run used other device data; the tables show the active data pack");
  for (const w of (tw && tw.bom_warnings) || []) warn.push(`⚠ ${w}`);
  if (level === "V3-mock") warn.push("⚠ MockLab 的假裝 V3，不是真實機器的孿生 / MockLab's pretend V3, not a twin of a real machine");
  for (const w of (tw && tw.staleness_warnings) || []) warn.push(`⚠ ${w.code} ${w.message_zh} / ${w.message_en}`);
  $("#twin-warnings").innerHTML = warn.map((w) => `<p class="warning">${esc(w)}</p>`).join("")
    || `<p class="muted">沒有過期警告 / no staleness warnings</p>`;
  if (!tw) {
    $("#twin-history").innerHTML = `<tbody><tr><td>此 run 的裝置不在 devices/ 目錄 / the run's device is not in the devices directory</td></tr></tbody>`;
    $("#twin-bom").innerHTML = ""; $("#twin-bindings").innerHTML = "";
    return;
  }
  table("twin-history", ["檔案 source", "實體 instance", "項目 entries", "校正時間 calibrated at", "已套用 applied"],
    tw.calibration_history.map((h) => [h.source, h.instance ?? "—", h.entries, h.calibrated_at.join(", ") || "—", h.applied ? "✓" : "—"]));
  const origin = { real: "真實資料 real", stand_in: "替代資料 stand-in", unbound: "文獻值 literature" };
  table("twin-bom", ["型別 type", "廠商 maker", "料號 part no.", "版本 rev", "狀態 lifecycle", "資料來源 data", "數量 count"],
    tw.bom.map((b) => [b.component_type, b.manufacturer || "—", b.part_number || "—", b.revision || "—", b.lifecycle || "—", origin[b.origin] || b.origin, b.quantity]));
  table("twin-bindings", ["元件 component", "型別 type", "零件 part", "資料來源 data"],
    tw.bindings.map((b) => [b.id, b.type, b.part || "未綁定 unbound", origin[b.origin || "unbound"]]));
}

