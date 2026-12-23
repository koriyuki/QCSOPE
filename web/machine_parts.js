// 整機 3D 的零件外型：依 shape 名稱畫出替代外型（不是任何廠商的 CAD）。
// Part shapes of the 3D machine: procedural stand-in shapes by name (not any vendor's CAD).
// 單位公尺；z 向上；設備正面朝 −y；原點在底面中心 / metres, z up, fronts face −y, origin at the base centre.
import * as THREE from "three";

// ------------------------------------------------------------------------------------- materials
const std = (color, metalness, roughness, extra = {}) =>
  new THREE.MeshStandardMaterial({ color, metalness, roughness, ...extra });
export const MAT = {
  rack: std(0x1b1d20, 0.55, 0.55), panel: std(0x26292d, 0.45, 0.6), chassis: std(0x8e9399, 0.8, 0.42),
  alu: std(0xc3c7cb, 0.9, 0.34), steel: std(0xd5d8da, 1.0, 0.2), darkSteel: std(0x5b6066, 0.95, 0.35),
  gold: std(0xe2b04a, 1.0, 0.22), copper: std(0xc77b4d, 1.0, 0.26), black: std(0x0f1012, 0.3, 0.5),
  white: std(0xe9eaea, 0.1, 0.45), cabinet: std(0xdfe2e4, 0.25, 0.42), blue: std(0x1f4e8c, 0.35, 0.4),
  rubber: std(0x141414, 0, 0.9), pcb: std(0x0d3b2a, 0, 0.75), silicon: std(0x49506b, 0.75, 0.12),
  glass: new THREE.MeshPhysicalMaterial({ color: 0xcfe6f5, metalness: 0, roughness: 0.04, transparent: true, opacity: 0.5, clearcoat: 1 }),
  spool: std(0x2b2e33, 0.1, 0.55), fibreCoil: std(0xf0c419, 0, 0.45),
  fiber: std(0xf2c230, 0, 0.4), cable: std(0x2558a8, 0, 0.55), hose: std(0xa9adb1, 0.9, 0.35),
  beam: new THREE.MeshBasicMaterial({ color: 0xff2a1a, transparent: true, opacity: 0.8 }),
  tray: std(0x9ea4a9, 0.85, 0.4), table: std(0x3a3d41, 0.6, 0.45),
  bad: new THREE.MeshBasicMaterial({ color: 0xe02020, transparent: true, opacity: 0.35, depthWrite: false }),
};
const led = (color) => new THREE.MeshBasicMaterial({ color });
const LED = { green: led(0x35e07a), blue: led(0x4aa8ff), amber: led(0xffb02e), red: led(0xff4433) };

// ------------------------------------------------------------------------------------- primitives
const GEO = new Map(); // 共用幾何，減少記憶體 / shared geometry
function geo(key, make) {
  if (!GEO.has(key)) GEO.set(key, make());
  return GEO.get(key);
}
function put(parent, geometry, material, x = 0, y = 0, z = 0) {
  const m = new THREE.Mesh(geometry, material);
  m.position.set(x, y, z);
  m.castShadow = m.receiveShadow = !material.transparent;
  parent.add(m);
  return m;
}
/** 方塊；z 為底面高度 / a box; z is the height of its base. */
export function box(p, w, d, h, mat, x = 0, y = 0, z = 0) {
  const m = put(p, geo("box", () => new THREE.BoxGeometry(1, 1, 1)), mat, x, y, z + h / 2);
  m.scale.set(w, d, h);
  return m;
}
/** 帶圓角的方塊 / a box with rounded edges. */
function rbox(p, w, d, h, r, mat, x = 0, y = 0, z = 0) {
  const g = geo(`r${[w, d, h, r]}`, () => {
    const s = new THREE.Shape();
    const a = w / 2 - r; const b = d / 2 - r; const c = r * 0.5;
    s.moveTo(-a, -b - c).lineTo(a, -b - c).quadraticCurveTo(a + c, -b - c, a + c, -b)
      .lineTo(a + c, b).quadraticCurveTo(a + c, b + c, a, b + c).lineTo(-a, b + c)
      .quadraticCurveTo(-a - c, b + c, -a - c, b).lineTo(-a - c, -b).quadraticCurveTo(-a - c, -b - c, -a, -b - c);
    const e = new THREE.ExtrudeGeometry(s, { depth: h - r, bevelEnabled: true, bevelThickness: r / 2, bevelSize: r / 2, bevelSegments: 3, curveSegments: 5 });
    e.translate(0, 0, r / 2);
    return e;
  });
  return put(p, g, mat, x, y, z);
}
/** 圓柱；axis 為軸向，z 為底面（軸為 z 時）或中心高度 / a cylinder along an axis. */
export function cyl(p, r, h, mat, x = 0, y = 0, z = 0, axis = "z", seg = 40, r2 = r) {
  const m = put(p, geo(`c${[r, r2, h, seg]}`, () => new THREE.CylinderGeometry(r2, r, h, seg)), mat, x, y, z);
  if (axis === "z") { m.rotation.x = Math.PI / 2; m.position.z += h / 2; } else if (axis === "x") m.rotation.z = Math.PI / 2;
  return m;
}
function ring(p, r, t, mat, x, y, z, axis = "z") {
  const m = put(p, geo(`t${[r, t]}`, () => new THREE.TorusGeometry(r, t, 10, 48)), mat, x, y, z);
  if (axis === "y") m.rotation.x = Math.PI / 2; else if (axis === "x") m.rotation.y = Math.PI / 2;
  return m;
}
/** 圓柱殼；open 時切掉正面一角以看到內部 / a cylindrical shell, cut open at the front when asked. */
function shell(p, r, h, mat, z, open) {
  const cut = open ? Math.PI * 0.9 : 0;
  const m2 = mat.clone(); m2.side = THREE.DoubleSide;
  const m = put(p, new THREE.CylinderGeometry(r, r, h, 64, 1, true, cut / 2, Math.PI * 2 - cut), m2, 0, 0, z + h / 2);
  m.rotation.x = Math.PI / 2; // 缺口朝 −y / the opening faces −y
  return m;
}
/** 許多相同的小零件 / many identical small parts. */
function many(p, geometry, material, places, rotX = 0) {
  if (!places.length) return null;
  const mesh = new THREE.InstancedMesh(geometry, material, places.length);
  const o = new THREE.Object3D();
  places.forEach(([x, y, z], i) => { o.position.set(x, y, z); o.rotation.set(rotX, 0, 0); o.updateMatrix(); mesh.setMatrixAt(i, o.matrix); });
  mesh.castShadow = true;
  p.add(mesh);
  return mesh;
}
/** 前面板上的 SMA / BNC / 光纖接頭（圓柱朝 −y）/ round connectors on a front panel. */
function jacks(p, places, r = 0.004, mat = MAT.gold) {
  many(p, geo(`j${r}`, () => new THREE.CylinderGeometry(r, r, 0.012, 14)), mat, places);
  many(p, geo(`jn${r}`, () => new THREE.CylinderGeometry(r * 1.6, r * 1.6, 0.003, 6)), MAT.steel, places.map(([x, y, z]) => [x, y + 0.005, z]));
}
function gridOf(n, cols, x0, dx, z0, dz, y) {
  return Array.from({ length: n }, (_, i) => [x0 + (i % cols) * dx, y, z0 - Math.floor(i / cols) * dz]);
}

