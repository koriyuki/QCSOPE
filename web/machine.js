// 「整機 Machine」頁：把 QHDL 裝置組成一台完整的機器，用 3D 顯示（資料來自 /api/devices/{hash}/assembly）。
// The Machine page: the whole assembled machine in 3D, from /api/devices/{hash}/assembly.
import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";
import { RoomEnvironment } from "three/addons/RoomEnvironment.js";
import { GLTFLoader } from "three/addons/GLTFLoader.js";
import { $, platformBanner, getDoc, getJSON, fileLines, fmt, esc } from "./core.js";
import { webglAvailable } from "./scene.js";
import { DEVICES, SETUP, fillDevices, redraw, report } from "./pages2.js";
import { MAT, box, buildBody } from "./machine_parts.js";

const RADIUS = { fiber: 0.0016, cable: 0.0024, hose: 0.013, beam: 0.0014 };
const KIND_TEXT = { rack: "機架 rack", unit: "機架設備 rack unit", system: "落地設備 floor unit", cryostat: "冷凍機 cryostat",
  element: "內部元件 inner part", chip: "光子晶片 photonic chip", table: "光學桌 optical table", optic: "光學元件 optic",
  support: "支援設備，不參與模擬 support equipment, not simulated" };
let view = null;

window.qcsopeMachine = { get view() { return view; } };

