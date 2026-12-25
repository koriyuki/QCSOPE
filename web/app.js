// QCSOPE 儀表板 v2（原生 ES modules，無建置步驟）/ dashboard v2 (native ES modules, no build step).
import { $, RUNS, platformBanner, criticalBanner, pageError, showWarnings, getDoc, getJSON, layout, plot, empty, estimate, fmt, cards, css, esc } from "./core.js";
import { renderRun, renderWhatIf } from "./run.js";
import { renderDevice, renderQEC, renderExperiments, renderCalibration, renderProvenance, renderTwin, resetKnobs, DEVICES, SETUP } from "./pages2.js";
import { renderMachine } from "./machine.js";

const PAGES = {
  run: renderRun, results: renderResults, noise: renderNoise, failures: renderFailures,
  machine: renderMachine, device: renderDevice, qec: renderQEC, experiments: renderExperiments,
  calibration: renderCalibration, provenance: renderProvenance, twin: renderTwin,
};

function estimatesFrom(res) {
  let probs = res.probabilities;
  if (!probs && res.counts) {
    const n = Object.values(res.counts).reduce((a, b) => a + b, 0) || 1;
    probs = Object.fromEntries(Object.entries(res.counts).map(([k, v]) => [k, v / n]));
  }
  return Object.fromEntries(Object.entries(probs || {}).map(([k, v]) => [k, { value: v, low: v, high: v }]));
}

async function renderResults(run) {
  const [res, man] = await Promise.all([getDoc(run, "results"), getDoc(run, "manifest")]);
  $("#known-answer").hidden = !(man && man.compiled_with_known_answer);
  showWarnings("#results-warnings", man);
  if (!res) { cards("#results-summary", []); empty("chart-counts", "沒有結果 / no results"); empty("chart-classes", ""); return; }
  const shots = res.n_shots ?? (man && man.shots_completed);
  if (!res.estimates && !res.probabilities && !res.counts) {
    // 例如 QEC 模擬（T2）：只有邏輯錯誤率 / for example a QEC simulation (T2): a logical error rate only
    cards("#results-summary", [
      ["邏輯錯誤率 logical error p_L", estimate(res.p_logical)],
      ["shots", shots == null ? "—" : String(shots)],
    ]);
    empty("chart-counts", "這個 run 沒有位元串計數；QEC 模擬請看 QEC 頁 / this run has no bitstring counts; for QEC simulations see the QEC page");
    empty("chart-classes", "—");
    return;
  }
  // 舊 bundle 可能只有 probabilities 或 counts（SPEC-API-008）/ older bundles may lack estimates
  const est = res.estimates || estimatesFrom(res);
  const keys = Object.keys(est).sort();
  const p = keys.map((k) => est[k].value);
  const err = keys.map((k) => est[k].high - est[k].value);
  const errm = keys.map((k) => est[k].value - est[k].low);
  const traces = [{ type: "bar", name: "模擬 simulated (95% CI)", x: keys, y: p, marker: { color: css("--accent") },
    error_y: { type: "data", array: err, arrayminus: errm, visible: true } }];
  if (res.ideal) traces.push({ type: "bar", name: "理想 ideal", x: keys, y: keys.map((k) => res.ideal[k] || 0), marker: { color: css("--muted") } });
  plot("chart-counts", traces, layout(res.ideal ? "P(位元串 | accepted) vs 理想 · vs ideal" : "P(位元串 | accepted)（這個 run 沒有存理想分布 · no ideal distribution stored）", { barmode: "group", yaxis: { range: [0, 1.05] } }),
    "沒有被接受的 shot / no shot was accepted");
  const cls = res.shot_classes || {};
  plot("chart-classes", [{ type: "bar", x: Object.keys(cls), y: Object.values(cls), marker: { color: css("--good") } }],
    layout(res.weighted ? "Shot 分類（重要性抽樣的條件化樣本）· shot classes (conditioned samples)" : "Shot 分類 · shot classes"),
    "這個 bundle 沒有存 shot 分類 / this bundle holds no shot classes");
  const items = [
    ["accepted_fraction", fmt(res.accepted_fraction)],
    ["shots", shots == null ? "—" : String(shots)],
    ["抽樣 sampling", man ? man.sampling || "direct" : "—"],
  ];
  if (res.success) items.push([`P(${res.success_keys.join("|")} | accepted)`, estimate(res.success)]);
  if (res.tvd) items.push(["TVD(ideal)", `${fmt(res.tvd.value)} ± ${fmt(res.tvd.std_error, 3)}`]);
  if (res.model_uncertainty) {
    const mu = res.model_uncertainty;
    items.push([`統計誤差 statistical (${mu.metric})`, `± ${fmt(mu.statistical_std, 3)}`]);
    items.push(["模型不確定度 model band", `[${fmt(mu.band[0])}, ${fmt(mu.band[1])}] (n=${mu.n_ensemble})`]);
  }
  cards("#results-summary", items);
}