function canvasTexture(w, h, draw) {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d"), w, h);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  return t;
}
/** 面板上的文字或螢幕 / text or a screen on a front panel. */
function decal(p, w, h, x, y, z, draw, glow = false) {
  const px = 2600;
  const t = canvasTexture(Math.round(w * px), Math.round(h * px), draw);
  const mat = glow ? new THREE.MeshBasicMaterial({ map: t }) : new THREE.MeshBasicMaterial({ map: t, transparent: true });
  const m = put(p, new THREE.PlaneGeometry(w, h), mat, x, y, z);
  m.rotation.x = Math.PI / 2; // 朝 −y / facing −y
  m.castShadow = m.receiveShadow = false;
  return m;
}
const text = (s, size = 0.5, color = "#cfd4d9") => (g, w, h) => {
  g.fillStyle = color;
  let px = h * size;
  g.font = `600 ${px}px system-ui, "Noto Sans TC", sans-serif`;
  const tw = g.measureText(s).width;
  if (tw > w * 0.96) { px *= (w * 0.96) / tw; g.font = `600 ${px}px system-ui, "Noto Sans TC", sans-serif`; }
  g.textBaseline = "middle";
  g.fillText(s, w * 0.02, h / 2);
};
function screen(lines) {
  return (g, w, h) => {
    g.fillStyle = "#071522"; g.fillRect(0, 0, w, h);
    g.fillStyle = "#58d1ff";
    const px = Math.min((h / (lines.length + 0.6)), w / 9);
    g.font = `${px * 0.8}px ui-monospace, monospace`;
    lines.forEach((l, i) => g.fillText(l, w * 0.06, px * (i + 1), w * 0.9));
  };
}
function vents(g, w, h) {
  g.fillStyle = "#0a0b0c";
  const s = Math.max(7, h / 12);
  for (let y = s * 0.7; y < h - s * 0.4; y += s) for (let x = ((Math.round(y / s) % 2) * s) / 2 + s * 0.6; x < w - s * 0.4; x += s) { g.beginPath(); g.arc(x, y, s * 0.36, 0, 7); g.fill(); }
}

// ------------------------------------------------------------------------------------- 19" units
/** 機箱、前面板、把手與名稱 / chassis, front panel, handles and name plate. */
function chassis(g, b, open, { panel = MAT.panel, handles = true } = {}) {
  const [w, d, h] = b.size;
  const y0 = -d / 2;
  if (open) {
    box(g, w, d - 0.006, 0.002, MAT.chassis, 0, 0.003, 0.001);
    box(g, 0.002, d - 0.006, h - 0.004, MAT.chassis, -w / 2, 0.003, 0.002);
    box(g, 0.002, d - 0.006, h - 0.004, MAT.chassis, w / 2, 0.003, 0.002);
    box(g, w, 0.002, h - 0.004, MAT.chassis, 0, d / 2 - 0.001, 0.002);
  } else box(g, w, d - 0.006, h - 0.003, MAT.chassis, 0, 0.003, 0.001);
  box(g, 0.4826, 0.004, h - 0.0016, panel, 0, y0 + 0.002, 0.0008);
  many(g, geo("screw", () => new THREE.CylinderGeometry(0.0042, 0.0042, 0.003, 12)), MAT.steel,
    [-1, 1].flatMap((s) => (h > 0.06 ? [0.012, h - 0.012] : [h / 2]).map((z) => [s * 0.2325, y0 - 0.001, z])));
  if (handles && h > 0.05) {
    for (const s of [-1, 1]) {
      box(g, 0.007, 0.007, h * 0.7, MAT.alu, s * 0.211, y0 - 0.024, h * 0.15);
      for (const z of [0.17, 0.76]) box(g, 0.007, 0.026, 0.007, MAT.alu, s * 0.211, y0 - 0.012, h * z);
    }
  }
  return { w, d, h, y: y0 - 0.0006 };
}
const name = (b) => (b.kind === "support" ? b.label.split(" / ")[1] || b.label : b.components.length === 1 ? b.components[0] : b.id);

