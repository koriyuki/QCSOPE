// QCSOPE 儀表板 v1（原生 ES module，無建置步驟）/ dashboard v1 (native ES module, no build step).
const $ = (sel) => document.querySelector(sel);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const PAGES = { results: renderResults, noise: renderNoise, failures: renderFailures };
const RUNS = new Map(); // id → {has: [...]}：只請求存在的文件，避免 404 / only fetch documents that exist

async function getDoc(run, kind) {
  const info = RUNS.get(decodeURIComponent(run));
  if (!info || !info.has.includes(kind)) return null;
  return getJSON(`/api/runs/${run}/${kind}`);
}

async function getJSON(url) {
  const r = await fetch(url);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

function layout(title, extra = {}) {
  const { xaxis = {}, yaxis = {}, ...rest } = extra;
  return {
    title: { text: title, font: { size: 14 } },
    paper_bgcolor: css("--panel"), plot_bgcolor: css("--panel"),
    font: { color: css("--text") }, margin: { t: 48, r: 16, b: 110, l: 64 },
    legend: { orientation: "h", y: -0.3 },
    // 位元串是類別，不是數字 / bitstrings are categories, not numbers
    xaxis: { type: "category", automargin: true, ...xaxis },
    yaxis: { exponentformat: "power", automargin: true, ...yaxis },
    ...rest,
  };
}

function plot(id, traces, lay) {
  const el = document.getElementById(id);
  Plotly.react(el, traces, lay, { displaylogo: false, responsive: true });
}

function empty(id, msg) {
  const el = document.getElementById(id);
  Plotly.purge(el);
  el.innerHTML = `<div class="empty">${msg}</div>`;
}

function fmt(x, digits = 4) {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  if (x !== 0 && (Math.abs(x) < 1e-3 || Math.abs(x) >= 1e4)) return x.toExponential(2);
  return Number(x).toFixed(digits);
}

function cards(id, items) {
  $(id).innerHTML = items
    .map(([label, value]) => `<div class="card"><div class="label">${label}</div><div class="value">${value}</div></div>`)
    .join("");
}

async function renderResults(run) {
  const [res, man] = await Promise.all([getDoc(run, "results"), getDoc(run, "manifest")]);
  $("#known-answer").hidden = !(man && man.compiled_with_known_answer);
  if (!res) { empty("chart-counts", "沒有結果 / no results"); empty("chart-classes", ""); return; }
  const keys = Object.keys(res.estimates).sort();
  const p = keys.map((k) => res.estimates[k].value);
  const err = keys.map((k) => res.estimates[k].high - res.estimates[k].value);
  const errm = keys.map((k) => res.estimates[k].value - res.estimates[k].low);
  const traces = [{ type: "bar", name: "模擬 simulated (95% CI)", x: keys, y: p, marker: { color: css("--accent") },
    error_y: { type: "data", array: err, arrayminus: errm, visible: true } }];
  if (res.ideal) traces.push({ type: "bar", name: "理想 ideal", x: keys, y: keys.map((k) => res.ideal[k] || 0), marker: { color: css("--muted") } });
  plot("chart-counts", traces, layout("P(位元串 | accepted) vs 理想 · vs ideal", { barmode: "group", yaxis: { range: [0, 1.05] } }));
  const cls = res.shot_classes;
  plot("chart-classes", [{ type: "bar", x: Object.keys(cls), y: Object.values(cls), marker: { color: css("--good") } }],
    layout(res.weighted ? "Shot 分類（重要性抽樣的條件化樣本）· shot classes (conditioned samples)" : "Shot 分類 · shot classes"));
  const items = [
    ["accepted_fraction", fmt(res.accepted_fraction)],
    ["shots", String(res.n_shots)],
    ["抽樣 sampling", man ? man.sampling || "direct" : "—"],
  ];
  if (res.success) items.push([`P(${res.success_keys.join("|")} | accepted)`, `${fmt(res.success.value)} [${fmt(res.success.low)}, ${fmt(res.success.high)}]`]);
  if (res.tvd) items.push(["TVD(ideal)", `${fmt(res.tvd.value)} ± ${fmt(res.tvd.std_error, 3)}`]);
  if (res.model_uncertainty) {
    const mu = res.model_uncertainty;
    items.push([`統計誤差 statistical (${mu.metric})`, `± ${fmt(mu.statistical_std, 3)}`]);
    items.push(["模型不確定度 model band", `[${fmt(mu.band[0])}, ${fmt(mu.band[1])}] (n=${mu.n_ensemble})`]);
  }
  cards("#results-summary", items);
}

async function renderNoise(run) {
  const nb = await getDoc(run, "noise_budget");
  if (!nb) {
    $("#noise-note").textContent = "此 run 沒有 noise budget / this run has no noise budget";
    empty("chart-waterfall", "—"); empty("chart-accepted", "—"); return;
  }
  $("#noise-note").textContent = `※ ${nb.note}`;
  const groups = Object.keys(nb.contributions);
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
  const acc = nb.accepted || {};
  const ak = Object.keys(acc);
  if (ak.length) {
    plot("chart-accepted", [{ type: "bar", x: ak, y: ak.map((k) => acc[k]), marker: { color: css("--accent") } }],
      layout("各情境 accepted_fraction · per scenario", { yaxis: { type: "log" }, xaxis: { tickangle: -40 } }));
  } else {
    const wi = nb.what_if || {}; const wk = Object.keys(wi);
    plot("chart-accepted", [{ type: "bar", x: wk, y: wk.map((k) => wi[k].value), marker: { color: css("--accent") } }],
      layout("What-if 情境 · scenarios"));
  }
}

async function renderFailures(run) {
  const fr = await getDoc(run, "failure_rates");
  if (!fr) { cards("#failures-summary", []); empty("chart-primitives", "此 run 沒有失敗率資料 / no failure-rate data"); empty("chart-aborts", "—"); return; }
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
    layout("中止原因比例 · abort budget", { xaxis: { tickangle: -40 } }));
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

async function show() {
  const page = currentPage();
  document.querySelectorAll("section.page").forEach((s) => { s.hidden = s.dataset.page !== page; });
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.page === page));
  const run = $("#run-select").value;
  const status = $("#status");
  if (!run) { status.textContent = "runs/ 中沒有 run bundle / no run bundles in runs/"; return; }
  status.textContent = "載入中 / loading…";
  await PAGES[page](encodeURIComponent(run));
  status.textContent = "";
  document.body.dataset.ready = page;
}

async function init() {
  const runs = (await getJSON("/api/runs")) || [];
  runs.forEach((r) => RUNS.set(r.id, r));
  const sel = $("#run-select");
  sel.innerHTML = runs.map((r) => `<option value="${r.id}">${r.name} · ${r.id}</option>`).join("");
  const want = new URLSearchParams(location.search).get("run");
  if (want && runs.some((r) => r.id === want)) sel.value = want;
  sel.addEventListener("change", show);
  window.addEventListener("hashchange", show);
  await show();
}

init().catch((e) => { $("#status").textContent = `錯誤 / error: ${e.message}`; console.error(e); });