async function renderNoise(run) {
  await renderWhatIf(run);
  const nb = await getDoc(run, "noise_budget");
  if (!nb) {
    $("#noise-note").textContent = "此 run 沒有 noise budget / this run has no noise budget";
    empty("chart-waterfall", "—"); empty("chart-accepted", "—"); return;
  }
  $("#noise-note").textContent = (nb.platform_label ? `⚠ ${nb.platform_label} · ` : "") + `※ ${nb.note}`;
  const groups = Object.keys(nb.contributions);
  if (nb.method === "sensitivity") {
    // ∂metric/∂ln(param) 是各自獨立的導數，不會累加成 full → ideal，所以畫成橫向長條而非瀑布圖 /
    // independent derivatives that do not add up from full to ideal: a bar chart, not a waterfall
    const d = groups.map((g) => nb.contributions[g].value);
    plot("chart-waterfall", [{ type: "bar", orientation: "h", y: groups, x: d,
      marker: { color: d.map((v) => (v >= 0 ? css("--good") : css("--bad"))) },
      error_x: { type: "data", array: groups.map((g) => nb.contributions[g].std_error), visible: true },
      hovertemplate: "%{y}: %{x:.4g}<extra></extra>" }],
      layout(`∂${nb.metric}/∂ln(param)（sensitivity）· 敏感度`, { showlegend: false }));
  } else {
  const x = ["完整 full", ...groups, "理想 ideal"];
  const base = [0]; const y = [nb.total.value]; const colors = [css("--accent")];
  let level = nb.total.value;
  for (const g of groups) {
    const d = nb.contributions[g].value;
    base.push(d >= 0 ? level : level + d); y.push(Math.abs(d)); colors.push(d >= 0 ? css("--good") : css("--bad"));
    level += d;
  }
  base.push(0); y.push(nb.ideal.value); colors.push(css("--muted"));
  const errs = [nb.total.std_error, ...groups.map((g) => nb.contributions[g].std_error), nb.ideal.std_error];
  plot("chart-waterfall", [{ type: "bar", x, y, base, marker: { color: colors },
    error_y: { type: "data", array: errs, visible: true },
    hovertemplate: "%{x}: %{y:.4f}<extra></extra>" }],
    layout(`${nb.metric}（${nb.method}）瀑布圖 · waterfall`, { showlegend: false, xaxis: { tickangle: -40 } }));
  }
  const acc = nb.accepted || {};
  const ak = Object.keys(acc);
  if (ak.length) {
    plot("chart-accepted", [{ type: "bar", x: ak, y: ak.map((k) => acc[k]), marker: { color: css("--accent") } }],
      layout("各情境 accepted_fraction · per scenario", { yaxis: { type: "log" }, xaxis: { tickangle: -40 } }));
  } else {
    const wi = nb.what_if || {}; const wk = Object.keys(wi);
    plot("chart-accepted", [{ type: "bar", x: wk, y: wk.map((k) => wi[k].value), marker: { color: css("--accent") } }],
      layout("What-if 情境 · scenarios"),
      "這個 noise budget 沒有各情境的 accepted_fraction 或 what-if 結果 / this noise budget holds no accepted_fraction per scenario and no what-if results");
  }
}