const UNIT = {
  server(g, b, o) {
    const { h, y } = chassis(g, b, false);
    decal(g, 0.3, h * 0.72, 0.045, y, h * 0.5, vents);
    for (let i = 0; i < 2; i++) { box(g, 0.07, 0.006, h * 0.3, MAT.black, -0.155, y - 0.002, h * (0.16 + 0.36 * i)); put(g, geo("led", () => new THREE.SphereGeometry(0.002, 8, 8)), LED.green, -0.125, y - 0.006, h * (0.31 + 0.36 * i)); }
    decal(g, 0.09, 0.012, -0.145, y, h * 0.9, text(name(b)));
  },
  switch(g, b) {
    const { h, y } = chassis(g, b, false, { handles: false });
    many(g, geo("rj", () => new THREE.BoxGeometry(0.012, 0.004, 0.01)), MAT.black, gridOf(24, 12, -0.09, 0.0155, h * 0.68, 0.014, y));
    many(g, geo("led", () => new THREE.SphereGeometry(0.002, 8, 8)), LED.green, gridOf(12, 12, -0.09, 0.0155, h * 0.9, 0, y));
    decal(g, 0.1, 0.012, -0.155, y, h * 0.5, text(name(b)));
    jacks(g, gridOf(6, 6, 0.115, 0.014, h * 0.5, 0, y - 0.004), 0.0035);
  },
  instrument(g, b) {
    const { h, y } = chassis(g, b, false);
    decal(g, 0.11, h * 0.56, -0.12, y, h * 0.5, screen(b.shape === "instrument" && b.kind === "support" ? ["T 298.150 K", "PID  LOCK"] : [name(b), "READY"]), true);
    cyl(g, h * 0.17, 0.016, MAT.alu, -0.03, y - 0.008, h * 0.5, "y", 32);
    jacks(g, gridOf(b.kind === "support" ? 4 : 8, 8, 0.02, 0.021, h * 0.5, 0, y - 0.004), 0.0045);
    decal(g, 0.16, 0.011, 0.1, y, h * 0.86, text(name(b)));
  },
  driver(g, b) {
    const { h, y } = chassis(g, b, false);
    const n = 32;
    jacks(g, gridOf(n, 16, -0.09, 0.0172, h * 0.62, h * 0.3, y - 0.004), 0.0035);
    many(g, geo("led", () => new THREE.SphereGeometry(0.002, 8, 8)), LED.blue, gridOf(16, 16, -0.09, 0.0172, h * 0.8, 0, y));
    decal(g, 0.2, 0.012, 0.03, y, h * 0.92, text(name(b)));
    decal(g, 0.075, h * 0.36, -0.15, y, h * 0.5, screen(["CH 1-32", "ON"]), true);
  },
  laser(g, b) {
    const { h, y } = chassis(g, b, false, { panel: MAT.white });
    decal(g, 0.13, h * 0.5, -0.11, y, h * 0.52, screen([name(b), "PULSED", "EMISSION ON"]), true);
    cyl(g, 0.009, 0.012, MAT.black, 0.0, y - 0.006, h * 0.5, "y");
    box(g, 0.003, 0.012, 0.014, MAT.steel, 0.0, y - 0.016, h * 0.5 - 0.007);
    put(g, geo("ledb", () => new THREE.SphereGeometry(0.0045, 12, 12)), LED.red, 0.035, y, h * 0.5);
    decal(g, 0.05, 0.05 * 0.87, 0.085, y, h * 0.5, (c, w, hh) => { // 雷射警告標誌 / laser warning sign
      c.fillStyle = "#111"; c.beginPath(); c.moveTo(w / 2, 0); c.lineTo(w, hh); c.lineTo(0, hh); c.fill();
      c.fillStyle = "#ffd21f"; c.beginPath(); c.moveTo(w / 2, hh * 0.09); c.lineTo(w * 0.93, hh * 0.955); c.lineTo(w * 0.07, hh * 0.955); c.fill();
      c.strokeStyle = "#111"; c.lineWidth = w * 0.025;
      for (let i = 0; i < 12; i++) { const a = (i * Math.PI) / 6; c.beginPath(); c.moveTo(w / 2, hh * 0.65); c.lineTo(w / 2 + Math.cos(a) * w * 0.17, hh * 0.65 + Math.sin(a) * w * 0.17); c.stroke(); }
    });
    jacks(g, [[0.15, y - 0.004, h * 0.5], [0.18, y - 0.004, h * 0.5]], 0.005, MAT.steel);
  },
  fpga(g, b) {
    const { h, y } = chassis(g, b, false);
    jacks(g, gridOf(24, 12, -0.02, 0.0175, h * 0.66, h * 0.32, y - 0.004), 0.0035);
    many(g, geo("sfp", () => new THREE.BoxGeometry(0.014, 0.006, 0.01)), MAT.steel, gridOf(4, 4, -0.115, 0.018, h * 0.4, 0, y - 0.002));
    many(g, geo("led", () => new THREE.SphereGeometry(0.002, 8, 8)), LED.green, gridOf(8, 8, -0.115, 0.009, h * 0.64, 0, y));
    decal(g, 0.16, 0.012, -0.11, y, h * 0.87, text(name(b)));
  },
  tagger(g, b) {
    const { h, y } = chassis(g, b, false, { panel: MAT.blue });
    jacks(g, gridOf(16, h > 0.06 ? 8 : 16, -0.1, h > 0.06 ? 0.032 : 0.0185, h * (h > 0.06 ? 0.68 : 0.42), h * 0.36, y - 0.004), 0.0045, MAT.steel);
    decal(g, 0.18, 0.011, -0.07, y, h * 0.86, text(name(b), 0.6, "#ffffff"));
    decal(g, 0.06, h * 0.45, -0.16, y, h * 0.42, screen(["ps", "16 CH"]), true);
  },
  ups(g, b) {
    const { h, y } = chassis(g, b, false);
    decal(g, 0.36, h * 0.6, 0, y, h * 0.36, vents);
    decal(g, 0.09, h * 0.2, 0, y, h * 0.83, screen(["100%  AC"]), true);
  },
  shelf(g, b, o) {
    chassis(g, b, o.open);
    decal(g, 0.2, 0.014, -0.05, -b.size[1] / 2 - 0.0006, b.size[2] * 0.75, text("FIBRE DELAY  " + b.components.join("  ")));
    jacks(g, gridOf(b.components.length * 2, 18, -0.17, 0.0195, b.size[2] * 0.36, 0, -b.size[1] / 2 - 0.0046), 0.0035, MAT.blue);
  },
  chip_drawer(g, b, o) {
    const { h, y } = chassis(g, b, o.open);
    decal(g, 0.22, 0.017, -0.06, y, h * 0.86, text("PHOTONIC CHIP MODULE", 0.8));
    jacks(g, gridOf(48, 24, -0.19, 0.0165, h * 0.56, h * 0.26, y - 0.004), 0.0032, MAT.blue);
    put(g, geo("ledb", () => new THREE.SphereGeometry(0.0045, 12, 12)), LED.green, 0.17, y, h * 0.86);
  },
};

