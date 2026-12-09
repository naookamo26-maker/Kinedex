// Kinedex のビューア（画面側）。server.py の API を呼び、three.js で骨を表示する。
import * as THREE from './vendor/three.module.min.js';

const $ = (id) => document.getElementById(id);
const SIDE_COLOR = { L: 0x4aa3ff, R: 0xff5a5a, C: 0xffd24a };
const ACTOR_COLOR = { single: 0xd8d8d8, q: 0x7fc0ff, r: 0xffb366 };

// ---------------------------------------------------------------------------
//  API
// ---------------------------------------------------------------------------
async function api(route, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const res = await fetch('/api/' + route, opt);
  const js = await res.json().catch(() => ({ error: 'サーバーの応答が読めません' }));
  if (!res.ok || js.error) throw new Error(js.error || res.statusText);
  return js;
}
const qs = (o) => Object.entries(o).map(([k, v]) => k + '=' + encodeURIComponent(v)).join('&');

let toastTimer = 0;
function toast(msg, err = false, ms = 3500) {
  const t = $('toast');
  t.textContent = msg;
  t.className = 'toast' + (err ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add('hidden'), ms);
}
async function guard(fn) {
  try { return await fn(); } catch (e) { console.error(e); toast(e.message, true, 6000); }
}
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtF = (f) => (Math.abs(f - Math.round(f)) < 1e-3 ? String(Math.round(f)) : f.toFixed(1));
const fmtSec = (s) => s.toFixed(s < 10 ? 2 : 1) + ' 秒';
function sigColor(sig) {
  let h = 0;
  for (const c of String(sig)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return `hsl(${h % 360},55%,58%)`;
}

// ---------------------------------------------------------------------------
//  状態
// ---------------------------------------------------------------------------
const S = {
  state: null,            // /api/state
  clipsByName: new Map(),
  motions: new Map(),     // 名前 → 読み込んだ動き
  cur: null,              // タイムラインに出しているクリップ（の動き）
  t: 0,                   // cur のサンプル番号（小数）
  playing: false,
  range: null,            // [開始, 終了]（元ファイルのフレーム番号）
  pins: [],               // 複数ポーズのフレーム（cur のクリップの）
  pinsClip: null,
  tags: { user: [], auto: [], suggested: [] },
  query: null,            // 検索したときのクエリ {clip, start, end, pins, mode}
  results: [],
  selResult: -1,
  compare: null,          // {qm, anchors: [[結果のフレーム, クエリのフレーム]...], mirrored}
};

function decodeMotion(m) {
  const b64 = (s, T) => { const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return new T(u.buffer); };
  const J = m.joints.length;
  return {
    ...m, J, T: m.frames,
    pos: b64(m.positions, Float32Array),
    fwd: b64(m.forward, Float32Array),
    contacts: b64(m.contacts, Uint8Array),
    E: m.effectors.length,
    src: m.src_frames,
  };
}
async function getMotion(name) {
  if (S.motions.has(name)) return S.motions.get(name);
  const m = decodeMotion(await api('motion?' + qs({ clip: name })));
  S.motions.set(name, m);
  return m;
}
// 元ファイルのフレーム番号 → サンプル番号（小数）
function srcToIdx(m, f) {
  const s = m.src;
  if (f <= s[0]) return 0;
  if (f >= s[s.length - 1]) return s.length - 1;
  let lo = 0, hi = s.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (s[mid] <= f) lo = mid; else hi = mid; }
  return lo + (f - s[lo]) / Math.max(s[hi] - s[lo], 1e-9);
}
function idxToSrc(m, i) {
  const a = Math.max(0, Math.min(m.T - 1, Math.floor(i))), b = Math.min(m.T - 1, a + 1);
  return m.src[a] + (m.src[b] - m.src[a]) * (i - a);
}
const curFrame = () => (S.cur ? idxToSrc(S.cur, Math.round(S.t)) : 0);

// ---------------------------------------------------------------------------
//  3D
// ---------------------------------------------------------------------------
const canvas = $('gl');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(window.devicePixelRatio);
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x3d3d3d);
const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 500);
scene.add(new THREE.HemisphereLight(0xffffff, 0x444444, 2.2));
const dl = new THREE.DirectionalLight(0xffffff, 1.2); dl.position.set(3, 6, 4); scene.add(dl);
const grid = new THREE.GridHelper(40, 80, 0x6a6a6a, 0x4a4a4a); scene.add(grid);
const axes = new THREE.AxesHelper(0.4); axes.position.y = 0.001; scene.add(axes);

const cam = { target: new THREE.Vector3(0, 0.8, 0), dist: 5, yaw: 0.6, pitch: 0.25 };
function updateCamera() {
  const cp = Math.cos(cam.pitch);
  camera.position.set(cam.target.x + cam.dist * cp * Math.sin(cam.yaw), cam.target.y + cam.dist * Math.sin(cam.pitch),
    cam.target.z + cam.dist * cp * Math.cos(cam.yaw));
  camera.lookAt(cam.target);
}
let drag = null;
canvas.addEventListener('contextmenu', (e) => e.preventDefault());
canvas.addEventListener('mousedown', (e) => {
  const mode = e.button === 0 ? 'rot' : e.button === 1 ? 'pan' : 'zoom';
  drag = { mode, x: e.clientX, y: e.clientY };
  document.activeElement?.blur?.();
  e.preventDefault();
});
window.addEventListener('mouseup', () => { drag = null; });
window.addEventListener('mousemove', (e) => {
  if (!drag) return;
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
  drag.x = e.clientX; drag.y = e.clientY;
  if (drag.mode === 'rot') {
    cam.yaw -= dx * 0.008;
    cam.pitch = Math.max(-1.5, Math.min(1.5, cam.pitch + dy * 0.008));
  } else if (drag.mode === 'pan') {
    const s = cam.dist * 0.0015;
    const right = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(camera.matrix, 1);
    cam.target.addScaledVector(right, -dx * s).addScaledVector(up, dy * s);
    $('optFollow').checked = false;
  } else {
    cam.dist = Math.max(0.3, Math.min(200, cam.dist * Math.exp((dx - dy) * 0.006)));
  }
  updateCamera();
});
canvas.addEventListener('wheel', (e) => {
  cam.dist = Math.max(0.3, Math.min(200, cam.dist * Math.exp(e.deltaY * 0.001)));
  updateCamera();
  e.preventDefault();
}, { passive: false });

