// 3D 場景（Three.js r160，vendored）：instanced mesh 的方塊／球、線段、點選與 frame-time 量測。
// 3D scene (Three.js r160, vendored): instanced boxes / spheres, line segments, picking and frame timing.
import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";

export function webglAvailable() {
  try {
    const c = document.createElement("canvas");
    return Boolean(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

const tmp = new THREE.Object3D();
const color = new THREE.Color();

export class Scene3D {
  constructor(container) {
    this.container = container;
    this.renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: false });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(getComputedStyle(document.documentElement).getPropertyValue("--panel").trim() || "#ffffff");
    this.camera = new THREE.PerspectiveCamera(45, 1, 0.1, 5000);
    this.camera.position.set(10, -18, 14);
    this.camera.up.set(0, 0, 1);
    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.addEventListener("change", () => this.render());
    this.scene.add(new THREE.AmbientLight(0xffffff, 0.75));
    const sun = new THREE.DirectionalLight(0xffffff, 0.9);
    sun.position.set(5, -10, 20);
    this.scene.add(sun);
    this.groups = new Map(); // 名稱 → 物件 / name → object
    this.ids = []; // instanceId → 元件 id / component id
    this.raycaster = new THREE.Raycaster();
    container.innerHTML = "";
    container.appendChild(this.renderer.domElement);
    this.resize();
    this._ro = new ResizeObserver(() => this.resize());
    this._ro.observe(container);
  }

  resize() {
    const w = Math.max(this.container.clientWidth, 100);
    const h = Math.max(this.container.clientHeight, 100);
    this.renderer.setSize(w, h, false);
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.render();
  }

  render() {
    this.renderer.render(this.scene, this.camera);
  }

  _replace(name, obj) {
    const old = this.groups.get(name);
    if (old) {
      this.scene.remove(old);
      old.geometry?.dispose?.();
      old.material?.dispose?.();
    }
    if (obj) {
      this.scene.add(obj);
      this.groups.set(name, obj);
    } else {
      this.groups.delete(name);
    }
  }

  /** 方塊（instanced）：items = [{id, position:[x,y,z], size:[sx,sy,sz], color}] / instanced boxes. */
  setBoxes(name, items) {
    const geo = new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshLambertMaterial({ color: 0xffffff });
    const mesh = new THREE.InstancedMesh(geo, mat, Math.max(items.length, 1));
    mesh.count = items.length;
    items.forEach((it, i) => {
      tmp.position.set(...it.position);
      tmp.scale.set(...(it.size || [1, 1, 1]));
      tmp.updateMatrix();
      mesh.setMatrixAt(i, tmp.matrix);
      mesh.setColorAt(i, color.set(it.color || "#888888"));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.userData.items = items;
    this._replace(name, mesh);
    if (name === "components") this.ids = items.map((it) => it.id);
    return mesh;
  }

  /** 球（instanced）/ instanced spheres. */
  setSpheres(name, items, radius = 0.18) {
    const geo = new THREE.SphereGeometry(radius, 10, 8);
    const mat = new THREE.MeshLambertMaterial({ color: 0xffffff });
    const mesh = new THREE.InstancedMesh(geo, mat, Math.max(items.length, 1));
    mesh.count = items.length;
    items.forEach((it, i) => {
      tmp.position.set(...it.position);
      tmp.scale.setScalar(it.scale || 1);
      tmp.updateMatrix();
      mesh.setMatrixAt(i, tmp.matrix);
      mesh.setColorAt(i, color.set(it.color || "#888888"));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.userData.items = items;
    this._replace(name, mesh);
    return mesh;
  }

  recolor(name, colorOf) {
    const mesh = this.groups.get(name);
    if (!mesh || !mesh.userData.items) return;
    mesh.userData.items.forEach((it, i) => mesh.setColorAt(i, color.set(colorOf(it, i))));
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    this.render();
  }

  /** 線段：segs = [[[x,y,z],[x,y,z], color]] / line segments. */
  setLines(name, segs) {
    const pos = new Float32Array(segs.length * 6);
    const col = new Float32Array(segs.length * 6);
    segs.forEach(([a, b, c], i) => {
      pos.set(a, i * 6);
      pos.set(b, i * 6 + 3);
      color.set(c || "#999999");
      col.set([color.r, color.g, color.b, color.r, color.g, color.b], i * 6);
    });
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.BufferAttribute(pos, 3));
    geo.setAttribute("color", new THREE.BufferAttribute(col, 3));
    const lines = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ vertexColors: true }));
    this._replace(name, lines);
    return lines;
  }

  frame(points) {
    if (!points.length) return;
    const box = new THREE.Box3();
    points.forEach((p) => box.expandByPoint(new THREE.Vector3(...p)));
    const c = box.getCenter(new THREE.Vector3());
    const r = Math.max(box.getSize(new THREE.Vector3()).length(), 4);
    this.controls.target.copy(c);
    this.camera.position.set(c.x + 0.35 * r, c.y - 0.9 * r, c.z + 0.7 * r);
    this.camera.far = 20 * r;
    this.camera.updateProjectionMatrix();
    this.controls.update();
    this.render();
  }

  /** 元件 id → 畫布上的 client 座標 / client coordinates of a component. */
  project(id) {
    const mesh = this.groups.get("components");
    const i = this.ids.indexOf(id);
    if (!mesh || i < 0) return null;
    const p = new THREE.Vector3(...mesh.userData.items[i].position).project(this.camera);
    const r = this.renderer.domElement.getBoundingClientRect();
    return { x: r.left + ((p.x + 1) / 2) * r.width, y: r.top + ((1 - p.y) / 2) * r.height };
  }

  /** client 座標 → 元件 id（射線點選）/ ray picking. */
  pick(clientX, clientY) {
    const mesh = this.groups.get("components");
    if (!mesh) return null;
    const r = this.renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((clientX - r.left) / r.width) * 2 - 1, -((clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(ndc, this.camera);
    const hit = this.raycaster.intersectObject(mesh)[0];
    return hit && hit.instanceId !== undefined ? this.ids[hit.instanceId] : null;
  }

  /**
   * frame-time 量測（spec §20.1、AC-13.4）：nComponents 個方塊 + nEvents 個光子事件（instanced），
   * 相機旋轉 frames 幀。Frame timing: boxes + photon events as instanced meshes, rotating camera.
   */
  async benchmark({ nComponents = 2000, nEvents = 50000, frames = 60 } = {}) {
    const side = Math.ceil(Math.sqrt(nComponents));
    const boxes = Array.from({ length: nComponents }, (_, i) => ({
      id: `bench_${i}`, position: [(i % side) * 1.5, Math.floor(i / side) * 1.5, 0], size: [1, 0.7, 0.5],
      color: `hsl(${(i * 37) % 360},55%,55%)`,
    }));
    this.setBoxes("bench_components", boxes);
    const ev = Array.from({ length: nEvents }, (_, i) => ({
      position: [Math.random() * side * 1.5, Math.random() * side * 1.5, 0.6 + Math.random() * 3],
      color: i % 2 ? "#e07a76" : "#6ea8ec", scale: 0.4,
    }));
    this.setSpheres("bench_events", ev, 0.12);
    this.frame([[0, 0, 0], [side * 1.5, side * 1.5, 3]]);
    const times = [];
    let last = performance.now();
    for (let f = 0; f < frames; f += 1) {
      await new Promise((res) => requestAnimationFrame(res));
      this.controls.target.z += 0.0;
      this.camera.position.applyAxisAngle(new THREE.Vector3(0, 0, 1), 0.02);
      this.camera.lookAt(this.controls.target);
      this.render();
      const now = performance.now();
      times.push(now - last);
      last = now;
    }
    this._replace("bench_components", null);
    this._replace("bench_events", null);
    this.render();
    times.sort((a, b) => a - b);
    const q = (x) => times[Math.min(times.length - 1, Math.floor(x * times.length))];
    return { frames, nComponents, nEvents, median_ms: q(0.5), p95_ms: q(0.95), fps: 1000 / q(0.5),
      renderer: this.renderer.getContext().getParameter(this.renderer.getContext().VERSION) };
  }

  dispose() {
    this._ro.disconnect();
    for (const name of [...this.groups.keys()]) this._replace(name, null);
    this.controls.dispose();
    this.renderer.dispose();
    this.container.innerHTML = "";
  }
}