// ------------------------------------------------------------------------------------- floor units
function frame(g, w, d, h, mat, t = 0.04) {
  for (const x of [-1, 1]) for (const y of [-1, 1]) box(g, t, t, h, mat, x * (w - t) / 2, y * (d - t) / 2, 0);
  for (const z of [0.06, h - t]) {
    for (const y of [-1, 1]) box(g, w - 2 * t, t, t, mat, 0, y * (d - t) / 2, z);
    for (const x of [-1, 1]) box(g, t, d - 2 * t, t, mat, x * (w - t) / 2, 0, z);
  }
}
function feet(g, w, d) {
  many(g, geo("foot", () => new THREE.CylinderGeometry(0.02, 0.026, 0.05, 20).rotateX(Math.PI / 2)), MAT.rubber,
    [-1, 1].flatMap((x) => [-1, 1].map((y) => [x * (w / 2 - 0.05), y * (d / 2 - 0.05), 0.025])));
}

const FLOOR = {
  rack(g, b, o) {
    const [w, d, h] = b.size; const cav = b.cavity;
    const t = 0.035;
    for (const x of [-1, 1]) for (const y of [-1, 1]) box(g, t, t, h - 0.05, MAT.rack, x * (w - t) / 2, y * (d - t) / 2, 0.05);
    rbox(g, w, d, 0.05, 0.008, MAT.rack, 0, 0, h - 0.05);
    rbox(g, w, d, 0.045, 0.008, MAT.rack, 0, 0, 0.045);
    feet(g, w, d);
    const uz = cav.base; const uh = cav.size[2]; const front = -cav.size[1] / 2;
    for (const x of [-1, 1]) {
      box(g, 0.02, 0.003, uh, MAT.darkSteel, x * 0.2355, front + 0.006, uz);
      box(g, 0.02, 0.003, uh, MAT.darkSteel, x * 0.2355, -front - 0.05, uz);
    }
    if (!o.open) for (const x of [-1, 1]) box(g, 0.004, d - 2 * t, h - 0.1, MAT.rack, x * (w / 2 - 0.003), 0, 0.09);
    // 空的 U 位用盲板蓋住 / blanking panels over empty units
    const U = 0.04445; const used = new Array(Math.round(uh / U)).fill(false);
    for (const c of o.children) {
      const u0 = Math.round((c.position[2] - b.position[2] - uz) / U);
      for (let i = u0; i < u0 + Math.ceil(c.size[2] / U - 1e-6); i++) used[i] = true;
    }
    const free = used.map((v, i) => [v, i]).filter(([v]) => !v).map(([, i]) => [0, front + 0.003, uz + (i + 0.5) * U]);
    many(g, geo("blank", () => new THREE.BoxGeometry(0.482, 0.002, U - 0.0015)), MAT.panel, free);
    decal(g, 0.16, 0.026, 0, -d / 2 - 0.001, h - 0.026, text(`QCSOPE · ${b.id.replace("rack:", "RACK ")}`, 0.75, "#e8eaec"));
  },
  cryostat(g, b, o) {
    // 低溫恆溫器：外框、真空罐、冷頭，內部是逐級降溫的鍍金平板 / frame, vacuum can, cold head, and
    // gold-plated stages of falling temperature hanging inside
    const [w, d, h] = b.size; const cav = b.cavity;
    const base = cav ? cav.base : h * 0.45; const r = Math.min(w, d) * 0.37; const ri = cav ? cav.size[0] / 2 : r * 0.6;
    const zLid = Math.min(h - 0.33, base + 0.47); const zBot = Math.max(0.3, base - 0.1);
    frame(g, w, d, zLid + 0.02, MAT.alu); feet(g, w, d);
    for (const s of [-1, 1]) box(g, w, 0.05, 0.03, MAT.alu, 0, s * r * 0.7, zLid - 0.01);
    cyl(g, r + 0.025, 0.022, MAT.steel, 0, 0, zLid);
    many(g, geo("bolt", () => new THREE.CylinderGeometry(0.006, 0.006, 0.012, 6).rotateX(Math.PI / 2)), MAT.darkSteel,
      Array.from({ length: 20 }, (_, i) => [Math.cos((i * Math.PI) / 10) * (r + 0.012), Math.sin((i * Math.PI) / 10) * (r + 0.012), zLid + 0.027]));
    // 真空罐與 40 K 輻射屏蔽 / vacuum can and 40 K radiation shield
    shell(g, r, zLid - zBot, MAT.steel, zBot, o.open);
    ring(g, r + 0.004, 0.009, MAT.steel, 0, 0, zBot + 0.02); ring(g, r + 0.004, 0.009, MAT.steel, 0, 0, zLid - 0.02);
    cyl(g, r, 0.012, MAT.steel, 0, 0, zBot - 0.012);
    shell(g, r * 0.86, zLid - 0.13 - zBot - 0.03, MAT.alu, zBot + 0.03, o.open);
    const stages = [[zLid - 0.13, r * 0.88, MAT.alu], [zLid - 0.21, r * 0.74, MAT.copper], [base - 0.012, ri, MAT.gold]];
    let above = zLid;
    for (const [z, rr, mat] of stages) {
      cyl(g, rr, 0.012, mat, 0, 0, z);
      for (let i = 0; i < 4; i++) { const a = Math.PI / 4 + (i * Math.PI) / 2; cyl(g, 0.006, above - z - 0.012, MAT.steel, Math.cos(a) * Math.min(rr, ri) * 0.94, Math.sin(a) * Math.min(rr, ri) * 0.94, z + 0.012, "z", 14); }
      above = z;
    }
    // 冷頭 / the cold head
    cyl(g, 0.034, zLid - stages[1][0] - 0.01, MAT.steel, 0.0, r * 0.4, stages[1][0] + 0.012);
    many(g, geo("braid", () => new THREE.CylinderGeometry(0.005, 0.005, 1, 10).rotateX(Math.PI / 2).scale(1, 1, 1)), MAT.copper, []);
    for (const x of [-0.02, 0, 0.02]) cyl(g, 0.005, stages[1][0] - base, MAT.copper, x, ri * 0.85, base, "z", 12);
    cyl(g, 0.075, 0.03, MAT.steel, 0, r * 0.4, zLid + 0.022);
    cyl(g, 0.055, h - zLid - 0.14, MAT.white, 0, r * 0.4, zLid + 0.052);
    rbox(g, 0.13, 0.16, 0.085, 0.012, MAT.black, 0, r * 0.4, h - 0.09);
    // 光纖與訊號穿孔 / fibre and signal feedthroughs
    cyl(g, 0.045, h - zLid - 0.05, MAT.steel, 0, -0.2 + 0.03, zLid + 0.02); cyl(g, 0.055, 0.02, MAT.blue, 0, -0.17, h - 0.03);
    cyl(g, 0.04, h - zLid - 0.05, MAT.steel, 0.12, 0.15, zLid + 0.02); cyl(g, 0.05, 0.02, MAT.gold, 0.12, 0.15, h - 0.03);
    // 從探測器往上的光纖 / fibres from the cold parts up to the feedthrough
    if (o.open) for (const c of o.children) {
      const p = [c.position[0] - b.position[0], c.position[1] - b.position[1], c.position[2] - b.position[2] + c.size[2]];
      const e = 0.018; const a = (p[0] * 31 + p[1] * 17) * 9;
      const q = [Math.cos(a) * e, -0.17 + Math.sin(a) * e, zLid];
      const curve = new THREE.CatmullRomCurve3([new THREE.Vector3(...p), new THREE.Vector3(p[0], p[1], p[2] + 0.05), new THREE.Vector3(p[0] * 0.8, -ri * 1.02, stages[1][0] - 0.03), new THREE.Vector3(q[0], q[1], stages[0][0] + 0.02), new THREE.Vector3(...q)]);
      put(g, new THREE.TubeGeometry(curve, 40, 0.0011, 6), MAT.fiber);
    }
    // 真空幫浦與控制箱 / pump and controller in the lower part of the frame
    cyl(g, 0.075, 0.16, MAT.darkSteel, 0, 0, zBot - 0.2); cyl(g, 0.09, 0.015, MAT.steel, 0, 0, zBot - 0.04);
    rbox(g, w * 0.66, d * 0.5, 0.17, 0.008, MAT.cabinet, 0, -0.06, 0.1);
    decal(g, 0.16, 0.05, -0.06, -0.06 - d * 0.25 - 0.004, 0.2, screen(["1.50 K", "P 2.1e-6 mbar"]), true);
  },
  source_cabinet(g, b, o) {
    // 量子點光源：下方機櫃，上方是小型冷台與收光光路 / quantum-dot source: cabinet, small cryostat and optics
    const [w, d, h] = b.size; const cav = b.cavity; const top = (cav ? cav.base : h * 0.8) - 0.06;
    rbox(g, w, d, top - 0.05, 0.02, MAT.cabinet, 0, 0, 0.05); feet(g, w, d);
    box(g, 0.003, 0.004, top - 0.14, MAT.darkSteel, 0, -d / 2 - 0.0005, 0.1);
    for (const x of [-1, 1]) box(g, 0.01, 0.02, 0.14, MAT.darkSteel, x * 0.03, -d / 2 - 0.01, top * 0.5);
    decal(g, 0.2, 0.09, -w * 0.25, -d / 2 - 0.004, top - 0.13, screen(["QD SOURCE", `${b.components.length} EMITTERS`, "4.0 K"]), true);
    decal(g, 0.3, 0.16, -w * 0.24, -d / 2 - 0.004, 0.24, vents); decal(g, 0.3, 0.16, w * 0.24, -d / 2 - 0.004, 0.24, vents);
    box(g, 0.1, 0.02, 0.06, MAT.black, w / 2 - 0.05, -d / 2 - 0.004, 0.97); jacks(g, gridOf(8, 4, w / 2 - 0.082, 0.021, 1.014, 0.028, -d / 2 - 0.014), 0.004, MAT.blue);
    const z0 = top; const r = 0.085;
    rbox(g, w * 0.86, d * 0.8, 0.02, 0.006, MAT.black, 0, 0, z0);
    // 小型冷台 / the small cryostat
    shell(g, r, h - z0 - 0.05, MAT.steel, z0 + 0.02, o.open); cyl(g, r + 0.012, 0.014, MAT.steel, 0, 0, z0 + 0.02);
    cyl(g, 0.042, 0.03, MAT.gold, 0, 0, z0 + 0.03);
    if (!o.open) { cyl(g, r + 0.006, 0.016, MAT.steel, 0, 0, h - 0.04); cyl(g, 0.03, 0.024, MAT.black, 0, 0, h - 0.025); }
    // 收光光路 / collection optics
    const zb = z0 + 0.075;
    for (let i = 0; i < 4; i++) { const x = 0.15 + i * 0.055; box(g, 0.012, 0.045, 0.06, MAT.black, x, 0, z0 + 0.02); cyl(g, 0.0127, 0.014, MAT.glass, x, 0, zb, "x"); }
    cyl(g, 0.0016, 0.24, MAT.beam, 0.2, 0, zb, "x", 10);
    rbox(g, 0.16, 0.24, 0.1, 0.008, MAT.black, -0.24, 0.02, z0 + 0.02);
    if (!o.open) { const m = box(g, w * 0.84, d * 0.78, h - z0 - 0.025, MAT.glass, 0, 0, z0 + 0.02); m.renderOrder = 2; }
  },
  compressor(g, b) {
    const [w, d, h] = b.size;
    rbox(g, w, d, h - 0.05, 0.015, MAT.cabinet, 0, 0, 0.05); feet(g, w, d);
    decal(g, w * 0.8, h * 0.45, 0, -d / 2 - 0.004, h * 0.36, vents);
    decal(g, 0.12, 0.045, -w * 0.22, -d / 2 - 0.004, h * 0.82, screen(["He 16.4 bar"]), true);
    for (const x of [-0.05, 0.05]) cyl(g, 0.016, 0.03, MAT.gold, x, -d / 2 - 0.012, h * 0.7, "y");
  },
  table(g, b) {
    const [w, d, h] = b.size; const t = 0.2;
    rbox(g, w, d, t, 0.008, MAT.black, 0, 0, h - t);
    const tex = canvasTexture(128, 128, (c) => { c.fillStyle = "#b9bdc1"; c.fillRect(0, 0, 128, 128); c.fillStyle = "#26282a"; c.beginPath(); c.arc(64, 64, 17, 0, 7); c.fill(); });
    tex.wrapS = tex.wrapT = THREE.RepeatWrapping; tex.repeat.set(Math.round(w / 0.025), Math.round(d / 0.025)); // 25 mm 孔距 / hole pitch
    const m = put(g, new THREE.PlaneGeometry(w - 0.01, d - 0.01), new THREE.MeshStandardMaterial({ map: tex, metalness: 0.75, roughness: 0.38 }), 0, 0, h + 0.0004);
    m.castShadow = false;
    for (const x of [-1, 1]) for (const y of [-1, 1]) {
      cyl(g, 0.075, h - t - 0.06, MAT.table, x * (w / 2 - 0.25), y * (d / 2 - 0.2), 0.02, "z", 32);
      cyl(g, 0.095, 0.06, MAT.rubber, x * (w / 2 - 0.25), y * (d / 2 - 0.2), h - t - 0.06, "z", 32);
      cyl(g, 0.1, 0.02, MAT.darkSteel, x * (w / 2 - 0.25), y * (d / 2 - 0.2), 0, "z", 32);
    }
  },
};