class Actor {
  constructor(m, kind) {
    this.m = m;
    this.kind = kind;
    this.outer = new THREE.Group();
    this.mid = new THREE.Group();
    this.inner = new THREE.Group();
    this.outer.add(this.mid); this.mid.add(this.inner);
    scene.add(this.outer);
    const J = m.J;
    this.bones = [];
    for (let j = 0; j < J; j++) if (m.parents[j] >= 0) this.bones.push([j, m.parents[j]]);
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(this.bones.length * 6), 3));
    g.setAttribute('color', new THREE.BufferAttribute(new Float32Array(this.bones.length * 6), 3));
    const base = new THREE.Color(ACTOR_COLOR[kind]), dim = new THREE.Color(0x5a5a5a);
    const col = g.attributes.color.array;
    this.bones.forEach(([a, b], i) => {
      const c = m.role[a] === 3 ? dim : base;
      for (let k = 0; k < 2; k++) { col[i * 6 + k * 3] = c.r; col[i * 6 + k * 3 + 1] = c.g; col[i * 6 + k * 3 + 2] = c.b; }
    });
    this.lines = new THREE.LineSegments(g, new THREE.LineBasicMaterial({ vertexColors: true }));
    this.lines.frustumCulled = false;
    this.inner.add(this.lines);
    // 骨の球
    const sph = new THREE.SphereGeometry(1, 12, 8);
    this.joints = new THREE.InstancedMesh(sph, new THREE.MeshLambertMaterial(), J);
    this.joints.frustumCulled = false;
    this.jointScale = new Float32Array(J);
    const c = new THREE.Color();
    for (let j = 0; j < J; j++) {
      const r = m.role[j];
      let s = 0.025, hex = ACTOR_COLOR[kind];
      if (r === 3) { hex = 0x555555; s = 0.015; }
      if (r === 1) { const e = m.effectors[m.effector_of[j]]; hex = SIDE_COLOR[e.side] ?? 0xffffff; s = e.joint === j ? 0.055 : 0.022; }
      if (r === 2) { hex = 0xffffff; s = 0.075; }
      this.jointScale[j] = s;
      this.joints.setColorAt(j, c.setHex(hex));
    }
    this.inner.add(this.joints);
    // 接地の輪
    const ring = new THREE.RingGeometry(0.07, 0.11, 24); ring.rotateX(-Math.PI / 2);
    this.rings = new THREE.InstancedMesh(ring, new THREE.MeshBasicMaterial({ color: 0x55dd77, side: THREE.DoubleSide, transparent: true, opacity: 0.85 }), Math.max(1, m.E));
    this.rings.frustumCulled = false;
    this.inner.add(this.rings);
    // 軌跡（ハブを床に落としたもの）
    const tp = new Float32Array(m.T * 3);
    for (let t = 0; t < m.T; t++) { const o = (t * J + m.hub) * 3; tp[t * 3] = m.pos[o]; tp[t * 3 + 1] = 0.004; tp[t * 3 + 2] = m.pos[o + 2]; }
    const tg = new THREE.BufferGeometry(); tg.setAttribute('position', new THREE.BufferAttribute(tp, 3));
    this.trail = new THREE.Line(tg, new THREE.LineBasicMaterial({ color: kind === 'r' ? 0xb07030 : kind === 'q' ? 0x3a7ab8 : 0x888888 }));
    this.trailHi = new THREE.Line(tg.clone(), new THREE.LineBasicMaterial({ color: kind === 'r' ? 0xffb366 : 0x8fd0ff }));
    this.inner.add(this.trail, this.trailHi);
    this.tmp = new Float32Array(J * 3);
    this.mat = new THREE.Matrix4();
  }
  dispose() {
    scene.remove(this.outer);
    this.outer.traverse((o) => { o.geometry?.dispose?.(); o.material?.dispose?.(); });
  }
  // 並べる: 基準のフレームでハブを原点、正面を +Z に。offsetX だけ横にずらす。mirror で左右反転
  place(anchorIdx, align, offsetX, mirror) {
    const m = this.m;
    if (align) {
      const a = Math.round(anchorIdx), o = (a * m.J + m.hub) * 3;
      const fx = m.fwd[a * 2], fz = m.fwd[a * 2 + 1];
      this.inner.position.set(-m.pos[o], 0, -m.pos[o + 2]);
      this.mid.rotation.y = -Math.atan2(fx, fz);
    } else {
      this.inner.position.set(0, 0, 0);
      this.mid.rotation.y = 0;
    }
    this.outer.position.set(offsetX, 0, 0);
    this.outer.scale.set(mirror ? -1 : 1, 1, 1);
  }
  setHighlight(a, b) {
    const ia = Math.max(0, Math.floor(a)), ib = Math.min(this.m.T - 1, Math.ceil(b));
    this.trailHi.geometry.setDrawRange(ia, Math.max(0, ib - ia + 1));
    this.hiOn = b > a;
  }
  setFrame(t) {
    const m = this.m, J = m.J;
    t = Math.max(0, Math.min(m.T - 1, t));
    const a = Math.floor(t), b = Math.min(m.T - 1, a + 1), w = t - a;
    const P = this.tmp;
    for (let i = 0; i < J * 3; i++) P[i] = m.pos[a * J * 3 + i] * (1 - w) + m.pos[b * J * 3 + i] * w;
    const lp = this.lines.geometry.attributes.position.array;
    this.bones.forEach(([j, p], i) => { lp.set(P.subarray(j * 3, j * 3 + 3), i * 6); lp.set(P.subarray(p * 3, p * 3 + 3), i * 6 + 3); });
    this.lines.geometry.attributes.position.needsUpdate = true;
    for (let j = 0; j < J; j++) {
      const s = this.jointScale[j];
      this.mat.makeScale(s, s, s).setPosition(P[j * 3], P[j * 3 + 1], P[j * 3 + 2]);
      this.joints.setMatrixAt(j, this.mat);
    }
    this.joints.instanceMatrix.needsUpdate = true;
    const ci = Math.round(t);
    let n = 0;
    if ($('optContacts').checked) {
      m.effectors.forEach((e, ei) => {
        if (!m.contacts[ci * m.E + ei]) return;
        this.mat.makeScale(1, 1, 1).setPosition(P[e.joint * 3], 0.006, P[e.joint * 3 + 2]);
        this.rings.setMatrixAt(n++, this.mat);
      });
    }
    this.rings.count = n;
    this.rings.instanceMatrix.needsUpdate = true;
    this.trail.visible = $('optTrail').checked;
    this.trailHi.visible = $('optTrail').checked && !!this.hiOn;
    this.outer.updateMatrixWorld(true);
  }
  worldOf(j) {
    return new THREE.Vector3(this.tmp[j * 3], this.tmp[j * 3 + 1], this.tmp[j * 3 + 2]).applyMatrix4(this.inner.matrixWorld);
  }
  headTop() {
    let best = 0;
    for (let j = 1; j < this.m.J; j++) if (this.tmp[j * 3 + 1] > this.tmp[best * 3 + 1]) best = j;
    const v = this.worldOf(best); v.y += 0.15; return v;
  }
}

let actors = { main: null, q: null };
function clearActors() {
  for (const k of Object.keys(actors)) { actors[k]?.dispose(); actors[k] = null; }
}

// クエリのフレーム（結果のフレームから、アンカーで区分線形に写す）
function mapToQuery(f) {
  const an = S.compare.anchors;
  if (an.length === 1) return an[0][1] + (f - an[0][0]) * (S.compare.qm.src_fps / S.cur.src_fps);
  if (f <= an[0][0]) return an[0][1];
  for (let i = 1; i < an.length; i++) {
    if (f <= an[i][0]) {
      const [a0, b0] = an[i - 1], [a1, b1] = an[i];
      return b0 + (b1 - b0) * (f - a0) / Math.max(a1 - a0, 1e-9);
    }
  }
  return an[an.length - 1][1];
}