async function renderFailures(run) {
  const fr = await getDoc(run, "failure_rates");
  if (!fr) { cards("#failures-summary", []); empty("chart-primitives", "此 run 沒有失敗率資料（只有 FBQC 的 run 有）/ no failure-rate data (FBQC runs only)"); empty("chart-aborts", "—"); return; }
  const names = []; const succ = [];
  for (const [k, v] of Object.entries(fr.preparation || {})) {
    names.push(`herald ${k}`); succ.push(v.herald_prob);
    names.push(`herald ${k} (M=${fr.multiplexing})`); succ.push(v.multiplexed_herald_prob);
  }
  for (const [k, v] of Object.entries(fr.fusion || {})) { names.push(`fusion ${k}`); succ.push(v.success); }
  for (const [k, v] of Object.entries(fr.measurement || {})) { names.push(`meas ${k}`); succ.push(v.valid); }
  plot("chart-primitives", [{ type: "bar", x: names, y: succ, marker: { color: css("--good") } }],
    layout("各基元成功率 · per-primitive success", { yaxis: { range: [0, 1.05] }, xaxis: { tickangle: -40 } }));
  const ab = fr.abort_budget || {}; const ak = Object.keys(ab);
  plot("chart-aborts", [{ type: "bar", x: ak, y: ak.map((k) => ab[k]), marker: { color: css("--bad") } }],
    layout("中止原因比例 · abort budget", { xaxis: { tickangle: -40 } }),
    "沒有記錄中止原因 / no abort reasons were recorded");
  cards("#failures-summary", [
    ["預測接受率 predicted success", fmt(fr.predicted_shot_success)],
    ["log10", fmt(fr.predicted_log10_success, 2)],
    ["多工 multiplexing", String(fr.multiplexing)],
    ["開關每級透射 switch stage", fmt(fr.switch_stage_transmission)],
  ]);
}

function currentPage() {
  const h = location.hash.replace("#", "");
  return h in PAGES ? h : "results";
}

let showing = Promise.resolve();
async function show() {
  const page = currentPage();
  document.querySelectorAll("section.page").forEach((s) => { s.hidden = s.dataset.page !== page; });
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === page));
  const run = $("#run-select").value;
  const status = $("#status");
  delete document.body.dataset.ready;
  pageError(null);
  const needsRun = !["machine", "device", "experiments"].includes(page);
  if (!run && needsRun) { status.textContent = "runs/ 中沒有 run bundle / no run bundles in runs/"; return; }
  // B1 驗證平台的結果在每一頁都標示（spec §5.3.1）；裝置頁依所選裝置在 renderDevice 中設定
  // B1 results are labelled on every page; the device page sets it from the selected device
  platformBanner(run ? (RUNS.get(run) || {}).platform_label : null);
  criticalBanner(null);
  criticalBanner(run ? await getDoc(encodeURIComponent(run), "manifest") : null);
  status.textContent = "載入中 / loading…";
  await PAGES[page](encodeURIComponent(run || ""));
  status.textContent = "";
  document.body.dataset.ready = page;
}

function failed(e) {
  $("#status").textContent = `錯誤 / error: ${e.message}`;
  console.error(e);
}

const showPage = () => show().catch((e) => { pageError(e); failed(e); });

function queueShow() {
  showing = showing.then(showPage);
  return showing;
}