// ------------------------------------------------------------------------------------- small parts
const BEAM = 0.087; // 光束離桌面的高度 / beam height above the table
function post(g, top) { cyl(g, 0.0065, top - 0.01, MAT.steel, 0, 0, 0.01, "z", 18); cyl(g, 0.0125, Math.min(0.045, top * 0.6), MAT.black, 0, 0, 0.006, "z", 24); box(g, 0.026, 0.05, 0.008, MAT.black); }
const SMALL = {
  detector(g, b) {
    const [w, d, h] = b.size;
    rbox(g, w, d, h * 0.3, 0.001, MAT.gold); box(g, w * 0.82, d * 0.82, h * 0.34, MAT.copper, 0, 0, h * 0.3);
    cyl(g, w * 0.16, h * 0.28, MAT.white, 0, 0, h * 0.64, "z", 16); cyl(g, w * 0.09, h * 0.08, MAT.blue, 0, 0, h * 0.92, "z", 12);
    cyl(g, 0.0022, d * 0.4, MAT.gold, w * 0.28, -d * 0.45, h * 0.46, "y", 12);
  },
  qd_chip(g, b) {
    const [w, d, h] = b.size;
    box(g, w, d, h * 0.7, MAT.copper); box(g, w * 0.5, d * 0.5, h * 0.12, MAT.silicon, 0, 0, h * 0.7);
    cyl(g, w * 0.1, h * 0.14, MAT.gold, 0, 0, h * 0.82, "z", 16);
  },
  spool(g, b) {
    const r = b.size[0] / 2; const h = b.size[2];
    cyl(g, r, h * 0.08, MAT.spool); cyl(g, r, h * 0.08, MAT.spool, 0, 0, h * 0.92); cyl(g, r * 0.84, h * 0.84, MAT.fibreCoil, 0, 0, h * 0.08);
    for (let i = 0; i < 6; i++) ring(g, r * 0.845, h * 0.035, MAT.fibreCoil, 0, 0, h * (0.16 + i * 0.136));
    cyl(g, r * 0.32, h * 0.02, MAT.black, 0, 0, h * 0.985);
  },
  waveplate(g, b) { const r = b.size[0] / 2; ring(g, r * 0.9, r * 0.1, MAT.alu, 0, 0, r, "y"); cyl(g, r * 0.88, 0.003, MAT.glass, 0, 0, r, "y"); },
  rotation_stage(g, b) {
    const w = b.size[0]; const h = b.size[2]; const bore = h * 0.62;
    post(g, bore - w * 0.42);
    const t = put(g, geo(`rs${w}`, () => new THREE.TorusGeometry(w * 0.34, w * 0.13, 4, 40)), MAT.black, 0, 0, bore); t.rotation.x = Math.PI / 2;
    ring(g, w * 0.34, w * 0.03, MAT.alu, 0, -0.012, bore, "y"); box(g, w * 0.4, 0.03, w * 0.34, MAT.black, 0, 0, bore + w * 0.42 - 0.002);
    decal(g, w * 0.3, 0.008, 0, -0.0156, bore + w * 0.55, text(b.id, 0.9));
  },
  cube(g, b) {
    const s = 0.0254; post(g, BEAM - s / 2 - 0.006); cyl(g, 0.022, 0.006, MAT.black, 0, 0, BEAM - s / 2 - 0.006);
    box(g, s, s, s, MAT.glass, 0, 0, BEAM - s / 2);
    const m = put(g, new THREE.PlaneGeometry(s * 1.41, s), new THREE.MeshPhysicalMaterial({ color: 0x9fd0ff, side: THREE.DoubleSide, transparent: true, opacity: 0.5, roughness: 0.05 }), 0, 0, BEAM);
    m.rotation.set(Math.PI / 2, Math.PI / 4, 0);
  },
  fiber_coupler(g, b) {
    post(g, BEAM - 0.025); rbox(g, 0.05, 0.016, 0.05, 0.003, MAT.black, 0, 0, BEAM - 0.025);
    cyl(g, 0.0127, 0.026, MAT.alu, 0, -0.02, BEAM, "y"); cyl(g, 0.0095, 0.002, MAT.glass, 0, -0.034, BEAM, "y"); cyl(g, 0.0045, 0.02, MAT.blue, 0, 0.018, BEAM, "y");
    for (const [x, z] of [[-0.018, 0.018], [0.018, -0.018]]) cyl(g, 0.0045, 0.016, MAT.gold, x, 0.014, BEAM + z, "y", 20);
  },
  spad(g, b) {
    const [w, d, h] = b.size; rbox(g, w, d, h, 0.005, MAT.black); cyl(g, 0.008, 0.012, MAT.steel, -w * 0.2, -d / 2 - 0.006, h * 0.55, "y"); cyl(g, 0.0055, 0.014, MAT.gold, w * 0.22, -d / 2 - 0.006, h * 0.55, "y");
    decal(g, w * 0.8, 0.009, 0, -d / 2 - 0.004, h * 0.86, text(b.id, 0.9)); put(g, geo("led", () => new THREE.SphereGeometry(0.002, 8, 8)), LED.green, 0, -d / 2 - 0.002, h * 0.55);
  },
  crystal_box(g, b) {
    const [w, d, h] = b.size; rbox(g, w, d, h, 0.006, MAT.black); decal(g, w * 0.6, 0.022, 0, -d / 2 - 0.004, h * 0.72, text(`SPDC · ${b.id}`, 0.8));
    cyl(g, 0.012, 0.01, MAT.alu, w / 2 + 0.004, 0, BEAM, "x"); decal(g, 0.09, 0.03, -w * 0.28, -d / 2 - 0.004, h * 0.32, screen(["T 40.0 C"]), true);
  },
  carrier(g, b, { chip }) {
    // 銅座、電路板（由打線焊墊扇出到排線插座）/ copper base and a board fanning out from the bond pads
    const [w, d, h] = b.size; rbox(g, w, d, h * 0.7, 0.002, MAT.copper);
    const top = h * 0.86; box(g, w * 0.97, d * 0.97, top - h * 0.7, MAT.pcb, 0, 0, h * 0.7);
    const cw = chip ? chip.size_um[0] * 1e-6 : w * 0.3; const cd = chip ? chip.size_um[1] * 1e-6 : d * 0.3;
    box(g, cw + 0.0012, cd + 0.0012, h - top, MAT.gold, 0, 0, top);
    const n = bondCount(chip); const W = w * 0.97; const D = d * 0.97;
    const t = canvasTexture(2048, Math.round((2048 * D) / W), (c, pw, ph) => {
      const X = (x) => (x / W + 0.5) * pw; const Y = (y) => (0.5 - y / D) * ph; const k = pw / W;
      c.fillStyle = "#0b3a29"; c.fillRect(0, 0, pw, ph);
      c.fillStyle = "#d9a93f"; c.fillRect(X(-cw / 2 - 0.0016), Y(cd / 2 + 0.0016), (cw + 0.0032) * k, (cd + 0.0032) * k);
      for (const s of [-1, 1]) for (let i = 0; i < n; i++) {
        const u = (i + 0.5) / n - 0.5; const x0 = u * cw * BOND.fan; const y0 = s * (cd / 2 + BOND.reach); const x1 = u * w * 0.84; const y1 = s * d * 0.43;
        const pitch = (cw * BOND.fan) / n;
        c.strokeStyle = "#17684a"; c.lineWidth = Math.max(1.5, pitch * 0.42 * k); c.beginPath(); c.moveTo(X(x0), Y(y0)); c.lineTo(X(x0), Y(y0 + s * 0.004)); c.lineTo(X(x1), Y(y1 - s * 0.006)); c.lineTo(X(x1), Y(y1)); c.stroke();
        c.fillStyle = "#f0c75a"; c.fillRect(X(x0 - pitch * 0.32), Y(y0) - 0.0006 * k, pitch * 0.64 * k, 0.0012 * k);
      }
      c.fillStyle = "#e9efe9"; c.font = `600 ${0.0035 * k}px system-ui, sans-serif`; c.fillText("QCSOPE PIC CARRIER", X(-W * 0.47), Y(-D * 0.4));
      for (const [sx, sy] of [[-1, -1], [1, 1], [1, -1], [-1, 1]]) { c.fillStyle = "#d9a93f"; c.beginPath(); c.arc(X(sx * W * 0.465), Y(sy * D * 0.3), 0.002 * k, 0, 7); c.fill(); c.fillStyle = "#1a1a1a"; c.beginPath(); c.arc(X(sx * W * 0.465), Y(sy * D * 0.3), 0.0011 * k, 0, 7); c.fill(); }
    });
    const m = put(g, new THREE.PlaneGeometry(W, D), new THREE.MeshStandardMaterial({ map: t, roughness: 0.75, metalness: 0, envMapIntensity: 0.4 }), 0, 0, top + 0.00005); m.castShadow = false;
    for (const s of [-1, 1]) {
      box(g, w * 0.88, 0.006, 0.005, MAT.white, 0, s * d * 0.45, top); // 排線插座 / flat-cable sockets
      many(g, geo("cap", () => new THREE.BoxGeometry(0.0016, 0.0008, 0.0008)), MAT.copper, Array.from({ length: 8 }, (_, i) => [((i + 0.5) / 8 - 0.5) * w * 0.3, s * d * 0.36, top + 0.0004]));
    }
  },
};