function layoutActors() {
  if (!actors.main) return;
  const align = $('optAlign').checked;
  if (S.compare && actors.q) {
    const r = S.results[S.selResult];
    const gap = 1.4;
    actors.q.place(srcToIdx(S.compare.qm, S.compare.anchors[0][1]), align, align ? -gap : 0, false);
    actors.main.place(srcToIdx(S.cur, S.compare.anchors[0][0]), align, align ? gap : 0, r?.mirrored && $('optMirror').checked);
    actors.q.setHighlight(srcToIdx(S.compare.qm, S.query.start), srcToIdx(S.compare.qm, S.query.end));
  } else {
    actors.main.place(0, false, 0, false);
  }
  const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
  actors.main.setHighlight(srcToIdx(S.cur, rg[0]), S.range ? srcToIdx(S.cur, rg[1]) : -1);
  applyFrame();
}

function applyFrame() {
  if (!actors.main) return;
  actors.main.setFrame(S.t);
  if (S.compare && actors.q) actors.q.setFrame(srcToIdx(S.compare.qm, mapToQuery(idxToSrc(S.cur, S.t))));
  updateFrameUI();
}

function frameActors(immediate = true) {
  const list = [actors.main, actors.q].filter(Boolean);
  if (!list.length) return;
  const box = new THREE.Box3();
  for (const a of list) for (let j = 0; j < a.m.J; j++) box.expandByPoint(a.worldOf(j));
  const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
  cam.target.copy(c);
  if (immediate) cam.dist = Math.max(2.5, Math.max(size.x, size.y, size.z) * 1.8);
  updateCamera();
}

function followCamera() {
  if (!$('optFollow').checked) return;
  const list = [actors.main, actors.q].filter(Boolean);
  if (!list.length) return;
  const c = new THREE.Vector3();
  for (const a of list) c.add(a.worldOf(a.m.hub));
  c.multiplyScalar(1 / list.length);
  c.y = Math.max(0.5, c.y * 0.8);
  cam.target.lerp(c, 0.15);
  updateCamera();
}

function updateLabels() {
  const host = $('labels');
  const items = [];
  const W = canvas.clientWidth, H = canvas.clientHeight;
  const proj = (v) => { const p = v.clone().project(camera); return p.z > 1 ? null : [(p.x + 1) / 2 * W, (1 - p.y) / 2 * H]; };
  if (S.compare && actors.q) {
    const r = S.results[S.selResult];
    const pq = proj(actors.q.headTop()), pr = proj(actors.main.headTop());
    if (pq) items.push(`<div class="lbl q" style="left:${pq[0]}px;top:${pq[1]}px">クエリ</div>`);
    if (pr) items.push(`<div class="lbl r" style="left:${pr[0]}px;top:${pr[1]}px">結果 ${S.selResult + 1}${r?.mirrored ? '（反転）' : ''}</div>`);
  }
  if ($('optNames').checked) {
    for (const a of [actors.main, actors.q].filter(Boolean)) {
      for (const e of a.m.effectors) {
        const p = proj(a.worldOf(e.joint));
        if (p) items.push(`<div class="lbl eff" style="left:${p[0]}px;top:${p[1]}px">${esc(e.name)}</div>`);
      }
      const p = proj(a.worldOf(a.m.hub));
      if (p) items.push(`<div class="lbl eff" style="left:${p[0]}px;top:${p[1]}px">ハブ: ${esc(a.m.joints[a.m.hub])}</div>`);
    }
  }
  host.innerHTML = items.join('');
}

function resize() {
  const vp = $('viewport');
  renderer.setSize(vp.clientWidth, vp.clientHeight, false);
  camera.aspect = vp.clientWidth / Math.max(1, vp.clientHeight);
  camera.updateProjectionMatrix();
  drawTimeline();
}
new ResizeObserver(resize).observe($('viewport'));

// ---------------------------------------------------------------------------
//  再生
// ---------------------------------------------------------------------------
let lastTime = performance.now();
function playRange() {
  const m = S.cur;
  if (S.range && $('optLoop').checked) return [srcToIdx(m, S.range[0]), srcToIdx(m, S.range[1])];
  return [0, m.T - 1];
}
function tick(now) {
  const dt = Math.min(0.1, (now - lastTime) / 1000);
  lastTime = now;
  if (S.playing && S.cur) {
    S.t += dt * S.cur.fps * parseFloat($('speed').value);
    const [a, b] = playRange();
    if (S.t > b) {
      if ($('optLoop').checked) S.t = a + ((S.t - a) % Math.max(b - a, 1e-6));
      else { S.t = b; setPlaying(false); }
    }
    if (S.t < a && $('optLoop').checked) S.t = a;
    applyFrame();
  }
  if (actors.main) followCamera();
  renderer.render(scene, camera);
  updateLabels();
  requestAnimationFrame(tick);
}
function setPlaying(p) {
  S.playing = p && !!S.cur;
  $('btnPlay').textContent = S.playing ? '❚❚' : '▶';
  if (!S.playing && S.cur) { S.t = Math.round(S.t); applyFrame(); }
}
function setT(t) {
  if (!S.cur) return;
  S.t = Math.max(0, Math.min(S.cur.T - 1, t));
  applyFrame();
}
function step(d) { setPlaying(false); setT(Math.round(S.t) + d); }