class MachineView {
  constructor(el, doc, hash) {
    this.el = el; this.doc = doc; this.hash = hash;
    this.byId = new Map(doc.bodies.map((b) => [b.id, b]));
    this.groups = new Map();
    this.opts = { covers: true, links: true, support: true, labels: true };
    this.renderer = new THREE.WebGLRenderer({ antialias: true, logarithmicDepthBuffer: true, preserveDrawingBuffer: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFSoftShadowMap;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 0.82;
    this.scene = new THREE.Scene();
    const pm = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pm.fromScene(new RoomEnvironment(this.renderer), 0.04).texture;
    pm.dispose();
    for (const m of Object.values(MAT)) if (m.isMeshStandardMaterial) m.envMapIntensity = 0.75;
    this.scene.background = new THREE.Color(0xc9d0d7);
    this.camera = new THREE.PerspectiveCamera(38, 1, 0.002, 60);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.maxPolarAngle = Math.PI * 0.52;
    this.controls.addEventListener("change", () => this.render());
    el.innerHTML = "";
    el.appendChild(this.renderer.domElement);
    this.labels = document.createElement("div");
    this.labels.className = "labels3d";
    el.appendChild(this.labels);
    this.bounds = this._bounds();
    this._room();
    this.machine = new THREE.Group();
    this.scene.add(this.machine);
    this.build();
    this.renderer.domElement.addEventListener("click", (e) => { const id = this.pick(e.clientX, e.clientY); if (id) this.onpick?.(id); });
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(el);
    this.resize();
    this.look("all");
  }

  _bounds(ids = null) {
    const bx = new THREE.Box3();
    for (const b of this.doc.bodies) {
      if (ids ? !ids.includes(b.id) : b.parent !== null) continue;
      const r = Math.hypot(b.size[0], b.size[1]) / 2; const [x, y, z] = b.position;
      const turned = Math.abs(b.yaw_deg % 180) > 1;
      const hx = turned ? r : b.size[0] / 2; const hy = turned ? r : b.size[1] / 2;
      bx.expandByPoint(new THREE.Vector3(x - hx, y - hy, z)); bx.expandByPoint(new THREE.Vector3(x + hx, y + hy, z + b.size[2]));
    }
    return bx;
  }

  _room() {
    const c = this.bounds.getCenter(new THREE.Vector3()); const s = this.bounds.getSize(new THREE.Vector3());
    // 60 cm 的實驗室地磚，也當作比例尺 / 60 cm floor tiles, doubling as a scale
    const cv = document.createElement("canvas"); cv.width = cv.height = 256;
    const g = cv.getContext("2d"); g.fillStyle = "#8d949b"; g.fillRect(0, 0, 256, 256); g.strokeStyle = "#6f767d"; g.lineWidth = 3; g.strokeRect(0, 0, 256, 256);
    const t = new THREE.CanvasTexture(cv); t.colorSpace = THREE.SRGBColorSpace; t.wrapS = t.wrapT = THREE.RepeatWrapping; t.anisotropy = 8;
    const w = 24; t.repeat.set(w / 0.6, w / 0.6);
    const floor = new THREE.Mesh(new THREE.PlaneGeometry(w, w), new THREE.MeshStandardMaterial({ map: t, roughness: 0.6, metalness: 0.05, envMapIntensity: 0.45 }));
    floor.position.set(c.x, c.y, -0.0005); floor.receiveShadow = true; this.scene.add(floor);
    this.scene.fog = new THREE.Fog(0xc9d0d7, 8, 16);
    const sun = new THREE.DirectionalLight(0xfff6ea, 2.4);
    sun.position.set(c.x - 2.2, c.y - 3.2, 5.2); sun.target.position.copy(c); sun.castShadow = true;
    const r = Math.max(s.x, s.y, 2) * 0.75 + 0.6;
    Object.assign(sun.shadow.camera, { left: -r, right: r, top: r, bottom: -r, near: 0.5, far: 14 });
    sun.shadow.mapSize.set(2048, 2048); sun.shadow.bias = -0.0004; sun.shadow.normalBias = 0.004; sun.shadow.radius = 4;
    this.scene.add(sun, sun.target);
  }

  build() {
    this.machine.traverse((o) => { if (o.isInstancedMesh) o.dispose(); });
    this.machine.clear(); this.groups.clear();
    const kids = new Map();
    for (const b of this.doc.bodies) if (b.parent) { if (!kids.has(b.parent)) kids.set(b.parent, []); kids.get(b.parent).push(b); }
    for (const b of this.doc.bodies) {
      if (b.kind === "support" && !this.opts.support) continue;
      const children = (kids.get(b.id) || []).filter((c) => c.kind !== "support" || this.opts.support);
      const g = b.model ? new THREE.Group() : buildBody(b, { open: !this.opts.covers, children, chip: this.doc.chip });
      if (b.model) this._cad(g, b);
      if (b.conflict) box(g, b.size[0] + 0.004, b.size[1] + 0.004, b.size[2] + 0.004, MAT.bad, 0, 0, -0.002);
      g.position.set(...b.position); g.rotation.z = (b.yaw_deg * Math.PI) / 180;
      g.traverse((o) => { o.userData.body = b.id; });
      this.machine.add(g); this.groups.set(b.id, g);
    }
    if (this.opts.links) this._links();
    this._labels();
  }

  async _cad(g, b) {
    // 真實 CAD（或資料包提供的模型）：以外框底面中心對齊 / real CAD: aligned by its bounding box
    const m = this.doc.models[b.model];
    try {
      const gltf = await new GLTFLoader().loadAsync(`/api/devices/${this.hash}/models/${b.model}`);
      const inner = new THREE.Group(); inner.add(gltf.scene);
      if (m.up === "y") inner.rotation.x = Math.PI / 2;
      const o = new THREE.Group(); o.add(inner);
      o.position.set(-(m.lo[0] + m.hi[0]) / 2, -(m.lo[1] + m.hi[1]) / 2, -m.lo[2]);
      o.traverse((q) => { q.userData.body = b.id; q.castShadow = q.receiveShadow = true; });
      g.add(o); this.render();
    } catch (e) {
      console.error(e); g.add(buildBody({ ...b, model: null })); this.render();
    }
  }

  _links() {
    const ends = new Map();
    let tray = null;
    const top = Math.max(0, ...this.doc.bodies.filter((b) => b.kind === "rack").map((b) => b.size[2]));
    for (const l of this.doc.links) {
      if (!this.opts.support && (l.from.startsWith("support:") || l.to.startsWith("support:"))) continue;
      const pts = l.points.map((p) => new THREE.Vector3(...p));
      const r = RADIUS[l.kind];
      const bend = l.kind === "hose" ? 0.12 : l.kind === "beam" ? 0 : 0.035;
      const path = new THREE.CurvePath();
      let prev = pts[0];
      for (let i = 1; i < pts.length - 1; i++) {
        const a = pts[i].clone().sub(pts[i - 1]); const c = pts[i + 1].clone().sub(pts[i]);
        const k = Math.min(bend, a.length() / 2, c.length() / 2);
        if (k < 1e-5) continue;
        const p = pts[i].clone().addScaledVector(a.normalize(), -k); const q = pts[i].clone().addScaledVector(c.normalize(), k);
        if (prev.distanceTo(p) > 1e-6) path.add(new THREE.LineCurve3(prev, p));
        path.add(new THREE.QuadraticBezierCurve3(p, pts[i], q)); prev = q;
      }
      path.add(new THREE.LineCurve3(prev, pts[pts.length - 1]));
      const m = new THREE.Mesh(new THREE.TubeGeometry(path, l.kind === "beam" ? 2 : 72, r, l.kind === "hose" ? 14 : 7), MAT[l.kind]);
      m.castShadow = l.kind !== "beam"; m.userData.link = l;
      this.machine.add(m);
      if (l.kind === "fiber" || l.kind === "cable") for (const p of l.points) if (top && p[2] > top + 0.05) tray = [Math.min(tray?.[0] ?? p[0], p[0]), Math.max(tray?.[1] ?? p[0], p[0]), Math.min(tray?.[2] ?? p[1], p[1]), Math.max(tray?.[3] ?? p[1], p[1])];
      ends.set(l.kind, true);
    }
    if (tray && top) this._tray(tray, top);
  }

  _tray([x0, x1, y0, y1], top) {
    // 機架上方的走線架 / the overhead cable tray
    const g = new THREE.Group(); const z = top + 0.155; const a = y0 - 0.03; const b = Math.max(y1 + 0.03, y0 + 0.25);
    const len = x1 - x0 + 0.1; const cx = (x0 + x1) / 2;
    for (const y of [a, b]) box(g, len, 0.012, 0.05, MAT.tray, cx, y, z);
    for (let x = x0 - 0.03; x < x1 + 0.05; x += 0.15) box(g, 0.02, b - a, 0.008, MAT.tray, x, (a + b) / 2, z);
    for (const r of this.doc.bodies.filter((q) => q.kind === "rack" && q.position[0] - 0.3 > x0 - 0.3 && q.position[0] + 0.3 < x1 + 0.35)) {
      for (const s of [-1, 1]) box(g, 0.02, 0.02, 0.16, MAT.tray, r.position[0] + s * 0.24, r.position[1] - r.size[1] / 2 + 0.03, top);
      for (const s of [-1, 1]) box(g, 0.02, Math.max(0.05, r.position[1] - r.size[1] / 2 + 0.04 - a), 0.012, MAT.tray, r.position[0] + s * 0.24, (a + r.position[1] - r.size[1] / 2 + 0.04) / 2, z - 0.012);
    }
    this.machine.add(g);
  }

  _labels() {
    this.labels.innerHTML = "";
    this.tags = [];
    if (!this.opts.labels) return;
    for (const b of this.doc.bodies) {
      if (b.parent !== null || (b.kind === "support" && !this.opts.support)) continue;
      const d = document.createElement("span");
      d.textContent = b.label.split(" / ")[0];
      if (b.conflict) d.className = "bad";
      this.labels.appendChild(d);
      this.tags.push([d, new THREE.Vector3(b.position[0], b.position[1], b.position[2] + b.size[2] + 0.06), b.id]);
    }
  }

  setOption(key, on) { this.opts[key] = on; this.build(); this.render(); }

  /** 預設視角 / preset views. */
  look(which) {
    const first = (kind) => this.doc.bodies.find((b) => b.kind === kind);
    const dirs = { all: [-0.42, -1, 0.42], racks: [-0.12, -1, 0.1], cryo: [-0.3, -1, 0.12], chip: [-0.25, -0.75, 0.9], source: [0.4, -1, 0.55], table: [-0.25, -1, 0.75] };
    let bx = this.bounds.clone(); let pad = 1;
    const inside = ["cryo", "chip", "source"].includes(which);
    if (which === "racks") bx = this._bounds(this.doc.bodies.filter((b) => b.kind === "rack").map((b) => b.id));
    if (which === "chip") { const c = this._bounds(["chip"]); const m = c.getCenter(new THREE.Vector3()); bx = new THREE.Box3().setFromCenterAndSize(m, c.getSize(new THREE.Vector3()).addScalar(0.013)); }
    if (which === "table") { const ids = this.doc.bodies.filter((b) => b.kind === "optic").map((b) => b.id); bx = this._bounds(ids); pad = 0.8; }
    if (which === "cryo" || which === "source") {
      const b = first(which === "cryo" ? "cryostat" : "system"); const c = b.cavity;
      const m = new THREE.Vector3(b.position[0], b.position[1], b.position[2] + (c ? c.base + (which === "cryo" ? 0.16 : 0.05) : b.size[2] / 2));
      bx = new THREE.Box3().setFromCenterAndSize(m, new THREE.Vector3(1, 1, 1).multiplyScalar(which === "cryo" ? 0.6 : 0.3));
    }
    if (bx.isEmpty()) return;
    if (inside && this.opts.covers) { this.opts.covers = false; const box0 = $("#machine-covers"); if (box0) box0.checked = false; this.build(); }
    this.solo(which === "chip" ? "chip" : null);
    const c = bx.getCenter(new THREE.Vector3()); const s = bx.getSize(new THREE.Vector3());
    const v = new THREE.Vector3(...dirs[which]).normalize();
    // 拉近到八個角都剛好在畫面內 / the closest distance at which all eight corners stay in view
    const corners = [0, 1, 2, 3, 4, 5, 6, 7].map((i) => new THREE.Vector3(i & 1 ? bx.max.x : bx.min.x, i & 2 ? bx.max.y : bx.min.y, i & 4 ? bx.max.z : bx.min.z));
    this.controls.target.copy(c);
    let lo = 0; let hi = 30;
    for (let i = 0; i < 24; i++) {
      const dist = (lo + hi) / 2; this.camera.position.copy(c).addScaledVector(v, dist); this.camera.lookAt(c); this.camera.updateMatrixWorld();
      const ok = dist > s.length() / 2 && corners.every((q) => { const n = q.clone().project(this.camera); return Math.abs(n.x) < 0.94 / pad && Math.abs(n.y) < 0.9 / pad; });
      if (ok) hi = dist; else lo = dist;
    }
    this.camera.position.copy(c).addScaledVector(v, hi);
    this.controls.update(); this.render();
  }

  /** 看晶片時隱藏機架與其他設備，只留晶片模組 / show only the chip module when looking at the chip. */
  solo(id) {
    const keep = id ? new Set([id, this.byId.get(id)?.parent, "chip_carrier"]) : null;
    for (const [k, g] of this.groups) g.visible = !keep || keep.has(k);
    for (const o of this.machine.children) if (!o.userData.body) o.visible = !keep;
    this.isolated = Boolean(keep);
    this.labels.hidden = this.isolated;
  }

  pick(cx, cy) {
    const r = this.renderer.domElement.getBoundingClientRect(); const ray = new THREE.Raycaster();
    ray.setFromCamera(new THREE.Vector2(((cx - r.left) / r.width) * 2 - 1, 1 - ((cy - r.top) / r.height) * 2), this.camera);
    const hit = ray.intersectObjects([...this.groups.values()].filter((g) => g.visible), true).find((h) => h.object.material !== MAT.bad);
    return hit ? hit.object.userData.body : null;
  }

  highlight(id) {
    if (this.sel) { this.scene.remove(this.sel); this.sel = null; }
    const b = this.byId.get(id);
    if (b) {
      this.sel = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(b.size[0] + 0.006, b.size[1] + 0.006, b.size[2] + 0.006)), new THREE.LineBasicMaterial({ color: 0x1f7ae0 }));
      this.sel.position.set(b.position[0], b.position[1], b.position[2] + b.size[2] / 2); this.sel.rotation.z = (b.yaw_deg * Math.PI) / 180;
      this.scene.add(this.sel);
    }
    this.render();
  }