// 打線的落點與扇出 / where the wire bonds land and how far they fan out
const BOND = { reach: 0.0032, fan: 1.7 };
const bondCount = (chip) => Math.min(60, Math.max(14, (chip?.heaters.length || 0) * 2));

/** 晶片：矽基板，表面以版圖畫出波導、加熱器與電極 / the die, with the layout drawn on its surface. */
function die(g, b, chip) {
  const [w, d, h] = b.size;
  box(g, w, d, h, MAT.silicon);
  if (!chip) return;
  const [lx, ly] = chip.size_um;
  const k = Math.min(4096 / lx, 4096 / ly);
  const tex = canvasTexture(Math.max(8, Math.round(lx * k)), Math.max(8, Math.round(ly * k)), (c, cw, ch) => {
    const grd = c.createLinearGradient(0, 0, cw, ch);
    grd.addColorStop(0, "#26305a"); grd.addColorStop(0.5, "#3a2f66"); grd.addColorStop(1, "#1d4660");
    c.fillStyle = grd; c.fillRect(0, 0, cw, ch);
    const X = (x) => x * k; const Y = (y) => ch - y * k;
    const rect = (r, col) => { c.fillStyle = col; c.fillRect(X(r[0]), Y(r[3]), Math.max(2, (r[2] - r[0]) * k), Math.max(2, (r[3] - r[1]) * k)); };
    chip.electrodes.forEach((r) => rect(r, "#f2cf63")); chip.heaters.forEach((r) => rect(r, "#ff9a4a"));
    c.strokeStyle = "#a9f0ff"; c.lineWidth = Math.max(2.2, 3 * k); c.lineJoin = "round";
    for (const p of chip.waveguides) { c.beginPath(); p.forEach(([x, y], i) => (i ? c.lineTo(X(x), Y(y)) : c.moveTo(X(x), Y(y)))); c.stroke(); }
    c.strokeStyle = "rgba(255,255,255,.35)"; c.strokeRect(1, 1, cw - 2, ch - 2);
  });
  const m = put(g, new THREE.PlaneGeometry(w, d), new THREE.MeshPhysicalMaterial({ map: tex, metalness: 0.1, roughness: 0.45, clearcoat: 0.25, envMapIntensity: 0.6 }), 0, 0, h + 0.00002);
  m.castShadow = false;
  // 光纖陣列與打線 / fibre arrays and wire bonds
  const sides = { left: [], right: [] };
  for (const [x, y] of Object.values(chip.facets)) (x < lx / 2 ? sides.left : sides.right).push((y / ly - 0.5) * d);
  for (const [s, ys] of [[-1, sides.left], [1, sides.right]]) {
    if (!ys.length) continue;
    const span = Math.max(...ys) - Math.min(...ys) + 0.0012; const mid = (Math.max(...ys) + Math.min(...ys)) / 2;
    box(g, 0.0034, span, 0.0016, MAT.white, s * (w / 2 + 0.0018), mid, -0.0003);
    many(g, geo("fib", () => new THREE.CylinderGeometry(0.000125, 0.000125, 0.022, 8).rotateZ(Math.PI / 2)), MAT.fiber, ys.map((y) => [s * (w / 2 + 0.0143), y, 0.0005]));
  }
  const pts = [];
  const n = bondCount(chip);
  for (const s of [-1, 1]) for (let i = 0; i < n; i++) {
    const x = ((i + 0.5) / n - 0.5) * w * 0.94; const x1 = ((i + 0.5) / n - 0.5) * w * BOND.fan; const y0 = s * (d / 2 - 0.00012); const y1 = s * (d / 2 + BOND.reach);
    let prev = [x, y0, h];
    for (let j = 1; j <= 6; j++) { const t = j / 6; const q = [x + (x1 - x) * t, y0 + (y1 - y0) * t, h - (h + 0.0016) * t + 0.0011 * Math.sin(Math.PI * t)]; pts.push(...prev, ...q); prev = q; }
  }
  const lg = new THREE.BufferGeometry(); lg.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
  g.add(new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: 0xf4d27a })));
}

/** 依外型名稱建立一個物件；沒有對應外型時畫成方塊 / build one body; unknown shapes become boxes. */
export function buildBody(b, { open = false, children = [], chip = null } = {}) {
  const g = new THREE.Group();
  const o = { open, children, chip };
  if (b.shape === "die") die(g, b, chip);
  else if (b.parent === null || b.kind === "table") (FLOOR[b.shape] || ((q) => rbox(q, ...b.size, 0.01, MAT.cabinet)))(g, b, o);
  else if (SMALL[b.shape]) SMALL[b.shape](g, b, o);
  else if (UNIT[b.shape]) UNIT[b.shape](g, b, o);
  else if (b.size[0] > 0.3) UNIT.instrument(g, b, o);
  else box(g, ...b.size, MAT.chassis);
  return g;
}