// ---------------------------------------------------------------------------
//  タイムライン
// ---------------------------------------------------------------------------
const tl = $('tlCanvas');
const TL = { pad: 12, ruler: 20, laneH: 13, lanes: 4, bottom: 18 };
let tagHits = [];
function tlX(f) {
  const m = S.cur, W = tl.clientWidth;
  const f0 = m.src[0], f1 = m.src[m.T - 1];
  return TL.pad + (f - f0) / Math.max(f1 - f0, 1e-9) * (W - 2 * TL.pad);
}
function tlF(x) {
  const m = S.cur, W = tl.clientWidth;
  const f0 = m.src[0], f1 = m.src[m.T - 1];
  return f0 + (x - TL.pad) / Math.max(W - 2 * TL.pad, 1) * (f1 - f0);
}
function drawTimeline() {
  const dpr = window.devicePixelRatio || 1;
  const W = tl.clientWidth, H = tl.clientHeight;
  if (tl.width !== W * dpr || tl.height !== H * dpr) { tl.width = W * dpr; tl.height = H * dpr; }
  const g = tl.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.fillStyle = '#262626'; g.fillRect(0, 0, W, H);
  if (!S.cur) return;
  const m = S.cur, f0 = m.src[0], f1 = m.src[m.T - 1];
  const yB = H - TL.bottom;
  // 範囲
  if (S.range) {
    const xa = tlX(S.range[0]), xb = tlX(S.range[1]);
    g.fillStyle = S.compare ? 'rgba(255,154,60,0.16)' : 'rgba(94,160,216,0.18)';
    g.fillRect(xa, 0, xb - xa, H);
    g.fillStyle = S.compare ? 'rgba(255,154,60,0.7)' : 'rgba(94,160,216,0.7)';
    g.fillRect(xa, yB, xb - xa, TL.bottom);
  }
  g.fillStyle = 'rgba(255,255,255,0.04)'; g.fillRect(0, yB, W, TL.bottom);
  g.fillStyle = '#888'; g.font = '10px sans-serif'; g.textAlign = 'left';
  if (!S.range) g.fillText('ここをドラッグ（または Shift+ドラッグ）で範囲を選ぶ', TL.pad + 4, yB + 12);
  // 目盛り
  const span = f1 - f0, px = W - 2 * TL.pad;
  const steps = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000];
  const st = steps.find((s) => s / Math.max(span, 1) * px >= 45) || 10000;
  g.strokeStyle = '#555'; g.fillStyle = '#aaa'; g.textAlign = 'center';
  for (let f = Math.ceil(f0 / st) * st; f <= f1 + 1e-6; f += st) {
    const x = tlX(f);
    g.beginPath(); g.moveTo(x + 0.5, 12); g.lineTo(x + 0.5, TL.ruler); g.stroke();
    g.fillText(fmtF(f), x, 10);
  }
  g.strokeStyle = '#444'; g.beginPath(); g.moveTo(0, TL.ruler + 0.5); g.lineTo(W, TL.ruler + 0.5); g.stroke();
  // タグの帯
  tagHits = [];
  const rows = [];
  const all = [...S.tags.user.map((t) => ({ ...t, src: 'user' })), ...S.tags.suggested.map((t) => ({ ...t, src: 'suggested' })),
    ...S.tags.auto.map((t) => ({ ...t, src: 'auto' }))];
  const colors = { user: '#49b36b', auto: '#6f6f6f', suggested: '#9168cc' };
  g.textAlign = 'left'; g.font = '10px sans-serif';
  for (const t of all) {
    const xa = tlX(t.start), xb = Math.max(tlX(t.end), xa + 3);
    const label = t.tag + (t.src === 'suggested' ? '?' : '');
    const need = xa + Math.max(xb - xa, g.measureText(label).width + 6);
    let r = rows.findIndex((end) => end < xa - 1);
    if (r < 0) { r = rows.length; rows.push(0); }
    if (r >= TL.lanes) continue;
    rows[r] = need;
    const y = TL.ruler + 2 + r * TL.laneH;
    g.fillStyle = colors[t.src]; g.globalAlpha = 0.85;
    g.fillRect(xa, y, xb - xa, TL.laneH - 2);
    g.globalAlpha = 1; g.fillStyle = '#fff';
    g.save(); g.beginPath(); g.rect(xa, y, Math.max(xb - xa, need - xa), TL.laneH); g.clip();
    g.fillText(label, xa + 3, y + 9); g.restore();
    tagHits.push({ x0: xa, x1: xb, y0: y, y1: y + TL.laneH - 2, t });
  }
  // 比較のときのポーズ（結果側）と、ピン留めしたポーズ
  const r = S.compare ? S.results[S.selResult] : null;
  if (r?.pose_frames) {
    g.fillStyle = '#ffb366';
    r.pose_frames.forEach((f, i) => { const x = tlX(f); g.fillRect(x - 1, yB, 2, TL.bottom); g.fillText(String(i + 1), x + 3, yB + 12); });
  }
  if (S.pinsClip === m.name) {
    g.fillStyle = '#7fc0ff';
    S.pins.forEach((f, i) => { const x = tlX(f); g.fillText('📌' + (i + 1), x - 6, yB + 13); });
  }
  // 今のフレーム
  const x = tlX(idxToSrc(m, S.t));
  g.fillStyle = '#ff4d4d'; g.fillRect(x - 1, 0, 2, H);
}
let tlDrag = null;
tl.addEventListener('mousedown', (e) => {
  document.activeElement?.blur?.();
  if (!S.cur) return;
  const rc = tl.getBoundingClientRect(), x = e.clientX - rc.left, y = e.clientY - rc.top;
  const yB = tl.clientHeight - TL.bottom;
  if (e.shiftKey || y >= yB) {
    tlDrag = { mode: 'range', f0: snap(tlF(x)) };
    S.range = null;
  } else {
    const hit = y > TL.ruler && tagHits.find((h) => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1);
    if (hit) {
      setRange([hit.t.start, hit.t.end]);
      setPlaying(false); setT(srcToIdx(S.cur, hit.t.start));
      return;
    }
    tlDrag = { mode: 'scrub' };
    setPlaying(false);
    setT(srcToIdx(S.cur, tlF(x)));
  }
});
window.addEventListener('mousemove', (e) => {
  if (!tlDrag || !S.cur) return;
  const x = e.clientX - tl.getBoundingClientRect().left;
  if (tlDrag.mode === 'scrub') setT(srcToIdx(S.cur, tlF(x)));
  else {
    const f = snap(tlF(x));
    S.range = f === tlDrag.f0 ? null : [Math.min(f, tlDrag.f0), Math.max(f, tlDrag.f0)];
    setT(srcToIdx(S.cur, f));
    onRangeChanged(false);
  }
});
window.addEventListener('mouseup', () => { if (tlDrag?.mode === 'range') onRangeChanged(true); tlDrag = null; });
function snap(f) {
  const m = S.cur;
  return m.src[Math.round(srcToIdx(m, f))];
}

function setRange(rg) {
  if (rg) rg = [Math.min(rg[0], rg[1]), Math.max(rg[0], rg[1])];
  S.range = rg && rg[1] > rg[0] ? rg : null;
  onRangeChanged(true);
}
function onRangeChanged(final) {
  if (S.cur && actors.main) {
    actors.main.setHighlight(S.range ? srcToIdx(S.cur, S.range[0]) : 0, S.range ? srcToIdx(S.cur, S.range[1]) : -1);
    applyFrame();
  }
  $('rangeStart').value = S.range ? fmtF(S.range[0]) : '';
  $('rangeEnd').value = S.range ? fmtF(S.range[1]) : '';
  if (final) renderQueryDesc();
  drawTimeline();
}

function updateFrameUI() {
  if (!S.cur) return;
  const f = curFrame();
  if (document.activeElement !== $('frameInput')) $('frameInput').value = fmtF(f);
  $('frameInfo').textContent = `${Math.round(S.t) + 1}/${S.cur.T}  ${(S.t / S.cur.fps).toFixed(2)}s`;
  drawTimeline();
}

// ---------------------------------------------------------------------------
//  クリップを開く・比較
// ---------------------------------------------------------------------------
async function openClip(name, opts = {}) {
  const m = await getMotion(name);
  const keepPins = S.pinsClip === name;
  S.compare = null; S.selResult = opts.keepResult ? S.selResult : -1;
  clearActors();
  S.cur = m;
  actors.main = new Actor(m, 'single');
  S.range = opts.range || null;
  if (!keepPins) { S.pins = []; S.pinsClip = name; }
  S.t = opts.frame != null ? srcToIdx(m, opts.frame) : (S.range ? srcToIdx(m, S.range[0]) : 0);
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.add('hidden');
  $('vpTitle').innerHTML = esc(name);
  layoutActors(); frameActors(true);
  onRangeChanged(true);
  renderClipList(); renderPins(); renderResults();
  await loadTags();
  renderInfo();
}

