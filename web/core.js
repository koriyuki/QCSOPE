// QCSOPE 儀表板共用工具（原生 ES module）/ shared dashboard helpers (native ES module).
export const $ = (sel) => document.querySelector(sel);
export const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
// B1 驗證平台的標示（spec §5.3.1）：label 為空時隱藏 / the B1 validation-bench banner (hidden when empty)
export function platformBanner(label) {
  const banner = $("#platform-label");
  banner.hidden = !label;
  banner.textContent = label ? `⚠ ${label}（B1）` : "";
}
// 嚴重警告（例如儀器沒有照要求設定）：這個 run 的結果可能不能用 / critical warnings, for example an instrument that
// did not do as told: the results of this run may be unusable
export function criticalBanner(man) {
  const all = man && Array.isArray(man.warnings) ? man.warnings : [];
  const lines = all.filter((w) => typeof w === "string" && w.startsWith("[CRITICAL]"));
  const el = $("#critical-warnings");
  el.innerHTML = lines.map((w) => `<p>⚠ ${esc(w)}</p>`).join("");
  el.hidden = lines.length === 0;
}
// run 的警告（例如 QEC-W001）；文獻常數等逐項記錄數量多，只留在 manifest，[CRITICAL] 已由 criticalBanner 顯示（與
// qcsope.provenance.manifest.notable_warnings 相同的規則）/ a run's warnings, such as QEC-W001; per-item records, e.g.
// of literature constants, are many and stay in the manifest, and criticalBanner shows the [CRITICAL] ones (the same
// rule as qcsope.provenance.manifest.notable_warnings)
export function showWarnings(sel, man) {
  const all = man && Array.isArray(man.warnings) ? man.warnings : [];
  const lines = all.filter((w) => typeof w === "string" && !/^\[(verify|calibration|override|CRITICAL)\]/.test(w));
  const el = $(sel);
  el.innerHTML = lines.map((w) => `<p>⚠ ${esc(w)}</p>`).join("");
  el.hidden = lines.length === 0;
}
export const RUNS = new Map(); // id → {has: [...]}：只請求存在的文件，避免 404 / only fetch documents that exist

export async function getDoc(run, kind) {
  const info = RUNS.get(decodeURIComponent(run));
  if (!info || !info.has.includes(kind)) return null;
  return getJSON(`/api/runs/${run}/${kind}`);
}

// 伺服器說明的原因（FastAPI 的 detail）要讓使用者看到 / show the reason the server gives (FastAPI's detail)
async function failure(url, r) {
  const detail = await r.json().then((d) => d.detail, () => null);
  const why = typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : url;
  return new Error(`${why} (HTTP ${r.status})`);
}

export async function getJSON(url) {
  const r = await fetch(url);
  if (r.status === 404) return null;
  if (!r.ok) throw await failure(url, r);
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
  el.innerHTML = `<div class="empty">${esc(msg)}</div>`;
}

/** 數字的文字；不是數字時為 —，所以結果永遠可以放進 HTML / a number as text, — for anything else (safe in HTML). */
export function fmt(value, digits = 4) {
  const x = value === null || value === undefined ? NaN : Number(value);
  if (Number.isNaN(x)) return "—";
  if (x !== 0 && (Math.abs(x) < 1e-3 || Math.abs(x) >= 1e4)) return x.toExponential(2);
  return x.toFixed(digits);
}

// 文字在這裡轉義，呼叫端傳原文：bundle 的內容可能來自別人 / text is escaped here and callers pass it as it is:
// the contents of a bundle may come from someone else
export function cards(target, items) {
  const el = typeof target === "string" ? $(target) : target;
  el.innerHTML = items
    .map(([label, value]) => `<div class="card"><div class="label">${esc(label)}</div><div class="value">${esc(value)}</div></div>`)
    .join("");
}

/** 估計值與 95% 區間（沒有區間時為標準誤）/ an estimate with its 95% interval (or its standard error). */
export function estimate(e) {
  if (!e) return "—";
  if (e.low != null && e.high != null) return `${fmt(e.value)} [${fmt(e.low)}, ${fmt(e.high)}]`;
  return `${fmt(e.value)} ± ${fmt(e.std_error ?? e.stderr)}`;
}

/** 秒，用適當的單位 / seconds, in a fitting unit. */
export function fmtTime(s) {
  const [unit, scale] = [["ns", 1e-9], ["µs", 1e-6], ["ms", 1e-3]].find(([, k]) => Math.abs(s) < 1e3 * k) || ["s", 1];
  return `${fmt(s / scale, 2)} ${unit}`;
}

export async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw await failure(url, r);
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