// 沒有 run 或裝置時，說明搜尋了哪個資料夾、該執行什麼指令 / say which folder was searched and what to run
function setupBanner(st) {
  if (!st) return;
  Object.assign(SETUP, st);
  const msgs = [];
  if (st.runs.n_runs === 0) {
    msgs.push(`<p>⚠ <code>${esc(st.runs.dir)}</code> 中沒有 run，所以多數頁面是空的。先在 QCSOPE 資料夾執行
      <code>${esc(st.hints.runs)}</code> 產生示範資料。<br>No runs in that folder, so most pages are empty: run
      <code>${esc(st.hints.runs)}</code> to write demo runs.</p>`);
  }
  (st.runs.errors || []).slice(0, 5).forEach((e) => msgs.push(`<p>✗ 略過無法讀取的 run / skipped an unreadable run:
    <code>${esc(e.id)}</code>: ${esc(e.error)}</p>`));
  const d = st.devices;
  if (!d.n_devices) {
    const why = d.exists ? `沒有可載入的 *.qhdl.yaml（找到 ${d.n_files} 個檔案）/ no loadable *.qhdl.yaml (${d.n_files} files)`
      : "資料夾不存在 / folder not found";
    msgs.push(`<p>⚠ 裝置資料夾 <code>${esc(d.dir ?? "—")}</code>：${why}。請指定：<code>${esc(st.hints.devices)}</code></p>`);
  }
  if (!d.n_devices) (d.errors || []).slice(0, 5).forEach((e) => msgs.push(`<p>✗ <code>${esc(e.file)}</code>: ${esc(e.error)}</p>`));
  const el = $("#setup-banner");
  el.innerHTML = msgs.join("");
  el.hidden = msgs.length === 0;
}

// 資料包：一鍵切換替代資料與真實資料 / data packs: one-click switch between stand-in and real data
function showPacks(doc) {
  if (!doc) return;
  const sel = $("#pack-select");
  const label = (p) => p.error ? "檔案有錯 invalid" : p.origin === "real" ? "真實 real" : "替代 stand-in";
  sel.innerHTML = doc.packs.map((p) => `<option value="${esc(p.name)}"${p.error ? " disabled" : ""}>${esc(p.name)} · ${label(p)}</option>`).join("");
  sel.value = doc.active;
  sel.title = doc.packs.filter((p) => p.error).map((p) => `${p.name}: ${p.error}`).join("\n");
  const act = doc.packs.find((p) => p.name === doc.active);
  const badge = $("#pack-badge");
  const real = act && act.origin === "real";
  badge.textContent = real ? `真實資料 ${doc.n_real}/${doc.readiness.length}` : "替代資料 stand-in";
  badge.className = `layer ${real ? "layer-calibration" : "layer-experiment"}`;
  badge.title = doc.readiness.map((r) => `${{ real: "✓", stand_in: "△", missing: "✗" }[r.status]} ${r.title_zh}`).join("\n");
  sel.dataset.active = doc.active;
}

async function switchPack() {
  const sel = $("#pack-select");
  const res = await fetch("/api/datapacks", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ use: sel.value }) });
  const doc = await res.json();
  if (!res.ok) {
    sel.value = sel.dataset.active;
    throw new Error(doc.detail);
  }
  showPacks(doc);
  resetKnobs();
  const devices = await getJSON("/api/devices");
  DEVICES.clear();
  (devices || []).forEach((d) => DEVICES.set(d.hash, d));
}

async function init() {
  const [runs, devices, st, packs] = await Promise.all([
    getJSON("/api/runs"), getJSON("/api/devices"), getJSON("/api/status").catch(() => null),
    getJSON("/api/datapacks").catch(() => null),
  ]);
  showPacks(packs);
  // 切換後重畫目前頁面 / redraw the current page after a switch
  $("#pack-select").addEventListener("change", () => { showing = showing.then(switchPack).then(showPage, failed); });
  setupBanner(st);
  (runs || []).forEach((r) => RUNS.set(r.id, r));
  (devices || []).forEach((d) => DEVICES.set(d.hash, d));
  const sel = $("#run-select");
  sel.innerHTML = (runs || []).map((r) => `<option value="${esc(r.id)}">${esc(r.name)} · ${esc(r.id)}${r.platform_label ? " · B1" : ""}</option>`).join("");
  const want = new URLSearchParams(location.search).get("run");
  if (want && (runs || []).some((r) => r.id === want)) sel.value = want;
  sel.addEventListener("change", queueShow);
  window.addEventListener("hashchange", queueShow);
  await queueShow();
}

init().catch(failed);