async function openResult(i) {
  const r = S.results[i], q = S.query;
  if (!r || !q) return;
  const [rm, qm] = await Promise.all([getMotion(r.clip), getMotion(q.clip)]);
  clearActors();
  S.selResult = i;
  S.cur = rm;
  S.range = [r.start, r.end];
  let anchors;
  if (q.mode === 'poses' && r.pose_frames) anchors = r.pose_frames.map((f, k) => [f, q.pins[k]]);
  else anchors = [[r.start, q.start], [r.end, q.end]];
  S.compare = { qm, anchors };
  if (S.pinsClip !== rm.name) { S.pins = []; S.pinsClip = rm.name; }
  actors.q = new Actor(qm, 'q');
  actors.main = new Actor(rm, 'r');
  S.t = srcToIdx(rm, r.start);
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.remove('hidden');
  $('vpTitle').innerHTML = `<span class="q">クエリ: ${esc(q.clip)} ${fmtF(q.start)}〜${fmtF(q.end)}</span><br>` +
    `<span class="r">結果 ${i + 1}: ${esc(r.clip)} ${fmtF(r.start)}〜${fmtF(r.end)}${r.mirrored ? '（左右反転）' : ''}</span>`;
  layoutActors(); frameActors(true);
  onRangeChanged(true);
  renderClipList(); renderResults(); renderPins();
  setPlaying(true);
  await loadTags();
  renderInfo();
}

// ---------------------------------------------------------------------------
//  左: クリップ一覧
// ---------------------------------------------------------------------------
async function refreshState() {
  S.state = await api('state');
  S.clipsByName = new Map(S.state.clips.map((c) => [c.name, c]));
  $('indexPath').textContent = S.state.index_dir || 'インデックス未選択';
  $('indexPath').title = S.state.index_dir || '';
  const tagSel = $('filterTag'), skSel = $('filterSkel');
  const tv = tagSel.value, sv = skSel.value;
  const used = new Set();
  S.state.clips.forEach((c) => [...c.user_tags, ...c.auto_tags].forEach((t) => used.add(t)));
  tagSel.innerHTML = '<option value="">タグ: すべて</option><option value="__none">人のタグなし</option><option value="__sug">提案あり</option>' +
    [...used].sort().map((t) => `<option>${esc(t)}</option>`).join('');
  tagSel.value = tv;
  const sigs = new Map();
  S.state.clips.forEach((c) => { const s = sigs.get(c.signature) || { n: 0, ex: c, j: c.joints }; s.n++; sigs.set(c.signature, s); });
  skSel.innerHTML = '<option value="">骨格: すべて</option>' + [...sigs.entries()].sort((a, b) => b[1].n - a[1].n)
    .map(([s, v]) => `<option value="${esc(s)}">● 骨 ${v.j} 本・${v.n} 本（例: ${esc(v.ex.name.split('/').pop())}）</option>`).join('');
  skSel.value = sv;
  const opts = new Set([...S.state.tag_names]);
  S.state.tag_presets.forEach((g) => g.tags.forEach((t) => opts.add(t.tag)));
  $('tagOptions').innerHTML = [...opts].sort().map((t) => `<option value="${esc(t)}">`).join('');
  renderPresets();
  renderClipList();
  renderJob(S.state.job);
}
function renderClipList() {
  if (!S.state) return;
  const ft = $('filterText').value.trim().toLowerCase();
  const tag = $('filterTag').value, sk = $('filterSkel').value;
  const words = ft.split(/\s+/).filter(Boolean);
  const list = S.state.clips.filter((c) => {
    if (words.length && !words.every((w) => c.name.toLowerCase().includes(w))) return false;
    if (sk && c.signature !== sk) return false;
    if (tag === '__none') return !c.user_tags.length;
    if (tag === '__sug') return c.suggested > 0;
    if (tag && !c.user_tags.includes(tag) && !c.auto_tags.includes(tag)) return false;
    return true;
  });
  $('clipCount').textContent = `${list.length} / ${S.state.clips.length} 本`;
  const qn = S.query?.clip;
  const LIMIT = 3000;
  $('clipList').innerHTML = list.slice(0, LIMIT).map((c) => {
    const chips = [
      c.external ? '<span class="chip ext">外部</span>' : '',
      ...c.user_tags.map((t) => `<span class="chip user">${esc(t)}</span>`),
      ...c.auto_tags.slice(0, 4).map((t) => `<span class="chip auto">${esc(t)}</span>`),
      c.suggested ? `<span class="chip sug">提案 ${c.suggested}</span>` : '',
    ].join('');
    return `<li data-name="${esc(c.name)}" class="${S.cur?.name === c.name ? 'sel' : ''} ${qn === c.name ? 'query' : ''}" title="${esc(c.file || '')}">
      <div class="name">${esc(c.name)}</div>
      <div class="meta"><span class="dot" style="background:${sigColor(c.signature)}" title="骨格 ${esc(c.signature)}"></span>${fmtSec(c.duration)} ・ ${c.frames}f ${chips}</div></li>`;
  }).join('') + (list.length > LIMIT ? `<li class="muted">ほか ${list.length - LIMIT} 本（絞り込んでください）</li>` : '');
}
$('clipList').addEventListener('click', (e) => {
  const li = e.target.closest('li[data-name]');
  if (li) guard(() => openClip(li.dataset.name));
});
['filterText', 'filterTag', 'filterSkel'].forEach((id) => $(id).addEventListener('input', renderClipList));

// ---------------------------------------------------------------------------
//  右: 検索
// ---------------------------------------------------------------------------
const mode = () => document.querySelector('input[name=mode]:checked').value;
document.querySelectorAll('input[name=mode]').forEach((r) => r.addEventListener('change', () => { renderQueryDesc(); $('posesBox').classList.toggle('hidden', mode() !== 'poses'); }));
$('posesBox').classList.add('hidden');
function renderWeights() {
  const groups = S.state?.feature_groups || ['移動', '高さ・姿勢', '接地', '手足の速さ'];
  $('weights').innerHTML = groups.map((g) => `<div class="w"><span>${esc(g)}</span><input type="range" min="0" max="3" step="0.1" value="1" data-g="${esc(g)}"><span>1.0</span></div>`).join('') +
    '<div class="row end"><button id="btnResetW">戻す</button></div>';
  $('weights').querySelectorAll('input').forEach((i) => i.addEventListener('input', () => { i.nextElementSibling.textContent = (+i.value).toFixed(1); }));
  $('btnResetW').onclick = () => $('weights').querySelectorAll('input').forEach((i) => { i.value = 1; i.nextElementSibling.textContent = '1.0'; });
}
function weights() {
  const w = {};
  $('weights').querySelectorAll('input').forEach((i) => { w[i.dataset.g] = +i.value; });
  return w;
}
function renderQueryDesc() {
  const d = $('queryDesc');
  if (!S.cur) { d.textContent = 'クリップを選んで、タイムラインで範囲を選んでください'; return; }
  if (mode() === 'poses') {
    const n = S.pinsClip === S.cur.name ? S.pins.length : 0;
    d.innerHTML = `<span class="q">${esc(S.cur.name)}</span> のポーズ ${n} 個`;
  } else {
    const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
    const sec = (srcToIdx(S.cur, rg[1]) - srcToIdx(S.cur, rg[0])) / S.cur.fps;
    d.innerHTML = `<span class="q">${esc(S.cur.name)}</span> ${fmtF(rg[0])}〜${fmtF(rg[1])}（${fmtSec(sec)}${S.range ? '' : '・全体'}）`;
  }
}
function renderPins() {
  const pins = S.pinsClip === S.cur?.name ? S.pins : [];
  $('pinList').innerHTML = pins.map((f, i) => `<li><span class="n">${i + 1}</span><a href="#" data-go="${f}">フレーム ${fmtF(f)}</a>
    <span class="spacer"></span><button data-up="${i}" title="前へ">↑</button><button data-del="${i}" title="外す">×</button></li>`).join('') ||
    '<li class="muted small">まだありません</li>';
  renderQueryDesc();
  drawTimeline();
}
$('pinList').addEventListener('click', (e) => {
  const t = e.target;
  if (t.dataset.go) { e.preventDefault(); setPlaying(false); setT(srcToIdx(S.cur, +t.dataset.go)); }
  if (t.dataset.del) { S.pins.splice(+t.dataset.del, 1); renderPins(); }
  if (t.dataset.up && +t.dataset.up > 0) { const i = +t.dataset.up; [S.pins[i - 1], S.pins[i]] = [S.pins[i], S.pins[i - 1]]; renderPins(); }
});
function addPin() {
  if (!S.cur) return;
  if (S.pinsClip !== S.cur.name) { S.pins = []; S.pinsClip = S.cur.name; }
  const f = curFrame();
  if (!S.pins.includes(f)) S.pins.push(f);
  document.querySelector('input[name=mode][value=poses]').checked = true;
  $('posesBox').classList.remove('hidden');
  renderPins();
  toast(`ポーズ ${S.pins.length}: フレーム ${fmtF(f)}`, false, 1500);
}