  /** 標籤是否被別的設備擋住 / whether another unit hides the label. */
  _hidden(p, id) {
    const dir = p.clone().sub(this.camera.position); const far = dir.length(); const ray = new THREE.Ray(this.camera.position.clone(), dir.normalize());
    const hit = new THREE.Vector3();
    return this.doc.bodies.some((b) => b.parent === null && b.id !== id && ray.intersectBox(this._bounds([b.id]), hit) && hit.distanceTo(this.camera.position) < far - 0.05);
  }

  resize() {
    const w = Math.max(this.el.clientWidth, 100); const h = Math.max(this.el.clientHeight, 100);
    this.renderer.setSize(w, h, false); this.renderer.domElement.style.width = "100%"; this.renderer.domElement.style.height = "100%";
    this.camera.aspect = w / h; this.camera.updateProjectionMatrix(); this.render();
  }

  render() {
    this.renderer.render(this.scene, this.camera);
    const w = this.el.clientWidth; const h = this.el.clientHeight; const v = new THREE.Vector3();
    for (const [d, p, id] of this.tags || []) {
      v.copy(p).project(this.camera);
      d.style.transform = `translate(-50%, -100%) translate(${((v.x + 1) / 2) * w}px, ${((1 - v.y) / 2) * h}px)`;
      d.hidden = v.z > 1 || this._hidden(p, id);
    }
  }

