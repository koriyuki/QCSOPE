// QCSOPE 儀表板共用工具（原生 ES module）/ shared dashboard helpers (native ES module).
export const $ = (sel) => document.querySelector(sel);
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
// B1 驗證平台的標示（spec §5.3.1）：label 為空時隱藏 / the B1 validation-bench banner (hidden when empty)
export function platformBanner(label) {
  const banner = $("#platform-label");
  banner.hidden = !label;
  banner.textContent = label ? `⚠ ${label}（B1）` : "";
}
export const RUNS = new Map(); // id → {has: [...]}：只請求存在的文件，避免 404 / only fetch documents that exist

export async function getDoc(run, kind) {
  const info = RUNS.get(decodeURIComponent(run));
  if (!info || !info.has.includes(kind)) return null;
  return getJSON(`/api/runs/${run}/${kind}`);
}

export async function getJSON(url) {
  const r = await fetch(url);
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

export function layout(title, extra = {}) {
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

export function plot(id, traces, lay) {
  const el = document.getElementById(id);
  Plotly.react(el, traces, lay, { displaylogo: false, responsive: true });
}

export function empty(id, msg) {
  const el = document.getElementById(id);
  Plotly.purge(el);
  el.innerHTML = `<div class="empty">${msg}</div>`;
}

export function fmt(x, digits = 4) {
  if (x === null || x === undefined || Number.isNaN(x)) return "—";
  if (x !== 0 && (Math.abs(x) < 1e-3 || Math.abs(x) >= 1e4)) return x.toExponential(2);
  return Number(x).toFixed(digits);
}

export function cards(id, items) {
  $(id).innerHTML = items
    .map(([label, value]) => `<div class="card"><div class="label">${label}</div><div class="value">${value}</div></div>`)
    .join("");
}


export async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

/** 輪詢 job 直到完成 / poll a job until it finishes. */
export async function waitJob(job, onProgress = () => {}) {
  let j = job;
  while (j.status === "queued" || j.status === "running") {
    onProgress(j);
    await new Promise((res) => setTimeout(res, 250));
    j = await getJSON(`/api/jobs/${j.id}`);
  }
  if (j.status !== "done") throw new Error(j.error || "job failed");
  return j.result;
}

export function esc(x) {
  return String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

export function table(id, head, rows) {
  const h = `<thead><tr>${head.map((x) => `<th>${esc(x)}</th>`).join("")}</tr></thead>`;
  const b = rows.map((r) => `<tr>${r.map((x) => `<td>${esc(x)}</td>`).join("")}</tr>`).join("");
  document.getElementById(id).innerHTML = h + `<tbody>${b}</tbody>`;
}