async function runSearch() {
  if (!S.cur) return toast('クリップを選んでください', true);
  if (!S.state?.index_dir) return toast('インデックスを開いてください', true);
  const md = mode();
  const common = { clip: S.cur.name, top: +$('optTop').value || 20, skeleton: $('optSkeleton').value, mirror: $('optSearchMirror').checked, weights: weights() };
  $('btnSearch').disabled = true; $('searchMsg').textContent = '検索中…';
  try {
    let res, q;
    if (md === 'poses') {
      const pins = S.pinsClip === S.cur.name ? S.pins.slice() : [];
      if (!pins.length) throw new Error('ポーズをピン留めしてください（P キー）');
      res = await api('search/poses', { ...common, frames: pins, min_gap: +$('minGap').value, max_gap: +$('maxGap').value, velocity_weight: +$('velW').value });
      q = { clip: S.cur.name, mode: 'poses', pins, start: Math.min(...pins), end: Math.max(...pins) };
    } else {
      const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
      res = await api('search/similar', { ...common, start: rg[0], end: rg[1] });
      q = { clip: S.cur.name, mode: 'similar', start: rg[0], end: rg[1] };
    }
    S.query = q; S.results = res.results; S.selResult = -1;
    $('searchMsg').textContent = `${res.results.length} 件（${res.seconds.toFixed(2)} 秒）`;
    renderResults(); renderClipList();
    showTab('results');
    if (S.results.length) await openResult(0);
  } catch (e) {
    $('searchMsg').textContent = ''; toast(e.message, true, 6000);
  } finally { $('btnSearch').disabled = false; }
}
$('btnSearch').onclick = runSearch;