  dispose() { this._ro.disconnect(); this.controls.dispose(); this.renderer.dispose(); this.renderer.forceContextLoss(); }
}

// ------------------------------------------------------------------------------------------ the page
const origin = (o) => ({ real: "真實資料 real", stand_in: "替代資料 stand-in", literature: "文獻值 literature" }[o] || o || "—");

async function showParams(cid) {
  const from = view;
  const info = await getJSON(`/api/devices/${from.hash}/components/${encodeURIComponent(cid)}`);
  if (!info || view !== from) return; // 已換裝置 / another machine is shown by now
  const rows = info.params.map((p) => `<tr><td>${esc(p.name)}</td><td>${fmt(p.value_si)}</td><td><span class="layer layer-${esc(p.source_layer)}">${esc(p.source_layer)}</span></td></tr>`).join("");
  const el = $("#machine-params");
  el.innerHTML = `<h2>${esc(info.id)} <span class="muted">${esc(info.type)}</span></h2><p>${esc(info.principle_zh)}</p>${fileLines(info)}
    <table><thead><tr><th>參數 param</th><th>SI</th><th>狀態層 layer</th></tr></thead><tbody>${rows}</tbody></table>`;
  el.dataset.selected = cid;
}

function select(id) {
  const b = view.byId.get(id);
  view.highlight(id);
  const el = $("#machine-info");
  const [zh, en] = b.label.split(" / ");
  el.innerHTML = `<h2>${esc(zh)}</h2><p class="muted">${esc(en || "")}</p>
    <p>${esc(b.id)} · ${esc(KIND_TEXT[b.kind] || b.kind)}<br>尺寸 size：${b.size.map((v) => fmt(v * 1e3, 1)).join(" × ")} mm</p>
    <p>零件 part：${esc(b.part || "—")}<br>規格 specs：${esc(origin(b.data_origin))}<br>外型 shape：${b.shape_origin === "real" ? (b.model ? "廠商 CAD vendor CAD" : "資料包尺寸 pack dimensions") : "替代外型，非廠商 CAD / stand-in, not vendor CAD"}</p>
    ${b.components.length ? `<h2>元件 components</h2><ul class="list">${b.components.map((c) => `<li><button type="button" data-cid="${esc(c)}">${esc(c)}</button></li>`).join("")}</ul>` : ""}`;
  el.dataset.selected = id;
  el.onclick = (ev) => { const q = ev.target.closest("button[data-cid]"); if (q) showParams(q.dataset.cid).catch(report); };
  if (b.components.length === 1) showParams(b.components[0]).catch(report);
}

/** 沒有 3D 畫面時，視角與顯示選項沒有作用 / the view buttons and options do nothing without a 3D view. */
function toolbar(on) {
  document.querySelectorAll("#machine-views button, #page-machine .toolbar input").forEach((q) => { q.disabled = !on; });
}

async function showMachine(hash) {
  platformBanner((DEVICES.get(hash) || {}).platform_label);
  const el = $("#machine-3d");
  if (view) { view.dispose(); view = null; }
  toolbar(false);
  let doc = null; let why = "裝置檔已改變，請重新載入頁面 / the device files have changed; reload the page";
  try { doc = await getJSON(`/api/devices/${hash}/assembly`); } catch (e) { why = e.message; }
  if ($("#machine-select").value !== hash) return; // 已改選別的裝置 / another device has been chosen meanwhile
  if (!doc) {
    // 例如沒有外形的元件：說明原因，並清掉前一台機器的內容 / for example a component without a shape: say why and
    // clear what belongs to the previous machine
    el.innerHTML = `<div class="empty">${esc(why)}</div>`;
    $("#machine-standin").hidden = true;
    $("#machine-conflicts").hidden = true;
    for (const id of ["#machine-log", "#machine-info", "#machine-params"]) $(id).innerHTML = "";
    return;
  }
  $("#machine-standin").hidden = !doc.stand_in;
  const bad = $("#machine-conflicts");
  bad.hidden = doc.valid;
  bad.innerHTML = doc.valid ? "" : `<strong>這台機器裝不起來（${doc.conflicts.length} 項）· this machine cannot be assembled</strong><ul>${doc.conflicts.map((c) =>
    `<li><code>${esc(c.code)}</code> ${esc(c.message_zh)}<br><span class="muted">${esc(c.message_en)}</span>${c.hint_zh ? `<br>建議 fix：${esc(c.hint_zh)} / ${esc(c.hint_en)}` : ""}</li>`).join("")}</ul>`;
  $("#machine-log").innerHTML = doc.log.map((l) => `<li>${esc(l)}</li>`).join("");
  const has = (k) => doc.bodies.some((b) => b.kind === k);
  const show = { racks: has("rack"), cryo: has("cryostat"), chip: has("chip"), source: has("system"), table: has("table") };
  document.querySelectorAll("#machine-views button").forEach((q) => { q.hidden = q.dataset.view !== "all" && !show[q.dataset.view]; });
  $("#machine-info").innerHTML = '<p class="muted">點選 3D 畫面中的設備 / click a unit in the 3D view</p>';
  $("#machine-params").innerHTML = "";
  if (!webglAvailable()) { el.innerHTML = '<div class="empty">此瀏覽器沒有 WebGL / WebGL unavailable</div>'; return; }
  view = new MachineView(el, doc, hash);
  view.onpick = select;
  toolbar(true);
  for (const k of ["covers", "links", "support", "labels"]) { const c = $(`#machine-${k}`); c.checked = true; c.onchange = () => { view.solo(null); view.setOption(k, c.checked); }; }
  $("#machine-views").onclick = (ev) => { const q = ev.target.closest("button[data-view]"); if (q) view.look(q.dataset.view); };
}

export async function renderMachine(run) {
  const sel = $("#machine-select");
  fillDevices(sel);
  sel.onchange = () => redraw(() => showMachine(sel.value));
  const man = run ? await getDoc(run, "manifest") : null;
  if (man && DEVICES.has(man.device_hash) && sel.dataset.fromRun !== run) {
    sel.value = man.device_hash;
    sel.dataset.fromRun = run;
  }
  if (!sel.value) { $("#machine-3d").innerHTML = `<div class="empty">沒有裝置 / no devices — ${esc(SETUP.hints?.devices ?? "")}</div>`; return; }
  await showMachine(sel.value);
}