// ---------------------------------------------------------------------------
//  右: 結果
// ---------------------------------------------------------------------------
function renderResults() {
  $('resultCount').textContent = S.results.length || '';
  const q = S.query;
  if (!q) return;
  $('resultHead').innerHTML = `クエリ: <span style="color:var(--q)">${esc(q.clip)}</span> ` +
    (q.mode === 'poses' ? `ポーズ ${q.pins.map(fmtF).join(', ')}` : `${fmtF(q.start)}〜${fmtF(q.end)}`) +
    `<br>スコアは小さいほど似ています。クリックで並べて再生、ダブルクリックでそのクリップだけを開きます。`;
  const sc = S.results.map((r) => r.score);
  const lo = Math.min(...sc), hi = Math.max(...sc);
  $('resultList').innerHTML = S.results.map((r, i) => {
    const w = hi > lo ? 100 - 85 * (r.score - lo) / (hi - lo) : 100;
    const badges = [r.mirrored ? '<span class="chip">左右反転</span>' : '', r.same_skeleton ? '' : '<span class="chip">別の骨格</span>'].join('');
    const poses = r.pose_frames ? ` ・ ポーズ ${r.pose_frames.map(fmtF).join(', ')}` : '';
    return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
      <div class="top"><span class="rank">${i + 1}</span><span class="name" title="${esc(r.file || '')}">${esc(r.clip)}</span>${badges}</div>
      <div class="sub"><span>${fmtF(r.start)}〜${fmtF(r.end)}</span><span>${fmtSec(r.end_sec - r.start_sec)}</span><span>スコア ${r.score.toFixed(3)}</span><span>${poses}</span></div>
      <div class="bar"><div style="width:${w}%"></div></div></li>`;
  }).join('');
}
$('resultList').addEventListener('click', (e) => { const li = e.target.closest('li[data-i]'); if (li) guard(() => openResult(+li.dataset.i)); });
$('resultList').addEventListener('dblclick', (e) => {
  const li = e.target.closest('li[data-i]'); if (!li) return;
  const r = S.results[+li.dataset.i];
  guard(() => openClip(r.clip, { range: [r.start, r.end], keepResult: true }));
});
$('btnEndCompare').onclick = () => guard(() => openClip(S.cur.name, { range: S.range, frame: curFrame(), keepResult: true }));

// ---------------------------------------------------------------------------
//  右: タグ
// ---------------------------------------------------------------------------
async function loadTags() {
  if (!S.cur || !S.state?.index_dir) { S.tags = { user: [], auto: [], suggested: [] }; renderTags(); return; }
  S.tags = await api('tags?' + qs({ clip: S.cur.name }));
  renderTags();
}
function tagRow(t, src) {
  const sw = { user: 'var(--user)', auto: 'var(--auto)', suggested: 'var(--sug)' }[src];
  const conf = t.confidence != null ? ` ・ 信頼度 ${(t.confidence * 100).toFixed(0)}%` : '';
  const btn = src === 'user' ? `<button data-op="remove" title="このタグを消す">削除</button>`
    : src === 'auto' ? `<button data-op="accept_auto" title="人のタグとして残す">人のタグに</button>`
      : `<button data-op="accept" title="人のタグとして採用">採用</button><button data-op="reject" title="この提案を出さない">却下</button>`;
  return `<div class="tagrow" data-src="${src}" data-tag="${esc(t.tag)}" data-start="${t.start}" data-end="${t.end}">
    <span class="swatch" style="background:${sw}"></span><span class="t">${esc(t.tag)}</span>
    <span class="rng" title="クリックでこの区間を範囲に">${fmtF(t.start)}〜${fmtF(t.end)}${conf}</span>${btn}</div>`;
}
function renderTags() {
  const T = S.tags, box = $('clipTags');
  if (!S.cur) { box.innerHTML = ''; return; }
  if (S.cur.name.startsWith('外部:')) { box.innerHTML = '<div class="muted small">インデックスの外のクリップにはタグを付けられません</div>'; return; }
  const grp = (title, lst, src) => `<div class="grp"><div class="grp-title">${title}（${lst.length}）</div>${lst.map((t) => tagRow(t, src)).join('') || '<div class="muted small">なし</div>'}</div>`;
  box.innerHTML = grp('人のタグ', T.user, 'user') + grp('提案（似た動きから）', T.suggested, 'suggested') + grp('自動タグ（ルール）', T.auto, 'auto');
  drawTimeline();
}
$('clipTags').addEventListener('click', (e) => {
  const row = e.target.closest('.tagrow'); if (!row) return;
  const op = e.target.dataset.op;
  const t = { tag: row.dataset.tag, start: +row.dataset.start, end: +row.dataset.end };
  if (!op) { setRange([t.start, t.end]); setPlaying(false); setT(srcToIdx(S.cur, t.start)); return; }
  guard(async () => {
    S.tags = await api('tags/' + op, { clip: S.cur.name, ...t });
    renderTags(); refreshState();
  });
});
async function addTag(tag) {
  tag = (tag ?? $('tagInput').value).trim();
  if (!S.cur || !tag) return;
  const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
  S.tags = await api('tags/add', { clip: S.cur.name, tag, start: rg[0], end: rg[1] });
  renderTags(); refreshState();
  toast(`「${tag}」を ${fmtF(rg[0])}〜${fmtF(rg[1])} に付けました`, false, 2000);
}
$('btnAddTag').onclick = () => guard(() => addTag());
$('tagInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') guard(() => addTag()); });
function renderPresets() {
  const P = S.state?.tag_presets || [];
  if (!P.length) { $('presetBox').classList.add('hidden'); return; }
  $('presetBox').classList.remove('hidden');
  $('presets').innerHTML = P.map((g) => `<div class="pg"><div class="pg-title">${esc(g.group)}</div>${g.tags.map((t) =>
    `<span class="chip ${t.parent ? 'child' : ''}" data-tag="${esc(t.tag)}" title="${esc(t.label)}${t.parent ? '（' + esc(t.parent) + '）' : ''}">${esc(t.tag)}${t.label ? ' ' + esc(t.label) : ''}</span>`).join('')}</div>`).join('');
}
$('presets').addEventListener('click', (e) => { const c = e.target.closest('[data-tag]'); if (c) { $('tagInput').value = c.dataset.tag; $('tagInput').focus(); } });
$('btnAutoTags').onclick = () => guard(async () => renderJob(await api('tags/auto', {})));
$('btnSuggest').onclick = () => guard(async () => renderJob(await api('tags/suggest', { min_confidence: +$('minConf').value })));
async function findTag() {
  const tag = $('findTagInput').value.trim(); if (!tag) return;
  const res = await api('find_tag?' + qs({ tag }));
  const lbl = { user: '人', auto: '自動', suggested: '提案' };
  $('findTagList').innerHTML = res.results.map((t) => `<li data-clip="${esc(t.clip)}" data-s="${t.start}" data-e="${t.end}">
    <span class="chip ${t.source === 'user' ? 'user' : t.source === 'auto' ? 'auto' : 'sug'}">${lbl[t.source] || t.source}</span> ${esc(t.clip)} <span class="muted">${fmtF(t.start)}〜${fmtF(t.end)}</span></li>`).join('') ||
    '<li class="muted">見つかりません</li>';
}
$('btnFindTag').onclick = () => guard(findTag);
$('findTagInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') guard(findTag); });
$('findTagList').addEventListener('click', (e) => {
  const li = e.target.closest('li[data-clip]');
  if (li) guard(() => openClip(li.dataset.clip, { range: [+li.dataset.s, +li.dataset.e] }));
});

// ---------------------------------------------------------------------------
//  右: 情報
// ---------------------------------------------------------------------------
function renderInfo() {
  const m = S.cur; if (!m) return;
  const c = S.clipsByName.get(m.name) || {};
  const effs = m.effectors.map((e) => `<span class="chip" style="border-left:3px solid #${(SIDE_COLOR[e.side] ?? 0xffffff).toString(16).padStart(6, '0')}">${esc(e.name)}${e.lower ? '（脚）' : ''}</span>`).join(' ');
  $('infoBody').innerHTML = `<table>
    <tr><td>クリップ</td><td>${esc(m.name)}</td></tr>
    <tr><td>ファイル</td><td>${esc(m.file)}</td></tr>
    <tr><td>テイク</td><td>${esc(m.take)}</td></tr>
    <tr><td>長さ</td><td>${m.T} サンプル（${m.fps} fps）・${fmtSec((m.T - 1) / m.fps)}・元のフレーム ${fmtF(m.src[0])}〜${fmtF(m.src[m.T - 1])}（${m.src_fps} fps）</td></tr>
    <tr><td>骨格</td><td><span class="dot" style="background:${sigColor(c.signature)}"></span> ${esc(c.signature || '')} ・ 骨 ${m.J} 本</td></tr>
    <tr><td>体格 L</td><td>${m.L.toFixed(3)}（ファイルの単位。表示は L でそろえています）</td></tr>
    <tr><td>末端</td><td>${effs}</td></tr>
  </table><pre>${esc(m.describe)}</pre>`;
}

// ---------------------------------------------------------------------------
//  裏の処理（インデックス作成など）
// ---------------------------------------------------------------------------
let jobTimer = 0;
function renderJob(j) {
  const el = $('jobStatus');
  if (!j || (!j.running && !j.kind)) { el.classList.add('hidden'); return; }
  el.classList.remove('hidden');
  const last = j.log[j.log.length - 1] || '';
  el.textContent = j.running ? `⏳ ${j.kind}: ${last}` : (j.error ? `⚠ ${j.kind}: ${j.error}` : `✓ ${j.kind}: ${last}`);
  el.title = j.log.join('\n');
  clearTimeout(jobTimer);
  if (j.running) jobTimer = setTimeout(() => guard(async () => {
    const nj = await api('job');
    renderJob(nj);
    if (!nj.running) {
      await refreshState(); await loadTags();
      toast(nj.error ? `${nj.kind}に失敗しました: ${nj.error}` : `${nj.kind}が終わりました`, !!nj.error);
    }
  }), 700);
}

// ---------------------------------------------------------------------------
//  フォルダ・ファイルを選ぶ画面
// ---------------------------------------------------------------------------
const D = { mode: null, path: '', sel: null, resolve: null };
async function browse(path) {
  const r = await api('ls?' + qs({ path: path || '' }));
  D.path = r.path; D.sel = null; D.parent = r.parent;
  $('dlgPath').value = r.path;
  const items = [...r.drives.map((d) => `<li data-dir="${esc(d)}">💽 ${esc(d)}</li>`),
    ...r.dirs.map((d) => `<li data-dir="${esc(d)}">📁 ${esc(d)}</li>`),
    ...(D.mode === 'fbx' ? r.files.map((f) => `<li data-file="${esc(f)}">🎞 ${esc(f)}</li>`) : r.files.length ? [`<li class="muted">FBX ${r.files.length} 個</li>`] : [])];
  $('dlgList').innerHTML = items.join('') || '<li class="muted">（空）</li>';
  $('dlgMsg').textContent = r.is_index ? 'このフォルダはインデックスです（index.json あり）' : '';
  if (D.mode === 'build') $('bFolder').value = r.path;
}
const sep = () => (D.path.includes('\\') ? '\\' : '/');
function join(a, b) { return /[\\/]$/.test(a) ? a + b : a + sep() + b; }
function openDialog(mode) {
  D.mode = mode;
  const st = S.state || {};
  const titles = { index: 'インデックスを開く（index.json のあるフォルダを選んで OK）', build: 'インデックスを作る・更新する', fbx: 'FBX を開く（インデックスには入れずに表示・クエリに使う）' };
  $('dlgTitle').textContent = titles[mode];
  $('dlgExtra').innerHTML = mode === 'build' ? `
    <div class="row"><label>FBX のフォルダ <input id="bFolder" class="grow"></label></div>
    <div class="row"><label>インデックスの保存先 <input id="bIndex" class="grow" value="${esc(st.index_dir || '')}"></label></div>
    <div class="row"><label title="変更のないファイルも作り直す"><input type="checkbox" id="bForce">すべて作り直す</label>
      <span class="muted small">下の一覧で FBX のフォルダを選びます（サブフォルダも含めて読みます）</span></div>` : '';
  const recent = mode === 'build' ? st.recent_folders : st.recent_indexes;
  $('dlgRecent').innerHTML = (recent || []).map((p) => `<span class="chip" data-p="${esc(p)}" title="${esc(p)}">${esc(p)}</span>`).join('');
  $('dlg').classList.remove('hidden');
  const start = mode === 'build' ? (recent?.[0] || '') : mode === 'index' ? (st.index_dir || recent?.[0] || '') : (st.recent_folders?.[0] || '');
  guard(() => browse(start));
}
$('dlgList').addEventListener('click', (e) => {
  const li = e.target.closest('li'); if (!li) return;
  if (li.dataset.dir) guard(() => browse(/^[A-Z]:\\$/.test(li.dataset.dir) ? li.dataset.dir : join(D.path, li.dataset.dir)));
  if (li.dataset.file) { $('dlgList').querySelectorAll('li').forEach((x) => x.classList.remove('sel')); li.classList.add('sel'); D.sel = join(D.path, li.dataset.file); }
});
$('dlgList').addEventListener('dblclick', (e) => { const li = e.target.closest('li[data-file]'); if (li) $('dlgOk').click(); });
$('dlgRecent').addEventListener('click', (e) => { const c = e.target.closest('[data-p]'); if (c) guard(() => browse(c.dataset.p)); });
$('dlgUp').onclick = () => D.parent && guard(() => browse(D.parent));
$('dlgGo').onclick = () => guard(() => browse($('dlgPath').value));
$('dlgPath').addEventListener('keydown', (e) => { if (e.key === 'Enter') guard(() => browse($('dlgPath').value)); });
$('dlgCancel').onclick = () => $('dlg').classList.add('hidden');
$('dlgOk').onclick = () => guard(async () => {
  if (D.mode === 'index') {
    S.state = await api('open', { index_dir: D.path });
    S.motions.clear(); S.results = []; S.query = null;
    clearActors(); S.cur = null; $('vpEmpty').classList.remove('hidden'); $('vpTitle').textContent = '';
    await refreshState(); renderResults(); drawTimeline();
    toast(`インデックスを開きました（${S.state.clips.length} 本）`);
  } else if (D.mode === 'build') {
    const folder = $('bFolder').value.trim(), idx = $('bIndex').value.trim() || join(folder, '_motion_index');
    renderJob(await api('build', { folder, index_dir: idx, force: $('bForce').checked }));
  } else {
    if (!D.sel) throw new Error('FBX を選んでください');
    const r = await api('load_fbx', { path: D.sel });
    S.motions.delete(r.name);
    await refreshState();
    await openClip(r.name);
  }
  $('dlg').classList.add('hidden');
});
$('btnOpenIndex').onclick = () => openDialog('index');
$('btnBuild').onclick = () => openDialog('build');
$('btnOpenFbx').onclick = () => openDialog('fbx');

// ---------------------------------------------------------------------------
//  そのほかの操作
// ---------------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll('.tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + name));
}
document.querySelectorAll('.tabs button').forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
$('btnPlay').onclick = () => setPlaying(!S.playing);
$('btnPrev').onclick = () => step(-1);
$('btnNext').onclick = () => step(1);
$('btnFirst').onclick = () => { setPlaying(false); setT(S.range ? srcToIdx(S.cur, S.range[0]) : 0); };
$('btnLast').onclick = () => { setPlaying(false); setT(S.range ? srcToIdx(S.cur, S.range[1]) : S.cur.T - 1); };
$('frameInput').addEventListener('change', () => { setPlaying(false); setT(srcToIdx(S.cur, +$('frameInput').value)); });
$('rangeStart').addEventListener('change', () => S.cur && setRange([+$('rangeStart').value, $('rangeEnd').value === '' ? S.cur.src[S.cur.T - 1] : +$('rangeEnd').value]));
$('rangeEnd').addEventListener('change', () => S.cur && setRange([$('rangeStart').value === '' ? S.cur.src[0] : +$('rangeStart').value, +$('rangeEnd').value]));
$('btnClearRange').onclick = () => setRange(null);
$('btnPin').onclick = addPin;
['optAlign', 'optMirror'].forEach((id) => $(id).addEventListener('change', () => { layoutActors(); frameActors(false); }));
['optTrail', 'optContacts'].forEach((id) => $(id).addEventListener('change', applyFrame));
$('btnHelp').onclick = () => $('help').classList.remove('hidden');
$('helpClose').onclick = () => $('help').classList.add('hidden');

window.addEventListener('keydown', (e) => {
  const tag = e.target.tagName;
  if (e.key === 'F1') { e.preventDefault(); $('help').classList.remove('hidden'); return; }
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runSearch(); return; }
  if (tag === 'INPUT' && e.target.type !== 'checkbox' && e.target.type !== 'radio' || tag === 'SELECT' || tag === 'TEXTAREA') return;
  if (e.key === 'Escape') {
    if (!$('dlg').classList.contains('hidden')) $('dlg').classList.add('hidden');
    else if (!$('help').classList.contains('hidden')) $('help').classList.add('hidden');
    else setRange(null);
    return;
  }
  if (!S.cur) return;
  const k = e.key.toLowerCase();
  if (e.key === ' ') { e.preventDefault(); setPlaying(!S.playing); }
  else if (e.key === 'ArrowLeft') { e.preventDefault(); step(-1); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); step(1); }
  else if (e.key === 'Home') $('btnFirst').click();
  else if (e.key === 'End') $('btnLast').click();
  else if (k === 'f') frameActors(true);
  else if (k === 'i') setRange([curFrame(), S.range ? S.range[1] : S.cur.src[S.cur.T - 1]]);
  else if (k === 'o') setRange([S.range ? S.range[0] : S.cur.src[0], curFrame()]);
  else if (k === 'p') addPin();
});

// ---------------------------------------------------------------------------
//  起動
// ---------------------------------------------------------------------------
updateCamera();
guard(async () => {
  await refreshState();
  renderWeights();
  renderPins();
  if (!S.state.index_dir) toast('［インデックスを開く…］か［作成・更新…］から始めてください', false, 6000);
});
requestAnimationFrame(tick);
window.__msv = { S, api, openClip, openResult, runSearch, setRange, addPin };   // 動作確認用
