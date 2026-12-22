// Kinedex のビューア（画面側）。server.py の API を呼び、three.js で骨を表示する。
import * as THREE from './vendor/three.module.min.js';

const $ = (id) => document.getElementById(id);
const UI_PAGE = Math.random().toString(36).slice(2, 12);     // このページの番号（エージェントとの連動。docs/api.md）
// 専用ウィンドウ（PySide6 の Qt WebEngine）では、ツール名はタイトルバーに出るので上のバーには出さない
if (/QtWebEngine/.test(navigator.userAgent)) document.documentElement.classList.add('app');
const SIDE_COLOR = { L: 0x4aa3ff, R: 0xff5a5a, C: 0xffd24a };
const ACTOR_COLOR = { single: 0xd8d8d8, q: 0x7fc0ff, r: 0xffb366 };
const SCORE_TIP = '上ほど似ています。バーは、この結果の中で一番似ているものを満たんにした長さです（ほかの検索の結果とは比べられません）';

// ---------------------------------------------------------------------------
//  API
// ---------------------------------------------------------------------------
async function api(route, body) {
  // X-Kinedex-Page: 自分で変えたものの知らせ（ui/poll の refresh）を、自分では無視するため
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Kinedex-Page': UI_PAGE }, body: JSON.stringify(body) };
  const b = busyStart(busyLabel(route, body));
  try {
    const res = await fetch('/api/' + route, opt);
    const js = await res.json().catch(() => ({ error: 'サーバーの応答が読めません' }));
    if (!res.ok || js.error) throw new Error(js.error || res.statusText);
    return js;
  } finally { busyEnd(b); }
}
// 待ち時間のかかる呼び出しのあいだ、上のバーに「何をしているか」と動くバーを出す（すぐ終わるものは出さない）
function busyLabel(route, body) {
  const r = route.split('?')[0];
  if (r.startsWith('search/')) return '検索しています';
  if (r === 'load_fbx' || r === 'upload_fbx') return 'FBX を読んでいます';
  if (r === 'map') return '分布マップを並べています';
  if (r === 'map/refit') return '分布マップの軸を作り直しています';
  if (r === 'map/outliers') return '離れ具合を計算しています';
  if (r === 'map/group' && body?.search) return '選んだ群に近いクリップを探しています';
  if (r === 'open' || r.startsWith('workspace/')) return 'インデックスを読んでいます';
  if (r === 'motion') return 'クリップを読んでいます';
  if (r === 'tags/bulk') return 'タグを保存しています';
  return null;
}
const BUSY = new Map();
let busySeq = 0, busyTimer = 0;
function busyStart(label) {
  if (!label) return 0;
  const id = ++busySeq;
  BUSY.set(id, { label, t: performance.now() });
  clearTimeout(busyTimer); busyTimer = setTimeout(renderBusy, 260);
  return id;
}
function busyEnd(id) { if (id && BUSY.delete(id)) renderBusy(); }
function renderBusy() {
  const el = document.getElementById('busy'); if (!el) return;
  const now = performance.now(), live = [...BUSY.values()].filter((b) => now - b.t >= 250);
  el.classList.toggle('hidden', !live.length);
  if (live.length) el.querySelector('.txt').textContent = live[live.length - 1].label + '…';
  if (BUSY.size && live.length < BUSY.size) { clearTimeout(busyTimer); busyTimer = setTimeout(renderBusy, 120); }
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
const icon = (n) => `<svg class="i"><use href="#i-${n}"/></svg>`;
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtF = (f) => (Math.abs(f - Math.round(f)) < 1e-3 ? String(Math.round(f)) : f.toFixed(1));
const fmtSec = (s) => s.toFixed(s < 10 ? 2 : 1) + ' 秒';
const fmtFr = (a, b) => `${fmtF(a)}–${fmtF(b)} f`;          // フレームの区間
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
  compare: null,          // {qm, anchors: [[結果のフレーム, クエリのフレーム]...]} / {traj: true}
  view: 'clip',           // ビューポートに出しているもの: 'clip'（クリップ）/ 'doll'（人形）
  doll: null,             // 人形 {joints, parents, rest, pos, role, effectors, hub, L, ...}
  dollPoses: [],          // 人形で作ったポーズ（Float32Array の並び）
  dollPoseSel: -1,
  dollUndo: [],
  traj: { points: [] },   // 描いた軌跡（ビューアの座標）
  drawMode: false,
  statCache: null,
  joined: null,           // つないだプレビュー {seam: つなぎ目（元の最後のフレーム）, blend: [開始, 終了]}
  base: null,             // 最後に 1 本だけで開いたクリップの名前（比較・つないだプレビューをやめたときに戻る先）
  origin: null,           // 検索の起点 {clip, range, frame} / {chain: true}。結果を開いても変わらない（ライブラリから開く・◎・ここから探すで変わる）
  originLive: false,      // ビューポートに起点のクリップそのものを出している（範囲・今のフレームを起点に写す）
  nav: { list: [], pos: -1 },  // 操作の履歴（‹ › で行き来する）。結果の一覧を出す・結果を選ぶたびに足す {q, results, sel, shelf, at}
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
let motionGen = 0;           // インデックスを開き直す・作り直すと増やす（前のインデックスの読み込みを覚えないように）
async function getMotion(name) {
  if (S.motions.has(name)) return S.motions.get(name);
  const g = motionGen, m = decodeMotion(await api('motion?' + qs({ clip: name })));
  if (g === motionGen) S.motions.set(name, m);
  return m;
}
function forgetMotions() { motionGen++; S.motions.clear(); PV.clear(); }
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
scene.background = new THREE.Color(0x262b31);
const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 500);
scene.add(new THREE.HemisphereLight(0xffffff, 0x444444, 2.2));
const dl = new THREE.DirectionalLight(0xffffff, 1.2); dl.position.set(3, 6, 4); scene.add(dl);
const grid = new THREE.GridHelper(40, 80, 0x4a525c, 0x343a42); scene.add(grid);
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
  if (dollMouseDown(e)) { document.activeElement?.blur?.(); e.preventDefault(); return; }
  const mode = e.button === 0 ? 'rot' : e.button === 1 ? 'pan' : 'zoom';
  drag = { mode, x: e.clientX, y: e.clientY };
  document.activeElement?.blur?.();
  e.preventDefault();
});
window.addEventListener('mouseup', () => { drag = null; dollMouseUp(); });
window.addEventListener('mousemove', (e) => {
  if (dollMouseMove(e)) return;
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
    this.trail.visible = $('optTrail').checked && !this.noTrail;
    this.trailHi.visible = $('optTrail').checked && !!this.hiOn && !this.noTrail;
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
  for (const a of S.joined?.actors || []) if (a !== actors.main) a.dispose();
  S.joined = null;
}
// つないだプレビューで今見えている区間の動き（ほかは actors.main と actors.q）
function liveActors() {
  if (S.joined) return [S.joined.actors.find((a, k) => S.t < S.joined.layers[k].end + 0.5) || actors.main];
  return [actors.main, actors.q].filter(Boolean);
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
  } else if (S.compare?.traj) {
    const r = S.results[S.selResult];
    actors.main.place(0, false, 0, r?.mirrored && $('optMirror').checked);
    addTrajOverlay(actors.main, r);
  } else {
    actors.main.place(0, false, 0, false);
    for (const a of S.joined?.actors || []) a.place(0, false, 0, false);
  }
  const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
  actors.main.setHighlight(srcToIdx(S.cur, rg[0]), S.range ? srcToIdx(S.cur, rg[1]) : -1);
  applyFrame();
}

function applyFrame() {
  if (!actors.main) return;
  actors.main.setFrame(S.t);
  if (S.joined) {          // つないだプレビュー: 区間ごとの動きを、その区間のあいだだけ見せる（青と橙が交互）
    const live = liveActors()[0];
    for (const a of S.joined.actors) { if (a !== actors.main) a.setFrame(S.t); a.outer.visible = a === live; }
  }
  if (S.compare && actors.q) actors.q.setFrame(srcToIdx(S.compare.qm, mapToQuery(idxToSrc(S.cur, S.t))));
  updateFrameUI();
}

function frameActors(immediate = true) {
  const list = liveActors();
  if (!list.length) return;
  const box = new THREE.Box3();
  for (const a of list) for (let j = 0; j < a.m.J; j++) box.expandByPoint(a.worldOf(j));
  const c = box.getCenter(new THREE.Vector3()), size = box.getSize(new THREE.Vector3());
  cam.target.copy(c);
  if (immediate) cam.dist = Math.max(2.5, Math.max(size.x, size.y, size.z) * 1.8);
  updateCamera();
}

// クリップ・結果を開いたときのカメラ。最初の 1 回だけ全体が入るように合わせ、あとは今のカメラを保つ
// （固定カメラなら向き・距離・注視点をそのまま。体に追従しているなら注視点だけ合わせる）。F でいつでも合わせ直せる
let camFramed = false;
function frameOnOpen() {
  if (!camFramed) { frameActors(true); camFramed = true; return; }
  if ($('optFollow').checked) frameActors(false);
}

function followCamera() {
  if (!$('optFollow').checked || S.view === 'doll') return;
  const list = liveActors();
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
    if (pq) items.push(`<div class="lbl q" style="left:${pq[0]}px;top:${pq[1]}px">${S.query?.motion ? '人形' : 'クエリ'}</div>`);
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
  $('btnPlay').innerHTML = icon(S.playing ? 'pause' : 'play');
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
let tagHits = [], seqHits = [];
// 接続のプレビューで、タイムラインにシーケンサのように並べるクリップの帯（無ければ null）。
// [{clip, side: 'q'|'r', a, b, s0, s1, k}]: a・b はタイムラインのフレーム、s0・s1 はその間に使う元のクリップのフレーム
function seqBlocks() {
  if (S.joined) {
    const n = S.joined.layers.length;
    return S.joined.layers.map((L, k) => ({ clip: L.orig.name, side: (n - 1 - k) % 2 ? 'q' : 'r', k, a: L.start, b: L.end,
      s0: L.orig.src[L.from], s1: L.orig.src[Math.min(L.orig.T - 1, L.from + L.end - L.start)] }));
  }
  // 末端が対応しない候補（並べて再生）: 起点はタイムライン全体で並べて動く（つなぐ点に合わせて写したフレーム。端で止まる）、
  // 候補はつなぐ点から（prev ならつなぐ点まで）
  const r = S.compare?.qm && S.query?.mode === 'transition' ? S.results[S.selResult] : null;
  if (!r) return null;
  const qm = S.compare.qm, m = S.cur, f0 = m.src[0], f1 = m.src[m.T - 1], nxt = S.query.direction === 'next';
  const toQ = (f) => Math.max(qm.src[0], Math.min(qm.src[qm.T - 1], mapToQuery(f)));
  const qb = { clip: qm.name, side: 'q', a: f0, b: f1, s0: toQ(f0), s1: toQ(f1) };
  const rb = { clip: m.name, side: 'r', a: nxt ? r.src_frame : f0, b: nxt ? f1 : r.src_frame };
  Object.assign(rb, { s0: rb.a, s1: rb.b });
  return nxt ? [{ ...qb, k: 0 }, { ...rb, k: 1 }] : [{ ...rb, k: 0 }, { ...qb, k: 1 }];
}
// タイムラインのフレーム t で見えている帯と、その元のクリップのフレーム
function seqAt(t) {
  const L = S.joined?.layers.find((x) => t < x.end + 0.5) || S.joined?.layers.at(-1);
  return L ? { clip: L.orig.name, f: L.orig.src[Math.max(0, Math.min(L.orig.T - 1, L.from + Math.round(t) - L.start))] } : null;
}
const cssVar = (k) => getComputedStyle(document.documentElement).getPropertyValue(k).trim();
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
function drawTlMini() {
  const m = S.cur;
  if (!m || !LY.timeline.collapsed) return;
  const f0 = m.src[0], f1 = m.src[m.T - 1], pct = (f) => ((f - f0) / Math.max(f1 - f0, 1e-9) * 100) + '%';
  const rg = $('tlMini').querySelector('.rng'), hd = $('tlMini').querySelector('.head');
  rg.style.display = S.range ? '' : 'none';
  if (S.range) { rg.style.left = pct(S.range[0]); rg.style.width = `calc(${pct(S.range[1])} - ${pct(S.range[0])})`; }
  hd.style.left = pct(curFrame());
}
function drawTimeline() {
  drawTlMini();
  if (LY.timeline.collapsed) return;
  const dpr = window.devicePixelRatio || 1;
  const W = tl.clientWidth, H = tl.clientHeight;
  if (tl.width !== W * dpr || tl.height !== H * dpr) { tl.width = W * dpr; tl.height = H * dpr; }
  const g = tl.getContext('2d');
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  g.fillStyle = '#1c2025'; g.fillRect(0, 0, W, H);
  if (S.view === 'doll') {
    g.fillStyle = '#888'; g.font = '12px sans-serif'; g.textAlign = 'left';
    g.fillStyle = '#646d78'; g.fillText('人形を編集中', TL.pad, 30);
    return;
  }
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
  // つないだプレビューのブレンドの区間とつなぎ目
  for (const [a, b] of S.joined?.bands || []) {
    const xa = tlX(a), xb = Math.max(tlX(b), xa + 2);
    g.fillStyle = 'rgba(255,154,60,0.16)'; g.fillRect(xa, 0, xb - xa, H);
    g.fillStyle = 'rgba(255,154,60,0.7)'; g.fillRect(xa, yB, xb - xa, TL.bottom);
  }
  g.fillStyle = 'rgba(255,255,255,0.04)'; g.fillRect(0, yB, W, TL.bottom);
  g.fillStyle = '#888'; g.font = '10px sans-serif'; g.textAlign = 'left';
  if (!S.range && !S.joined) { g.fillStyle = '#646d78'; g.fillText('ドラッグで範囲', TL.pad + 4, yB + 12); }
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
  // 接続のプレビュー: クリップごとの帯を 2 段に交互に並べる（シーケンサのように。色はビューポートの青と橙）
  tagHits = []; seqHits = [];
  const seq = seqBlocks();
  if (seq) {
    const top = TL.ruler + 3, th = Math.max(10, Math.min(24, (yB - top - 4) / 2));
    const col = { q: cssVar('--q') || '#6fb5ff', r: cssVar('--r') || '#ffa851' };
    g.font = '11px sans-serif'; g.textAlign = 'left';
    for (const s of seq) {
      const xa = tlX(s.a), xb = Math.max(tlX(s.b), xa + 3), y = top + (s.k % 2) * (th + 2);
      const live = S.joined ? seqAt(S.t)?.clip === s.clip && S.t >= s.a - 0.5 && S.t <= s.b + 0.5 : true;
      g.fillStyle = col[s.side]; g.globalAlpha = live ? 0.55 : 0.3;
      g.fillRect(xa, y, xb - xa, th);
      g.globalAlpha = 1; g.strokeStyle = col[s.side]; g.strokeRect(xa + 0.5, y + 0.5, xb - xa - 1, th - 1);
      g.save(); g.beginPath(); g.rect(xa + 1, y, xb - xa - 2, th); g.clip();
      g.fillStyle = '#fff';
      const label = `${s.k + 1}. ${clipLabel(s.clip)}`, rng = s.s0 === s.s1 ? `${fmtF(s.s0)} で止まる` : `${fmtF(s.s0)}–${fmtF(s.s1)}`;
      g.fillText(label, xa + 4, y + th / 2 + 4);
      const lw = g.measureText(label).width;
      if (xb - xa > lw + g.measureText(rng).width + 16) { g.fillStyle = 'rgba(255,255,255,0.7)'; g.textAlign = 'right'; g.fillText(rng, xb - 4, y + th / 2 + 4); g.textAlign = 'left'; }
      g.restore();
      seqHits.push({ x0: xa, x1: xb, y0: y, y1: y + th, s });
    }
  }
  // タグの帯
  const rows = [];
  const all = [...S.tags.user.map((t) => ({ ...t, src: 'user' })), ...S.tags.suggested.map((t) => ({ ...t, src: 'suggested' })),
    ...S.tags.auto.map((t) => ({ ...t, src: 'auto' }))];
  const colors = { user: '#49b36b', auto: '#6f6f6f', suggested: '#9168cc' };
  g.textAlign = 'left'; g.font = '10px sans-serif';
  for (const t of seq ? [] : all) {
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
  if (!S.cur || S.view === 'doll') return;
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
// 接続の帯: マウスを乗せると元のクリップと区間を出し、ダブルクリックでそのクリップをその区間で開く
const seqHit = (e) => { const rc = tl.getBoundingClientRect(), x = e.clientX - rc.left, y = e.clientY - rc.top;
  return seqHits.find((h) => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1)?.s; };
tl.addEventListener('mousemove', (e) => {
  const s = !tlDrag && seqHit(e);
  tl.title = s ? `${s.k + 1}. ${s.clip}\n元のフレーム ${fmtF(s.s0)}–${fmtF(s.s1)}\nダブルクリックでこのクリップを開く` : '';
});
tl.addEventListener('dblclick', (e) => {
  const s = seqHit(e);
  if (s) guard(() => openClip(s.clip, { keepResult: true, origin: false, range: [Math.min(s.s0, s.s1), Math.max(s.s0, s.s1)] }));
});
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
  // 起点のクリップそのものを見ているときは、範囲を起点に写す（結果を見ているときは写さない）
  if (S.originLive && S.origin && S.cur?.name === S.origin.clip) S.origin.range = S.range ? [...S.range] : null;
  $('rangeStart').value = S.range ? fmtF(S.range[0]) : '';
  $('rangeEnd').value = S.range ? fmtF(S.range[1]) : '';
  if (final) renderQueryDesc();
  drawTimeline();
}

function updateFrameUI() {
  if (!S.cur) return;
  const f = curFrame();
  if (document.activeElement !== $('frameInput')) $('frameInput').value = fmtF(f);
  if (S.originLive && S.origin && S.cur?.name === S.origin.clip && S.origin.frame !== f) {
    S.origin.frame = f;
    if (mode() === 'transition' && $('transAtCur').checked) renderQueryDesc();
  }
  const sa = S.joined ? seqAt(S.t) : null;
  $('frameInfo').textContent = `${Math.round(S.t) + 1}/${S.cur.T}  ${(S.t / S.cur.fps).toFixed(2)}s` + (sa ? `  ${clipLabel(sa.clip)} ${fmtF(sa.f)}` : '');
  drawTimeline();
}

// ---------------------------------------------------------------------------
//  クリップを開く・比較
// ---------------------------------------------------------------------------
// opts.origin: 起点にするか（省略時は、検索の結果ではなくライブラリ・一覧から開いたときだけ起点にする）
// ビューポートに出すものを変える操作の番号。読み込みを待つあいだにほかの操作（別の結果・モードの切り替え・人形・
// インデックスの開き直し）があったら、待っていた古い操作は何もせずにやめる（後から古いものが出て、画面に残らないように）
let viewSeq = 0;
const viewTicket = () => ++viewSeq;
async function viewLoad(t, p) {
  try { const v = await p; if (t !== viewSeq) throw VIEW_STALE; return v; } catch (e) { throw t !== viewSeq ? VIEW_STALE : e; }
}
const VIEW_STALE = new Error('（古い操作）');
async function openClip(name, opts = {}) {
  const t = viewTicket();
  let m;
  try { m = await viewLoad(t, getMotion(name)); } catch (e) { if (e === VIEW_STALE) return; throw e; }
  if (!opts.keepOverlay) closeOverlays();
  S.base = name;
  S.compare = null; S.selResult = opts.keepResult ? S.selResult : -1;
  leaveDoll();
  clearActors();
  S.cur = m;
  actors.main = new Actor(m, 'single');
  S.range = opts.range || null;
  const toOrigin = opts.origin ?? (!opts.keepResult || !isSearchQuery(S.query));
  if (toOrigin) setOrigin({ clip: name, range: S.range });
  S.originLive = S.origin?.clip === name && !S.origin.chain && (toOrigin || sameRange(S.origin.range, S.range));
  S.t = opts.frame != null ? srcToIdx(m, opts.frame) : (S.range ? srcToIdx(m, S.range[0]) : 0);
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.add('hidden');
  $('vpTitle').innerHTML = S.originLive ? `<span class="q">${esc(name)}</span>` : esc(name);
  $('vpTitle').title = '';
  layoutActors(); frameOnOpen();
  onRangeChanged(true);
  renderClipList(); renderPins(); renderResults();
  await loadTags();
  renderInfo();
}

// ビューポートの上に重ねる画面（提案の確認・分布マップ）は 1 つだけ出す。keep 以外を閉じる
// （結果のタイルは右、骨格の一覧は左のパネルに出すので、ビューポートを覆わない）
function closeOverlays(keep = null) {
  if (keep !== 'map' && MP.open) showMap(false);
  if (keep !== 'review' && !$('review').classList.contains('hidden')) closeReview();
}
// 結果のタイルを出す・隠す（右のパネルの中で、一覧の代わりに並べる）
function setTiles(on) {
  $('optTiles').checked = on;
  if (on) showTab('results');
  renderTiles();
}
// 何も開いていない状態に戻す
function clearViewport() {
  viewTicket();
  setPlaying(false);
  leaveDoll(); clearActors();
  S.cur = null; S.compare = null; S.range = null; S.selResult = -1; S.originLive = false;
  $('vpEmpty').classList.remove('hidden'); $('vpTitle').textContent = ''; $('vpTitle').title = '';
  $('btnEndCompare').classList.add('hidden');
  $('frameInfo').textContent = ''; $('frameInput').value = '';
  cam.target.set(0, 0.8, 0); Object.assign(cam, { dist: 5, yaw: 0.6, pitch: 0.25 }); updateCamera(); camFramed = false;
  onRangeChanged(true);
  S.tags = { user: [], auto: [], suggested: [] };
  renderTags(); renderInfo(); renderPins(); renderClipList();
}
// 比較・つないだプレビューをやめて、最後に 1 本で開いたクリップ（無ければ何も無い状態）に戻る
// 比較・つないだプレビューからは、その検索の起点のクリップに戻る（つないだプレビューの先頭と同じ）。無ければ最後に開いたクリップ
async function backToBase(opts = {}) {
  const has = (n) => n && (S.motions.has(n) || S.clipsByName.has(n));
  const from = (S.compare || S.joined) && S.origin && !S.origin.chain ? S.origin.clip : null;
  const name = has(from) ? from : S.base;
  if (has(name)) {
    try { return await openClip(name, { keepOverlay: true, origin: false, ...opts }); } catch (e) { console.error(e); }
  }
  clearViewport();
}
// 結果を入れ替える。前の結果の比較・つないだプレビューが残っていれば、クリップだけの表示に戻す
// （view: false なら戻さない。すぐ結果を開くとき）
// （nav: false なら操作の履歴に足さない。履歴から戻すとき）
async function setResults(q, results, { view = true, nav = true } = {}) {
  S.query = q; S.results = results; S.selResult = -1;
  Object.assign(SORT, { key: '', desc: true });          // 新しい結果は検索の順から
  if (nav) navPush(q, results);
  if (view && (S.compare || (S.joined && !S.cur?.chainView))) await backToBase();
  renderResults(); renderClipList(); renderTiles(); drawMap(); renderHistPanel();
}
// 結果を開く（選ぶ）。選び直しは操作の履歴に足す（nav: false なら足さない）。play: false なら開いても再生を始めない（検索した直後）
async function openResult(i, { play = true, nav = true } = {}) {
  await openResultView(i, { play });
  if (nav && S.selResult === i) navSel(i);
}
async function openResultView(i, { play = true } = {}) {
  const r = S.results[i], q = S.query;
  if (!r || !q) return;
  if (q.mode === 'dupes') Object.assign(q, { clip: r.q.clip, start: r.q.start, end: r.q.end });   // 組ごとに a をクエリにする
  if (q.mode === 'filter' || q.mode === 'collection' || q.mode === 'map' || q.mode === 'shelf') {
    S.selResult = i;
    await openClip(r.clip, { keepResult: true, range: q.mode === 'collection' ? [r.start, r.end] : undefined });
    return;
  }
  if (q.mode === 'transition') return openTransition(i, { play });
  const traj = q.mode === 'trajectory', t = viewTicket();
  let rm, qm;
  try { [rm, qm] = await viewLoad(t, Promise.all([getMotion(r.clip), traj ? null : q.motion || getMotion(q.clip)])); } catch (e) { if (e === VIEW_STALE) return; throw e; }
  if (S.query !== q) return;                 // 待つあいだに結果が入れ替わった
  closeOverlays();
  leaveDoll();
  clearActors();
  S.selResult = i;
  S.cur = rm;
  S.range = [r.start, r.end];
  if (traj) {
    S.compare = { traj: true };
  } else {
    let anchors;
    if (q.mode === 'poses' && r.pose_frames) anchors = r.pose_frames.map((f, k) => [f, q.pins[k]]);
    else anchors = [[r.start, q.start], [r.end, q.end]];
    S.compare = { qm, anchors };
    actors.q = new Actor(qm, 'q');
    if (q.motion) actors.q.noTrail = true;
  }
  S.originLive = false;
  actors.main = new Actor(rm, 'r');
  S.t = srcToIdx(rm, r.start);
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.remove('hidden');
  const qdesc = traj ? `描いた軌跡（${esc(q.partLabel)}）` : q.motion ? `人形のポーズ ${q.pins.length} 個` : `${esc(q.clip)} ${fmtF(q.start)}〜${fmtF(q.end)}`;
  $('vpTitle').innerHTML = `<span class="q">クエリ: ${qdesc}</span><br>` +
    `<span class="r">結果 ${i + 1}: ${esc(r.clip)} ${fmtF(r.start)}〜${fmtF(r.end)}${r.effector ? '・' + esc(r.effector) : ''}${r.mirrored ? '（左右反転）' : ''}</span>`;
  layoutActors(); frameOnOpen();
  onRangeChanged(true);
  renderClipList(); renderResults(); renderPins();
  setPlaying(play);
  await loadTags();
  renderInfo();
}

// 接続の候補を開く: 末端の役割が対応すればつないだ動きを作って再生（骨格が違えばつなぎ目で骨格が切り替わる）、
// 対応しなければ（脚の数が違うなど）並べて再生。列の続きを探した結果なら、列の全体に候補をつないで再生する
async function openTransition(i, { play = true } = {}) {
  const r = S.results[i], q = S.query, t = viewTicket();
  let qm, rm, chain;
  try {
    [qm, rm] = await viewLoad(t, Promise.all([getMotion(q.clip), getMotion(r.clip)]));
    chain = q.chain && S.chain ? await viewLoad(t, chainSegs(r.query_frame)) : null;
  } catch (e) { if (e === VIEW_STALE) return; throw e; }
  if (S.query !== q) return;
  const next = q.direction === 'next';
  const [A, ai, B, bi] = next ? [qm, r.query_frame, rm, r.frame] : [rm, r.frame, qm, r.query_frame];
  const pairs = (r.pairs || []).map(([x, y]) => (next ? [x, y] : [y, x]));     // [A の末端, B の末端]
  closeOverlays();
  leaveDoll();
  clearActors();
  S.selResult = i;
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.remove('hidden');
  const at = (m, k) => fmtF(m.src[Math.max(0, Math.min(k, m.T - 1))]);
  const head = `<span class="q">${chain ? `列（${chain.length} 本）の ${esc(clipLabel(A.name))}` : esc(clipLabel(A.name))}（${at(A, ai)} まで）</span> → <span class="r">${esc(clipLabel(B.name))}（${at(B, bi)} から）</span>`;
  if (!r.matched) {           // 末端が対応しない: 元をつなぐ点で止め、先をつなぐ点から並べて再生
    const ri = Math.round(srcToIdx(rm, r.src_frame)), n2 = Math.round(2 * rm.fps);
    S.cur = rm; S.range = next ? [r.src_frame, rm.src[Math.min(rm.T - 1, ri + n2)]] : [rm.src[Math.max(0, ri - n2)], r.src_frame];
    S.compare = { qm, anchors: [[r.src_frame, r.query_src_frame]] };
    actors.q = new Actor(qm, 'q');
    actors.main = new Actor(rm, 'r');
    S.t = srcToIdx(rm, S.range[0]);
    $('vpTitle').innerHTML = head;
  } else {
    const lead = Math.max(0.5, +$('transLead').value || 2), blend = +$('transBlend').value, n = Math.round(lead * A.fps);
    const segs = chain ? [...chain, { m: B, from: bi, to: bi + n, pairs }]
      : [{ m: A, from: ai - n, to: ai }, { m: B, from: bi, to: bi + n, pairs }];
    const j = showJoined(segs, blend);
    S.t = Math.max(0, j.seams[j.seams.length - 1] - n);
    $('vpTitle').innerHTML = head;
  }
  S.originLive = false;
  layoutActors(); frameOnOpen();
  onRangeChanged(true);
  renderClipList(); renderResults(); renderPins();
  setPlaying(play);
  await loadTags();
  renderInfo();
}
// つないだ動きを作って、区間ごとの動きを置く（最後の区間が actors.main。青と橙が交互）
function showJoined(segs, blend) {
  const j = buildChain(segs, { blend, align: $('transAlign').checked, anchor: $('transAnchor').value });
  const n = j.layers.length;
  const list = j.layers.map((L, k) => { const a = new Actor(L.m, (n - 1 - k) % 2 ? 'q' : 'r'); if (k < n - 1) a.noTrail = true; return a; });
  actors.main = list[n - 1];
  S.cur = j.layers[n - 1].m; S.range = null; S.compare = null;
  S.joined = { layers: j.layers, actors: list, bands: j.bands };
  return j;
}

// ---------------------------------------------------------------------------
//  つなぎの列: 接続の候補を順に足していき、ひと続きで再生する（プレビューだけ。元のクリップは変えない）
//  S.chain.segs = [{clip, from, to, pairs}]（from・to はサンプル番号。to が null ならクリップの終わりまで）
// ---------------------------------------------------------------------------
async function chainSegs(lastTo) {
  const segs = S.chain.segs.map((s) => ({ ...s }));
  if (lastTo != null) segs[segs.length - 1].to = lastTo;
  const ms = await Promise.all(segs.map((s) => getMotion(s.clip)));
  return segs.map((s, k) => ({ ...s, m: ms[k] }));
}
// 結果 i を列に足し、足した候補の続きを探す
async function chainAdd(i) {
  const r = S.results[i], q = S.query;
  if (!r || q?.mode !== 'transition') return;
  if (q.direction !== 'next') return toast('列に足せるのは［後につなぐ］の結果です', true);
  if (!r.matched) return toast('末端が対応しない候補（別骨格）は、つないで再生できないので列に足せません', true);
  const seg = { clip: r.clip, from: r.frame, to: null, pairs: r.pairs };
  if (q.chain && S.chain) {
    S.chain.segs[S.chain.segs.length - 1].to = r.query_frame;
    S.chain.segs.push(seg);
  } else {
    if (S.chain && S.chain.segs.length > 1) toast('新しい列を始めました（前の列は消えます）', false, 2500);
    S.chain = { segs: [{ clip: q.clip, from: 0, to: r.query_frame }, seg] };
  }
  S.useChain = true;
  renderChain();
  await openChain(true);
  await chainSearch(false);
}
// 列の最後のクリップの続きを探す（［今のフレームでつなぐ］なら、最後の区間の今のフレームから）
// frame（最後のクリップの元のフレーム番号）を渡すと、そこからつなぐ（エージェントから）
function chainSpec(atCur = $('transAtCur').checked, frame = null) {
  const last = S.chain.segs[S.chain.segs.length - 1], m = S.motions.get(last.clip);
  let f = frame;
  if (atCur && f == null) {
    const L = S.joined?.layers?.[S.joined.layers.length - 1];
    if (!S.cur?.chainView || !L || S.t < L.start) throw new Error('列の最後のクリップ（橙）の中のフレームを選んでください');
    f = m.src[Math.min(m.T - 1, last.from + Math.round(S.t - L.start))];
  }
  const anywhere = $('transAnywhere').checked;
  const common = searchCommon();
  return { route: 'search/transition', body: { ...common, clip: last.clip, direction: 'next', weights: transWeights(), frame: f, anywhere },
    q: { mode: 'transition', clip: last.clip, direction: 'next', frame: f, anywhere, chain: true, tags: common.filter?.tags || [] },
    label: `接続: 列（${S.chain.segs.length} 本）の後${anywhere ? '（候補の途中も）' : ''}` };
}
async function chainSearch(atCur) {
  if (!S.chain) return;
  document.querySelector('input[name=mode][value=transition]').checked = true;
  document.querySelector('input[name=transDir][value=next]').checked = true;
  S.useChain = true;
  updateModeUI(); renderQueryDesc();
  let spec;
  try { spec = chainSpec(atCur); } catch (e) { return toast(e.message, true, 6000); }
  await execSearch(spec, { record: false });
}
// 列の全体を再生する
async function openChain(atLast = false) {
  if (!S.chain) return;
  const t = viewTicket();
  let segs;
  try { segs = await viewLoad(t, chainSegs(null)); } catch (e) { if (e === VIEW_STALE) return; throw e; }
  if (!S.chain) return;
  closeOverlays();
  leaveDoll();
  clearActors();
  S.selResult = -1; S.originLive = false;
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.remove('hidden');
  const blend = +$('transBlend').value;
  const j = showJoined(segs, blend);
  S.cur.chainView = true;
  S.t = atLast && j.seams.length ? Math.max(0, j.seams[j.seams.length - 1] - Math.round(2 * S.cur.fps)) : 0;
  $('vpTitle').innerHTML = `つなぎの列（${segs.length} 本・${(j.T / S.cur.fps).toFixed(1)} 秒）: ` +
    segs.map((s, k) => `<span class="${(segs.length - 1 - k) % 2 ? 'q' : 'r'}">${esc(clipLabel(s.clip))}</span>`).join(' → ');
  layoutActors(); frameOnOpen();
  onRangeChanged(true);
  renderClipList(); renderResults(); renderPins();
  setPlaying(true);
  await loadTags();
  renderInfo();
}
function renderChain() {
  const box = $('chainBox'), segs = S.chain?.segs || [];
  box.classList.toggle('hidden', segs.length < 2);
  if (segs.length < 2) return;
  $('chainList').innerHTML = segs.map((s, k) => {
    const m = S.motions.get(s.clip), f = (x) => (m ? fmtF(m.src[Math.min(m.T - 1, x)]) : x);
    return `<li><span class="n">${k + 1}</span><span class="name" title="${esc(s.clip)}">${esc(clipLabel(s.clip))}</span>` +
      `<span class="rng">${f(s.from)}–${s.to == null ? '終わり' : f(s.to)}</span></li>`;
  }).join('');
}
$('btnChainPlay').onclick = () => guard(() => openChain());
$('btnChainNext').onclick = () => guard(() => chainSearch());
// 列の最後を外す（2 本より少なくなったら列を消す）
async function chainPop() {
  if (!S.chain) return;
  S.chain.segs.pop();
  S.chain.segs[S.chain.segs.length - 1].to = null;
  if (S.chain.segs.length < 2) { chainClear(); return; }
  renderChain();
  await openChain(true);
}
function chainClear() { S.chain = null; S.useChain = false; renderChain(); renderQueryDesc(); }
$('btnChainPop').onclick = () => guard(chainPop);
$('btnChainClear').onclick = chainClear;
// 基準・ブレンド・位置合わせを変えたら、開いているつないだプレビューを作り直す
for (const id of ['transAnchor', 'transBlend', 'transAlign']) $(id).addEventListener('change', () => {
  if (!S.joined) return;
  guard(() => (S.cur.chainView ? openChain() : S.query?.mode === 'transition' && S.selResult >= 0 ? openTransition(S.selResult) : null));
});
// 同じ骨格: 骨の木が同じで、骨の長さの割合（最初のフレーム）もそろっている（同じ骨の木で比率の違うキャラは別にする）
function sameRig(A, B) {
  if (!(A.J === B.J && A.parents.every((p, j) => p === B.parents[j]))) return false;
  const la = boneLens(A), lb = boneLens(B);
  return la.every((x, j) => Math.abs(x - lb[j]) <= 0.05 * Math.max(x, lb[j]) + 0.002);
}
function boneLens(m) {
  if (m._bones) return m._bones;
  const P = m.pos, k = (j) => j * 3;
  // 根元の骨の直下（地面を動く root → 腰など、長さが動きで変わる骨）は数えない
  const b = m.parents.map((p, j) => (p < 0 || m.parents[p] < 0 ? 0 : Math.hypot(P[k(j)] - P[k(p)], P[k(j) + 1] - P[k(p) + 1], P[k(j) + 2] - P[k(p) + 2])));
  const sum = b.reduce((x, y) => x + y, 0) || 1;
  m._bones = b.map((x) => x / sum);          // 骨の長さの割合（体格 L の取り方によらない）
  return m._bones;
}
// 区間 segs = [{m, from, to, pairs}] を順につなぐ（区間 k の from は区間 k-1 の to の次のフレームとして続く）。
// 戻り値の layers は区間ごとの動き（どれも同じ長さ T）で、区間 k は [start, end] のあいだだけ見せる（前は最初の姿勢、
// 後は最後の姿勢のまま）。pairs: 前の区間と対応する末端 [前の番号, この区間の番号]。
// 骨格が違うときは、大きさを脚の長さで前の区間にそろえる。align: 位置と向きを、前の区間の端から 1 フレーム進んだところに
// そろえる。blend: つなぎ目の段差（脚の先の中心に対する位置の差）を、つないだ後の blend 秒で少しずつ消す。
// 同じ骨格ならすべての骨を動かし、違う骨格なら対応した末端の枝（体の中心と分かれる骨から末端まで）を枝の根元のまわりに回す（骨の長さは変えない）。
// anchor: 位置を合わせる基準（planted = A のつなぎ目で接地している足、feet = 両足の中心、hub = 腰）。
// 元のクリップは変えない（プレビューだけ）
function buildChain(segs, { blend = 0.2, align = true, anchor = 'planted' } = {}) {
  const fps = segs[0].m.fps;
  const sg = segs.map((s) => {
    const from = Math.max(0, Math.min(s.m.T - 1, Math.round(s.from)));
    const to = Math.max(from, Math.min(s.m.T - 1, Math.round(s.to ?? s.m.T - 1)));
    return { ...s, from, to, n: to - from + 1 };
  });
  let T = 0;
  for (const s of sg) { s.start = T; T += s.n; s.end = T - 1; }
  const layers = [], bands = [];
  let prev = null;
  for (const s of sg) {
    const M = s.m, J = M.J, same = prev ? sameRig(prev.M, M) : true;
    // 大きさ（最初の区間の単位）・向き・位置
    let scale = 1, rot = 0, tx = 0, tz = 0, effs = null;
    if (prev) {
      const A = prev.M, ta = s.start - 1;
      effs = anchorEffs(A, prev.con, ta, M, s.pairs || [], same, anchor);
      scale = prev.scale * (same ? 1 : (M.L / (M.leg_chain || M.L)) / (A.L / (A.leg_chain || A.L)));
      if (align) {
        const tp = Math.max(0, ta - 1);
        const [ax, , az] = anchorAt(A, prev.pos, ta, effs[0]), [px, , pz] = anchorAt(A, prev.pos, tp, effs[0]);
        rot = Math.atan2(prev.fwd[ta * 2], prev.fwd[ta * 2 + 1]) - Math.atan2(M.fwd[s.from * 2], M.fwd[s.from * 2 + 1]);
        const c = Math.cos(rot), sn = Math.sin(rot);
        const [bx, , bz] = anchorAt(M, M.pos, s.from, effs[1]).map((v) => v * scale);
        tx = 2 * ax - px - (c * bx + sn * bz); tz = 2 * az - pz - (-sn * bx + c * bz);
      }
    }
    const c = Math.cos(rot), sn = Math.sin(rot);
    const pos = new Float32Array(T * J * 3), fwd = new Float32Array(T * 2), con = new Uint8Array(T * M.E);
    for (let t = 0; t < T; t++) {
      const k = s.from + Math.max(0, Math.min(t - s.start, s.n - 1)), src = k * J * 3, dst = t * J * 3;
      for (let j = 0; j < J; j++) {
        const x = M.pos[src + j * 3] * scale, y = M.pos[src + j * 3 + 1] * scale, z = M.pos[src + j * 3 + 2] * scale;
        pos[dst + j * 3] = c * x + sn * z + tx; pos[dst + j * 3 + 1] = y; pos[dst + j * 3 + 2] = -sn * x + c * z + tz;
      }
      const fx = M.fwd[k * 2], fz = M.fwd[k * 2 + 1];
      fwd[t * 2] = c * fx + sn * fz; fwd[t * 2 + 1] = -sn * fx + c * fz;
      if (t >= s.start && t <= s.end) con.set(M.contacts.subarray(k * M.E, (k + 1) * M.E), t * M.E);
    }
    if (prev) {
      const nbl = Math.min(s.n, Math.round(blend * fps));
      bands.push([s.start - 1, s.start - 1 + Math.max(1, nbl)]);
      if (nbl > 0) blendSeam(prev.M, prev.pos, M, pos, s.start, nbl, same, s.pairs || [], effs, prev.scale, scale);
    }
    const cur = { M, pos, fwd, con, scale };
    layers.push({ ...s, same, motion: cur });
    prev = cur;
  }
  const src = Array.from({ length: T }, (_, t) => t);
  const common = { joined: true, file: '', take: '', stats: null, describe: '', T, frames: T, src, src_frames: src, src_fps: fps, fps };
  const name = '接続: ' + sg.map((s) => clipLabel(s.m.name)).join(' → ');
  for (const L of layers) L.m = { ...L.motion.M, ...common, name, pos: L.motion.pos, fwd: L.motion.fwd, contacts: L.motion.con };
  // orig・from: 元のクリップと、区間の最初のサンプル番号（タイムラインに元のクリップのフレームを出すため）
  return { layers: layers.map(({ m, start, end, same, from }, k) => ({ m, start, end, same, from, orig: sg[k].m })), T, bands, seams: layers.slice(1).map((L) => L.start - 1) };
}
// 位置を合わせる基準の末端 [A の番号の列, B の番号の列]（null なら腰）。planted: A のフレーム ta で接地している足と、
// それに対応する B の足（無ければ両足の中心）
function anchorEffs(A, conA, ta, B, pairs, same, anchor) {
  if (anchor === 'hub') return [null, null];
  const lowA = A.effectors.map((e, k) => (e.lower ? k : -1)).filter((k) => k >= 0);
  const lowB = B.effectors.map((e, k) => (e.lower ? k : -1)).filter((k) => k >= 0);
  if (!lowA.length || !lowB.length) return [null, null];
  if (anchor === 'planted') {
    const map = new Map(pairs.length ? pairs : same ? A.effectors.map((_, k) => [k, k]) : []);
    const pa = lowA.filter((k) => conA[ta * A.E + k] && map.has(k));
    if (pa.length && pa.length < lowA.length) return [pa, pa.map((k) => map.get(k))];
  }
  return [lowA, lowB];
}
// 基準の位置（末端の骨の位置の平均。effs が null なら腰）
function anchorAt(m, P, t, effs) {
  const o = [0, 0, 0];
  if (!effs) { for (let a = 0; a < 3; a++) o[a] = P[(t * m.J + m.hub) * 3 + a]; return o; }
  for (const k of effs) for (let a = 0; a < 3; a++) o[a] += P[(t * m.J + m.effectors[k].joint) * 3 + a] / effs.length;
  return o;
}
// つなぎ目の段差を消す: 前の区間（posA、つなぎ目は ta = na - 1）を 1 フレーム先へ延ばした姿勢と、この区間の最初の姿勢
// （posB のフレーム na）の、基準 effs からの位置の差を、na から nbl フレームで 1 → 0 に減らしながら posB に足す
// sa・sb: A・B の位置に掛けた大きさ（骨盤から末端までの道のりを、表示の単位に直すため）
function blendSeam(A, posA, B, posB, na, nbl, same, pairs, effs, sa = 1, sb = 1) {
  const JA = A.J, JB = B.J;
  // 基準（接地している足・両足の中心・腰）に対する位置で比べる
  const ta = na - 1, tp = Math.max(0, na - 2);
  const fa = anchorAt(A, posA, ta, effs[0]), fp = anchorAt(A, posA, tp, effs[0]), fb = anchorAt(B, posB, na, effs[1]);
  const predA = (j, a) => 2 * (posA[(ta * JA + j) * 3 + a] - fa[a]) - (posA[(tp * JA + j) * 3 + a] - fp[a]);
  const d = new Float32Array(JB * 3), wt = new Float32Array(JB), rots = [];
  if (same) {
    for (let j = 0; j < JB; j++) { wt[j] = 1; for (let a = 0; a < 3; a++) d[j * 3 + a] = predA(j, a) - (posB[(na * JB + j) * 3 + a] - fb[a]); }
  } else {
    // 違う骨格: 対応した末端ごとに、その枝（体の中心と分かれる骨から末端まで）を枝の根元のまわりに回して、末端を A の
    // 末端の向きへ寄せる。骨の長さは変えない（位置をずらして寄せると、腕・脚の長さが違うとき骨が伸び縮みする）。
    // 寄せる先は、骨盤から A の末端への向きを、骨盤から末端までの骨の道のりの比で B の長さに直した位置
    // （骨盤・道のりが無い古いデータは、A の末端の位置そのもの）
    const pa = A.pelvis ?? -1, pb = B.pelvis ?? -1;
    const at = (j, a) => posB[(na * JB + j) * 3 + a];
    for (const [ea, eb] of pairs) {
      const ja = A.effectors[ea].joint, jb = B.effectors[eb].joint;
      const ra = A.reach?.[ea], rb = B.reach?.[eb];
      const prop = pa >= 0 && pb >= 0 && ra > 0 && rb > 0;
      const k = prop ? (rb * sb) / (ra * sa) : 1;
      const target = [0, 1, 2].map((a) => (prop ? at(pb, a) - fb[a] + k * (predA(ja, a) - predA(pa, a)) : predA(ja, a)) + fb[a]);
      // 末端から親へたどり、ほかの末端の枝と合わさる骨（体の中心）の手前までを枝とする
      const chain = [];
      for (let p = B.parents[jb]; p >= 0 && p !== B.hub; p = B.parents[p]) {
        if (B.effectors.some((e, i) => i !== eb && isAncestorIn(B.parents, p, e.joint))) break;
        chain.push(p);
      }
      const root = chain.length ? B.parents[chain[chain.length - 1]] : B.parents[jb];
      if (root < 0) continue;
      const v = [0, 1, 2].map((a) => at(jb, a) - at(root, a)), t = [0, 1, 2].map((a) => target[a] - at(root, a));
      const r = seamRotation(v, t);
      if (!r) continue;
      const joints = [...chain];
      for (let j = 0; j < JB; j++) if (B.effector_of[j] === eb) joints.push(j);
      rots.push({ ...r, root, joints });
    }
  }
  for (let k = 0; k < nbl; k++) {
    const u = (k + 1) / (nbl + 1), w = 1 - u * u * (3 - 2 * u);     // なめらかに 1 → 0
    const dst = (na + k) * JB * 3;
    for (let j = 0; j < JB; j++) if (wt[j]) for (let a = 0; a < 3; a++) posB[dst + j * 3 + a] += d[j * 3 + a] * w * wt[j];
    for (const r of rots) rotateJoints(posB, dst, r.root, r.joints, r.ax, r.ang * w);
  }
}
// 向き v を向き t へ回す軸（単位ベクトル）と角度。回さなくてよい（同じ向き・長さが 0）ときは null。
// 外積がほぼ 0 でも、逆向きなら 180 度回す（軸は v に直交するもの。v の一番小さい成分の軸との外積で決める）
function seamRotation(v, t) {
  const lv = Math.hypot(...v), lt = Math.hypot(...t);
  if (lv < 1e-9 || lt < 1e-9) return null;
  const ax = [v[1] * t[2] - v[2] * t[1], v[2] * t[0] - v[0] * t[2], v[0] * t[1] - v[1] * t[0]];
  const sn = Math.hypot(...ax), dot = v[0] * t[0] + v[1] * t[1] + v[2] * t[2];
  if (sn >= 1e-9 * lv * lt) return { ax: ax.map((x) => x / sn), ang: Math.atan2(sn, dot) };
  if (dot > 0) return null;
  const m = [0, 1, 2].reduce((a, b) => (Math.abs(v[b]) < Math.abs(v[a]) ? b : a), 0), e = [0, 0, 0];
  e[m] = 1;
  const p = [v[1] * e[2] - v[2] * e[1], v[2] * e[0] - v[0] * e[2], v[0] * e[1] - v[1] * e[0]], lp = Math.hypot(...p);
  return { ax: p.map((x) => x / lp), ang: Math.PI };
}
// 骨 joints を、骨 root の位置を中心に軸 ax（単位ベクトル）のまわりに ang 回す（dst はそのフレームの先頭）
function rotateJoints(P, dst, root, joints, ax, ang) {
  const c = Math.cos(ang), s = Math.sin(ang), [x, y, z] = ax;
  const o = [P[dst + root * 3], P[dst + root * 3 + 1], P[dst + root * 3 + 2]];
  for (const j of joints) {
    const i = dst + j * 3, px = P[i] - o[0], py = P[i + 1] - o[1], pz = P[i + 2] - o[2];
    const dot = x * px + y * py + z * pz;
    const cx = y * pz - z * py, cy = z * px - x * pz, cz = x * py - y * px;      // ax × p
    P[i] = o[0] + px * c + cx * s + x * dot * (1 - c);
    P[i + 1] = o[1] + py * c + cy * s + y * dot * (1 - c);
    P[i + 2] = o[2] + pz * c + cz * s + z * dot * (1 - c);
  }
}
function isAncestorIn(parents, a, b) { for (let p = b; p >= 0; p = parents[p]) if (p === a) return true; return false; }

// ---------------------------------------------------------------------------
//  左: 棚（どこを探すか）。選ぶとその中のクリップを結果に並べる
// ---------------------------------------------------------------------------
// インデックス（ワークスペースの一覧）のラベル → 色
const wsEntries = () => S.state?.workspace?.entries || [];
const isMulti = () => !!S.state?.workspace?.multi;
function srcChip(label) {
  if (!label || !isMulti()) return '';
  const k = Math.max(0, wsEntries().findIndex((e) => e.label === label)) % 6 + 1;
  return `<span class="chip src" style="--c:var(--src-${k})" title="インデックス: ${esc(label)}">${esc(label)}</span>`;
}
const shortName = (c) => (isMulti() && c.local ? c.local : c.clip ?? c.name);
function renderIndexChip() {
  const ws = S.state.workspace, on = wsEntries().filter((e) => e.enabled);
  const bad = wsEntries().filter((e) => e.error || e.stale);
  const chip = $('indexPath');
  chip.textContent = ws.multi ? `${ws.name || 'ワークスペース'}（${on.length}）` : (S.state.index_dir || 'インデックスを開く');
  chip.title = ws.multi ? on.map((e) => `${e.label}: ${e.path}`).join('\n') : (S.state.index_dir || '');
  if (bad.length) chip.title += '\n⚠ 作り直しが必要なインデックスがあります';
  chip.classList.toggle('warn', bad.length > 0);
  // 対象・絞り込みのインデックス（複数のときだけ出す）
  // 絞っているインデックスが無くなった（外した・別のワークスペースを開いた）ら、絞り込みをやめる
  if (SCOPE.src && !(ws.multi && on.some((e) => e.label === SCOPE.src))) SCOPE.src = '';
  for (const [id, first] of [['optSources', 'すべてのインデックス']]) {
    const sel = $(id);
    sel.innerHTML = `<option value="">${first}</option>` + on.map((e) => `<option>${esc(e.label)}</option>`).join('');
    sel.value = SCOPE.src;
  }
  $('srcRow').classList.toggle('hidden', !ws.multi);
  if (!$('wsDlg').classList.contains('hidden')) renderWsDlg();
}
async function refreshState() {
  S.state = await api('state');
  S.clipsByName = new Map(S.state.clips.map((c) => [c.name, c]));
  renderIndexChip();
  const opts = new Set([...S.state.tag_names]);
  S.state.tag_presets.forEach((g) => g.tags.forEach((t) => opts.add(t.tag)));
  $('tagOptions').innerHTML = [...opts].sort().map((t) => `<option value="${esc(t)}">`).join('');
  renderPresets();
  const nsug = S.state.clips.reduce((a, c) => a + (c.suggested || 0), 0);
  $('sugCount').textContent = nsug || '';
  renderClipList();
  renderJob(S.state.job);
  MP.data = null;                 // 開き直し・作成のあとは点を取り直す（軸は保存したものを使う）
  if (MP.open) await loadMap();
}
const SHELF = { kind: 'all', value: '' };          // ライブラリで選んでいるもの
// 絞っているインデックス（ワークスペースで複数のとき）。ライブラリの数・骨格・タグ・結果・分布マップ・検索の対象をその中だけにする
const SCOPE = { src: '' };
const inScope = (c) => !SCOPE.src || c.source === SCOPE.src;
const scopeClips = () => (S.state?.clips || []).filter(inScope);
// インデックスで絞る（もう一度同じものを選ぶか '' で外す）。今選んでいるものがその中で空になるなら、すべてのクリップに戻す
function setScope(src) {
  SCOPE.src = src && isMulti() ? src : '';
  $('optSources').value = SCOPE.src;
  renderQueryDesc();
  if (SHELF.kind !== 'all' && !scopeClips().some((c) => shelfHas(c))) Object.assign(SHELF, { kind: 'all', value: '' });
  if (!$('skels').classList.contains('hidden')) showSkels(true);
  if (MP.open) drawMap();
  return guard(showShelf);
}
function shelfHas(c, kind = SHELF.kind, value = SHELF.value) {
  if (kind === 'src') return c.source === value;
  if (kind === 'skel') return c.signature === value;
  if (kind === 'name') return inNameGroup(c, value);
  if (kind === 'body') return !c.external && inBodyGroup(bodyTypeOf(c.signature), value);
  if (kind === 'tag') return value === '__none' ? !c.user_tags.length : value === '__sug' ? c.suggested > 0 : c.user_tags.includes(value) || c.auto_tags.includes(value);
  return true;
}
function shelfLabel(kind = SHELF.kind, value = SHELF.value) {
  if (SCOPE.src && kind !== 'src') return `${SCOPE.src}・${shelfLabel1(kind, value)}`;
  return shelfLabel1(kind, value);
}
function shelfLabel1(kind, value) {
  if (kind === 'src') return `インデックス ${value}`;
  if (kind === 'skel') { const g = skeletonGroups().find((x) => x.sig === value); return g ? `${bodyType(g)}・骨 ${g.joints}` : '骨格'; }
  if (kind === 'body') return BODY_GROUP_LABEL[value] || '骨格';
  if (kind === 'name') return nameLabel(value);
  if (kind === 'tag') return value === '__none' ? '人のタグなし' : value === '__sug' ? '提案あり' : `タグ ${value}`;
  return 'すべてのクリップ';
}
const SHELF_ICON = { all: 'list', src: 'stack', name: 'folder', skel: 'doll', body: 'doll', tag: 'tag', col: 'star' };
// 棚と名前の絞り込みに入るクリップ（分布マップの薄さ・重複の対象にも使う）
function shelfClips() {
  const words = $('filterText').value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return scopeClips().filter((c) => shelfHas(c) && (!words.length || words.every((w) => c.name.toLowerCase().includes(w))));
}
// ---- ライブラリのツリー（インデックス・ファイル名の分類・骨格） ----
// 開いている・畳んでいる枝（id → true/false。既定と違うものだけ残す。設定に保存）
function treeOpen(id, def = false) { return LY.tree[id] ?? def; }
function treeRow(kind, value, label, n, id, hasKids, depth, extra = '', tip = label, cls = '') {
  const sel = cls === 'nosel' ? '' : cls || (SHELF.kind === kind && SHELF.value === value ? 'sel' : '');
  const tw = hasKids ? `<button class="tw${treeOpen(id, id[0] !== 'n') ? ' open' : ''}" data-tw="${esc(id)}" data-def="${id[0] !== 'n' ? 1 : 0}" title="畳む・開く">${icon('chev')}</button>` : '<span class="tw"></span>';
  return `<li data-kind="${kind}" data-value="${esc(value)}" class="${sel}" style="--depth:${depth}" title="${esc(tip)}">
    ${tw}${extra}<span class="nm">${esc(label)}</span><span class="n">${n}</span></li>`;
}
// ファイル名で分けた分類: クリップの名前（インデックスのフォルダからの相対パス）を、フォルダとファイル名の
// 区切り（_ - . 空白）で分ける。大文字・小文字は区別しない。2 本以上が入るまとまり（フォルダは 1 本でも）を枝にする。
// 枝の値は「インデックスのラベル \u0001 区切ったキーを \u0002 でつないだもの」で、そこから始まるクリップが入る
const NK_SEP = '\u0002';
function nameKeys(c) {
  if (c._nk) return c._nk;
  const [file, take] = String(c.local ?? c.name).split('::');
  const parts = file.split(/[\\/]/).filter(Boolean), base = (parts.pop() || '').replace(/\.fbx$/i, '');
  const ks = [...parts.map((d) => ['d:' + d.toLowerCase(), d]), ...base.split(/[_\-.\s]+/).filter(Boolean).map((t) => ['t:' + t.toLowerCase(), t])];
  if (take) ks.push(['k:' + take.toLowerCase(), take]);
  c._nk = ks; c._nks = ks.map((k) => k[0]).join(NK_SEP);
  return ks;
}
const NT = { clips: null, trees: new Map() };
function nameTree(src) {
  const clips = S.state?.clips || [];
  if (NT.clips !== clips) { NT.clips = clips; NT.trees = new Map(); }
  if (NT.trees.has(src)) return NT.trees.get(src);
  const root = { k: '', label: '', n: 0, kids: new Map() };
  for (const c of clips) {
    if (c.external || (c.source || '') !== src) continue;
    root.n++;
    let node = root;
    for (const [k, label] of nameKeys(c)) {
      let ch = node.kids.get(k);
      if (!ch) node.kids.set(k, (ch = { k: node.k ? node.k + NK_SEP + k : k, label, folder: k[0] === 'd', n: 0, kids: new Map() }));
      ch.n++; node = ch;
    }
  }
  const cmp = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
  const fix = (node, isRoot) => {
    let kids = [...node.kids.values()].filter((x) => x.n >= 2 || (x.folder && x.n >= 1));
    // 子が 1 つで、その子にすべてが入るなら 1 段にまとめる（フォルダどうしは「a/b」、名前どうしは「a_b」。名前の段はフォルダに入れる）
    while (kids.length === 1 && kids[0].n === node.n) {
      const ch = kids[0];
      if (isRoot || (node.folder && !ch.folder)) { /* 段を飛ばす */ }
      else { node.label += (ch.folder ? '/' : '_') + ch.label; node.k = ch.k; }
      kids = [...ch.kids.values()].filter((x) => x.n >= 2 || (x.folder && x.n >= 1));
    }
    node.kids = kids.map((x) => fix(x, false)).sort((a, b) => (b.folder - a.folder) || cmp.compare(a.label, b.label));
    return node;
  };
  const t = fix(root, true);
  NT.trees.set(src, t);
  return t;
}
function nameRows(nodes, depth, src) {
  return nodes.map((x) => {
    const id = 'n:' + src + '\u0001' + x.k, open = treeOpen(id);
    return treeRow('name', src + '\u0001' + x.k, x.label, x.n, id, x.kids.length > 0, depth, icon(x.folder ? 'folder' : 'file'),
      `${x.folder ? 'フォルダ' : 'ファイル名'}: ${x.label}`) + (open ? nameRows(x.kids, depth + 1, src) : '');
  }).join('');
}
function inNameGroup(c, value) {
  const i = value.indexOf('\u0001'), src = value.slice(0, i), k = value.slice(i + 1);
  if (c.external || (c.source || '') !== src) return false;
  nameKeys(c);
  return !k || c._nks === k || c._nks.startsWith(k + NK_SEP);
}
function nameLabel(value) {
  const i = value.indexOf('\u0001'), src = value.slice(0, i), k = value.slice(i + 1);
  // 上の枝から名前をつなぐ（フォルダの後は /、ファイル名の区切りは _）
  const find = (nodes, pre) => {
    for (const x of nodes) {
      const lab = pre ? pre + (x.folder || pre.endsWith('/') ? '' : '_') + x.label : x.label;
      if (x.k === k) return lab;
      const y = find(x.kids, x.folder ? lab + '/' : lab); if (y) return y;
    }
    return null;
  };
  const lab = find(nameTree(src).kids, '');
  return lab ? (src && !SCOPE.src ? `${src}・` : '') + lab : 'ファイル名';
}
function renderClipList() {
  if (!S.state) return;
  const all = S.state.clips, clips = scopeClips();      // 骨格・タグの数は、絞っているインデックスの中で数える
  S.visibleClips = shelfClips();
  const nameOn = !!$('filterText').value.trim();
  $('clipCount').textContent = `${shelfLabel()} ・ ${S.visibleClips.length}${nameOn || SHELF.kind !== 'all' || SCOPE.src ? ` / ${all.length}` : ''} 本`;
  const row = (kind, value, label, n, extra = '', tip = label, cls = '') => `<li data-kind="${kind}" data-value="${esc(value)}" class="${cls} ${SHELF.kind === kind && SHELF.value === value ? 'sel' : ''}" title="${esc(tip)}">
    ${extra}<span class="nm">${esc(label)}</span><span class="n">${n}</span></li>`;
  const count = (kind, value) => clips.reduce((a, c) => a + (shelfHas(c, kind, value) ? 1 : 0), 0);   // 行の少ない棚だけに使う（タグは下でまとめて数える）
  $('shelfTop').innerHTML = row('all', '', SCOPE.src ? `${SCOPE.src} のすべて` : 'すべてのクリップ', clips.length, icon('list'));
  // インデックスと、その下のファイル名で分けた分類（ツリー。▸ で畳む）
  const ents = wsEntries().filter((e) => e.enabled !== false && e.label);
  const multi = isMulti();
  $('shelf-src').classList.toggle('hidden', !ents.length || !all.length);
  $('shelf-src').querySelector('ul').innerHTML = ents.map((e) => {
    const src = multi ? e.label : '', tree = nameTree(src), id = 's:' + src;
    const tip = `${e.label}\n${e.path || ''}${e.source ? `\nFBX: ${e.source}` : ''}\n` +
      (multi ? 'クリックでこのインデックスだけにする（骨格・タグ・結果・検索もこの中だけ）。もう一度で外す' : 'クリックですべてのクリップ');
    const head = treeRow(multi ? 'src' : 'all', src, e.label, tree.n, id, tree.kids.length > 0, 0,
      multi ? srcChip(e.label).replace(/>[^<]*</, '><') : icon('stack'), tip, multi ? (SCOPE.src === e.label ? 'sel' : '') : 'nosel');
    return head + (treeOpen(id, true) ? nameRows(tree.kids, 1, src) : '');
  }).join('');
  // 骨格（1 種類だけなら出さない）。区分ごとにまとめ、その下に骨格を並べる（ツリー。▸ で畳む）。
  // 人型と準人型は「人型（準人型を含む）」の下に入れ、まとめても分けても選べるようにする
  const G = skeletonGroups();
  $('shelf-skel').classList.toggle('hidden', G.length <= 1);
  let hideSub = false;
  $('shelf-skel').querySelector('ul').innerHTML = bodySections(G).map(({ key, gs, n, depth }) => {
    if (depth === 0) hideSub = false;
    else if (hideSub) return '';
    const id = 'b:' + key, open = treeOpen(id, true);
    if (key === 'humanlike') { hideSub = !open; return treeRow('body', key, BODY_GROUP_LABEL[key], n, id, true, 0, `<span class="btype ${key}"></span>`); }
    return treeRow('body', key, BODY_GROUP_LABEL[key], n, id, gs.length > 0, depth, `<span class="btype ${key}"></span>`) +
      (open ? gs.map((g) => treeRow('skel', g.sig, `${bodyType(g)}・骨 ${g.joints}`, g.clips.length, '', false, depth + 1,
        `<span class="dot" style="background:${sigColor(g.sig)}"></span>`, bodyTip(g.sig, g.rep.name))).join('') : '');
  }).join('');
  // タグ（人のタグが先、自動のタグが後）
  const user = new Map(), auto = new Map(), tagN = new Map();
  let none = 0, sug = 0;
  for (const c of clips) {
    c.user_tags.forEach((t) => { user.set(t, (user.get(t) || 0) + 1); tagN.set(t, (tagN.get(t) || 0) + 1); });
    c.auto_tags.forEach((t) => { if (!c.user_tags.includes(t)) { auto.set(t, (auto.get(t) || 0) + 1); tagN.set(t, (tagN.get(t) || 0) + 1); } });
    if (!c.user_tags.length) none++;
    if (c.suggested > 0) sug++;
  }
  const tagRows = [...new Set([...user.keys(), ...auto.keys()])]
    .sort((a, b) => (user.has(b) - user.has(a)) || a.localeCompare(b))
    .map((t) => row('tag', t, t, tagN.get(t) || 0, `<span class="swatch" style="background:var(--${user.has(t) ? 'user' : 'auto'})"></span>`));
  $('shelf-tag').querySelector('ul').innerHTML = tagRows.join('') +
    (sug ? row('tag', '__sug', '提案あり', sug, '<span class="swatch" style="background:var(--sug)"></span>') : '') +
    (clips.length ? row('tag', '__none', '人のタグなし', none, '<span class="swatch"></span>') : '');
  $('shelf-tag').classList.toggle('hidden', !clips.length);
  if (!$('skels').classList.contains('hidden')) renderSkels();
  document.querySelectorAll('#shelves [data-fold]').forEach((el) => el.classList.toggle('folded', !!LY.folded[el.id]));
}
// 棚を選ぶ: その中のクリップを結果に並べる（箱は区間ごと）
const SHELF_SHOW = 1000;                 // 結果に並べる数の上限（多いときは名前で絞る）
// 棚の中のクリップを結果の形で（箱は区間ごと）
function shelfResults() {
  const list = shelfClips(), name = $('filterText').value.trim();
  return { q: { mode: 'shelf', kind: SHELF.kind, desc: shelfLabel() + (name ? ` ・ 「${name}」` : ''), total: list.length, icon: SHELF_ICON[SHELF.kind] },
    results: list.slice(0, SHELF_SHOW).map((c) => ({ clip: c.name, source: c.source, local: c.local, file: c.file, start: c.start ?? 0, end: c.end ?? 0, start_sec: 0, end_sec: c.duration, score: null, same_skeleton: true, tags: c.user_tags })) };
}
async function showShelf() {
  if (!S.state) return;
  const r = shelfResults(); if (!r) return;
  await setResults(r.q, r.results);
  showTab('results');
}
// 裏の処理（自動タグなど）のあとで、棚の一覧を今のタグで並べ直す（表示は変えない）
function refreshShelfResults() {
  const r = shelfResults(); if (!r) return;
  const cur = S.nav.list[S.nav.pos];
  if (cur && cur.q === S.query) Object.assign(cur, { q: r.q, results: r.results, sel: -1 });
  S.query = r.q; S.results = r.results; S.selResult = -1;
  renderResults(); renderTiles(); drawMap();
}
function setShelf(kind, value = '') {
  Object.assign(SHELF, { kind, value });
  markSkels();
  return guard(showShelf);
}
// 棚・名前の絞り込みを外す（すべてのクリップ）
function clearShelf() { $('filterText').value = ''; SCOPE.src = ''; $('optSources').value = ''; return setShelf('all'); }
// 詳細の［対象］で選んだインデックスも、左のライブラリの絞り込みと同じにする
$('optSources').addEventListener('change', () => setScope($('optSources').value));
$('shelves').addEventListener('click', (e) => {
  const tw = e.target.closest('.tw[data-tw]');
  if (tw) {                                    // 枝を畳む・開く（選ばない）
    const id = tw.dataset.tw, def = tw.dataset.def === '1', open = !treeOpen(id, def);
    if (open === def) delete LY.tree[id]; else LY.tree[id] = open;
    renderClipList(); saveLayout();
    return;
  }
  const li = e.target.closest('.shelf-list li[data-kind]'); if (!li) return;
  const { kind, value } = li.dataset, listing = S.query?.mode === 'shelf' || S.query?.mode === 'collection';
  if (kind === 'src') return setScope(SCOPE.src === value ? '' : value);     // インデックスはほかの選択（骨格・タグ）を絞る
  // ほかのインデックスに絞っているときに、別のインデックスの分類を選んだら、絞り込みを外す
  if (kind === 'name' && SCOPE.src && SCOPE.src !== value.split('\u0001')[0]) { SCOPE.src = ''; $('optSources').value = ''; renderQueryDesc(); }
  // 選んでいる棚をもう一度押すと外す（結果がほかの検索に変わっていれば、その棚をもう一度並べる）
  if (kind !== 'all' && SHELF.kind === kind && SHELF.value === value && listing) return setShelf('all');
  setShelf(kind, value);
});
let nameTimer = 0;
$('filterText').addEventListener('input', () => {
  clearTimeout(nameTimer);
  nameTimer = setTimeout(() => guard(showShelf), 200);
});
$('filterText').addEventListener('keydown', (e) => { if (e.key === 'Escape' && $('filterText').value) { $('filterText').value = ''; guard(showShelf); } });

// ---------------------------------------------------------------------------
//  右: 検索
// ---------------------------------------------------------------------------
const mode = () => document.querySelector('input[name=mode]:checked').value;
document.querySelectorAll('input[name=mode], input[name=poseSrc]').forEach((r) => r.addEventListener('change', () => guard(onModeChanged)));
// 入力が詳細の中にしかないモード（ポーズ・軌跡・条件）に切り替えたら、詳細を開く
document.querySelectorAll('input[name=mode]').forEach((r) => r.addEventListener('change', () => { if (['poses', 'trajectory', 'filter'].includes(r.value) && r.checked) setDrawer(true); }));
function renderWeights() {
  const groups = S.state?.feature_groups || ['移動', '高さ・姿勢', '接地', '手足の速さ'];
  $('weights').innerHTML = groups.map((g) => `<div class="w"><span>${esc(g)}</span><input type="range" min="0" max="3" step="0.1" value="1" data-g="${esc(g)}"><span>1.0</span></div>`).join('') +
    '<div class="row end"><button id="btnResetW">戻す</button></div>';
  $('weights').querySelectorAll('input').forEach((i) => i.addEventListener('input', () => { i.nextElementSibling.textContent = (+i.value).toFixed(1); }));
  $('btnResetW').onclick = () => $('weights').querySelectorAll('input').forEach((i) => { i.value = 1; i.nextElementSibling.textContent = '1.0'; });
}
// 接続の検索の重み（姿勢・速さ・移動・接地）
function renderTransWeights() {
  const parts = S.state?.transition_parts || [];
  $('transWeights').innerHTML = parts.map((p) => `<div class="w"><span>${esc(p.label)}</span><input type="range" min="0" max="3" step="0.05" value="${p.weight}" data-k="${esc(p.key)}" data-d="${p.weight}"><span>${(+p.weight).toFixed(2)}</span></div>`).join('') +
    '<div class="row end"><button id="btnResetTW">戻す</button></div>';
  $('transWeights').querySelectorAll('input').forEach((i) => i.addEventListener('input', () => { i.nextElementSibling.textContent = (+i.value).toFixed(2); }));
  $('btnResetTW').onclick = () => $('transWeights').querySelectorAll('input').forEach((i) => { i.value = i.dataset.d; i.nextElementSibling.textContent = (+i.dataset.d).toFixed(2); });
}
function transWeights() {
  const w = {};
  $('transWeights').querySelectorAll('input').forEach((i) => { w[i.dataset.k] = +i.value; });
  return w;
}
const transDir = () => document.querySelector('input[name=transDir]:checked').value;
document.querySelectorAll('input[name=transDir], #transAtCur, #transAnywhere').forEach((r) => r.addEventListener('change', () => renderQueryDesc()));
function weights() {
  const w = {};
  $('weights').querySelectorAll('input').forEach((i) => { w[i.dataset.g] = +i.value; });
  return w;
}
// ---- 起点: 似た動き・接続の検索の元になるクリップと範囲。結果を開いても変わらない ----
// ライブラリ・一覧から開いたクリップは起点になる。検索の結果（比較・つないだプレビュー）を開いても起点は変わらず、
// 変えるときは検索バーの ◎（今開いているもの）か、結果の「ここから探す」で明示する
const isSearchQuery = (q) => !!q && !['shelf', 'filter', 'collection', 'map'].includes(q.mode);
const sameRange = (a, b) => (!a && !b) || (!!a && !!b && a[0] === b[0] && a[1] === b[1]);
function setOrigin(o) {
  S.origin = o ? { clip: o.clip, range: o.range ? [...o.range] : null, frame: o.frame ?? null } : null;
  S.useChain = false;
  renderQueryDesc();
}
// 起点の区間（範囲が無ければクリップ全体）
function originRange(o = S.origin) {
  const m = S.motions.get(o.clip), c = S.clipsByName.get(o.clip);
  return o.range || (m ? [m.src[0], m.src[m.T - 1]] : [c?.start ?? 0, c?.end ?? 0]);
}
// 検索バーの ◎: 今ビューポートに出しているクリップ（比較なら結果の側）と範囲を起点にする
function originFromView() {
  if (!S.cur || S.view === 'doll') return toast('クリップを開いてください', true);
  if (S.joined) return toast('つないだプレビューは起点にできません。結果の「ここから探す」か、クリップを開いてください', true);
  setOrigin({ clip: S.cur.name, range: S.range, frame: curFrame() });
  S.originLive = !S.compare;
  toast(`起点: ${clipLabel(S.cur.name)}`, false, 1500);
}
// 結果 i を起点にする（検索はまだしない）
function originFromResult(i) {
  const r = S.results[i]; if (!r) return;
  const full = S.query?.mode === 'transition' || !isSearchQuery(S.query);
  setOrigin({ clip: r.clip, range: full ? null : [r.start, r.end], frame: S.query?.mode === 'transition' ? r.src_frame ?? null : null });
  S.originLive = false;
  toast(`起点: ${clipLabel(r.clip)}${S.origin.range ? ` ${fmtF(r.start)}–${fmtF(r.end)}` : ''}`, false, 1800);
}
const MODE_INFO = { similar: ['range', '似た動き'], poses: ['poses', 'ポーズ'], trajectory: ['curve', '軌跡'], transition: ['link', '接続'], filter: ['filter', '条件'],
  dupes: ['copy', '重複'], shelf: ['list', '一覧'], collection: ['star', 'お気に入り'], map: ['scatter', '分布マップ'] };
const hasFilter = (f) => !!(f && (f.tags?.length || Object.keys(f.conds || {}).length));
// 検索バー: 起点（またはそのモードの入力）・条件の要約・入力のあるタブの印。結果の見出しの「条件が変わった」も合わせて直す
function renderQueryDesc() {
  const md = mode(), o = S.origin, el = $('qOrigin');
  const pick = `<button class="icon-btn xs" id="btnOriginHere" title="今開いているクリップ（範囲）を起点にする。比較・つないだプレビューのときは結果の側">${icon('target')}</button>`;
  let html, empty = false;
  if (md === 'filter') html = `${icon('filter')}<span class="qs">${esc(filterDesc(getFilter(true)))}</span>`;
  else if (md === 'trajectory') {
    const n = S.traj.points.length;
    html = `${icon('curve')}<span class="ql">描いた軌跡</span><span class="q">${esc($('trajPart').selectedOptions[0].textContent)}</span>`;
    if (!n) { html = `${icon('curve')}<span>［詳細］の［描く］で描いてください</span>`; empty = true; }
  } else if (md === 'poses' && poseSrc() === 'doll') {
    const n = S.dollPoses.length;
    html = n ? `${icon('doll')}<span class="ql">人形のポーズ</span><span class="q">${n} 個</span>` : `${icon('doll')}<span>人形の姿勢を［詳細］で足してください</span>`;
    empty = !n;
  } else if (md === 'poses') {
    const n = S.pins.length;
    html = n ? `${icon('pin')}<span class="ql">ポーズ</span><span class="q">${esc(clipLabel(S.pinsClip))}</span><span class="qs">${S.pins.map(fmtF).join(' · ')}</span>`
      : `${icon('pin')}<span>タイムラインで P（今のフレームをポーズに）</span>`;
    empty = !n;
  } else if (md === 'transition' && S.useChain && S.chain) {
    html = `${icon('lock')}<span class="ql">起点</span><span class="q">つなぎの列（${S.chain.segs.length} 本）</span><span class="qs">最後 → ${$('transAnywhere').checked ? '候補のどこか' : '候補の冒頭'}</span>${pick}`;
  } else if (!o) {
    html = `<span>起点: クリップを開いてください</span>${pick}`; empty = true;
  } else {
    let sub;
    if (md === 'transition') {
      const here = $('transAtCur').checked ? (o.frame != null ? `${fmtF(o.frame)} f` : '今のフレーム') : null, cand = $('transAnywhere').checked ? '候補のどこか' : null;
      sub = transDir() === 'next' ? `${here || '末尾'} → ${cand || '候補の冒頭'}` : `${cand || '候補の末尾'} → ${here || '冒頭'}`;
    } else {
      const [a, b] = originRange(o), m = S.motions.get(o.clip);
      sub = `${o.range ? `${fmtF(a)}–${fmtF(b)}` : '全体'}${m ? ` ・ ${((srcToIdx(m, b) - srcToIdx(m, a)) / m.fps).toFixed(2)}s` : ''}`;
    }
    html = `${icon('lock')}<span class="ql">起点</span><span class="q" title="${esc(o.clip)}">${esc(clipLabel(o.clip))}</span><span class="qs">${sub}</span>${pick}`;
  }
  el.innerHTML = html; el.classList.toggle('empty', empty);
  el.title = md === 'similar' || md === 'transition' ? '検索の起点です。結果を開いても変わりません（ライブラリから開いたクリップ・◎・結果の「ここから探す」で変わります）' : '';
  // 条件の要約
  const chips = [];
  if (isMulti() && $('optSources').value) chips.push(`インデックス ${$('optSources').value}`);
  if (md === 'transition') { chips.push(transDir() === 'next' ? '後につなぐ' : '前につなぐ'); if ($('transAnywhere').checked) chips.push('途中にも入る'); }
  if ($('optBody').value) chips.push($('optBody').selectedOptions[0].textContent);
  if (md !== 'filter' && md !== 'trajectory' && $('optSkeleton').value) chips.push($('optSkeleton').selectedOptions[0].textContent);
  if ((md === 'similar' || md === 'poses') && $('optSearchMirror').checked) chips.push('左右反転も');
  if (md !== 'filter' && hasFilter(getFilter())) chips.push(`絞り込み: ${filterDesc(getFilter())}`);
  $('qChips').innerHTML = chips.map((c) => `<span class="chip" title="${esc(c)}">${esc(c)}</span>`).join('');
  // 入力のあるタブに印
  const filled = { similar: !!o, transition: !!o || (S.useChain && !!S.chain), poses: S.pins.length > 0 || S.dollPoses.length > 0, trajectory: S.traj.points.length > 0, filter: hasFilter(getFilter(true)) };
  document.querySelectorAll('input[name=mode]').forEach((r) => r.closest('label').classList.toggle('filled', !!filled[r.value]));
  const [ic, lb] = MODE_INFO[md];
  $('qdTitle').innerHTML = `${icon(ic)} ${lb}の条件`;
  renderResultQuery();
}
$('qOrigin').addEventListener('click', (e) => { if (e.target.closest('#btnOriginHere')) originFromView(); });
// ピン留めしたポーズは、ピンを打ったクリップのもの（結果を開いても消えない。別のクリップで P を押すと、そのクリップで始め直す）
function renderPins() {
  const pins = S.pins;
  $('pinList').innerHTML = (pins.length ? `<li class="muted small" title="${esc(S.pinsClip)}">${icon('pin')} ${esc(clipLabel(S.pinsClip))}</li>` : '') + pins.map((f, i) => `<li><span class="n">${i + 1}</span><a data-go="${f}">${fmtF(f)}</a>
    <span class="acts"><button class="icon-btn xs" data-up="${i}" title="前へ">${icon('up')}</button><button class="icon-btn xs" data-del="${i}" title="外す">${icon('x')}</button></span></li>`).join('') ||
    `<li class="empty">${icon('pin')} タイムラインで P</li>`;
  renderQueryDesc();
  drawTimeline();
}
$('pinList').addEventListener('click', (e) => {
  const t = e.target.closest('[data-go],[data-del],[data-up]'); if (!t) return;
  if (t.dataset.go) guard(async () => {
    if (S.cur?.name !== S.pinsClip || S.joined || S.view === 'doll') await openClip(S.pinsClip, { keepResult: true, origin: false });
    setPlaying(false); setT(srcToIdx(S.cur, +t.dataset.go));
  });
  if (t.dataset.del) { S.pins.splice(+t.dataset.del, 1); renderPins(); }
  if (t.dataset.up && +t.dataset.up > 0) { const i = +t.dataset.up; [S.pins[i - 1], S.pins[i]] = [S.pins[i], S.pins[i - 1]]; renderPins(); }
});
function addPin() {
  if (!S.cur || S.view === 'doll') return;
  if (S.joined) return toast('つないだプレビューではポーズを取れません。クリップを開いてください', true);
  if (S.pinsClip !== S.cur.name) { S.pins = []; S.pinsClip = S.cur.name; }
  const f = curFrame();
  if (!S.pins.includes(f)) S.pins.push(f);
  document.querySelector('input[name=mode][value=poses]').checked = true;
  document.querySelector('input[name=poseSrc][value=clip]').checked = true;
  updateModeUI();
  renderPins();
  toast(`ポーズ ${S.pins.length}: フレーム ${fmtF(f)}`, false, 1500);
}

// 検索の指定 {route, body, q, label, doll?, dollPoses?} を今の画面の入力から作る
function searchCommon() {
  return { clip: S.origin?.clip, top: +$('optTop').value || 20, skeleton: $('optSkeleton').value, body_type: $('optBody').value, mirror: $('optSearchMirror').checked, weights: weights(), filter: getFilter(), sources: isMulti() && $('optSources').value ? [$('optSources').value] : [] };
}
const clipLabel = (name) => { const c = S.clipsByName.get(name); return c ? shortName(c) : String(name).replace(/^外部:/, ''); };
function buildSearchSpec() {
  const md = mode(), src = poseSrc(), o = S.origin;
  if (md === 'transition' && S.useChain && S.chain) return chainSpec();
  if ((md === 'similar' || md === 'transition') && !o) throw new Error('起点がありません。クリップを開いてください');
  const common = searchCommon();
  if (md === 'transition') {
    const dir = transDir();
    const atCur = $('transAtCur').checked, anywhere = $('transAnywhere').checked, f = atCur ? o.frame : null;
    if (atCur && f == null) throw new Error('起点のクリップを開いて、つなぐフレームを選んでください');
    return { route: 'search/transition', body: { ...common, direction: dir, weights: transWeights(), frame: f, anywhere },
      q: { mode: 'transition', clip: o.clip, direction: dir, frame: f, anywhere, tags: common.filter?.tags || [] },
      label: `接続: ${clipLabel(o.clip)} の${atCur ? ` ${fmtF(f)} ` : ''}${dir === 'next' ? '後' : '前'}${anywhere ? '（候補の途中も）' : ''}` };
  }
  if (md === 'filter') {
    const f = getFilter(true);
    return { route: 'search/filter', body: { filter: f, sources: common.sources, body_type: common.body_type }, q: { mode: 'filter', desc: filterDesc(f), conds: f.conds || {} }, label: `条件: ${filterDesc(f)}` };
  }
  if (md === 'trajectory') {
    const pts = trajQueryPoints();
    const [part, side] = $('trajPart').value.split(':');
    const partLabel = $('trajPart').selectedOptions[0].textContent;
    return { route: 'search/trajectory', body: { ...common, points: pts, part, side, view: $('trajView').value, duration: [+$('trajDurMin').value, +$('trajDurMax').value], position: $('trajPos').checked },
      q: { mode: 'trajectory', clip: '<軌跡>', points: pts, partLabel, view: $('trajView').value }, label: `軌跡: ${partLabel}（${$('trajView').selectedOptions[0].textContent}）` };
  }
  if (md === 'poses' && src === 'doll') {
    if (!S.doll) throw new Error('人形を作ってください');
    if (!S.dollPoses.length) throw new Error('人形のポーズを足してください（＋ 今の姿勢をポーズに足す）');
    const d = S.doll, n = S.dollPoses.length;
    return { route: 'search/doll', body: { ...common, doll: { joints: d.joints, parents: d.parents, rest: nest(d.rest) }, poses: S.dollPoses.map(nest), min_gap: +$('minGap').value, max_gap: +$('maxGap').value },
      q: { clip: '<人形>', mode: 'poses', pins: [...Array(n).keys()], start: 0, end: n - 1 },
      doll: { joints: d.joints, parents: d.parents, role: d.role, effectors: d.effectors, effector_of: d.effector_of, hub: d.hub, L: d.L },
      dollPoses: S.dollPoses.map((p) => Array.from(p)), label: `人形のポーズ ${n} 個（${d.label || ''}）` };
  }
  if (md === 'poses') {
    const pins = S.pins.slice();
    if (!pins.length) throw new Error('ポーズをピン留めしてください（P キー）');
    return { route: 'search/poses', body: { ...common, clip: S.pinsClip, frames: pins, min_gap: +$('minGap').value, max_gap: +$('maxGap').value, velocity_weight: +$('velW').value },
      q: { clip: S.pinsClip, mode: 'poses', pins, start: Math.min(...pins), end: Math.max(...pins) }, label: `ポーズ ${pins.length} 個: ${clipLabel(S.pinsClip)}` };
  }
  const rg = originRange(o);
  return similarSpec(o.clip, rg[0], rg[1], common);
}
function similarSpec(clip, start, end, common = searchCommon()) {
  return { route: 'search/similar', body: { ...common, clip, start, end }, q: { clip, mode: 'similar', start, end }, label: `似た動き: ${clipLabel(clip)} ${fmtF(start)}〜${fmtF(end)}` };
}
async function runSearch() {
  if (!S.state?.has_index) return toast('インデックスを開いてください', true);
  let spec;
  try { spec = buildSearchSpec(); } catch (e) { return toast(e.message, true, 6000); }
  await execSearch(spec);
}
// 検索を実行して結果を出す（履歴からの再実行・「これに似たもの」も同じ）。
// 結果には検索した時点の条件（spec・入力の写し）を残す。あとで検索バーを変えても、結果は勝手には変わらない
async function execSearch(spec, { record = true } = {}) {
  $('btnSearch').disabled = true; $('searchMsg').textContent = '検索中…';
  try {
    const res = await api(spec.route, spec.body);
    const q = { ...spec.q };
    if (spec.route === 'search/filter') {
      res.results = res.results.map((x) => {
        const c = S.clipsByName.get(x.clip) || {};
        return { clip: x.clip, source: x.source, local: x.local, file: c.file, start: c.start ?? 0, end: c.end ?? 0, start_sec: 0, end_sec: c.duration ?? x.stats.duration, score: null, stats: x.stats, tags: x.tags, same_skeleton: true };
      });
      q.total = res.total;
    }
    if (spec.doll) q.motion = motionFromDoll(spec.doll, spec.dollPoses.map((p) => Float32Array.from(p)));
    const f = spec.body.filter || {};
    if (spec.route !== 'search/filter' && (f.conds || f.tags)) q.filtered = filterDesc(f);
    Object.assign(q, { key: specKey(spec), at: Date.now(), body: spec.body, ui: spec.ui || snapUI() });
    $('searchMsg').textContent = '';
    q.seconds = res.seconds;
    if (record) recordSearch(spec, q.ui, res.results.length);
    if (!$('optQPin').checked) setDrawer(false);
    const open = res.results.length > 0;
    await setResults(q, res.results, { view: !open });
    showTab('results');
    if (open) { setPlaying(false); await openResult(0, { play: false }); }    // 検索したときは止めたまま見せる（再生は Space か結果を選び直す）
  } catch (e) {
    $('searchMsg').textContent = ''; toast(e.message, true, 6000);
  } finally { $('btnSearch').disabled = false; }
}
// 結果から「これに似たもの」を探す（その区間を起点にして、すぐ探す）
function searchFromResult(i) {
  const r = S.results[i]; if (!r) return;
  setOrigin({ clip: r.clip, range: [r.start, r.end] });
  document.querySelector('input[name=mode][value=similar]').checked = true;
  return guard(async () => { await onModeChanged(); await execSearch(similarSpec(r.clip, r.start, r.end)); });
}

// ---- 操作の履歴（‹ ›）: 結果の一覧を出したこと・結果を選んだことを残し、戻る・進むで元の一覧と選んだ結果に戻す ----
const NAV_MAX = 100;
function navPush(q, results) {
  const nv = S.nav, cur = nv.list[nv.pos];
  const shelf = q.mode === 'shelf' ? { kind: SHELF.kind, value: SHELF.value, name: $('filterText').value } : null;
  const e = { q, results, sel: -1, shelf, at: Date.now() };
  // 何も選ばずに続けた、同じ棚での名前の打ち直し・分布マップの選び直しは 1 つにまとめる
  const plainMap = (x) => x.mode === 'map' && !x.group && !x.outliers;
  if (cur && cur.sel < 0 && ((q.mode === 'shelf' && cur.q.mode === 'shelf' && cur.shelf?.kind === SHELF.kind && cur.shelf?.value === SHELF.value) || (plainMap(q) && plainMap(cur.q)))) {
    nv.list[nv.pos] = e; return;
  }
  nv.list = [...nv.list.slice(0, nv.pos + 1), e].slice(-NAV_MAX);
  nv.pos = nv.list.length - 1;
}
function navSel(i) {
  const nv = S.nav, cur = nv.list[nv.pos];
  if (!cur || cur.q !== S.query || cur.sel === i) return;
  if (cur.sel < 0) { cur.sel = i; renderHistPanel(); return; }      // 一覧を出して最初に選んだものは、同じ行にまとめる
  nv.list = [...nv.list.slice(0, nv.pos + 1), { ...cur, sel: i, at: Date.now() }].slice(-NAV_MAX);
  nv.pos = nv.list.length - 1;
  renderResultQuery(); renderHistPanel();
}
async function navGo(i) {
  const nv = S.nav, e = nv.list[i]; if (!e || i === nv.pos && S.query === e.q && S.selResult === e.sel) return;
  nv.pos = i;
  if (e.shelf) {
    $('filterText').value = e.shelf.name || '';
    Object.assign(SHELF, { kind: e.shelf.kind, value: e.shelf.value });
  }
  if (e.q.mode === 'collection' && CL.list.some((c) => c.name === e.q.desc)) { CL.sel = e.q.desc; renderCollections(); }
  await setResults(e.q, e.results, { nav: false, view: e.sel < 0 });
  showTab('results');
  if (e.sel >= 0) await openResult(e.sel, { nav: false });
}
const navStep = (d) => guard(() => navGo(S.nav.pos + d));
// 検索バーと詳細の入力の写し（描いた軌跡・人形のポーズは大きいので写さない）
function snapUI() {
  const vals = {};
  $('qdrawer').querySelectorAll('input[id], select[id]').forEach((el) => { vals[el.id] = el.type === 'checkbox' ? el.checked : el.value; });
  return { mode: mode(), poseSrc: poseSrc(), transDir: transDir(), origin: S.origin && { ...S.origin, range: S.origin.range && [...S.origin.range] },
    useChain: !!S.useChain, pins: S.pins.slice(), pinsClip: S.pinsClip, vals, weights: weights(), transWeights: transWeights(), filter: getFilter(true) };
}
async function restoreUI(u) {
  if (!u) return;
  for (const [id, v] of Object.entries(u.vals)) { const el = $(id); if (!el) continue; if (el.type === 'checkbox') el.checked = v; else el.value = v; }
  document.querySelector(`input[name=mode][value=${u.mode}]`).checked = true;
  document.querySelector(`input[name=poseSrc][value=${u.poseSrc}]`).checked = true;
  document.querySelector(`input[name=transDir][value=${u.transDir}]`).checked = true;
  $('weights').querySelectorAll('input').forEach((i) => { if (u.weights[i.dataset.g] != null) { i.value = u.weights[i.dataset.g]; i.nextElementSibling.textContent = (+i.value).toFixed(1); } });
  $('transWeights').querySelectorAll('input').forEach((i) => { if (u.transWeights[i.dataset.k] != null) { i.value = u.transWeights[i.dataset.k]; i.nextElementSibling.textContent = (+i.value).toFixed(2); } });
  $('statRows').innerHTML = '';
  for (const [k, [lo, hi]] of Object.entries(u.filter.conds || {})) {
    addStatRow(k);
    const ins = $('statRows').querySelectorAll(`input[data-k="${k}"]`), sl = $('statRows').querySelector(`select[data-k="${k}"]`);
    if (sl) sl.value = `${lo},${hi}`;
    else { ins[0].value = lo ?? ''; ins[1].value = hi ?? ''; }
  }
  document.activeElement?.blur?.();
  $('filterTags').value = (u.filter.tags || []).join(', ');
  renderStatRows();
  if (u.pinsClip) { S.pins = u.pins.slice(); S.pinsClip = u.pinsClip; }
  S.origin = u.origin && { ...u.origin, range: u.origin.range && [...u.origin.range] };
  S.useChain = u.useChain;
  S.originLive = !!S.origin && !S.compare && !S.joined && S.cur?.name === S.origin.clip && sameRange(S.origin.range, S.range);
  await onModeChanged();
  renderPins();
  toast('検索した時点の条件に戻しました', false, 1800);
}
// 結果の一覧の要約: [アイコン, 種類, 起点・条件の HTML]（結果の見出し・操作の履歴・検索の履歴で同じものを使う）
function describeQuery(q = {}) {
  const [ic, lb] = MODE_INFO[q.mode] || ['search', '検索'];
  const cl = (c) => `<span class="qc">${esc(clipLabel(c))}</span>`;
  let sub;
  if (q.mode === 'transition') sub = `${q.chain ? '列の最後の ' : ''}${cl(q.clip)} ${q.frame != null ? `${fmtF(q.frame)} f` : q.direction === 'next' ? 'の後' : 'の前'}`;
  else if (q.mode === 'trajectory') sub = `描いた軌跡（${esc(q.partLabel)}）`;
  else if (q.motion || q.clip === '<人形>') sub = `人形のポーズ ${q.pins?.length ?? ''} 個`;
  else if (q.mode === 'poses') sub = `${cl(q.clip)} ポーズ ${q.pins.map(fmtF).join(' · ')} f`;
  else if (q.mode === 'similar') sub = `${cl(q.clip)} ${fmtFr(q.start, q.end)}`;
  else if (q.mode === 'dupes') sub = 'ほぼ同じ動きの組';
  else if (q.mode === 'shelf') {      // 左のパネルで選んだもの（タグ walk → 「タグ」walk）
    const lbk = { src: 'インデックス', skel: '骨格', body: '骨格', tag: 'タグ' }[q.kind];
    return [q.icon || ic, lbk || lb, esc((q.desc || '').replace(/^(タグ|インデックス) /, ''))];
  }
  else sub = esc(q.desc || '');
  return [q.icon || ic, lb, sub];
}
// 時刻: 今日なら 10:32、昨日なら「昨日 10:32」、それより前なら 12/3
function fmtWhen(t) {
  if (!t) return '';
  const d = new Date(t), now = new Date(), day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const hm = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  const dd = Math.round((day(now) - day(d)) / 864e5);
  return dd === 0 ? hm : dd === 1 ? `昨日 ${hm}` : `${d.getMonth() + 1}/${d.getDate()}`;
}
// 戻る・進む・履歴の一覧のボタン
function navBar() {
  const nv = S.nav, n = nv.list.length;
  return `<span class="hist"><button class="icon-btn xs" data-nav="-1" title="戻る: 前の結果の一覧・選んでいた結果に戻る（Alt+←）" ${nv.pos <= 0 ? 'disabled' : ''}>${icon('back')}</button>` +
    `<button class="icon-btn xs" data-nav="1" title="進む（Alt+→）" ${nv.pos >= n - 1 ? 'disabled' : ''}>${icon('fwd')}</button>` +
    `<button class="icon-btn xs ${HP.open ? 'on' : ''}" data-nav="list" title="操作の履歴と前の検索の一覧（H）">${icon('clock')}</button></span>`;
}
// 結果の見出し: どの条件で・いつ出した結果か。検索バーの条件が変わっていれば知らせる（結果はそのまま）。
// 検索ではない一覧（棚・お気に入り・分布マップ）のときは、戻る・進むと履歴のボタンだけを出す
function renderResultQuery() {
  const el = $('resultQuery'), q = S.query;
  if (!q?.key) {
    const any = S.nav.list.length > 1 || HP.open || SH.history.some(forThisIndex) || SH.saved.some(forThisIndex);
    el.classList.toggle('hidden', !any);
    el.classList.add('slim');
    if (any) el.innerHTML = `<div class="r1"><span class="spacer"></span>${navBar()}</div>`;
    return;
  }
  el.classList.remove('slim');
  const [ic, lb, sub] = describeQuery(q), u = q.ui, b = q.body || {};
  const chips = [];
  // 既定から変えた条件だけを出す（つなぐ向きは既定でも出す）。件数の上限は、結果が上限に届いたときだけ
  if (q.mode === 'transition') { chips.push(q.direction === 'next' ? '後につなぐ' : '前につなぐ'); if (q.anywhere) chips.push('途中にも入る'); }
  if (b.body_type) chips.push(BODY_GROUP_LABEL[b.body_type] || b.body_type);
  if (b.skeleton) chips.push({ same: '同じ骨格', other: '違う骨格' }[b.skeleton] || b.skeleton);
  if ((q.mode === 'similar' || q.mode === 'poses') && b.mirror === false) chips.push('左右反転なし');
  if (b.top && S.results.length >= b.top) chips.push(`${b.top} 件まで`);
  if (q.filtered) chips.push(`絞り込み: ${q.filtered}`);
  let stale = false;
  try { stale = !!u && specKey(buildSearchSpec()) !== q.key; } catch (e) { stale = false; }
  el.classList.remove('hidden');
  el.innerHTML = `<div class="r1">${icon(ic)}<b>${lb}</b><span class="muted small" title="検索した時刻 ${fmtWhen(q.at)}${q.seconds != null ? `（${q.seconds.toFixed(2)} 秒かかりました）` : ''}">・ ${S.results.length} 件</span><span class="spacer"></span>${navBar()}</div>
    <div class="r2"><span class="ql">${q.mode === 'filter' ? '条件' : '起点'}</span><span class="desc">${sub}</span>
      ${q.clip && !q.clip.startsWith('<') && !q.chain ? `<button class="icon-btn xs" data-rq="open" title="起点のクリップを開く">${icon('play')}</button>` : ''}
      ${u ? `<button class="icon-btn xs" data-rq="restore" title="この検索の条件を検索バーに戻す（描いた軌跡・人形のポーズは戻しません）">${icon('reset')}</button>` : ''}</div>
    ${chips.length ? `<div class="r3">${chips.map((c) => `<span class="chip">${esc(c)}</span>`).join('')}</div>` : ''}
    ${stale ? `<div class="stale">${icon('warn')}<span>条件が変わっています（結果はそのまま）</span><button class="btn" data-rq="run" title="検索バーの条件で検索し直す（Ctrl+Enter）">更新</button></div>` : ''}`;
}
$('resultQuery').addEventListener('click', (e) => {
  const nb = e.target.closest('[data-nav]');
  if (nb) { if (nb.dataset.nav === 'list') showHistPanel(!HP.open); else navStep(+nb.dataset.nav); return; }
  const op = e.target.closest('[data-rq]')?.dataset.rq, q = S.query;
  if (op === 'run') runSearch();
  if (op === 'restore') guard(() => restoreUI(q.ui));
  if (op === 'open') guard(() => openClip(q.clip, { keepResult: true, origin: false, range: q.mode === 'similar' ? [q.start, q.end] : undefined }));
});

// ---- 検索の条件（詳細）の引き出し ----
function setDrawer(on) {
  $('qdrawer').classList.toggle('hidden', !on);
  $('btnQMore').classList.toggle('on', on);
}
$('btnQMore').onclick = () => setDrawer($('qdrawer').classList.contains('hidden'));
$('btnQClose').onclick = () => setDrawer(false);
// 条件を変えたら、検索バーの要約と「条件が変わった」を直す
for (const id of ['qdrawer', 'qbar']) {
  $(id).addEventListener('change', () => renderQueryDesc());
  $(id).addEventListener('input', (e) => { if (e.target.type === 'number' || e.target.type === 'range' || e.target.id === 'filterTags') renderQueryDesc(); });
}

// ---------------------------------------------------------------------------
//  重複・ほぼ同じ動きのクリップ（ライブラリと名前で絞っていれば、その中から探す）
// ---------------------------------------------------------------------------
$('btnDupes').onclick = () => guard(async () => {
  const vis = (S.visibleClips || []).filter((c) => !c.external);
  const all = vis.length === S.state.clips.filter((c) => !c.external).length;
  if (vis.length < 2) return toast('比べるクリップが 2 本以上必要です');
  renderJob(await api('dupes', all ? {} : { names: vis.map((c) => c.name) }));
});
async function showDupes() {
  const r = await api('dupes');
  if (!r.results) return;
  await setResults({ mode: 'dupes', total: r.total }, r.results);
  showTab('results');
  toast(r.results.length ? `重複の候補が ${r.results.length} 組見つかりました` : '重複は見つかりませんでした', false, 2500);
}

// ---------------------------------------------------------------------------
//  提案タグの一括確認（タイルで並べ、採用・却下する）
// ---------------------------------------------------------------------------
const RV = { list: [], tiles: [], obs: null };
async function openReview() {
  const tag = $('reviewTag').value || '';
  const r = await api('suggestions?' + qs({ tag }));
  RV.list = r.results;
  const total = Object.values(r.counts).reduce((a, b) => a + b, 0);
  $('reviewTag').innerHTML = `<option value="">すべてのタグ（${total}）</option>` +
    Object.entries(r.counts).sort((a, b) => b[1] - a[1]).map(([t, n]) => `<option value="${esc(t)}">${esc(t)}（${n}）</option>`).join('');
  $('reviewTag').value = r.counts[tag] ? tag : '';
  closeOverlays('review');
  $('review').classList.remove('hidden');
  renderReview();
}
function renderReview() {
  RV.obs?.disconnect(); RV.tiles = [];
  $('reviewInfo').textContent = RV.list.length ? `${RV.list.length} 件・一致度の高い順` : '';
  $('reviewGrid').innerHTML = RV.list.map((t, i) => `<div class="tile" data-i="${i}" title="${esc(t.clip)} ${fmtF(t.start)}–${fmtF(t.end)}（例 ${t.examples || 1} 件から）">
    <canvas></canvas><div class="cap"><div class="top"><span class="chip sug">${esc(t.tag)}</span>${srcChip(t.source)}<span class="name">${esc(shortName(t))}</span></div>
    <div class="sub"><span>${fmtF(t.start)}–${fmtF(t.end)}</span><span title="一致度（ほかのクリップと比べた近さ。正しい確率ではありません）">${((t.confidence ?? 0) * 100).toFixed(0)}%</span></div>
    <div class="verdict"><button class="btn ok" data-v="accept" title="採用（人のタグにする）">${icon('check')}採用</button><button class="btn ng" data-v="reject" title="却下（次に提案を作っても出さない）">${icon('x')}却下</button></div></div></div>`).join('') ||
    '<div class="muted center" style="grid-column:1/-1;padding:30px">確認する提案はありません。［提案を作る］で作ります</div>';
  RV.obs = new IntersectionObserver((ents) => ents.forEach((en) => {
    if (!en.isIntersecting) return;
    RV.obs.unobserve(en.target);
    const t = RV.list[+en.target.dataset.i];
    const tl = { el: en.target, cv: en.target.querySelector('canvas'), t0: t.start_sec, t1: Math.max(t.end_sec, t.start_sec + 1e-3), pv: null };
    RV.tiles[+en.target.dataset.i] = tl;
    getPreview(t.clip).then((pv) => { tl.pv = pv; queueDraw(tl); }).catch(() => {});
  }), { root: $('review') });
  $('reviewGrid').querySelectorAll('.tile').forEach((el) => RV.obs.observe(el));
}
async function reviewOps(items, op) {
  if (!items.length) return;
  await api('tags/bulk', { ops: items.map((t) => ({ op, clip: t.clip, tag: t.tag, start: t.start })) });
  const gone = new Set(items);
  RV.list = RV.list.filter((t) => !gone.has(t));
  renderReview(); refreshState(); loadTags();
  toast(`${items.length} 件を${op === 'accept' ? '採用' : '却下'}しました`, false, 2000);
}
function closeReview() { $('review').classList.add('hidden'); RV.obs?.disconnect(); tileState.hover = null; }
$('btnReview').onclick = () => guard(openReview);
$('reviewTag').addEventListener('change', () => guard(openReview));
$('reviewClose').onclick = closeReview;
$('reviewAcceptAll').onclick = () => guard(() => reviewOps(RV.list.slice(), 'accept'));
$('reviewRejectAll').onclick = () => guard(() => reviewOps(RV.list.slice(), 'reject'));
$('reviewGrid').addEventListener('click', (e) => {
  const el = e.target.closest('.tile'); if (!el) return;
  const t = RV.list[+el.dataset.i];
  const v = e.target.closest('[data-v]')?.dataset.v;
  if (v) return guard(() => reviewOps([t], v));
  closeReview();
  guard(async () => { await openClip(t.clip, { range: [t.start, t.end] }); showTab('tags'); });
});
$('reviewGrid').addEventListener('mouseover', (e) => {
  const el = e.target.closest('.tile'); const tl = el && RV.tiles[+el.dataset.i];
  if (tl === tileState.hover) return;
  if (tileState.hover) drawTile(tileState.hover);
  tileState.hover = tl || null;
  if (tl) { tl.start = performance.now(); requestAnimationFrame(animTile); }
});
$('reviewGrid').addEventListener('mouseleave', () => { if (tileState.hover) drawTile(tileState.hover); tileState.hover = null; });

// ---------------------------------------------------------------------------
//  コレクション（見つけたクリップの区間を名前を付けた箱にまとめる。インデックスのフォルダに保存）
// ---------------------------------------------------------------------------
const CL = { list: [], sel: 'お気に入り', naming: null };
async function loadCollections(data) {
  if (!data && !S.state?.has_index) { CL.list = []; renderCollections(); return; }
  CL.list = (data || await api('collections')).collections;
  if (!CL.list.some((c) => c.name === CL.sel)) CL.sel = CL.list[0]?.name || 'お気に入り';
  renderCollections();
}
const curCol = () => CL.list.find((c) => c.name === CL.sel) || { name: CL.sel, items: [] };
function renderCollections() {
  $('colSel').innerHTML = CL.list.map((c) => `<option value="${esc(c.name)}">${esc(c.name)}（${c.items.length}）</option>`).join('');
  $('colSel').value = CL.sel;
  const items = curCol().items;
  $('colList').innerHTML = items.map((x, i) => `<li data-i="${i}">
    <div class="top">${srcChip(x.source)}<span class="name" title="${esc(x.file || '')}">${esc(shortName(x))}</span>
      <span class="rowacts"><button class="icon-btn xs" data-op="remove" title="このリストから外す">${icon('x')}</button></span></div>
    <div class="sub"><span>${fmtF(x.start)}–${fmtF(x.end)}</span><span>${(x.end_sec - x.start_sec).toFixed(2)}s</span></div></li>`).join('') ||
    `<li class="muted small">結果の ${icon('star')} か［今の範囲を足す］で加えます</li>`;
  $('colCount').textContent = items.length || '';
  $('btnColDel').disabled = $('btnColRename').disabled = CL.sel === 'お気に入り';
}
async function addToCollection(clip, start, end) {
  await loadCollections(await api('collections/add', { name: CL.sel, clip, start, end }));
  toast(`「${CL.sel}」に足しました`, false, 1800);
}
$('colSel').addEventListener('change', () => { CL.sel = $('colSel').value; renderCollections(); renderResults(); });
$('colList').addEventListener('click', (e) => {
  const li = e.target.closest('li[data-i]'); if (!li) return;
  const x = curCol().items[+li.dataset.i];
  if (e.target.closest('[data-op=remove]')) return guard(async () => loadCollections(await api('collections/remove', { name: CL.sel, clip: x.clip, start: x.start })));
  guard(() => openClip(x.clip, { range: [x.start, x.end] }));
});
$('btnColAdd').onclick = () => guard(async () => {
  if (!S.cur || S.cur.joined || S.cur.name.startsWith('外部:')) throw new Error('インデックスのクリップを開いてください');
  const rg = S.range || [S.cur.src[0], S.cur.src[S.cur.T - 1]];
  await addToCollection(S.cur.name, rg[0], rg[1]);
});
function askColName(mode) {
  CL.naming = mode;
  $('colNameRow').classList.remove('hidden');
  $('colName').value = mode === 'rename' ? CL.sel : ''; $('colName').focus(); $('colName').select();
}
async function colNameOk() {
  const name = $('colName').value.trim(); if (!name) return;
  if (CL.naming === 'rename') await loadCollections(await api('collections/rename', { name: CL.sel, new: name }));
  else await loadCollections(await api('collections/create', { name }));
  CL.sel = name; $('colNameRow').classList.add('hidden'); renderCollections();
}
$('btnColNew').onclick = () => askColName('new');
$('btnColRename').onclick = () => askColName('rename');
$('colNameOk').onclick = () => guard(colNameOk);
$('colName').addEventListener('keydown', (e) => { if (e.key === 'Enter') guard(colNameOk); if (e.key === 'Escape') $('colNameRow').classList.add('hidden'); });
$('btnColDel').onclick = () => guard(async () => {
  if (curCol().items.length && $('btnColDel').dataset.armed !== '1') {   // 中身があるときは 2 回押しで消す
    $('btnColDel').dataset.armed = '1'; toast(`もう一度押すと「${CL.sel}」を消します（クリップは消えません）`, false, 3000);
    setTimeout(() => { $('btnColDel').dataset.armed = ''; }, 3000); return;
  }
  $('btnColDel').dataset.armed = '';
  await loadCollections(await api('collections/delete', { name: CL.sel }));
});
$('btnColTiles').onclick = () => guard(async () => {
  const c = curCol(); if (!c.items.length) return toast('このリストは空です');
  await setResults({ mode: 'collection', desc: c.name }, c.items.map((x) => ({ ...x })));
  setTiles(true); showTab('results');
});

// ---------------------------------------------------------------------------
//  履歴の一覧（結果の見出しの時計のボタンで開く）
//  ・操作の履歴: この画面で出した結果の一覧と選んだ結果（クリックでそこに戻る）
//  ・保存した検索・検索の履歴: ホームフォルダの設定に残し、次に開いたときも使える（クリックでもう一度検索）
// ---------------------------------------------------------------------------
const HIST_MAX = 30;
const SH = { history: [], saved: [] };
const HP = { open: false, more: false };
async function loadSearches() {
  const v = (await api('prefs?' + qs({ key: 'searches' }))).value || {};
  SH.history = v.history || []; SH.saved = v.saved || [];
  renderSearches();
}
const saveSearches = () => api('prefs', { key: 'searches', value: { history: SH.history, saved: SH.saved } }).catch(() => {});
const specKey = (sp) => JSON.stringify([sp.route, sp.body]);
// 同じ起点から重みなどを変えて続けた検索は、検索の履歴では 1 つにまとめる（新しい方を残す。‹ › ではどれにも戻れる）
const originKey = (sp) => { const q = sp.q || {}; return q.clip && !q.clip.startsWith('<') ? JSON.stringify([sp.route, q.mode, q.clip, q.start, q.end, q.pins, q.direction, q.frame, !!q.chain]) : null; };
function recordSearch(spec, ui, n) {
  const k = specKey(spec), ok = originKey(spec), top = SH.history.find(forThisIndex);
  const { name, ...sp } = spec;
  SH.history = [{ ...sp, ui, n, at: Date.now(), index: indexKey() },
    ...SH.history.filter((h) => specKey(h) !== k && !(h === top && ok && originKey(h) === ok))].slice(0, HIST_MAX);
  saveSearches(); renderSearches();
}
// 履歴・保存した検索は、その検索をしたインデックス（ワークスペース）を開いているときだけ出す（クリップの名前が違うため）。
// 0.18.0 までの履歴（インデックスの記録が無いもの）はいつも出す
const forThisIndex = (h) => !h.index || h.index === indexKey();
function renderSearches() { renderResultQuery(); renderHistPanel(); }
function showHistPanel(on) {
  HP.open = on; HP.more = false;
  if (on) showTab('results');
  renderSearches();
}
function renderHistPanel() {
  const el = $('histPanel');
  el.classList.toggle('hidden', !HP.open);
  if (!HP.open) return;
  const nv = S.nav;
  const navRows = nv.list.map((e, i) => {
    const [ic, lb, sub] = describeQuery(e.q), r = e.sel >= 0 && e.results[e.sel];
    const n = e.q.mode === 'shelf' ? e.q.total : e.results.length;
    return `<li data-nav-i="${i}" class="${i === nv.pos ? 'cur' : ''}" title="${i === nv.pos ? '今の表示' : 'クリックでこの一覧（と選んでいた結果）に戻る'}">${icon(ic)}
      <div class="body"><div class="l1"><b>${lb}</b><span class="desc">${sub}</span></div>
      ${r ? `<div class="l2">${icon('play')}${e.q.mode === 'transition' ? '候補' : '結果'} ${e.sel + 1}: ${esc(clipLabel(r.clip))}</div>` : ''}</div>
      <span class="tm">${n} 件<br>${fmtWhen(e.at)}</span></li>`;
  }).reverse().join('');
  const row = (h, i, kind) => {
    const [ic, lb, sub] = h.q ? describeQuery(h.q) : ['search', '検索', esc(h.label)];
    const title = kind === 'saved' && h.name ? `<b>${esc(h.name)}</b><span class="desc">${lb}・${sub}</span>` : `<b>${lb}</b><span class="desc">${sub}</span>`;
    return `<li data-kind="${kind}" data-i="${i}" title="クリックでもう一度検索">${icon(kind === 'saved' ? 'star' : ic)}
      <div class="body"><div class="l1">${title}</div></div>
      <span class="tm">${h.n != null ? `${h.n} 件<br>` : ''}${fmtWhen(h.at)}</span>
      <span class="acts">${kind === 'saved' ? `<button class="icon-btn xs" data-op="rename" title="名前を付ける・変える">${icon('pencil')}</button>`
        : `<button class="icon-btn xs" data-op="save" title="保存する（一覧の上に残る）">${icon('star')}</button>`}
      <button class="icon-btn xs" data-op="del" title="消す">${icon('x')}</button></span></li>`;
  };
  const saved = SH.saved.map((h, i) => (forThisIndex(h) ? row(h, i, 'saved') : '')).join('');
  const hist = SH.history.map((h, i) => (forThisIndex(h) ? row(h, i, 'history') : '')).filter(Boolean);
  const HMORE = 8, histShown = HP.more ? hist : hist.slice(0, HMORE);
  el.innerHTML = `<div class="hp-head">${icon('clock')}<b>履歴</b><span class="spacer"></span><button class="icon-btn xs" data-op="close" title="閉じる（Esc）">${icon('x')}</button></div>
    <div class="hp-sec" title="この画面で出した結果の一覧と、選んだ結果（新しい順）">操作の履歴</div>
    <ul class="hp-list">${navRows || '<li class="muted">まだありません</li>'}</ul>
    ${saved ? `<div class="hp-sec">保存した検索</div><ul class="hp-list">${saved}</ul>` : ''}
    <div class="hp-sec" title="前に開いたときの検索も残ります。同じ起点から続けた検索は 1 つにまとめます">検索の履歴</div>
    <ul class="hp-list">${histShown.join('') || '<li class="muted">まだありません</li>'}
      ${hist.length > HMORE && !HP.more ? `<li class="more" data-op="more">ほか ${hist.length - HMORE} 件を出す</li>` : ''}</ul>`;
}
$('histPanel').addEventListener('click', (e) => {
  const op = e.target.closest('[data-op]')?.dataset.op;
  if (op === 'close') return showHistPanel(false);
  if (op === 'more') { HP.more = true; return renderHistPanel(); }
  const nl = e.target.closest('li[data-nav-i]'); if (nl) return guard(() => navGo(+nl.dataset.navI));
  const li = e.target.closest('li[data-kind]'); if (!li) return;
  const list = li.dataset.kind === 'saved' ? SH.saved : SH.history, i = +li.dataset.i, h = list[i];
  if (op === 'del') { list.splice(i, 1); saveSearches(); renderSearches(); return; }
  if (op === 'save') { SH.saved.unshift({ ...h, name: '' }); saveSearches(); renderSearches(); toast('検索を保存しました（鉛筆で名前を付けられます）', false, 2500); return; }
  if (op === 'rename') {
    const body = li.querySelector('.l1');
    body.innerHTML = `<input class="grow" value="${esc(h.name || '')}" placeholder="名前（空なら条件を出す）">`;
    const inp = body.querySelector('input'); inp.focus(); inp.select();
    const done = () => { h.name = inp.value.trim(); saveSearches(); renderSearches(); };
    inp.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') done(); if (ev.key === 'Escape') { ev.stopPropagation(); renderSearches(); } });
    inp.addEventListener('blur', done);
    return;
  }
  if (op || e.target.tagName === 'INPUT') return;
  guard(() => execSearch(h));
});
$('btnSearch').onclick = runSearch;

// ---------------------------------------------------------------------------
//  右: 結果
// ---------------------------------------------------------------------------
function renderResults() {
  renderResultsBody();
  // 検索の結果なら、条件は上の見出し（#resultQuery）に出すので、一覧の上の行は空ける（説明のツールチップは残す）
  if (S.query?.key) $('resultHead').innerHTML = '';
}
function renderResultsBody() {
  $('resultCount').textContent = S.results.length || '';
  renderResultQuery();
  renderSortUI();
  markTiles();
  const q = S.query;
  if (!q) {
    $('resultHead').innerHTML = ''; $('resultHead').title = '';
    $('resultList').innerHTML = '<li class="muted">左のライブラリで選ぶか、検索してください</li>';
    return;
  }
  if (q.mode === 'shelf') {
    $('resultHead').innerHTML = `${icon(q.icon || 'list')} ${esc(q.desc)} ・ ${q.total} 本` + (q.total > S.results.length ? `<span class="muted small">（先頭の ${S.results.length} 本。名前で絞ってください）</span>` : '');
    $('resultHead').title = '左のライブラリで選んだクリップです。名前の欄で絞れます。クリックで開きます';
    $('resultList').innerHTML = S.results.map((r, i) => {
      const c = S.clipsByName.get(r.clip) || { user_tags: [], auto_tags: [] };
      const chips = [...(c.external ? ['<span class="chip ext">外部</span>'] : []), ...c.user_tags.map((t) => `<span class="chip user">${esc(t)}</span>`),
        ...(c.suggested ? [`<span class="chip sug" title="確かめていない提案のタグの数">提案タグ ${c.suggested}</span>`] : []), ...c.auto_tags.map((t) => `<span class="chip auto">${esc(t)}</span>`)];
      return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
      <div class="top">${srcChip(r.source)}<span class="name" title="${esc(r.file || '')}">${esc(shortName(r))}</span><span class="rowacts">${resultActs()}</span></div>
      <div class="sub"><span>${fmtSec(r.end_sec - r.start_sec)}</span>${chips.slice(0, 4).join('')}${chips.length > 4 ? `<span class="chip more">+${chips.length - 4}</span>` : ''}</div></li>`;
    }).join('') || '<li class="muted">ここにクリップはありません</li>';
    return;
  }
  if (q.mode === 'filter' || q.mode === 'collection' || q.mode === 'map') {
    const col = q.mode !== 'filter';
    $('resultHead').innerHTML = col ? `${icon(q.mode === 'map' ? 'scatter' : 'star')} ${esc(q.desc)} ・ ${S.results.length} 件` : `${icon('filter')} ${esc(q.desc)} ・ ${S.results.length} / ${q.total} 本`;
    $('resultHead').title = q.outliers ? '近いクリップまでの距離が、全体の中央値の何倍かの大きい順です。離れていることは、珍しい動きのことも、読み込み・骨格の判定の失敗のこともあります。理由は、近いクリップと比べて特に違う特徴です' : q.group ? `選んだ ${q.n} 本の群に近い順です（特徴の要約で比べます。平面の上の近さとは少し違います）` : '';
    const gtip = '離れ具合（近いクリップまでの距離が、ふつうのクリップの何倍か）';
    const why = (r) => (r.reasons ? `<div class="sub muted">${[...(r.hints || []).map((h) => `<span class="chip">${esc(h)}</span>`), `<span>${esc(r.reasons.map(traitText).join('・'))}</span>`].join('')}</div>` : '');
    $('resultList').innerHTML = resultOrder().map((i) => { const r = S.results[i]; return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
      <div class="top"><span class="rank">${i + 1}</span>${srcChip(r.source)}<span class="name" title="${esc(r.file || '')}">${esc(shortName(r))}</span><span class="rowacts">${resultActs()}</span></div>
      <div class="sub ${col ? '' : 'stats'}">${sortNote(r)}${r.same_skeleton === false ? '<span class="chip" title="選んだ群（1 つの骨格）と骨格が違う">別骨格</span>' : ''}${col ? `<span>${fmtFr(r.start, r.end)}</span><span>${fmtSec(r.end_sec - r.start_sec)}</span>${q.outliers && r.score != null ? `<span title="${gtip}">×${r.score.toFixed(1)}</span>` : ''}` : statSummary(r.stats, q.conds)}</div>${why(r)}</li>`; }).join('') || '<li class="muted">見つかりませんでした</li>';
    return;
  }
  if (q.mode === 'dupes') {
    $('resultHead').innerHTML = `${icon('copy')} 重複の候補 ${S.results.length} 組 ・ ${q.total} 本から`;
    $('resultHead').title = '上のクリップ（青）と下のクリップ（橙）がほぼ同じ動きの組です。上ほど似ています。クリックで並べて再生します';
    $('resultList').innerHTML = S.results.map((r, i) => {
      const badges = [r.identical ? '<span class="chip" title="中身がまったく同じ">同一</span>' : '', r.mirrored ? '<span class="chip" title="左右反転で同じ">反転</span>' : '',
        r.same_skeleton ? '' : '<span class="chip" title="骨格の違うキャラクター">別骨格</span>'].join('');
      return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
        <div class="top"><span class="rank">${i + 1}</span>${srcChip(r.q.source)}<span class="name" style="color:var(--q)" title="${esc(r.q.file || '')}">${esc(shortName(r.q))}</span></div>
        <div class="top"><span class="rank">↔</span>${srcChip(r.source)}<span class="name" title="${esc(r.file || '')}">${esc(shortName(r))}</span>${badges}<span class="rowacts">${resultActs()}</span></div>
        <div class="sub"><span>${fmtSec(r.end_sec - r.start_sec)}</span></div></li>`;
    }).join('') || '<li class="muted">重複は見つかりませんでした</li>';
    return;
  }
  if (q.mode === 'transition') {
    $('resultHead').innerHTML = `${icon('link')} ${q.chain ? '列の最後の ' : ''}<span style="color:var(--q)">${esc(clipLabel(q.clip))}</span>${q.frame != null ? ` ${fmtF(q.frame)} f` : ''} の${q.direction === 'next' ? '後' : '前'}につながる候補${q.anywhere ? '（候補の途中も）' : ''}${q.tags?.length ? `（${q.tags.map(esc).join('・')} の区間${q.anywhere ? 'の中' : q.direction === 'next' ? 'の頭' : 'の終わり'}）` : ''}`;
    $('resultHead').innerHTML += filteredNote(q);
    $('resultHead').title = '上ほどつながりやすい候補です。バーは、この結果の中で一番つながりやすいものを満たんにした長さです。クリックでつないで再生します';
    const parts = S.state?.transition_parts || [];
    const lo = Math.min(...S.results.map((r) => r.cost)), hi = Math.max(...S.results.map((r) => r.cost));
    $('resultList').innerHTML = resultOrder().map((i) => {
      const r = S.results[i], w = hi > lo ? 100 - 85 * (r.cost - lo) / (hi - lo) : 100;
      const badges = [r.self ? '<span class="chip" title="自分自身（ループ・同じクリップの別の所）">自分</span>' : '',
        r.same_skeleton ? '' : r.matched ? '<span class="chip" title="骨格は違うが、末端（脚・腕・頭）の役割が対応する。末端の位置で比べ、つないで再生できます">別骨格</span>'
          : '<span class="chip" title="脚の数などが違う骨格。つなげないので、骨格をまたぐ特徴で比べ、並べて再生します">並べるだけ</span>'].join('');
      const worst = parts.reduce((a, p) => (r.weighted[p.key] > r.weighted[a.key] ? p : a), parts[0] || { key: '' });
      return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
        <div class="top"><span class="rank">${i + 1}</span>${srcChip(r.source)}<span class="name" title="${esc(r.file || '')}">${esc(shortName(r))}</span>${badges}<span class="rowacts">${q.direction === 'next' && r.matched ? `<button class="icon-btn xs" data-act="chain" title="つなぎの列に足して、続きを探す">${icon('plus')}</button>` : ''}${resultActs()}</span></div>
        <div class="sub">${sortNote(r)}<span title="${q.direction === 'next' ? '候補のこのフレームからつなぐ' : '候補のこのフレームまででつなぐ'}（端の止まった余白は読み飛ばす）">${fmtF(r.src_frame)} f ${q.direction === 'next' ? 'から' : 'まで'}</span>${worst?.label ? `<span title="つなぎ目で一番違う項目">一番違う: ${esc(worst.label)}</span>` : ''}</div>
        <div class="bar"><div style="width:${w}%"></div></div></li>`;
    }).join('') || '<li class="muted">候補がありません</li>';
    return;
  }
  const qd = q.mode === 'trajectory' ? `描いた軌跡（${esc(q.partLabel)}）` : q.motion ? `人形のポーズ ${q.pins.length} 個`
    : `<span style="color:var(--q)">${esc(q.clip)}</span> ` + (q.mode === 'poses' ? `ポーズ ${q.pins.map(fmtF).join(', ')}` : `${fmtF(q.start)}〜${fmtF(q.end)}`);
  $('resultHead').innerHTML = qd + filteredNote(q);
  $('resultHead').title = SCORE_TIP + '。クリックで並べて再生、ダブルクリックでそのクリップだけを開きます';
  const sc = S.results.map((r) => r.score);
  const lo = Math.min(...sc), hi = Math.max(...sc);
  $('resultList').innerHTML = resultOrder().map((i) => {
    const r = S.results[i], w = hi > lo ? 100 - 85 * (r.score - lo) / (hi - lo) : 100;
    const badges = [r.mirrored ? '<span class="chip" title="左右反転で見つかった">反転</span>' : '', r.same_skeleton || q.mode === 'trajectory' ? '' : '<span class="chip" title="骨格の違うキャラクター">別骨格</span>'].join('');
    return `<li data-i="${i}" class="${i === S.selResult ? 'sel' : ''}">
      <div class="top"><span class="rank">${i + 1}</span>${srcChip(r.source)}<span class="name" title="${esc(r.file || '')}">${esc(shortName(r))}</span>${badges}<span class="rowacts">${resultActs()}</span></div>
      <div class="sub">${sortNote(r)}${r.pose_frames ? `<span title="それぞれのポーズが一致したフレーム">${icon('pin')}${r.pose_frames.map(fmtF).join(' · ')} f</span>` : `<span title="一致した区間">${fmtFr(r.start, r.end)}</span>`}${r.effector ? `<span title="軌跡が一致した骨（${esc(r.effector)}）">${esc(boneLabel(r.effector))}</span>` : ''}</div>
      <div class="bar" title="${SCORE_TIP}"><div style="width:${w}%"></div></div></li>`;
  }).join('');
}
// ---- 結果の並べ方（結果の中の見方だけを変える。対象を減らすのは［絞り込み］） ----
// 既定は検索の順（似ている順・つながりやすい順）。順位の数字は検索の順のまま
const SORTS = [
  { key: '', label: '似ている順' },
  { key: 'skel', label: '骨格' },
  { key: 'duration', label: '長さ', desc: true },
  { key: 'distance', label: '移動距離', desc: true },
  { key: 'direction', label: '移動の向き', desc: false },
  { key: 'speed_mean', label: '移動の速さ', desc: true },
  { key: 'turn_abs', label: '旋回の大きさ', desc: true },
];
const SORT = { key: '', desc: true };
const canSort = () => S.query && S.query.mode !== 'dupes' && S.results.some((r) => r.stats);
function skelLabelOf(sig) {
  const g = skeletonGroups().find((x) => x.sig === sig);
  return g ? `${BODY_LABEL[bodyTypeOf(sig)]}・${bodyType(g)}・骨 ${g.joints}` : '骨格不明';
}
function sortValue(r) {
  if (SORT.key === 'skel') return S.clipsByName.get(r.clip)?.signature ?? '';
  const v = r.stats?.[SORT.key];
  if (SORT.key === 'direction') return v == null ? null : Math.abs(v);     // 前 → 横 → 後ろ。その場は最後
  return v ?? null;
}
function resultOrder() {
  const ix = S.results.map((r, i) => i);
  if (!SORT.key || !canSort()) return ix;
  if (SORT.key === 'skel') {          // 骨格ごとにまとめる。まとまりは、一番上に来る結果の順。中は検索の順
    const first = new Map();
    ix.forEach((i) => { const k = sortValue(S.results[i]); if (!first.has(k)) first.set(k, i); });
    return ix.sort((a, b) => first.get(sortValue(S.results[a])) - first.get(sortValue(S.results[b])) || a - b);
  }
  const val = ix.map((i) => sortValue(S.results[i])), sg = SORT.desc ? -1 : 1;
  return ix.sort((a, b) => (val[a] == null) - (val[b] == null) || (val[a] == null ? 0 : sg * (val[a] - val[b])) || a - b);
}
// 並べている値を行に出す（なぜその順なのかがわかるように）
function sortNote(r) {
  if (!SORT.key || !canSort()) return '';
  const t = SORT.key === 'skel' ? skelLabelOf(S.clipsByName.get(r.clip)?.signature) : statText(SORT.key, r.stats?.[SORT.key]);
  return `<span class="sortv">${SORT.key === 'skel' || SORT.key === 'direction' ? '' : `${esc(shortStat(SORT.key))} `}${esc(t)}</span>`;
}
function renderSortUI() {
  const on = canSort(), sel = $('resultSort');
  sel.classList.toggle('hidden', !on);
  $('btnSortDir').classList.toggle('hidden', !on || !SORT.key || SORT.key === 'skel');
  if (!on) return;
  const first = S.query.mode === 'transition' ? 'つながりやすい順' : S.query.mode === 'filter' ? '名前の順' : '似ている順';
  sel.innerHTML = SORTS.map((x) => `<option value="${x.key}">${x.key ? x.label : first}</option>`).join('');
  sel.value = SORT.key;
  const up = SORT.key === 'direction' ? '前から' : '小さい順', down = SORT.key === 'direction' ? '後ろから' : '大きい順';
  $('btnSortDir').innerHTML = icon(SORT.desc ? 'down' : 'up');
  $('btnSortDir').title = `${SORT.desc ? down : up}（押すと${SORT.desc ? up : down}）`;
}
function setSort(key, desc) {
  const d = SORTS.find((x) => x.key === key) || SORTS[0];
  Object.assign(SORT, { key: d.key, desc: desc ?? d.desc ?? true });
  renderResults(); renderTiles();
}
$('resultSort').addEventListener('change', () => setSort($('resultSort').value));
$('btnSortDir').onclick = () => setSort(SORT.key, !SORT.desc);
// 骨の名前 → 「左手」のような部位の名前（わからなければそのまま）
function boneLabel(n) {
  const s = String(n).replace(/^.*[:|]/, '');
  const side = /(^|[^a-z])l([^a-z]|$)|left/i.test(s) ? '左' : /(^|[^a-z])r([^a-z]|$)|right/i.test(s) ? '右' : '';
  const part = /hand|wrist|finger|palm/i.test(s) ? '手' : /foot|toe|ankle/i.test(s) ? '足' : /head/i.test(s) ? '頭' : /tail/i.test(s) ? '尾' : '';
  return part ? side + part : s;
}
// 絞り込み（タグ・数値の条件）を掛けて探したときは、結果の見出しにそれを出す（前の条件が知らずに効いていないように）
const filteredNote = (q) => (q.filtered ? ` <span class="chip" title="［検索］の［絞り込み］の条件に合うクリップの中だけを探しました。外すには［絞り込み］をオフにするか、条件を消します">${icon('filter')}${esc(q.filtered)}</span>` : '');
// ---------------------------------------------------------------------------
//  結果のタイル（簡易プレビュー）: インデックスに入れた間引いた骨の位置を 2D で描く
// ---------------------------------------------------------------------------
const PV = new Map();              // クリップ名 → プレビュー（Promise）
const KIND_COLOR = ['#c9ced6', '#4aa3ff', '#ff5a5a', '#ffd24a', '#ffffff'];   // ふつう・左・右・中央・ハブ（3D と同じ色）
function getPreview(name) {
  if (!PV.has(name)) {
    PV.set(name, api('preview?' + qs({ clip: name })).then((p) => {
      const b64 = (s) => { const bin = atob(s); const u = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i); return new Float32Array(u.buffer); };
      return { ...p, J: p.joints, pos: b64(p.positions), fwd: b64(p.forward) };
    }).catch((e) => { PV.delete(name); throw e; }));
  }
  return PV.get(name);
}
// 時刻 t（秒）の骨の位置。キーのあいだは線形に補う
function pvPose(pv, t, out) {
  const T = pv.times, J = pv.J, n = T.length;
  let k = 0;
  if (t >= T[n - 1]) k = n - 1; else { let lo = 0, hi = n - 1; while (hi - lo > 1) { const m = (lo + hi) >> 1; if (T[m] <= t) lo = m; else hi = m; } k = lo; }
  const k2 = Math.min(k + 1, n - 1), w = k2 > k ? Math.min(1, Math.max(0, (t - T[k]) / (T[k2] - T[k]))) : 0;
  out = out || new Float32Array(J * 3);
  for (let i = 0; i < J * 3; i++) out[i] = pv.pos[k * J * 3 + i] * (1 - w) + pv.pos[k2 * J * 3 + i] * w;
  return out;
}
// タイルでは、ハブの水平の移動を除いてその場で動かす（歩き・走りでも体が小さくならないように）
function tilePose(tl, t) {
  const pv = tl.pv, P = pvPose(pv, t), h = pv.kind.indexOf(4);
  if (h >= 0) { const hx = P[h * 3], hz = P[h * 3 + 2]; for (let j = 0; j < pv.J; j++) { P[j * 3] -= hx; P[j * 3 + 2] -= hz; } }
  return P;
}
const tileState = { list: [], hover: null, obs: null };
function tileView(tl) {
  // 一致した区間の始めの向きを基準に、斜め前・少し上から見る。区間の動き全体が収まる大きさにする
  const { pv, t0, t1 } = tl, J = pv.J;
  let fx = 0, fz = 1;
  { const k = Math.max(0, pv.times.findIndex((x) => x >= t0)); fx = pv.fwd[k * 2]; fz = pv.fwd[k * 2 + 1]; const l = Math.hypot(fx, fz) || 1; fx /= l; fz /= l; }
  if (tl.flip) fx = -fx;
  const a = 0.6, cx = fx * Math.cos(a) + fz * Math.sin(a), cz = -fx * Math.sin(a) + fz * Math.cos(a);
  const el = 0.3, ce = Math.cos(el), se = Math.sin(el);
  const proj = (p, i) => { const x = tl.flip ? -p[i] : p[i], y = p[i + 1], z = p[i + 2]; return [x * cz - z * cx, y * ce - (x * cx + z * cz) * se]; };
  let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
  for (let s = 0; s <= 16; s++) {
    const Q = tilePose(tl, t0 + (t1 - t0) * s / 16);
    for (let j = 0; j < J; j++) { const [u, v] = proj(Q, j * 3); x0 = Math.min(x0, u); x1 = Math.max(x1, u); y0 = Math.min(y0, v); y1 = Math.max(y1, v); }
  }
  return { proj, x0, x1, y0, y1 };
}
// 止まった絵をまとめて描く: 先にすべての大きさを読み、そのあとで描く
// （1 枚ずつ読んで描くと、描くたびに配置の計算をやり直して、タイルが多いと重い）
const DQ = { set: new Set(), raf: 0 };
function queueDraw(tl) {
  DQ.set.add(tl);
  if (DQ.raf) return;
  DQ.raf = requestAnimationFrame(() => {
    DQ.raf = 0;
    const L = [...DQ.set]; DQ.set.clear();
    const sz = L.map((x) => [x.cv.clientWidth, x.cv.clientHeight]);
    L.forEach((x, i) => { if (x !== tileState.hover) drawTile(x, undefined, sz[i]); });
  });
}
function drawTile(tl, t, size) {
  const cv = tl.cv, ctx = cv.getContext('2d');
  const [cw, ch] = size || [cv.clientWidth, cv.clientHeight];
  const W = Math.round(cw * devicePixelRatio), H = Math.round(ch * devicePixelRatio);
  if (cv.width !== W) cv.width = W;
  if (cv.height !== H) cv.height = H;
  ctx.clearRect(0, 0, W, H);
  if (!tl.pv) return;
  const v = tl.view || (tl.view = tileView(tl)), pad = 0.12;
  const sc = Math.min(W * (1 - 2 * pad) / Math.max(v.x1 - v.x0, 0.3), H * (1 - 2 * pad) / Math.max(v.y1 - v.y0, 0.3));
  const ox = W / 2 - sc * (v.x0 + v.x1) / 2, oy = H / 2 + sc * (v.y0 + v.y1) / 2;
  const sp = (P, j) => { const [u, w] = v.proj(P, j * 3); return [ox + u * sc, oy - w * sc]; };
  const pv = tl.pv, kind = pv.kind.map((k) => (tl.flip && (k === 1 || k === 2) ? 3 - k : k));
  // 手先・足先の通り道
  const N = 40;
  const tr = Array.from({ length: N + 1 }, (_, s) => tilePose(tl, tl.t0 + (tl.t1 - tl.t0) * s / N));
  ctx.lineWidth = 1.2 * devicePixelRatio; ctx.globalAlpha = 0.55;
  for (const j of (tl.single && t == null ? [] : pv.tips)) {
    ctx.strokeStyle = KIND_COLOR[kind[j]]; ctx.beginPath();
    tr.forEach((Q, s) => { const [x, y] = sp(Q, j); s ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
  }
  const bones = (Q, alpha, lw) => {
    ctx.globalAlpha = alpha; ctx.lineWidth = lw * devicePixelRatio;
    for (let j = 0; j < pv.J; j++) {
      const p = pv.parents[j]; if (p < 0) continue;
      const [x, y] = sp(Q, j), [px, py] = sp(Q, p);
      ctx.strokeStyle = KIND_COLOR[kind[j]]; ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(x, y); ctx.stroke();
    }
  };
  if (tl.single && t == null) bones(tr[0], 1, 2);
  else if (t == null) {          // 止まっているとき: 始めと終わりを薄く、真ん中を濃く
    bones(tr[0], 0.22, 1.5); bones(tr[N], 0.22, 1.5); bones(tr[N >> 1], 1, 2);
  } else bones(tilePose(tl, t), 1, 2);
  ctx.globalAlpha = 1;
}
// 結果のタイルは、先頭から少しずつ足す（千件を一度に作ると、出すたび・棚を変えるたびに重い）。末尾の印が見えたら次を足す
const TILE_CHUNK = 48;
function renderTiles() {
  const on = $('optTiles').checked && S.results.length > 0 && !!S.query;
  $('tiles').classList.toggle('hidden', !on);
  tileState.obs?.disconnect(); tileState.list = []; tileState.hover = null; tileState.n = 0;
  if (!on) return;
  const mir = $('optMirror').checked;
  $('tiles').innerHTML = '<div class="tilemore"></div>';
  // 速くスクロールして通り過ぎただけのタイルは読み込まない（見えたまま少し経ってから取る）
  const wait = new Map();
  tileState.obs = new IntersectionObserver((ents) => ents.forEach((en) => {
    if (en.target.classList.contains('tilemore')) { if (en.isIntersecting) addTiles(TILE_CHUNK); return; }
    if (!en.isIntersecting) { clearTimeout(wait.get(en.target)); wait.delete(en.target); return; }
    if (!wait.has(en.target)) wait.set(en.target, setTimeout(() => { wait.delete(en.target); loadTile(en.target); }, 120));
  }), { root: $('tab-results'), rootMargin: '300px 0px' });
  const loadTile = (el) => {
    if (!el.isConnected || $('tiles').classList.contains('hidden')) return;     // 作り直した・隠したあとに残った待ち
    tileState.obs.unobserve(el);
    const i = +el.dataset.i, r = S.results[i], en = { target: el };
    const tl = { el: en.target, cv: en.target.querySelector('canvas'), r, t0: r.start_sec, t1: Math.max(r.end_sec, r.start_sec + 1e-3), flip: r.mirrored && mir, pv: null };
    tileState.list[i] = tl;
    getPreview(r.clip).then((pv) => { tl.pv = pv; queueDraw(tl); }).catch(() => { tl.el.querySelector('.cap .sub').insertAdjacentHTML('beforeend', '<span>プレビューなし</span>'); });
  };
  addTiles(Math.max(TILE_CHUNK, S.selResult + 1));
}
function addTiles(k) {
  const q = S.query, from = tileState.n, to = Math.min(S.results.length, from + k), more = $('tiles').querySelector('.tilemore');
  if (from >= to) { more?.remove(); return; }
  more.insertAdjacentHTML('beforebegin', resultOrder().slice(from, to).map((i) => { const r = S.results[i]; return `<div class="tile ${i === S.selResult ? 'sel' : ''}" data-i="${i}" title="${esc(r.clip)} ${fmtFr(r.start, r.end)}">
    <canvas></canvas><div class="cap"><div class="top"><span class="rank">${i + 1}</span>${srcChip(r.source)}<span class="name">${q.mode === 'dupes' ? `${esc(shortName(r.q))} ↔ ` : ''}${esc(shortName(r))}</span><span class="rowacts">${resultActs()}</span></div>
    <div class="sub">${sortNote(r)}${r.mirrored ? '<span>反転</span>' : ''}${q.mode !== 'trajectory' && q.mode !== 'filter' && r.same_skeleton === false ? '<span>別骨格</span>' : ''}</div></div></div>`; }).join(''));
  tileState.n = to;
  $('tiles').querySelectorAll('.tile:not([data-seen])').forEach((el) => { el.dataset.seen = ''; tileState.obs.observe(el); });
  // 印は末尾に残し、見えたままなら次を足すよう観察し直す
  tileState.obs.unobserve(more);
  if (to < S.results.length) tileState.obs.observe(more); else more.remove();
}
$('tiles').addEventListener('mouseover', (e) => {
  const el = e.target.closest('.tile'); const tl = el && tileState.list[+el.dataset.i];
  if (tl === tileState.hover) return;
  if (tileState.hover) drawTile(tileState.hover);
  tileState.hover = tl || null;
  if (tl) { tl.start = performance.now(); requestAnimationFrame(animTile); }
});
$('tiles').addEventListener('mouseleave', () => { if (tileState.hover) drawTile(tileState.hover); tileState.hover = null; });
function animTile(now) {
  const tl = tileState.hover; if (!tl || !tl.pv) return;
  const d = tl.t1 - tl.t0, hold = 0.25;          // 終わりで少し止めてから繰り返す
  const u = ((now - tl.start) / 1000) % (d + hold);
  drawTile(tl, tl.t0 + Math.min(u, d));
  requestAnimationFrame(animTile);
}
$('tiles').addEventListener('click', (e) => {
  if (resultAct(e)) return;
  const el = e.target.closest('.tile'); if (!el) return;
  guard(() => openResult(+el.dataset.i));      // タイルは出したまま、中央で再生する
});
$('optTiles').addEventListener('change', () => setTiles($('optTiles').checked));
// 開いている結果のタイルに印を付ける（並べ直さない）
function markTiles() {
  const pos = S.selResult < 0 ? -1 : resultOrder().indexOf(S.selResult);     // 並べ替えていれば、並びの中の位置
  if (!$('tiles').classList.contains('hidden') && pos >= tileState.n) addTiles(pos + 1 - tileState.n);
  $('tiles').querySelectorAll('.tile').forEach((el) => el.classList.toggle('sel', +el.dataset.i === S.selResult));
}

// ---- 一覧の行に乗せると、タイルと同じプレビューを横に出す（結果・箱の一覧） ----
const RHV = { el: null, key: null, tl: null };
function rowHoverEl() {
  if (!RHV.el) {
    RHV.el = document.createElement('div');
    RHV.el.id = 'rowHover'; RHV.el.className = 'tile hidden';
    RHV.el.innerHTML = '<canvas></canvas><div class="cap"><div class="top"><span class="name"></span></div><div class="sub"></div></div>';
    document.body.appendChild(RHV.el);
  }
  return RHV.el;
}
function hideRowHover() {
  if (!RHV.el) return;
  RHV.el.classList.add('hidden');
  if (RHV.tl && tileState.hover === RHV.tl) tileState.hover = null;
  RHV.tl = null; RHV.key = null;
}
// li: 乗せた行、r: {clip, start, end, start_sec, end_sec, mirrored?, ...}
function showRowHover(li, r, sub) {
  const el = rowHoverEl(), key = `${r.clip}|${r.start_sec}|${r.end_sec}`;
  el.classList.remove('hidden');
  const rc = li.getBoundingClientRect(), w = el.offsetWidth, h = el.offsetHeight;
  const left = rc.left - w - 10 >= 4 ? rc.left - w - 10 : rc.right + 10;
  el.style.left = `${left}px`;
  el.style.top = `${Math.max(4, Math.min(innerHeight - h - 4, rc.top + rc.height / 2 - h / 2))}px`;
  if (RHV.key === key) return;
  RHV.key = key;
  el.querySelector('.name').textContent = shortName(r);
  el.querySelector('.sub').innerHTML = sub;
  const tl = { el, cv: el.querySelector('canvas'), r, t0: r.start_sec, t1: Math.max(r.end_sec, r.start_sec + 1e-3), flip: !!r.mirrored && $('optMirror').checked, pv: null };
  RHV.tl = tl; drawTile(tl);
  getPreview(r.clip).then((pv) => { if (RHV.tl !== tl) return; tl.pv = pv; tl.view = null; tl.start = performance.now(); tileState.hover = tl; requestAnimationFrame(animTile); }).catch(() => {
    if (RHV.tl === tl) el.querySelector('.sub').insertAdjacentHTML('beforeend', '<span>プレビューなし</span>');
  });
}
const rowSub = (r) => (r.mirrored ? '<span>反転</span>' : '');     // 名前のほかは行に出ているので繰り返さない
$('resultList').addEventListener('mouseover', (e) => {
  const li = e.target.closest('li[data-i]'), r = li && S.results[+li.dataset.i];
  if (!r) return hideRowHover();
  if (+li.dataset.i === S.selResult && !RHV.key) return;       // 開いている結果は中央に出ている
  showRowHover(li, r, rowSub(r));
});
$('resultList').addEventListener('mouseleave', hideRowHover);
$('resultList').addEventListener('mousedown', hideRowHover);      // 開いたら中央で見るので、横のプレビューは消す
$('colList').addEventListener('mouseover', (e) => {
  const li = e.target.closest('li[data-i]'), x = li && curCol().items[+li.dataset.i];
  if (x) showRowHover(li, x, rowSub(x)); else hideRowHover();
});
$('colList').addEventListener('mouseleave', hideRowHover);

// ---------------------------------------------------------------------------
//  骨格の種類の一覧（同じ骨格のクリップをまとめ、代表の姿勢を描く）
// ---------------------------------------------------------------------------
// 骨格の区分（人型・準人型・非人型）。判定はサーバー（body_type.py）、手で直した区分は body_types.json に残る
const BODY_TYPES = ['human', 'semi', 'other'];
const BODY_LABEL = { human: '人型', semi: '準人型', other: '非人型' };
// 棚・検索で選ぶまとまり。区分は分けたまま、人型には準人型を含めても選べる（body_type.GROUPS と同じ）
const BODY_GROUPS = { humanlike: ['human', 'semi'], human: ['human'], semi: ['semi'], other: ['other'] };
const BODY_GROUP_LABEL = { humanlike: '人型（準人型を含む）', ...BODY_LABEL };
const inBodyGroup = (type, group) => (BODY_GROUPS[group] || []).includes(type);
// 骨格を区分の見出しごとに: 人型（準人型を含む）→ 人型 → 準人型 → 非人型（depth 1 は人型（準人型を含む）の下）
function bodySections(G) {
  const by = (t) => G.filter((g) => bodyTypeOf(g.sig) === t), n = (gs) => gs.reduce((a, g) => a + g.clips.length, 0);
  const h = by('human'), sm = by('semi'), o = by('other'), out = [];
  if (h.length && sm.length) out.push({ key: 'humanlike', gs: [...h, ...sm], n: n(h) + n(sm), depth: 0 });
  const d = h.length && sm.length ? 1 : 0;
  if (h.length) out.push({ key: 'human', gs: h, n: n(h), depth: d });
  if (sm.length) out.push({ key: 'semi', gs: sm, n: n(sm), depth: d });
  if (o.length) out.push({ key: 'other', gs: o, n: n(o), depth: 0 });
  return out;
}
const bodyTypeOf = (sig) => S.state?.body_types?.[sig]?.type || 'semi';
function bodyTip(sig, example) {
  const b = S.state?.body_types?.[sig];
  if (!b) return example ? `例: ${example}` : '';
  return `${BODY_LABEL[b.type]}${b.override ? `（手で直した。自動では${BODY_LABEL[b.auto]}）` : ''}\n${b.reason}${example ? `\n例: ${example}` : ''}\n直すには、クリップを開いて［情報］の［区分］で選びます`;
}
async function setBodyType(sig, type) {
  S.state = await api('body_type', { signature: sig, type });
  S.clipsByName = new Map(S.state.clips.map((c) => [c.name, c]));
  renderClipList(); renderInfo();
  if (SHELF.kind === 'body') await showShelf();
  toast(type ? `骨格を${BODY_LABEL[type]}にしました` : '骨格の区分を自動の判定に戻しました');
}
const bodyType = (g) => (g.legs === 0 ? '脚なし' : g.legs === 2 ? '二足' : g.legs === 4 ? '四足' : `脚 ${g.legs} 本`);
const fmtDur = (s) => (s >= 90 ? `${(s / 60).toFixed(s >= 600 ? 0 : 1)} 分` : `${s.toFixed(0)} 秒`);
// 絞っているインデックスの中の骨格だけ。同じクリップの一覧・絞り込みからは作り直さない（棚・ラベル・一覧から何度も呼ぶので、数万本だと重い）
const SKG = { clips: null, src: null, list: [] };
function skeletonGroups() {
  const clips = S.state?.clips || [];
  if (SKG.clips === clips && SKG.src === SCOPE.src) return SKG.list;
  const g = new Map();
  for (const c of clips) {
    if (c.external || !inScope(c)) continue;
    let x = g.get(c.signature);
    if (!x) g.set(c.signature, (x = { sig: c.signature, clips: [], dur: 0, joints: c.joints, eff: c.effectors, legs: c.n_lower, sources: new Map() }));
    x.clips.push(c); x.dur += c.duration;
    if (c.source) x.sources.set(c.source, (x.sources.get(c.source) || 0) + 1);
  }
  for (const x of g.values()) {     // 代表のクリップ: 待機らしい名前があればそれ、無ければ最初のもの
    x.rep = x.clips.find((c) => /idle|wait|stand|待機|立ち/i.test(c.name)) || x.clips[0];
  }
  SKG.clips = clips; SKG.src = SCOPE.src; SKG.list = [...g.values()].sort((a, b) => b.clips.length - a.clips.length);
  return SKG.list;
}
const skelState = { list: [], hover: null, key: null, obs: null };
// 骨格の種類の一覧は、左のパネルに棚の代わりに出す。選んでも閉じない（続けてほかの種類を選べる）
function showSkels(on) {
  if (on && LY.left.collapsed) setPanel('left', false);
  $('skels').classList.toggle('hidden', !on);
  $('btnSkels').classList.toggle('active', on);
  if (skelState.hover) { drawTile(skelState.hover); skelState.hover = null; tileState.hover = null; }
  if (!on) return;
  renderSkels();
  skelState.list.forEach((tl) => tl.pv && queueDraw(tl));      // 隠しているあいだに幅が変わっていてもよいように描き直す
}
// クリップ・区分・絞っているインデックスが変わったときだけ作り直す。同じなら選択の印だけ直す（絵は描いたものを残す）
function renderSkels() {
  const key = [S.state?.clips, S.state?.body_types, SCOPE.src];      // 絞っているインデックスが変わっても作り直す
  if (skelState.key && key.every((v, k) => skelState.key[k] === v)) return markSkels();
  skelState.key = key; skelState.list = []; skelState.hover = null;
  skelState.obs?.disconnect();
  const G = skeletonGroups(), secs = bodySections(G);
  let i = 0;
  const tile = (g) => { const k = i++; skelState.list[k] = { g }; return `<div class="tile" data-i="${k}" title="${esc(bodyTip(g.sig, g.rep.name))}">
    <canvas></canvas><div class="cap"><div class="top"><span class="dot" style="background:${sigColor(g.sig)}"></span><span class="name">${bodyType(g)}・骨 ${g.joints}</span></div>
    <div class="sub"><span>${BODY_LABEL[bodyTypeOf(g.sig)]}</span><span>${g.clips.length} 本</span><span>${fmtDur(g.dur)}</span><span title="末端（手先・足先・頭・尾の先など）の数">末端 ${g.eff}</span></div>
    ${g.sources.size ? `<div class="chips">${[...g.sources.entries()].map(([s, n]) => srcChip(s).replace('</span>', ` ${n}</span>`)).join('')}</div>` : ''}</div></div>`; };
  // 区分が 1 つだけなら見出しは出さない
  const body = secs.length <= 1 ? G.map(tile).join('') : secs.map(({ key: k, gs, n }) =>
    `<div class="skgrp" data-body="${k}" title="${BODY_GROUP_LABEL[k]}のクリップを結果に並べる（もう一度押すと外す）"><span class="btype ${k}"></span><span>${BODY_GROUP_LABEL[k]}</span><span class="n" title="骨格 ${gs.length} 種">${n} 本</span></div>` +
    (k === 'humanlike' ? '' : gs.map(tile).join(''))).join('');
  $('skels').innerHTML = `<div class="skhead"><span>骨格の種類</span><span class="spacer"></span><button class="icon-btn xs" data-close title="閉じる（Esc）">${icon('x')}</button></div>` +
    (body || '<div class="muted center">クリップがありません</div>');
  // 見えているタイルだけプレビューを取って描く（種類が多くても一度に読み込まない）
  skelState.obs = new IntersectionObserver((ents) => ents.forEach((en) => {
    if (!en.isIntersecting) return;
    skelState.obs.unobserve(en.target);
    const tl = skelState.list[+en.target.dataset.i];
    Object.assign(tl, { el: en.target, cv: en.target.querySelector('canvas'), t0: 0, t1: Math.min(tl.g.rep.duration, 3), single: true, pv: null });
    getPreview(tl.g.rep.name).then((pv) => { tl.pv = pv; queueDraw(tl); }).catch(() => {});
  }), { root: $('skels'), rootMargin: '200px 0px' });
  $('skels').querySelectorAll('.tile').forEach((el) => skelState.obs.observe(el));
  markSkels();
}
// 選んでいる棚（骨格・区分）に印を付ける
function markSkels() {
  if ($('skels').classList.contains('hidden')) return;
  $('skels').querySelectorAll('.tile').forEach((el) => el.classList.toggle('sel', SHELF.kind === 'skel' && skelState.list[+el.dataset.i]?.g.sig === SHELF.value));
  $('skels').querySelectorAll('.skgrp').forEach((el) => el.classList.toggle('sel', SHELF.kind === 'body' && el.dataset.body === SHELF.value));
}
$('btnSkels').onclick = () => showSkels($('skels').classList.contains('hidden'));
$('skels').addEventListener('mouseover', (e) => {
  const el = e.target.closest('.tile'); const tl = el && skelState.list[+el.dataset.i];
  const cur = tl && tl.cv ? tl : null;
  if (cur === skelState.hover) return;
  if (skelState.hover) drawTile(skelState.hover);
  skelState.hover = cur; tileState.hover = cur;
  if (cur) { cur.start = performance.now(); requestAnimationFrame(animTile); }
});
$('skels').addEventListener('mouseleave', () => { if (skelState.hover) drawTile(skelState.hover); skelState.hover = null; tileState.hover = null; });
$('skels').addEventListener('click', (e) => {
  if (e.target.closest('[data-close]')) return showSkels(false);
  const gh = e.target.closest('.skgrp');
  if (gh) return SHELF.kind === 'body' && SHELF.value === gh.dataset.body ? setShelf('all') : setShelf('body', gh.dataset.body);
  const el = e.target.closest('.tile'); if (!el) return;
  const g = skelState.list[+el.dataset.i].g;
  if (SHELF.kind === 'skel' && SHELF.value === g.sig) setShelf('all'); else setShelf('skel', g.sig);
});
window.addEventListener('resize', () => [...tileState.list, ...($('skels').classList.contains('hidden') ? [] : skelState.list)].forEach((tl) => tl?.pv && queueDraw(tl)));

// ---------------------------------------------------------------------------
//  分布マップ: すべてのクリップを動きの特徴（要約のベクトル）で平面に並べる。軸はサーバーが保存する
// ---------------------------------------------------------------------------
const MP = { open: false, data: null, pts: [], view: null, sel: new Set(), hover: -1, drag: null, tl: null, colors: null, group: null, groupSeq: 0, iso: null, axis: -1 };
function mapPalette() {
  return { cat: [1, 2, 3, 4, 5, 6, 7, 8].map((k) => cssVar(`--map-${k}`)), other: cssVar('--map-other'), dim: cssVar('--map-dim'),
    lo: cssVar('--map-seq-lo'), hi: cssVar('--map-seq-hi'), accent: cssVar('--accent'), text: cssVar('--text'), r: cssVar('--r') };
}
const hexRgb = (h) => { const n = parseInt(h.replace('#', ''), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; };
function mixHex(a, b, t) { const x = hexRgb(a), y = hexRgb(b); return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * t)).join(',')})`; }
async function showMap(on) {
  if (on) closeOverlays('map');
  MP.open = on;
  $('map').classList.toggle('hidden', !on);
  $('btnMap').classList.toggle('active', on);
  if (!on) { hideMapHover(); return; }
  if (!S.state?.has_index) { showMap(false); return toast('インデックスを開いてください', true); }
  if (!MP.data) await loadMap();
  else drawMap();
}
async function loadMap(refit = false) {
  $('mapInfo').textContent = refit ? '軸を作り直しています…' : '並べています…';
  const d = await api(refit ? 'map/refit' : 'map', refit ? {} : undefined);
  MP.data = d; MP.hover = -1; MP.iso = null; MP.group = null;
  MP.pts = d.names.map((n, i) => ({ i, name: n, x: d.x[i], y: d.y[i], c: S.clipsByName.get(n) }));
  const keep = new Set(d.names); MP.sel = new Set([...MP.sel].filter((n) => keep.has(n)));
  if (refit || !MP.view) fitMap();
  const ax = (k) => d.loadings[k].slice(0, 2).map((x) => x.name).join('・');
  $('mapAxisX').textContent = `→ 第 1 軸（${(d.explained[0] * 100).toFixed(0)}%）: ${ax(0)}`;
  $('mapAxisX').title = 'クリックで、この軸に効いている特徴を表示';
  $('mapAxisY').textContent = `↑ 第 2 軸（${(d.explained[1] * 100).toFixed(0)}%）: ${ax(1)}`;
  $('mapAxisY').title = 'クリックで、この軸に効いている特徴を表示';
  if (MP.axis >= 0) showMapAxis(MP.axis);
  const added = d.clips - d.fit_clips;
  $('mapInfo').textContent = `${d.clips} 本` + (d.refit_reason === 'outdated' ? '・特徴の計算が変わったので軸を作り直しました' : added > 0 ? `・軸を作ったあとに ${added} 本増えています` : '');
  if (d.refit_reason === 'outdated') toast('特徴の計算が新しい版になったので、分布マップの軸を作り直しました。点の位置が前と変わっています', false, 6000);
  $('mapInfo').title = (d.saved ? '軸は保存してあり、クリップを足しても点の位置は変わりません。' : '保存していないワークスペースなので、軸はビューアを閉じるまでだけ保ちます。') +
    '平面にすると情報が落ちます。近い点が本当に似ているかは、検索と再生で確かめてください。';
  updateMapButtons(); drawMap();
}
function fitMap() {
  const P = MP.pts; if (!P.length) return;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const p of P) { x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y); }
  const cv = $('mapCanvas'), W = cv.clientWidth || 600, H = cv.clientHeight || 400, pad = 40;
  const s = Math.min((W - 2 * pad) / Math.max(x1 - x0, 1e-6), (H - 2 * pad) / Math.max(y1 - y0, 1e-6));
  MP.view = { s, cx: (x0 + x1) / 2, cy: (y0 + y1) / 2 };
}
const mapToScreen = (p) => { const cv = $('mapCanvas'), v = MP.view; return [cv.clientWidth / 2 + (p.x - v.cx) * v.s, cv.clientHeight / 2 - (p.y - v.cy) * v.s]; };
// 点の色と凡例。色はデータにある情報だけから付ける（推定はしない）
function mapColoring(pal) {
  const by = $('mapColor').value, P = MP.pts, col = new Array(P.length), legend = [];
  if (by === 'skel') {
    const cnt = new Map(); P.forEach((p) => cnt.set(p.c?.signature, (cnt.get(p.c?.signature) || 0) + 1));
    P.forEach((p, i) => { col[i] = sigColor(p.c?.signature); });
    const G = skeletonGroups(); G.slice(0, 8).forEach((g) => legend.push({ color: sigColor(g.sig), label: `${bodyType(g)}・骨 ${g.joints}`, n: cnt.get(g.sig) || 0 }));
    if (G.length > 8) legend.push({ color: null, label: `ほか ${G.length - 8} 種類（色は骨格ごと）` });
  } else if (by === 'tag') {
    // ループ・単発はクリップ全体に付くので、動作の自動タグがあればそちらで色を分ける
    const whole = new Set(S.state.loop_tag_names || []);
    const main = (c) => (c ? c.user_tags[0] || c.auto_tags.find((t) => !whole.has(t)) || c.auto_tags[0] || null : null);
    const cnt = new Map(); P.forEach((p) => { const t = main(p.c); if (t) cnt.set(t, (cnt.get(t) || 0) + 1); });
    const top = [...cnt.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map((x) => x[0]);
    const ci = new Map(top.map((t, k) => [t, pal.cat[k]]));
    let none = 0, other = 0;
    P.forEach((p, i) => { const t = main(p.c); if (!t) { col[i] = pal.dim; none++; } else if (ci.has(t)) col[i] = ci.get(t); else { col[i] = pal.other; other++; } });
    top.forEach((t) => legend.push({ color: ci.get(t), label: t, n: cnt.get(t) }));
    if (other) legend.push({ color: pal.other, label: 'ほかのタグ', n: other });
    legend.push({ color: pal.dim, label: 'タグなし', n: none });
    legend.unshift({ color: null, label: '最初のタグ（人のタグ→自動タグ）' });
  } else if (by === 'src') {
    const ents = wsEntries();
    const ck = (s) => pal.cat[Math.max(0, ents.findIndex((e) => e.label === s)) % 8];
    P.forEach((p, i) => { col[i] = isMulti() ? ck(p.c?.source) : pal.cat[0]; });
    if (isMulti()) ents.filter((e) => e.enabled).forEach((e) => legend.push({ color: ck(e.label), label: e.label, n: P.filter((p) => p.c?.source === e.label).length }));
    else legend.push({ color: pal.cat[0], label: 'インデックス 1 つ', n: P.length });
  } else if (by === 'iso') {
    if (!MP.iso) { loadIsolation().then(drawMap).catch((e) => toast(e.message, true)); P.forEach((p, i) => { col[i] = pal.dim; }); legend.push({ color: null, label: '離れ具合を計算しています…' }); return { col, legend }; }
    P.forEach((p, i) => { col[i] = mixHex(pal.dim, pal.cat[7], Math.max(0, Math.min(1, ((MP.iso[i] ?? 1) - 1) / 2))); });
    legend.push({ ramp: 'iso', label: 'ふつう（1 倍以下）〜 3 倍以上' });
    legend.unshift({ color: null, label: `近い ${MP.isoK} 本までの距離（全体の中央値の何倍か）` });
  } else {
    const ds = P.map((p) => Math.log(Math.max(p.c?.duration || 0.1, 0.1)));
    const lo = Math.min(...ds), hi = Math.max(...ds);
    P.forEach((p, i) => { col[i] = mixHex(pal.lo, pal.hi, hi > lo ? (ds[i] - lo) / (hi - lo) : 0.5); });
    legend.push({ ramp: true, label: `${fmtDur(Math.exp(lo))} 〜 ${fmtDur(Math.exp(hi))}（対数）` });
  }
  return { col, legend };
}
function drawMap() {
  if (!MP.open || !MP.data) return;
  const cv = $('mapCanvas'), dpr = devicePixelRatio, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const ctx = cv.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
  const pal = mapPalette(), { col, legend } = mapColoring(pal);
  const vis = new Set((S.visibleClips || []).map((c) => c.name));
  const filtered = vis.size < (S.state?.clips.length || 0);
  const inRes = new Set((S.results || []).map((r) => r.clip));
  const r0 = Math.max(2.5, Math.min(5, 2 + MP.view.s * 0.02));
  // 薄い点（絞り込みの外）→ ふつうの点 → 結果・選択・今のクリップの輪 の順に描く
  const order = MP.pts.map((p, i) => i).sort((a, b) => (vis.has(MP.pts[a].name) ? 1 : 0) - (vis.has(MP.pts[b].name) ? 1 : 0));
  for (const i of order) {
    const p = MP.pts[i], [x, y] = mapToScreen(p);
    if (x < -10 || y < -10 || x > W + 10 || y > H + 10) continue;
    const on = !filtered || vis.has(p.name);
    ctx.globalAlpha = on ? 1 : 0.35;
    ctx.fillStyle = on ? col[i] : pal.dim;
    ctx.beginPath(); ctx.arc(x, y, on ? r0 : r0 * 0.8, 0, 7); ctx.fill();
    if (on) { ctx.lineWidth = 1; ctx.strokeStyle = 'rgba(0,0,0,.45)'; ctx.stroke(); }
  }
  ctx.globalAlpha = 1;
  const ring = (p, color, rr, lw) => { const [x, y] = mapToScreen(p); ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.beginPath(); ctx.arc(x, y, rr, 0, 7); ctx.stroke(); };
  for (const p of MP.pts) if (inRes.has(p.name)) ring(p, pal.r, r0 + 3, 1.5);
  for (const p of MP.pts) if (MP.sel.has(p.name)) ring(p, pal.text, r0 + 2.5, 2);
  const rep = MP.group && MP.pts.find((p) => p.name === MP.group.representative);
  if (rep) { const [x, y] = mapToScreen(rep); ctx.fillStyle = pal.text; ctx.beginPath(); ctx.moveTo(x, y - r0 - 9); ctx.lineTo(x - 4, y - r0 - 15); ctx.lineTo(x + 4, y - r0 - 15); ctx.fill(); }
  const cur = S.cur && MP.pts.find((p) => p.name === S.cur.name);
  if (cur) ring(cur, pal.accent, r0 + 6, 2);
  if (MP.hover >= 0) ring(MP.pts[MP.hover], pal.text, r0 + 4, 1.5);
  if (MP.drag?.kind === 'box') {
    const b = MP.drag; ctx.strokeStyle = pal.accent; ctx.lineWidth = 1; ctx.setLineDash([4, 3]);
    ctx.strokeRect(Math.min(b.x0, b.x1), Math.min(b.y0, b.y1), Math.abs(b.x1 - b.x0), Math.abs(b.y1 - b.y0)); ctx.setLineDash([]);
  }
  $('mapLegend').innerHTML = legend.map((l) => l.ramp ? `<div class="ramp${l.ramp === 'iso' ? ' iso' : ''}"></div><div class="muted">${esc(l.label)}</div>`
    : l.color ? `<div class="lg"><span class="dot" style="background:${l.color}"></span><span class="ellipsis">${esc(l.label)}</span>${l.n != null ? `<span class="n">${l.n}</span>` : ''}</div>`
      : `<div class="muted">${esc(l.label)}</div>`).join('') +
    (inRes.size ? `<div class="lg"><span class="dot" style="background:none;border:1.5px solid ${pal.r}"></span><span>今の結果</span></div>` : '') +
    (filtered ? `<div class="lg"><span class="dot" style="background:${pal.dim}"></span><span>ライブラリ・名前の絞り込みの外</span></div>` +
      `<div class="lg"><a data-act="unshelf" title="左のライブラリと名前の絞り込みを外して、すべての点を濃くする（ライブラリの「すべてのクリップ」と同じ）">${icon('x')}絞り込みを外す</a></div>` : '');
}
$('mapLegend').addEventListener('click', (e) => { if (e.target.closest('[data-act=unshelf]')) clearShelf(); });
// 点の選択を外す（Esc・× でも）
function clearMapSel() {
  MP.sel.clear(); MP.group = null;
  updateMapButtons(); drawMap();
}
$('mapSelClear').onclick = clearMapSel;
function mapPick(mx, my) {
  let best = -1, bd = 10 * 10;
  MP.pts.forEach((p, i) => { const [x, y] = mapToScreen(p); const d = (x - mx) ** 2 + (y - my) ** 2; if (d < bd) { bd = d; best = i; } });
  return best;
}
function updateMapButtons() {
  const n = MP.sel.size;
  $('mapToResults').disabled = $('mapToCol').disabled = !n;
  $('mapToResults').title = n ? `選んだ ${n} 本を結果に送る（タイルで並べて見比べられます）` : 'クリックか、ドラッグで囲んで点を選んでください';
  updateMapSel();
}
// 選んだ点の情報: 本数・平均の長さ・タグの割合（その場で数える）と、代表・特徴（サーバーが要約の空間で出す）
function updateMapSel() {
  const ps = mapSelected(), box = $('mapSel');
  box.classList.toggle('hidden', !ps.length);
  if (!ps.length) {                 // 選びを外したら、待っている・届く途中の群の情報を捨てる
    MP.group = null; MP.groupSeq++; clearTimeout(MP.groupTimer);
    $('mapSelRep').textContent = ''; $('mapSelTraits').textContent = '';
    return;
  }
  const dur = ps.reduce((a, p) => a + (p.c.duration || 0), 0) / ps.length;
  $('mapSelCount').innerHTML = `<b>${ps.length}</b> 本 ・ 平均 ${dur.toFixed(1)}s`;
  const cnt = new Map(); let none = 0;
  for (const { c } of ps) {
    const ts = new Set([...c.user_tags, ...c.auto_tags]);
    if (!ts.size) none++;
    ts.forEach((t) => cnt.set(t, (cnt.get(t) || 0) + 1));
  }
  const rows = [...cnt.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6);
  if (none) rows.push(['タグなし', none]);
  const bar = (t, n) => { const r = n / ps.length; return `<div class="bar" title="${esc(t)}: ${n} / ${ps.length} 本"><span class="ellipsis">${esc(t)}</span><span class="track"><span class="fill" style="display:block;width:${(100 * r).toFixed(0)}%"></span></span><span class="pct">${(100 * r).toFixed(0)}%</span></div>`; };
  $('mapSelTags').innerHTML = rows.map(([t, n]) => bar(t, n)).join('');
  $('mapSelTags').title = 'そのタグ（人のタグ・自動タグ）を持つクリップの割合。1 本に複数のタグがあるので、足すと 100% を超えることがあります';
  const key = ps.map((p) => p.name).join('\n'), seq = ++MP.groupSeq;
  if (MP.group?.key === key) return renderMapGroup();
  $('mapSelRep').textContent = ''; $('mapSelTraits').textContent = '';
  clearTimeout(MP.groupTimer);
  MP.groupTimer = setTimeout(() => api('map/group', { names: ps.map((p) => p.name) }).then((g) => {
    if (seq !== MP.groupSeq || mapSelected().map((p) => p.name).join('\n') !== key) return;
    MP.group = { ...g, key }; renderMapGroup(); drawMap();
  }).catch(() => {}), 150);
}
const traitText = (t) => `${t.name.replace(/（(平均|ばらつき)）$/, (m, k) => (k === '平均' ? '' : 'のばらつき'))}が${t.z > 0 ? '大きい' : '小さい'}`;
function renderMapGroup() {
  const g = MP.group; if (!g) return;
  const c = S.clipsByName.get(g.representative);
  $('mapSelRep').innerHTML = `代表: <a data-clip="${esc(g.representative)}">${esc(c ? shortName(c) : g.representative)}</a>`;
  $('mapSelTraits').innerHTML = g.traits.length ? g.traits.map((t) => `<div>${esc(traitText(t))} <span class="small">(${t.z > 0 ? '+' : '−'}${Math.abs(t.z).toFixed(1)})</span></div>`).join('') : '<div>全体の平均に近い群です</div>';
}
$('mapSelRep').addEventListener('click', (e) => { const a = e.target.closest('a[data-clip]'); if (a) { showMap(false); guard(() => openClip(a.dataset.clip)); } });
// 選んだ群に近いクリップを探す（平面ではなく要約の空間で）。結果は右に並べ、マップは開いたまま輪で示す
async function mapGroupSearch() {
  const ps = mapSelected(); if (!ps.length) return toast('点を選んでください', true);
  const g = await api('map/group', { names: ps.map((p) => p.name), search: true, top: 30 });
  await setResults({ mode: 'map', group: true, n: ps.length, spread: g.spread, desc: `分布マップで選んだ ${ps.length} 本に近いクリップ` }, g.results.map((x) => {
    const c = S.clipsByName.get(x.clip) || {};
    // 骨格が同じか: 選んだ群が 1 つの骨格だけのときはそれと比べ、混ざっているときは出さない（null）
    return { clip: x.clip, source: c.source, local: c.local, file: c.file, start: c.start ?? 0, end: c.end ?? 0, start_sec: 0, end_sec: c.duration || 0, score: x.score, same_skeleton: x.same_skeleton ?? null };
  }));
  showTab('results');
}
$('mapGroupSearch').onclick = () => guard(mapGroupSearch);
// 軸の説明: その軸に効いている要約の次元（主成分の係数）。+ は右（上）ほど大きい
function showMapAxis(k) {
  const el = $('mapAxisInfo'), d = MP.data;
  MP.axis = k;
  if (k < 0 || !d) { el.classList.add('hidden'); return; }
  const L = d.loadings[k], mx = Math.max(...L.map((x) => Math.abs(x.weight)), 1e-9), dir = k === 0 ? ['右', '左'] : ['上', '下'];
  el.innerHTML = `<h4>第 ${k + 1} 軸 ・ 全体のばらつきの ${(d.explained[k] * 100).toFixed(0)}%</h4>
    <div class="muted">${esc(d.method || 'PCA')}（主成分分析）で、特徴の要約を合わせて作った軸です。効いている特徴（${dir[0]}ほど大きい ＝ 青、${dir[1]}ほど大きい ＝ 水色）:</div>` +
    L.map((x) => { const w = Math.abs(x.weight) / mx * 50; return `<div class="ld" title="係数 ${x.weight.toFixed(2)}"><span class="ellipsis">${esc(x.name)}</span><span class="track"><span class="fill ${x.weight < 0 ? 'neg' : ''}" style="${x.weight < 0 ? `right:50%;width:${w}%` : `left:50%;width:${w}%`}"></span></span></div>`; }).join('') +
    '<div class="muted">1 つの軸は複数の特徴の組み合わせです。軸の名前は効いている上位 2 つを並べたものです。</div>';
  el.classList.remove('hidden');
}
$('mapAxisX').onclick = () => showMapAxis(MP.axis === 0 ? -1 : 0);
$('mapAxisY').onclick = () => showMapAxis(MP.axis === 1 ? -1 : 1);
// 外れ値の候補: ほかのクリップから離れているもの。珍しい動きのことも、読み込みや骨格の判定の失敗のこともある
async function loadIsolation() {
  if (MP.isoReq) return MP.isoReq;
  MP.isoReq = api('map/outliers?' + qs({ top: 30 })).then((d) => {
    MP.isoReq = null; MP.iso = d.isolation; MP.isoK = d.k; MP.outliers = d.results; return d;
  }, (e) => { MP.isoReq = null; throw e; });
  return MP.isoReq;
}
function clipHints(c) {
  if (!c) return [];
  const same = S.state.clips.filter((x) => x.signature === c.signature).length, out = [];
  if ((c.frames || 0) < 10) out.push(`${c.frames || 0} フレームだけ`);
  if (same === 1 && S.state.clips.length > 20) out.push('この骨格はこの 1 本だけ');
  if (!c.n_lower) out.push('脚が無いと判定');
  return out;
}
async function mapOutliers() {
  const d = MP.iso ? { results: MP.outliers } : await loadIsolation();
  await setResults({ mode: 'map', outliers: true, desc: 'ほかから離れたクリップ（外れ値の候補）' }, d.results.map((x) => {
    const c = S.clipsByName.get(x.clip) || {};
    return { clip: x.clip, source: c.source, local: c.local, file: c.file, start: c.start ?? 0, end: c.end ?? 0, start_sec: 0, end_sec: c.duration || 0, score: x.score, reasons: x.reasons, hints: clipHints(c), same_skeleton: null };
  }));
  showTab('results');
}
$('mapOutliers').onclick = () => guard(mapOutliers);
function hideMapHover() { $('mapHover').classList.add('hidden'); if (MP.tl && tileState.hover === MP.tl) tileState.hover = null; MP.tl = null; }
function showMapHover(i, mx, my) {
  const p = MP.pts[i], el = $('mapHover'), body = $('mapBody');
  el.classList.remove('hidden');
  const w = el.offsetWidth, h = el.offsetHeight, W = body.clientWidth, H = body.clientHeight;
  el.style.left = `${mx + 16 + w > W ? mx - 16 - w : mx + 16}px`;
  el.style.top = `${Math.max(4, Math.min(H - h - 4, my - h / 2))}px`;
  if (MP.tl?.name === p.name) return;
  el.querySelector('.name').textContent = p.c ? shortName(p.c) : p.name;
  const c = p.c || {};
  el.querySelector('.sub').innerHTML = `<span>${(c.duration || 0).toFixed(1)}s</span><span>${esc([...(c.user_tags || []), ...(c.auto_tags || [])].slice(0, 3).join(' ・ '))}</span>`;
  const tl = { name: p.name, el, cv: el.querySelector('canvas'), t0: 0, t1: Math.max(Math.min(c.duration || 1, 4), 1e-3), pv: null };
  MP.tl = tl; drawTile(tl);
  getPreview(p.name).then((pv) => { if (MP.tl !== tl) return; tl.pv = pv; tl.start = performance.now(); tileState.hover = tl; requestAnimationFrame(animTile); }).catch(() => {
    if (MP.tl === tl) el.querySelector('.sub').insertAdjacentHTML('beforeend', '<span>プレビューなし</span>');
  });
}
const mapXY = (e) => { const r = $('mapCanvas').getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
$('mapCanvas').addEventListener('mousedown', (e) => {
  const [x, y] = mapXY(e);
  if (e.button === 1 || e.button === 2) { e.preventDefault(); MP.drag = { kind: 'pan', x, y, cx: MP.view.cx, cy: MP.view.cy }; $('mapCanvas').classList.add('pan'); return; }
  MP.drag = { kind: 'box', x0: x, y0: y, x1: x, y1: y, add: e.shiftKey || e.ctrlKey || e.metaKey, hit: mapPick(x, y) };
});
window.addEventListener('mousemove', (e) => {
  if (!MP.open) return;
  const [x, y] = mapXY(e), d = MP.drag;
  if (d?.kind === 'pan') { MP.view.cx = d.cx - (x - d.x) / MP.view.s; MP.view.cy = d.cy + (y - d.y) / MP.view.s; drawMap(); return; }
  if (d?.kind === 'box') { d.x1 = x; d.y1 = y; if (Math.hypot(d.x1 - d.x0, d.y1 - d.y0) > 4) { d.moved = true; hideMapHover(); } drawMap(); return; }
  if (e.target !== $('mapCanvas')) return;
  const h = mapPick(x, y);
  if (h !== MP.hover) { MP.hover = h; drawMap(); }
  if (h >= 0) showMapHover(h, x, y); else hideMapHover();
});
window.addEventListener('mouseup', () => {
  const d = MP.drag; if (!d) return;
  MP.drag = null; $('mapCanvas').classList.remove('pan');
  if (d.kind !== 'box') return;
  if (!d.add) MP.sel.clear();
  if (d.moved) {
    const x0 = Math.min(d.x0, d.x1), x1 = Math.max(d.x0, d.x1), y0 = Math.min(d.y0, d.y1), y1 = Math.max(d.y0, d.y1);
    const vis = new Set((S.visibleClips || []).map((c) => c.name)), filtered = vis.size < (S.state?.clips.length || 0);
    for (const p of MP.pts) { const [x, y] = mapToScreen(p); if (x >= x0 && x <= x1 && y >= y0 && y <= y1 && (!filtered || vis.has(p.name))) MP.sel.add(p.name); }
  } else if (d.hit >= 0) {
    const n = MP.pts[d.hit].name;
    if (d.add && MP.sel.has(n)) MP.sel.delete(n); else MP.sel.add(n);
  }
  updateMapButtons(); drawMap();
});
$('mapCanvas').addEventListener('contextmenu', (e) => e.preventDefault());
$('mapCanvas').addEventListener('mouseleave', () => { if (MP.hover >= 0) { MP.hover = -1; drawMap(); } hideMapHover(); });
$('mapCanvas').addEventListener('wheel', (e) => {
  e.preventDefault();
  const [x, y] = mapXY(e), v = MP.view, cv = $('mapCanvas');
  const wx = v.cx + (x - cv.clientWidth / 2) / v.s, wy = v.cy - (y - cv.clientHeight / 2) / v.s;
  v.s *= Math.exp(-e.deltaY * 0.0015);
  v.cx = wx - (x - cv.clientWidth / 2) / v.s; v.cy = wy + (y - cv.clientHeight / 2) / v.s;
  drawMap();
}, { passive: false });
$('mapCanvas').addEventListener('dblclick', (e) => {
  const [x, y] = mapXY(e), i = mapPick(x, y); if (i < 0) return;
  showMap(false); guard(() => openClip(MP.pts[i].name));
});
$('btnMap').onclick = () => guard(() => showMap(!MP.open));
$('mapClose').onclick = () => showMap(false);
$('mapColor').addEventListener('change', drawMap);
$('mapRefit').onclick = () => guard(() => loadMap(true));
const mapSelected = () => MP.pts.filter((p) => MP.sel.has(p.name) && p.c);
$('mapToResults').onclick = () => guard(async () => {
  const ps = mapSelected(); if (!ps.length) return;
  await setResults({ mode: 'map', desc: `分布マップで選んだクリップ` }, ps.map(({ c }) => ({ clip: c.name, source: c.source, local: c.local, file: c.file, start: c.start ?? 0, end: c.end ?? 0, start_sec: 0, end_sec: c.duration, score: null, same_skeleton: true })));
  setTiles(true); showTab('results');
});
$('mapToCol').onclick = () => guard(async () => {
  const ps = mapSelected(); if (!ps.length) return;
  let data = null;
  for (const { c } of ps) data = await api('collections/add', { name: CL.sel, clip: c.name, start: c.start ?? 0, end: c.end ?? 0 });
  await loadCollections(data);
  toast(`「${CL.sel}」に ${ps.length} 本足しました`, false, 2000);
});
new ResizeObserver(() => drawMap()).observe($('mapBody'));

// 結果の行・タイルのボタン（これに似たもの）
const resultActs = () => `<button class="icon-btn xs" data-act="origin" title="ここから探す: このクリップ（区間）を検索の起点にする（検索はまだしません）">${icon('target')}</button>` +
  `<button class="icon-btn xs" data-act="similar" title="これに似たものを探す（この区間をクエリに）">${icon('search')}</button>` +
  `<button class="icon-btn xs" data-act="collect" title="お気に入り「${esc(CL.sel)}」に足す">${icon('star')}</button>`;
function resultAct(e) {
  const b = e.target.closest('[data-act]'); if (!b) return false;
  e.stopPropagation();
  const i = +b.closest('[data-i]').dataset.i;
  if (b.dataset.act === 'similar') searchFromResult(i);
  if (b.dataset.act === 'origin') originFromResult(i);
  if (b.dataset.act === 'collect') { const r = S.results[i]; guard(() => addToCollection(r.clip, r.start, r.end)); }
  if (b.dataset.act === 'chain') guard(() => chainAdd(i));
  return true;
}
$('resultList').addEventListener('click', (e) => { if (resultAct(e)) return; const li = e.target.closest('li[data-i]'); if (li) guard(() => openResult(+li.dataset.i)); });
$('resultList').addEventListener('dblclick', (e) => {
  const li = e.target.closest('li[data-i]'); if (!li) return;
  const r = S.results[+li.dataset.i];
  guard(() => openClip(r.clip, { range: [r.start, r.end], keepResult: true }));
});
$('btnEndCompare').onclick = () => guard(() => (S.joined ? backToBase({ keepResult: true })
  : openClip(S.cur.name, { range: S.range, frame: curFrame(), keepResult: true })));

// ---------------------------------------------------------------------------
//  右: タグ
// ---------------------------------------------------------------------------
async function loadTags() {
  if (!S.cur || !S.state?.has_index || S.cur.joined) { S.tags = { user: [], auto: [], suggested: [] }; renderTags(); return; }
  const name = S.cur.name, tags = await api('tags?' + qs({ clip: name }));
  if (S.cur?.name !== name || S.cur.joined) return;      // 待つあいだに別のクリップを開いた
  S.tags = tags;
  renderTags();
}
function tagRow(t, src) {
  const sw = { user: 'var(--user)', auto: 'var(--auto)', suggested: 'var(--sug)' }[src];
  const conf = t.confidence != null ? ` · <span title="一致度（ほかのクリップと比べた近さ。正しい確率ではありません）">${(t.confidence * 100).toFixed(0)}%</span>` : '';
  const b = (op, ic, tt) => `<button class="icon-btn xs" data-op="${op}" title="${tt}">${icon(ic)}</button>`;
  const btn = src === 'user' ? b('remove', 'erase', '消す')
    : src === 'auto' ? b('accept_auto', 'check', '人のタグとして残す')
      : b('accept', 'check', '採用') + b('reject', 'x', '却下');
  return `<div class="tagrow" data-src="${src}" data-tag="${esc(t.tag)}" data-start="${t.start}" data-end="${t.end}">
    <span class="swatch" style="background:${sw}"></span><span class="t">${esc(t.tag)}</span>
    <span class="rng" title="クリックでこの区間を範囲に">${fmtF(t.start)}–${fmtF(t.end)}${conf}</span><span class="acts">${btn}</span></div>`;
}
function renderTags() {
  const T = S.tags, box = $('clipTags');
  if (!S.cur) { box.innerHTML = ''; return; }
  if (S.cur.name.startsWith('外部:')) { box.innerHTML = '<div class="muted small center">インデックスの外のクリップにはタグを付けられません</div>'; return; }
  if (S.cur.joined) { box.innerHTML = '<div class="muted small center">つないだプレビューにはタグを付けられません</div>'; drawTimeline(); return; }
  const grp = (title, lst, src, color) => lst.length ? `<div class="grp"><div class="grp-title"><span class="dot" style="background:${color}"></span>${title}<span class="badge" style="background:var(--surface);color:var(--text-muted)">${lst.length}</span></div>${lst.map((t) => tagRow(t, src)).join('')}</div>` : '';
  box.innerHTML = grp('人のタグ', T.user, 'user', 'var(--user)') + grp('提案', T.suggested, 'suggested', 'var(--sug)') + grp('自動', T.auto, 'auto', 'var(--auto)');
  drawTimeline();
}
$('clipTags').addEventListener('click', (e) => {
  const row = e.target.closest('.tagrow'); if (!row) return;
  const op = e.target.closest('[data-op]')?.dataset.op;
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
  const used = S.tags.added || tag;
  toast(`「${used}」を ${fmtF(rg[0])}〜${fmtF(rg[1])} に付けました` + (used !== tag ? `（すでにある名前にそろえました）` : ''), false, used !== tag ? 4000 : 2000);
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
    <span class="chip ${t.source === 'user' ? 'user' : t.source === 'auto' ? 'auto' : 'sug'}">${lbl[t.source] || t.source}</span>${srcChip(t.index)}<span class="grow ellipsis">${esc(isMulti() ? t.clip.slice((t.index || '').length + 1) : t.clip)}</span><span class="muted">${fmtF(t.start)}–${fmtF(t.end)}</span></li>`).join('') ||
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
  const m = S.cur; if (!m) { $('infoBody').innerHTML = ''; return; }
  const c = S.clipsByName.get(m.name) || {};
  const bt = !c.external && S.state?.body_types?.[c.signature];
  const effs = m.effectors.map((e) => `<span class="chip"><span class="dot" style="background:#${(SIDE_COLOR[e.side] ?? 0xffffff).toString(16).padStart(6, '0')}"></span> ${esc(e.name)}</span>`).join(' ');
  $('infoBody').innerHTML = `<table>
    <tr><td>クリップ</td><td>${esc(shortName(c.name ? c : { name: m.name }))}</td></tr>
    ${isMulti() && c.source ? `<tr><td>インデックス</td><td>${srcChip(c.source)} <span class="muted">${esc(wsEntries().find((e) => e.label === c.source)?.path || '')}</span></td></tr>` : ''}
    <tr><td>ファイル</td><td class="muted">${esc(m.file)}</td></tr>
    <tr><td>テイク</td><td>${esc(m.take)}</td></tr>
    <tr><td>長さ</td><td>${fmtSec((m.T - 1) / m.fps)} ・ ${fmtF(m.src[0])}–${fmtF(m.src[m.T - 1])} f（${m.src_fps} fps）</td></tr>
    <tr><td>骨格</td><td><span class="dot" style="background:${sigColor(c.signature)}"></span> 骨 ${m.J} 本 ・ 体格 ${m.L.toFixed(2)}</td></tr>
    ${bt ? `<tr><td>区分</td><td><select id="infoBodyType" title="${esc(bodyTip(c.signature))}">
      <option value="">自動（${BODY_LABEL[bt.auto]}）</option>${BODY_TYPES.map((t) => `<option value="${t}" ${bt.override === t ? 'selected' : ''}>${BODY_LABEL[t]}</option>`).join('')}</select></td></tr>` : ''}
    <tr><td>末端</td><td>${effs}</td></tr>
  </table>
  <h4>数値</h4>
  <div class="statgrid">${(S.state?.stat_defs || []).map((d) => `<span title="${esc(d.help)}">${esc(d.label)}</span><span>${d.key === 'direction' ? `${dirText(m.stats?.direction)}${m.stats?.direction != null ? ` <small class="muted">${m.stats.direction.toFixed(0)}°</small>` : ''}` : `${fmtStat(m.stats?.[d.key])} <small class="muted">${esc(d.unit)}</small>`}</span>`).join('')}</div>
  <details><summary>骨格の判定</summary><pre>${esc(m.describe)}</pre></details>`;
  $('infoBodyType')?.addEventListener('change', (e) => guard(() => setBodyType(c.signature, e.target.value || null)));
}

// ---------------------------------------------------------------------------
//  裏の処理（インデックス作成など）
// ---------------------------------------------------------------------------
let jobTimer = 0, jobHideTimer = 0;
const JOB_SHOW_DONE = 10;           // 終わった処理の結果を上のバーに残す秒数（失敗はクリックで消すまで残す）
function renderJob(j) {
  const el = $('jobStatus');
  clearTimeout(jobHideTimer);
  const age = j?.done_at ? Date.now() / 1000 - j.done_at : 0;
  if (!j || (!j.running && !j.kind) || (!j.running && !j.error && age > JOB_SHOW_DONE)) { el.classList.add('hidden'); return; }
  el.classList.remove('hidden');
  const last = j.log[j.log.length - 1] || '';
  const p = j.running && j.progress && j.progress[1] > 0 ? j.progress : null;
  el.className = 'job' + (j.running ? '' : j.error ? ' err' : ' done');
  el.querySelector('.prog').classList.toggle('ind', j.running && !p);
  el.querySelector('.fill').style.width = p ? `${(100 * p[0] / p[1]).toFixed(1)}%` : '';
  el.querySelector('.txt').textContent = j.running ? `${j.kind}${p ? ` ${p[0]} / ${p[1]}（${Math.round(100 * p[0] / p[1])}%）` : ''}: ${last}`
    : j.error ? `⚠ ${j.kind}: ${j.error}` : `✓ ${j.kind}: ${last}`;
  el.title = j.log.join('\n') + (j.running ? '' : '\n（クリックで消す）');
  if (!j.running && !j.error) jobHideTimer = setTimeout(() => el.classList.add('hidden'), Math.max(0, JOB_SHOW_DONE - age) * 1000);
  clearTimeout(jobTimer);
  if (j.running) jobTimer = setTimeout(() => guard(async () => {
    const nj = await api('job');
    renderJob(nj);
    if (!nj.running) await onJobDone(nj);
  }), 500);
}
$('jobStatus').onclick = () => { const el = $('jobStatus'); if (el.classList.contains('done') || el.classList.contains('err')) el.classList.add('hidden'); };
// 裏の処理が終わったとき: インデックスを作った・作り直したなら、読み込んだ動きとプレビューを捨てて表示を合わせる
async function onJobDone(nj) {
  const before = indexKey();
  if (nj.kind === 'インデックス作成') { forgetMotions(); }
  await refreshState();
  if (nj.kind === 'インデックス作成' && indexKey() !== before) await afterIndexChange();
  else { await loadTags(); if (S.query?.mode === 'shelf') refreshShelfResults(); }
  if (nj.kind === '重複の検出' && !nj.error) return showDupes();
  const notes = nj.error ? [] : nj.log.filter((x) => /^(注意: |改名・移動した)/.test(x));      // 見落とすと困る知らせ
  toast(nj.error ? `${nj.kind}に失敗しました: ${nj.error}` : [`${nj.kind}が終わりました`, ...notes].join('。'),
    !!nj.error || notes.some((x) => x.startsWith('注意: ')), notes.length ? 12000 : undefined);
}
// 開いているインデックス（ワークスペースなら一覧）を表す文字列。変わったかどうかを見る
const indexKey = () => JSON.stringify([S.state?.index_dir || '', wsEntries().map((e) => [e.path, e.label, e.enabled])]);

// ---------------------------------------------------------------------------
//  フォルダ・ファイルを選ぶ画面
// ---------------------------------------------------------------------------
const D = { mode: null, path: '', sel: null, resolve: null };
async function browse(path) {
  const r = await api('ls?' + qs({ path: path || '' }));
  D.path = r.path; D.sel = null; D.parent = r.parent;
  $('dlgPath').value = r.path;
  const items = [...r.drives.map((d) => `<li data-dir="${esc(d)}">${icon('build')} ${esc(d)}</li>`),
    ...r.dirs.map((d) => `<li data-dir="${esc(d)}">${icon('folder')} ${esc(d)}</li>`),
    ...(D.mode === 'index' || D.mode === 'wssave' ? r.workspaces.map((f) => `<li data-file="${esc(f)}" title="ワークスペース">${icon('stack')} ${esc(f)}</li>`) : []),
    ...(D.mode === 'fbx' || D.mode === 'ref' ? r.files.map((f) => `<li data-file="${esc(f)}">${icon('file')} ${esc(f)}</li>`) : r.files.length ? [`<li class="muted">FBX ${r.files.length} 個</li>`] : [])];
  $('dlgList').innerHTML = items.join('') || '<li class="muted">（空）</li>';
  $('dlgMsg').textContent = r.is_index ? '✓ インデックスのフォルダです' : '';
  $('dlgOk').disabled = D.mode === 'add' && !r.is_index;
}
const sep = () => (D.path.includes('\\') ? '\\' : '/');
function join(a, b) { return /[\\/]$/.test(a) ? a + b : a + sep() + b; }
// インデックスのフォルダの共通の親（ワークスペースの保存先の初期値。_motion_index などの 1 つ上から）
function commonDir(paths) {
  const parts = paths.map((p) => p.split(/[\\/]/).slice(0, -2));
  if (!parts.length) return '';
  let n = Math.min(...parts.map((x) => x.length));
  while (n > 0 && !parts.every((x) => x.slice(0, n).join('/') === parts[0].slice(0, n).join('/'))) n--;
  const s = paths[0].includes('\\') ? '\\' : '/';
  return n ? parts[0].slice(0, n).join(s) || s : '';
}
function openDialog(mode) {
  D.mode = mode;
  const st = S.state || {};
  const titles = { ref: '参考の FBX で似た動きを探す', index: 'インデックス・ワークスペースを開く', fbx: 'FBX を開く', add: 'インデックスを足す', wssave: 'ワークスペースを保存',
    pickFolder: 'FBX のフォルダを選ぶ', pickIndex: 'インデックスの保存先を選ぶ' };
  $('dlgTitle').textContent = titles[mode];
  $('dlgOk').textContent = isPick() ? 'フォルダーの選択' : 'OK';
  $('dlgExtra').innerHTML = mode === 'wssave' ? `<div class="field" title="下の一覧で保存するフォルダを選ぶ"><span class="fl">名前</span><input id="wsName" class="grow" value="${esc(st.workspace?.name || '')}" placeholder="例: project_a"><span class="unit">.kinedex.json</span></div>` : '';
  $('dlgOk').disabled = false;
  const recent = mode === 'pickFolder' ? st.recent_folders : mode === 'pickIndex' ? st.recent_indexes : mode === 'index' ? [...(st.recent_workspaces || []), ...(st.recent_indexes || [])].slice(0, 12)
    : mode === 'wssave' ? (st.recent_workspaces || []).map((p) => p.replace(/[\\/][^\\/]*$/, '')) : st.recent_indexes;
  $('dlgRecent').innerHTML = (recent || []).map((p) => `<span class="chip" data-p="${esc(p)}" title="${esc(p)}">${esc(p)}</span>`).join('');
  $('dlg').classList.remove('hidden');
  const start = isPick() ? ($(mode === 'pickFolder' ? 'bFolder' : 'bIndex').value.trim() || recent?.[0] || '') : mode === 'index' || mode === 'add' ? (st.index_dir || st.recent_indexes?.[0] || '')
    : mode === 'wssave' ? (st.workspace?.path ? st.workspace.path.replace(/[\\/][^\\/]*$/, '') : commonDir(wsEntries().map((e) => e.path)) || recent?.[0] || '') : (st.recent_folders?.[0] || '');
  guard(() => browse(start));
}
const isPick = () => D.mode === 'pickFolder' || D.mode === 'pickIndex';
$('dlgList').addEventListener('click', (e) => {
  const li = e.target.closest('li'); if (!li) return;
  if (li.dataset.dir) guard(() => browse(/^[A-Z]:\\$/.test(li.dataset.dir) ? li.dataset.dir : join(D.path, li.dataset.dir)));
  if (li.dataset.file) {
    $('dlgList').querySelectorAll('li').forEach((x) => x.classList.remove('sel')); li.classList.add('sel'); D.sel = join(D.path, li.dataset.file);
    if (D.mode === 'wssave') $('wsName').value = li.dataset.file.replace(/\.kinedex\.json$/i, '');
  }
});
$('dlgList').addEventListener('dblclick', (e) => { const li = e.target.closest('li[data-file]'); if (li) $('dlgOk').click(); });
$('dlgRecent').addEventListener('click', (e) => {
  const c = e.target.closest('[data-p]'); if (!c) return;
  if (D.mode === 'index' && /\.kinedex\.json$/i.test(c.dataset.p)) guard(async () => { await openIndex(c.dataset.p); $('dlg').classList.add('hidden'); });
  else guard(() => browse(c.dataset.p));
});
$('dlgUp').onclick = () => D.parent && guard(() => browse(D.parent));
$('dlgGo').onclick = () => guard(() => browse($('dlgPath').value));
$('dlgPath').addEventListener('keydown', (e) => { if (e.key === 'Enter') guard(() => browse($('dlgPath').value)); });
$('dlgCancel').onclick = () => $('dlg').classList.add('hidden');
// 開いているインデックスが変わったら、表示をはじめに戻す（クリップの名前が変わることがあるため）
// 前のインデックスの結果・比較・つなぎの列・ポーズ・棚・分布マップの選択などはすべて消す
// （人形・描いた軌跡・数値の条件・重みなどの、検索の入力の設定は残す）
async function afterIndexChange() {
  forgetMotions();
  closeOverlays();
  S.results = []; S.query = null; S.selResult = -1;
  S.chain = null; S.useChain = false; renderChain();
  S.pins = []; S.pinsClip = null; S.base = null; S.origin = null; S.nav = { list: [], pos: -1 };
  clearViewport();
  Object.assign(SHELF, { kind: 'all', value: '' }); SCOPE.src = ''; $('filterText').value = '';
  Object.assign(MP, { data: null, pts: [], view: null, sel: new Set(), hover: -1, group: null, iso: null, outliers: null, axis: -1 });
  hideMapHover(); $('mapAxisInfo').classList.add('hidden');
  RV.list = [];
  $('searchMsg').textContent = ''; $('findTagList').innerHTML = ''; $('findTagInput').value = '';
  await api('external/clear', { reference_only: true }).catch(() => {});
  await refreshState();
  renderResults(); renderTiles(); renderTags(); renderInfo(); renderPins(); updateMapButtons(); renderSearches();
  if (needsDoll() && S.doll) showDoll();
  await loadCollections();
}
async function openIndex(path) {
  await api('open', { index_dir: path });
  await afterIndexChange();
  const ws = S.state.workspace;
  toast(ws.multi ? `ワークスペースを開きました（インデックス ${ws.entries.length} 個・${S.state.clips.length} 本）` : `インデックスを開きました（${S.state.clips.length} 本）`);
  warnStale();
}
function warnStale() {
  const bad = wsEntries().filter((e) => e.error || e.stale);
  if (bad.length) toast(`作り直しが必要なインデックスがあります: ${bad.map((e) => e.label + (e.stale ? `（古い版の ${e.stale} 本は検索に入りません）` : '')).join('、')}。左上のパスを押すと作り直せます`, true, 8000);
}
$('dlgOk').onclick = () => guard(async () => {
  if (D.mode === 'index') {
    await openIndex(D.sel || D.path);
  } else if (D.mode === 'add') {
    await api('workspace/add', { index_dir: D.path });
    await afterIndexChange();
    toast(`インデックスを足しました（${S.state.clips.length} 本）`);
    warnStale();
  } else if (D.mode === 'wssave') {
    const name = $('wsName').value.trim();
    if (!name) throw new Error('名前を入れてください');
    await api('workspace/save', { path: join(D.path, name) });
    await refreshState();
    toast(`保存しました: ${S.state.workspace.path}`);
  } else if (isPick()) {
    const f = $(D.mode === 'pickFolder' ? 'bFolder' : 'bIndex');
    f.value = D.path;
    f.dispatchEvent(new Event('change'));
  } else if (D.mode === 'ref') {
    if (!D.sel) throw new Error('FBX を選んでください');
    $('dlg').classList.add('hidden');
    await searchByReference(await api('load_fbx', { path: D.sel, reference: true }));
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
$('indexPath').onclick = () => (S.state?.has_index || wsEntries().length ? showWsDlg() : openDialog('index'));
$('btnWorkspace').onclick = () => showWsDlg();

// ---------------------------------------------------------------------------
//  インデックスを作る・更新する画面
// ---------------------------------------------------------------------------
const pathJoin = (a, b) => (/[\\/]$/.test(a) ? a + b : a + (a.includes('\\') ? '\\' : '/') + b);
const buildIndexDir = () => { const f = $('bFolder').value.trim(); return $('bIndex').value.trim() || (f ? pathJoin(f, '_motion_index') : ''); };
async function openBuildDlg() {
  const st = S.state || {};
  $('bFolder').value = ''; $('bIndex').value = st.index_dir || ''; $('bIgnore').value = ''; $('bInclude').value = ''; $('bForce').checked = false;
  $('bFolderList').innerHTML = (st.recent_folders || []).map((p) => `<option value="${esc(p)}">`).join('');
  $('bOther').classList.add('hidden');
  $('buildDlg').classList.remove('hidden');
  await loadBuildSettings(true);
  $('bFolder').focus();
}
// 保存先のインデックスに残した設定（元の FBX のフォルダ・足した除外の骨）を入れる
async function loadBuildSettings(fillFolder = false) {
  const idx = buildIndexDir();
  const r = await api('build/settings?' + qs({ index_dir: idx }));
  $('bIgnore').value = idx ? r.ignore.join('\n') : '';
  $('bInclude').value = idx ? r.include.join('\n') : '';
  $('bInclude').title = '使う骨の名前。ワイルドカード（* は何文字でも、? は 1 文字）で、1 行に 1 つずつ書きます。大文字・小文字は区別しません。' +
    '空ならすべての骨を使い、書くとそれに合う骨だけを使います（そこから除外する骨を外します）。外した骨の子は、残った一番近い親につなぎます。' +
    'インデックスに保存し、次の更新でも使います。変えるとすべてのファイルを読み直します。\n例（基本の骨だけ）: *hips* *spine* *neck* *head* *arm* *hand* *leg* *foot*';
  $('bIgnore').title = '計算から外す骨の名前。ワイルドカード（* は何文字でも、? は 1 文字）で、1 行に 1 つずつ書きます。大文字・小文字は区別しません。' +
    'インデックスに保存し、次の更新でも使います。変えるとすべてのファイルを読み直します。\nいつも外す骨: ' + r.default_ignore.join(' ');
  if (fillFolder && !$('bFolder').value) $('bFolder').value = r.source || S.state?.recent_folders?.[0] || '';
}
$('bIndex').addEventListener('change', () => guard(() => loadBuildSettings()));
$('bFolder').addEventListener('change', () => { if (!$('bIndex').value.trim()) guard(() => loadBuildSettings()); });
$('bFolderBrowse').onclick = () => openDialog('pickFolder');
$('bIndexBrowse').onclick = () => openDialog('pickIndex');
$('bCancel').onclick = () => $('buildDlg').classList.add('hidden');
// 保存先が別のフォルダから作ったインデックスなら、混ざらないように、別に作るか置き換えるかを選んでもらう
async function submitBuild(replace = false) {
  const folder = $('bFolder').value.trim(), index_dir = buildIndexDir();
  if (!folder) throw new Error('FBX のフォルダを入れてください');
  const { other } = replace ? {} : await api('build/settings?' + qs({ index_dir, folder }));
  $('bOther').classList.toggle('hidden', !other);
  if (other) {
    $('bOtherText').textContent = `この保存先は、別のフォルダから作ったインデックスです（${other.clips} 本）: ${other.source}` +
      (other.exists ? '' : '（見つかりません。フォルダを移動したのなら［置き換える］を選んでください）');
    $('bElse').classList.toggle('hidden', index_dir === pathJoin(folder, '_motion_index'));
    return;
  }
  renderJob(await api('build', { folder, index_dir, force: $('bForce').checked, ignore: $('bIgnore').value, include: $('bInclude').value, replace }));
  $('buildDlg').classList.add('hidden');
}
$('bOk').onclick = () => guard(() => submitBuild());
$('bReplace').onclick = () => guard(() => submitBuild(true));
$('bElse').onclick = () => guard(() => { $('bIndex').value = pathJoin($('bFolder').value.trim(), '_motion_index'); return submitBuild(); });
['bFolder', 'bIndex'].forEach((id) => ['input', 'change'].forEach((ev) => $(id).addEventListener(ev, () => $('bOther').classList.add('hidden'))));
$('buildDlg').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && e.target.tagName === 'INPUT' && e.target.type !== 'checkbox') { e.preventDefault(); $('bOk').click(); }
  if (e.key === 'Escape') { e.stopPropagation(); $('bCancel').click(); }
});

// ---------------------------------------------------------------------------
//  ワークスペース（開いているインデックスの一覧）
// ---------------------------------------------------------------------------
function showWsDlg() { renderWsDlg(); $('wsDlg').classList.remove('hidden'); }
function renderWsDlg() {
  const ws = S.state?.workspace || { entries: [] };
  $('wsTitle').textContent = ws.name ? `ワークスペース: ${ws.name}` : 'ワークスペース';
  $('wsTitle').title = ws.path || '保存していません（次に起動したときは開き直します）';
  $('wsList').innerHTML = ws.entries.map((e, i) => {
    const st = e.error ? `<span class="err" title="${esc(e.error)}">${icon('warn')} 開けません</span>`
      : e.stale ? `<span class="warn" title="${e.stale} 本が古い版の特徴量で作られています。混ぜると比べられないので、作り直すまで検索に入れません">${icon('warn')} 古い ${e.stale} 本</span>` +
        `<button class="btn" data-op="rebuild" title="${esc(e.source || '')} から作り直す"${e.source ? '' : ' disabled'}>作り直す</button>`
      : `<span>${e.clips} 本</span>`;
    return `<li data-path="${esc(e.path)}" class="${e.enabled ? '' : 'off'}">
      <label class="switch" title="検索に使う"><input type="checkbox" data-op="enabled" ${e.enabled ? 'checked' : ''}></label>
      <span class="dot" style="background:var(--src-${i % 6 + 1})"></span>
      <input data-op="label" value="${esc(e.label)}" title="ラベル（結果に出る名前）">
      <span class="path" title="${esc(e.path)}"><bdi>${esc(e.path)}</bdi></span>
      <span class="acts">${st}<button class="icon-btn xs" data-op="remove" title="一覧から外す（ファイルは消しません）">${icon('x')}</button></span></li>`;
  }).join('') || '<li class="empty">インデックスがありません。［足す］から加えてください</li>';
}
$('wsList').addEventListener('change', (e) => {
  const li = e.target.closest('li[data-path]'), op = e.target.dataset.op; if (!li || !op) return;
  const body = { path: li.dataset.path };
  if (op === 'enabled') body.enabled = e.target.checked;
  else if (op === 'label') body.label = e.target.value.trim();
  else return;
  guard(async () => { await api('workspace/update', body); await afterIndexChange(); });
});
$('wsList').addEventListener('click', (e) => {
  const li = e.target.closest('li[data-path]'), op = e.target.closest('button[data-op]')?.dataset.op; if (!li || !op) return;
  if (op === 'remove') guard(async () => { await api('workspace/remove', { path: li.dataset.path }); await afterIndexChange(); });
  if (op === 'rebuild') guard(async () => { renderJob(await api('workspace/rebuild', { path: li.dataset.path })); });
});
$('wsAdd').onclick = () => openDialog('add');
$('wsOpen').onclick = () => openDialog('index');
$('wsSave').onclick = () => openDialog('wssave');
$('wsClose').onclick = () => $('wsDlg').classList.add('hidden');
$('btnBuild').onclick = () => guard(openBuildDlg);
$('btnOpenFbx').onclick = () => openDialog('fbx');
$('btnRefFbx').onclick = () => openDialog('ref');

// ---------------------------------------------------------------------------
//  参考の FBX で探す（ドロップ・Ctrl+O・上のアイコン）: クリップ全体をクエリにして、似た動きを探す
// ---------------------------------------------------------------------------
async function searchByReference(r) {
  S.motions.delete(r.name); PV.delete(r.name);
  if (!S.state?.has_index) { await refreshState(); await openClip(r.name); throw new Error('インデックスを開くと、似た動きを探せます'); }
  // 前の結果・比較・範囲は、新しい参考の FBX のものではないので消す（タイルで見ていれば、タイルのまま）
  const tiles = $('optTiles').checked;
  await refreshState();
  await openClip(r.name);
  await setResults(null, [], { view: false, nav: false });
  if (tiles) $('optTiles').checked = true;
  if (mode() !== 'transition') document.querySelector('input[name=mode][value=similar]').checked = true;   // 接続を選んでいれば、つながる候補を探す
  await onModeChanged();
  setRange(null);
  await runSearch();
}
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');
window.addEventListener('dragenter', (e) => { if (!hasFiles(e)) return; e.preventDefault(); dragDepth++; $('dropzone').classList.remove('hidden'); });
window.addEventListener('dragover', (e) => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
window.addEventListener('dragleave', (e) => { if (!hasFiles(e)) return; if (--dragDepth <= 0) { dragDepth = 0; $('dropzone').classList.add('hidden'); } });
window.addEventListener('drop', (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $('dropzone').classList.add('hidden');
  const files = [...e.dataTransfer.files].filter((f) => /\.fbx$/i.test(f.name));
  if (!files.length) return toast('FBX をドロップしてください', true);
  if (files.length > 1) toast(`${files.length} 個のうち、最初の ${files[0].name} で探します`, false, 4000);
  guard(async () => {
    toast(`${files[0].name} を読んでいます…`, false, 60000);
    const b = busyStart('FBX を読んでいます');
    let res, r;
    try {
      res = await fetch('/api/upload_fbx?' + qs({ name: files[0].name }), { method: 'POST', body: files[0], headers: { 'X-Kinedex-Page': UI_PAGE } });
      r = await res.json().catch(() => ({ error: 'サーバーの応答が読めません' }));
    } finally { busyEnd(b); }
    if (!res.ok || r.error) throw new Error(r.error || res.statusText);
    $('toast').classList.add('hidden');
    await searchByReference(r);
  });
});

// ---------------------------------------------------------------------------
//  そのほかの操作
// ---------------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll('.tabs button').forEach((b) => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.id === 'tab-' + name));
  if (LY.right.collapsed) setPanel('right', false);
}
document.querySelectorAll('.tabs button').forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));   // 畳んでいれば開く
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

// マウスの戻る・進むのボタンでも操作の履歴を行き来する
window.addEventListener('mouseup', (e) => { if (e.button === 3 || e.button === 4) { e.preventDefault(); navStep(e.button === 3 ? -1 : 1); } });
window.addEventListener('keydown', (e) => {
  const tag = e.target.tagName;
  if (e.key === 'F1') { e.preventDefault(); $('help').classList.remove('hidden'); return; }
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runSearch(); return; }
  if (e.key.toLowerCase() === 'o' && (e.ctrlKey || e.metaKey) && !e.shiftKey) { e.preventDefault(); openDialog('ref'); return; }
  if (S.view === 'doll' && !(tag === 'INPUT' && e.target.type !== 'checkbox' && e.target.type !== 'radio') && tag !== 'SELECT') {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); dollUndo(); return; }
    if (e.key === 'Enter') { e.preventDefault(); addDollPose(); return; }
    if (e.key.toLowerCase() === 'f') { frameActors(true); return; }
    if (e.key === 'Escape' && S.drawMode) { setDrawMode(false); return; }
  }
  if (tag === 'INPUT' && e.target.type !== 'checkbox' && e.target.type !== 'radio' || tag === 'SELECT' || tag === 'TEXTAREA') return;
  // 操作の履歴: Alt+← 戻る・Alt+→ 進む・H 一覧
  if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) { e.preventDefault(); navStep(e.key === 'ArrowLeft' ? -1 : 1); return; }
  if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === 'h') { showHistPanel(!HP.open); return; }
  // パネルの表示・隠す（[ 左 ・ ] 右 ・ L タイムライン ・ \ すべて。JIS の ¥ も）
  if (!e.ctrlKey && !e.metaKey && !e.altKey && ['[', ']', '\\', '¥', 'l', 'L'].includes(e.key)) {
    if (e.key === '[') setPanel('left', !LY.left.collapsed);
    else if (e.key === ']') setPanel('right', !LY.right.collapsed);
    else if (e.key.toLowerCase() === 'l') setPanel('timeline', !LY.timeline.collapsed);
    else { const c = !(LY.left.collapsed && LY.right.collapsed && LY.timeline.collapsed); LY.left.collapsed = LY.right.collapsed = LY.timeline.collapsed = c; applyLayout(); saveLayout(); }
    return;
  }
  if (e.key === 'Escape') {
    if (!$('help').classList.contains('hidden')) $('help').classList.add('hidden');
    else if (!$('dlg').classList.contains('hidden')) $('dlg').classList.add('hidden');
    else if (!$('buildDlg').classList.contains('hidden')) $('buildDlg').classList.add('hidden');
    else if (!$('wsDlg').classList.contains('hidden')) $('wsDlg').classList.add('hidden');
    else if (MP.open && MP.axis >= 0) showMapAxis(-1);
    else if (MP.open && MP.sel.size) clearMapSel();
    else if (MP.open) showMap(false);
    else if (!$('review').classList.contains('hidden')) closeReview();
    else if (!$('skels').classList.contains('hidden')) showSkels(false);
    else if (HP.open) showHistPanel(false);
    else if (!$('qdrawer').classList.contains('hidden')) setDrawer(false);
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
  else if (k === 'b') $('btnColAdd').click();
});
window.addEventListener('keydown', (e) => {
  const tag = e.target.tagName;
  if (tag === 'INPUT' && e.target.type !== 'checkbox' && e.target.type !== 'radio' || tag === 'SELECT' || tag === 'TEXTAREA' || S.view === 'doll') return;
  if (e.key.toLowerCase() === 't' && !e.ctrlKey && !e.metaKey && S.results.length) setTiles(!$('optTiles').checked);
  if (e.key.toLowerCase() === 'q' && !e.ctrlKey && !e.metaKey && !e.altKey) setDrawer($('qdrawer').classList.contains('hidden'));
  if (e.key.toLowerCase() === 'm' && !e.ctrlKey && !e.metaKey && !e.altKey) guard(() => showMap(!MP.open));
  if (e.key.toLowerCase() === 'f' && MP.open && MP.view) { fitMap(); drawMap(); }
  if (e.key.toLowerCase() === 'g' && MP.open && MP.sel.size && !e.ctrlKey && !e.metaKey && !e.altKey) guard(mapGroupSearch);
});

// ---------------------------------------------------------------------------
//  検索の入力: モード・絞り込み（タグ・数値）
// ---------------------------------------------------------------------------
const poseSrc = () => document.querySelector('input[name=poseSrc]:checked').value;
const needsDoll = () => mode() === 'trajectory' || (mode() === 'poses' && poseSrc() === 'doll');
function updateModeUI() {
  const md = mode(), src = poseSrc();
  const show = (id, on) => $(id).classList.toggle('hidden', !on);
  show('transBox', md === 'transition');
  show('posesBox', md === 'poses');
  show('pinsPart', src === 'clip');
  show('dollPosesPart', src === 'doll');
  show('velWRow', src === 'clip');
  show('dollBox', needsDoll());
  show('trajBox', md === 'trajectory');
  show('optsBox', true);
  $('optsBox').classList.toggle('only-body', md === 'filter');      // 条件の一覧では区分（と対象）だけ
  show('weightsBox', md !== 'trajectory' && md !== 'transition');
  $('optSearchMirror').closest('.switch').classList.toggle('hidden', md === 'transition');
  $('skelRow').classList.toggle('hidden', md === 'trajectory' || md === 'filter');
  $('btnSearch').querySelector('span').textContent = md === 'filter' ? '一覧' : '検索';
  trajGroup.visible = md === 'trajectory' && S.view === 'doll';
  if (md !== 'trajectory' && S.drawMode) setDrawMode(false);
}
async function onModeChanged() {
  updateModeUI();
  renderQueryDesc();
  if (needsDoll()) {
    if (!S.doll) await makeDoll(S.cur && !S.cur.joined ? 'clip' : 'biped');
    else if (S.view !== 'doll') showDoll();
  } else if (S.view === 'doll') {
    // 人形をやめる: 人形を作る前のクリップ（つないだプレビューなら、その元のクリップ）に戻る。無ければ何も無い状態
    if (S.cur && !S.cur.joined) await openClip(S.cur.name, { keepResult: true, keepOverlay: true });
    else await backToBase({ keepResult: true });
  } else if (S.joined && mode() !== 'transition') {
    await backToBase({ keepResult: true });     // つないだプレビューのままでは、ほかの検索のクエリにならない
  }
  updateModeUI();
}
const fmtStat = (v) => (v == null ? '-' : Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(2));
function renderStatRows() {
  const defs = S.state?.stat_defs || [];
  const used = new Set([...$('statRows').querySelectorAll('.st')].map((r) => r.dataset.k));
  $('statAdd').innerHTML = '<option value="">＋ 数値の条件</option>' +
    defs.filter((d) => !used.has(d.key)).map((d) => `<option value="${d.key}" title="${esc(d.help)}">${esc(d.label)}</option>`).join('');
  updateStatCount();
}
function addStatRow(k) {
  const d = (S.state?.stat_defs || []).find((x) => x.key === k);
  if (!d) return;
  const row = document.createElement('div');
  row.className = 'st'; row.dataset.k = k; row.title = d.help;
  // 移動の向きは、角度ではなく前・左・右・後ろから選ぶ（後ろは 135〜−135 の向こう側）
  row.innerHTML = `<span class="nm">${esc(d.label)}${k === 'direction' ? '' : `<small>${esc(d.unit)}</small>`}</span>
    ${k === 'direction' ? `<select class="grow" data-k="${k}">${DIRS.map(([l, lo, hi]) => `<option value="${lo},${hi}">${l}</option>`).join('')}</select>`
    : `<input type="number" step="any" data-k="${k}" data-i="0" placeholder="最小"><input type="number" step="any" data-k="${k}" data-i="1" placeholder="最大">`}
    <button class="icon-btn xs" data-rm title="外す">${icon('x')}</button>`;
  $('statRows').appendChild(row);
  row.querySelectorAll('input').forEach((i) => i.addEventListener('input', updateStatCount));
  row.querySelector('input, select').focus();
  renderStatRows();
}
const DIRS = [['前へ', -45, 45], ['左へ', 45, 135], ['右へ', -135, -45], ['後ろへ', 135, -135]];
const dirRange = (lo, hi) => DIRS.find((d) => d[1] === lo && d[2] === hi)?.[0];
function updateStatCount() {
  const n = $('statRows').querySelectorAll('.st').length + ($('filterTags').value.trim() ? 1 : 0);
  $('statCount').textContent = n || '';
}
$('statAdd').addEventListener('change', () => { addStatRow($('statAdd').value); });
$('statRows').addEventListener('click', (e) => { if (e.target.closest('[data-rm]')) { e.target.closest('.st').remove(); renderStatRows(); } });
$('filterTags').addEventListener('input', updateStatCount);
$('btnClearStats').onclick = () => { $('statRows').innerHTML = ''; $('filterTags').value = ''; renderStatRows(); };
function getFilter(force = false) {
  if (!force && !$('useFilter').checked) return {};
  const conds = {};
  $('statRows').querySelectorAll('input').forEach((i) => {
    if (i.value === '') return;
    const c = conds[i.dataset.k] || (conds[i.dataset.k] = [null, null]);
    c[+i.dataset.i] = +i.value;
  });
  $('statRows').querySelectorAll('select[data-k]').forEach((sl) => { conds[sl.dataset.k] = sl.value.split(',').map(Number); });
  const tags = $('filterTags').value.split(/[,、]+/).map((t) => t.trim()).filter(Boolean);
  const f = {};
  if (Object.keys(conds).length) f.conds = conds;
  if (tags.length) f.tags = tags;
  return f;
}
function filterDesc(f) {
  const defs = new Map((S.state?.stat_defs || []).map((d) => [d.key, d]));
  const parts = [];
  if (f.tags) parts.push('タグ ' + f.tags.join('・'));
  for (const [k, [lo, hi]] of Object.entries(f.conds || {})) {
    const d = defs.get(k);
    parts.push(k === 'direction' && dirRange(lo, hi) ? `${d?.label || k} ${dirRange(lo, hi)}` : `${d?.label || k} ${lo ?? ''}〜${hi ?? ''} ${d?.unit || ''}`);
  }
  return parts.join(' / ') || '条件なし（すべて）';
}
// 絞り込みの結果の行: 長さと、条件に使った項目だけを単位付きで
function statSummary(st, conds) {
  if (!st) return '';
  const defs = new Map((S.state?.stat_defs || []).map((d) => [d.key, d]));
  const keys = Object.keys(conds || {}).filter((k) => k !== 'duration' && defs.has(k));
  return [`<span>${fmtSec(st.duration)}</span>`, ...keys.map((k) => `<span title="${esc(defs.get(k).help)}">${esc(shortStat(k))} ${statText(k, st[k])}</span>`)].join('');
}
const SHORT_STAT = { speed_mean: '速さ', speed_max: '最高速', distance: '移動', direction: '向き', turn: '旋回', turn_abs: '旋回', jump_height: 'ジャンプ', crouch_depth: 'しゃがみ', air_time: '空中', energy: '動き' };
const shortStat = (k) => SHORT_STAT[k] || (S.state?.stat_defs || []).find((d) => d.key === k)?.label || k;
// 数値を単位付きで（移動の向きは前・左・右・後ろの言葉で）
function statText(k, v) {
  if (k === 'direction') return dirText(v);
  if (v == null) return '-';
  const u = (S.state?.stat_defs || []).find((d) => d.key === k)?.unit || '';
  return k === 'duration' ? fmtSec(v) : `${fmtStat(v)} ${u === '度' ? '°' : u}`;
}
const dirText = (v) => (v == null ? 'その場' : Math.abs(v) <= 45 ? '前へ' : Math.abs(v) >= 135 ? '後ろへ' : v > 0 ? '左へ' : '右へ');

// ---------------------------------------------------------------------------
//  人形
// ---------------------------------------------------------------------------
const nest = (a) => { const o = []; for (let i = 0; i < a.length; i += 3) o.push([a[i], a[i + 1], a[i + 2]]); return o; };
function renderDollSources() {
  const sel = $('dollSrc'), v = sel.value;
  sel.innerHTML = '<option value="clip">今のクリップ・フレーム</option>' +
    (S.state?.templates || []).map((t) => `<option value="${esc(t.key)}">${esc(t.label)}（テンプレート）</option>`).join('');
  if (v) sel.value = v;
}
// 人形のポーズの並び → Actor に渡す「動き」の形（live なら 1 姿勢を S.doll.pos のまま参照）
function dollMotion(list, live = false) { return motionFromDoll(S.doll, list, live); }
function motionFromDoll(d, list, live = false) {
  const J = d.joints.length, T = list.length;
  const pos = live && T === 1 ? list[0] : new Float32Array(T * J * 3);
  if (!(live && T === 1)) list.forEach((p, t) => pos.set(p, t * J * 3));
  const fwd = new Float32Array(T * 2); for (let t = 0; t < T; t++) fwd[t * 2 + 1] = 1;
  return {
    name: '<人形>', joints: d.joints, parents: d.parents, J, T, pos, fwd, E: d.effectors.length,
    contacts: new Uint8Array(T * d.effectors.length), effectors: d.effectors, role: d.role, effector_of: d.effector_of,
    hub: d.hub, src: [...Array(T).keys()], fps: 1, src_fps: 0, L: d.L,
  };
}
async function makeDoll(src) {
  let joints, parents, positions, info, label;
  if (src === 'clip') {
    const m = S.cur;
    if (!m) throw new Error('クリップを選んでから作ってください（またはテンプレートを選ぶ）');
    const t = Math.round(S.t), J = m.J, o = (t * J + m.hub) * 3;
    const hx = m.pos[o], hz = m.pos[o + 2];
    const yaw = Math.atan2(m.fwd[t * 2], m.fwd[t * 2 + 1]);
    const c = Math.cos(-yaw), s = Math.sin(-yaw);
    positions = [];
    for (let j = 0; j < J; j++) {
      const x = m.pos[(t * J + j) * 3] - hx, y = m.pos[(t * J + j) * 3 + 1], z = m.pos[(t * J + j) * 3 + 2] - hz;
      positions.push([x * c + z * s, y, -x * s + z * c]);
    }
    joints = m.joints; parents = m.parents;
    info = await api('doll/describe', { joints, parents, positions });
    label = `${m.name} のフレーム ${fmtF(curFrame())}`;
  } else {
    info = await api('doll/template', { key: src });
    joints = info.joints; parents = info.parents; positions = info.positions;
    label = 'テンプレート: ' + info.label;
  }
  const J = joints.length, rest = new Float32Array(positions.flat());
  const hubY = rest[info.hub * 3 + 1];
  const effectors = info.effectors.map((e) => ({ ...e, lower: rest[e.joint * 3 + 1] < 0.35 * hubY }));
  const kids = Array.from({ length: J }, () => []);
  parents.forEach((p, j) => { if (p >= 0) kids[p].push(j); });
  const same = S.doll && S.doll.signature === info.signature && S.doll.joints.length === J;
  S.doll = { src, label, joints, parents, J, rest, pos: rest.slice(), role: info.role, effector_of: info.effector_of,
    effectors, hub: info.hub, L: info.L, signature: info.signature, kids };
  if (!same) { S.dollPoses = []; S.dollPoseSel = -1; }
  S.dollUndo = [];
  $('dollDesc').textContent = `${label} ・ 末端 ${effectors.length}`;
  $('dollDesc').title = effectors.map((e) => e.name).join('・');
  renderDollPoses();
  showDoll();
}
function showDoll() {
  if (!S.doll) return;
  viewTicket();                 // 読み込みを待っているクリップ・結果は出さない
  closeOverlays();
  S.view = 'doll'; document.body.classList.add('dollview'); S.compare = null; setPlaying(false);
  clearActors();
  actors.main = new Actor(dollMotion([S.doll.pos], true), 'single');
  actors.main.noTrail = true;
  actors.main.place(0, false, 0, false);
  actors.main.setFrame(0);
  $('viewport').classList.add('doll');
  $('vpEmpty').classList.add('hidden');
  $('btnEndCompare').classList.add('hidden');
  $('vpTitle').innerHTML = `${icon('doll')} 人形 <span class="sub">${esc(S.doll.label)}</span>`;
  $('vpTitle').title = '';
  updateModeUI();
  updateTrajLine();
  frameActors(true);
  drawTimeline(); renderClipList();
}
function leaveDoll() {
  if (S.view !== 'doll') return;
  S.view = 'clip'; document.body.classList.remove('dollview');
  setDrawMode(false);
  $('viewport').classList.remove('doll');
  trajGroup.visible = false;
}
function dollP(j, arr = S.doll.pos) { return new THREE.Vector3(arr[j * 3], arr[j * 3 + 1], arr[j * 3 + 2]); }
function setDollP(j, v) { S.doll.pos[j * 3] = v.x; S.doll.pos[j * 3 + 1] = v.y; S.doll.pos[j * 3 + 2] = v.z; }
function isAncestor(a, b) { for (let p = S.doll.parents[b]; p >= 0; p = S.doll.parents[p]) if (p === a) return true; return false; }
const movesWhole = (j) => j === S.doll.hub || isAncestor(j, S.doll.hub);
// 動かす骨 j から、ハブ側の付け根（固定する骨）までの鎖。最後が付け根
function chainFor(j) {
  const d = S.doll, out = [j];
  for (let p = d.parents[j]; p >= 0; p = d.parents[p]) {
    out.push(p);
    if (p === d.hub || isAncestor(p, d.hub)) break;
  }
  return out;
}
// FABRIK: 骨の長さを保って、鎖の先を target へ。鎖の途中から生えた骨（指・ねじれの骨など）は付いて動く
function solveChain(chain, target) {
  const n = chain.length;
  if (n < 2) return;
  const old = S.doll.pos.slice();
  const P = chain.map((j) => dollP(j));
  const len = []; for (let i = 0; i < n - 1; i++) len.push(P[i].distanceTo(P[i + 1]));
  const root = P[n - 1].clone();
  for (let it = 0; it < 16; it++) {
    P[0].copy(target);
    for (let i = 1; i < n; i++) P[i].sub(P[i - 1]).setLength(len[i - 1] || 1e-6).add(P[i - 1]);
    P[n - 1].copy(root);
    for (let i = n - 2; i >= 0; i--) P[i].sub(P[i + 1]).setLength(len[i] || 1e-6).add(P[i + 1]);
    if (P[0].distanceTo(target) < 1e-4) break;
  }
  const inChain = new Map(chain.map((j, i) => [j, i]));
  chain.forEach((j, i) => setDollP(j, P[i]));
  const d = S.doll;
  for (let k = 0; k < d.J; k++) {
    if (inChain.has(k)) continue;
    let c = d.parents[k];
    while (c >= 0 && !inChain.has(c)) c = d.parents[c];
    if (c < 0 || c === chain[n - 1]) continue;
    const delta = dollP(c).sub(dollP(c, old));
    setDollP(k, dollP(k, old).add(delta));
  }
}
const raycaster = new THREE.Raycaster();
function mouseRay(e) {
  const rc = canvas.getBoundingClientRect();
  raycaster.setFromCamera(new THREE.Vector2((e.clientX - rc.left) / rc.width * 2 - 1, -(e.clientY - rc.top) / rc.height * 2 + 1), camera);
  return raycaster.ray;
}
function pickJoint(e) {
  const rc = canvas.getBoundingClientRect(), mx = e.clientX - rc.left, my = e.clientY - rc.top;
  let best = -1, bd = 14 * 14;
  for (let j = 0; j < S.doll.J; j++) {
    if (S.doll.role[j] === 3) continue;
    const p = dollP(j).project(camera);
    const x = (p.x + 1) / 2 * rc.width, y = (1 - p.y) / 2 * rc.height;
    let dd = (x - mx) ** 2 + (y - my) ** 2;
    if (S.doll.role[j] !== 0) dd *= 0.6;            // 末端・ハブを優先してつかむ
    if (dd < bd) { bd = dd; best = j; }
  }
  return best;
}
let dollDrag = null, stroke = false;
function pushUndo() { S.dollUndo.push(S.doll.pos.slice()); if (S.dollUndo.length > 100) S.dollUndo.shift(); }
function dollUndo() { const p = S.dollUndo.pop(); if (p) { S.doll.pos.set(p); updateDollActor(); } }
function updateDollActor() { if (S.view === 'doll' && actors.main) actors.main.setFrame(0); }
function strokePlane() {
  const h = dollP(S.doll.hub), v = $('trajView').value;
  const n = v === 'front' ? new THREE.Vector3(0, 0, 1) : v === 'side' ? new THREE.Vector3(1, 0, 0) : new THREE.Vector3(0, 1, 0);
  return new THREE.Plane().setFromNormalAndCoplanarPoint(n, h);
}
function dollMouseDown(e) {
  if (S.view !== 'doll' || !S.doll || e.button !== 0 || e.altKey) return false;
  if (S.drawMode) {
    stroke = true;
    S.traj = { points: [], hub: dollP(S.doll.hub).toArray(), L: S.doll.L, view: $('trajView').value, plane: strokePlane() };
    addStrokePoint(e);
    return true;
  }
  const j = pickJoint(e);
  if (j < 0) return false;
  pushUndo();
  const p0 = dollP(j);
  const n = new THREE.Vector3(); camera.getWorldDirection(n);
  dollDrag = { j, p0, plane: new THREE.Plane().setFromNormalAndCoplanarPoint(n, p0), old: S.doll.pos.slice(), chain: movesWhole(j) ? null : chainFor(j) };
  return true;
}
function addStrokePoint(e) {
  const v = new THREE.Vector3();
  if (!mouseRay(e).intersectPlane(S.traj.plane, v)) return;
  const pts = S.traj.points, last = pts[pts.length - 1];
  if (last && v.distanceTo(new THREE.Vector3(...last)) < 0.01) return;
  pts.push(v.toArray());
  updateTrajLine();
}
function dollMouseMove(e) {
  if (stroke) { addStrokePoint(e); return true; }
  if (!dollDrag) return false;
  const t = new THREE.Vector3();
  if (!mouseRay(e).intersectPlane(dollDrag.plane, t)) return true;
  S.doll.pos.set(dollDrag.old);
  if (!dollDrag.chain) {
    const delta = t.clone().sub(dollDrag.p0);
    for (let j = 0; j < S.doll.J; j++) setDollP(j, dollP(j).add(delta));
    if ($('optLockFeet').checked) {
      for (const ef of S.doll.effectors) if (ef.lower) solveChain(chainFor(ef.joint), dollP(ef.joint, dollDrag.old));
    }
  } else {
    solveChain(dollDrag.chain, t);
  }
  updateDollActor();
  return true;
}
function dollMouseUp() {
  if (stroke) {
    stroke = false;
    if (S.traj.points.length < 3) { S.traj.points = []; toast('もう少し長く描いてください', true, 2000); }
    updateTrajLine();
  }
  dollDrag = null;
}
function addDollPose() {
  if (!S.doll) return;
  S.dollPoses.push(S.doll.pos.slice());
  S.dollPoseSel = S.dollPoses.length - 1;
  document.querySelector('input[name=mode][value=poses]').checked = true;
  document.querySelector('input[name=poseSrc][value=doll]').checked = true;
  updateModeUI();
  renderDollPoses();
  toast(`ポーズ ${S.dollPoses.length} を足しました`, false, 1500);
}
function renderDollPoses() {
  $('dollPoseList').innerHTML = S.dollPoses.map((_, i) => `<li class="${i === S.dollPoseSel ? 'cur' : ''}"><span class="n">${i + 1}</span>
    <a data-show="${i}" title="この姿勢を人形に出す">ポーズ ${i + 1}</a>
    <span class="acts"><button class="icon-btn xs" data-set="${i}" title="今の姿勢で上書き">${icon('check')}</button><button class="icon-btn xs" data-up="${i}" title="前へ">${icon('up')}</button><button class="icon-btn xs" data-del="${i}" title="外す">${icon('x')}</button></span></li>`).join('');
}
$('dollPoseList').addEventListener('click', (e) => {
  const t = e.target.closest('[data-show],[data-set],[data-del],[data-up]'), P = S.dollPoses; if (!t) return;
  if (t.dataset.show) { const i = +t.dataset.show; pushUndo(); S.doll.pos.set(P[i]); S.dollPoseSel = i; if (S.view !== 'doll') showDoll(); else updateDollActor(); }
  if (t.dataset.set) { P[+t.dataset.set] = S.doll.pos.slice(); toast(`ポーズ ${+t.dataset.set + 1} を上書きしました`, false, 1500); }
  if (t.dataset.del) { P.splice(+t.dataset.del, 1); S.dollPoseSel = -1; }
  if (t.dataset.up && +t.dataset.up > 0) { const i = +t.dataset.up; [P[i - 1], P[i]] = [P[i], P[i - 1]]; }
  renderDollPoses();
});
$('btnAddDollPose').onclick = addDollPose;
$('btnMakeDoll').onclick = () => guard(() => makeDoll($('dollSrc').value));
$('btnDollReset').onclick = () => { if (!S.doll) return; pushUndo(); S.doll.pos.set(S.doll.rest); updateDollActor(); };
$('btnShowDoll').onclick = () => guard(async () => { if (!S.doll) await makeDoll(S.cur ? 'clip' : 'biped'); else showDoll(); });

// ---------------------------------------------------------------------------
//  軌跡
// ---------------------------------------------------------------------------
const trajGroup = new THREE.Group(); scene.add(trajGroup); trajGroup.visible = false;
const TRAJ_COLOR = 0xc28bff, ACT_COLOR = 0xffa040;
function trajObjects(pts, color, parent) {
  if (pts.length < 2) return;
  const v = pts.map((p) => new THREE.Vector3(...p));
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(v), new THREE.LineBasicMaterial({ color, depthTest: false }));
  line.renderOrder = 10;
  const dot = new THREE.Mesh(new THREE.SphereGeometry(0.025, 10, 8), new THREE.MeshBasicMaterial({ color, depthTest: false }));
  dot.position.copy(v[0]); dot.renderOrder = 10;
  const a = v[v.length - 1], b = v[Math.max(0, v.length - 4)];
  const dir = a.clone().sub(b); if (dir.length() < 1e-6) dir.set(0, 1, 0);
  const cone = new THREE.Mesh(new THREE.ConeGeometry(0.03, 0.08, 12), new THREE.MeshBasicMaterial({ color, depthTest: false }));
  cone.position.copy(a); cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize()); cone.renderOrder = 10;
  parent.add(line, dot, cone);
}
function clearGroup(g) { while (g.children.length) { const o = g.children.pop(); o.geometry?.dispose(); o.material?.dispose(); } }
function updateTrajLine() {
  clearGroup(trajGroup);
  trajObjects(S.traj.points, TRAJ_COLOR, trajGroup);
  trajGroup.visible = mode() === 'trajectory' && S.view === 'doll';
  $('trajInfo').textContent = S.traj.points.length >= 2 ? '' : '';
}
function setDrawMode(on) {
  S.drawMode = on;
  if (on && !$('optQPin').checked) setDrawer(false);     // 描くあいだはビューポートを広く
  $('viewport').classList.toggle('draw', on);
  $('btnDraw').classList.toggle('on', on);
  $('btnDraw').querySelector('span').textContent = on ? '描いています（Esc）' : '描く';
  if (!on || !S.doll) return;
  if (S.view !== 'doll') showDoll();
  const v = $('trajView').value;
  cam.target.copy(dollP(S.doll.hub)); cam.target.y *= 0.9;
  if (v === 'front') { cam.yaw = 0; cam.pitch = 0.02; }
  else if (v === 'side') { cam.yaw = Math.PI / 2; cam.pitch = 0.02; }
  else { cam.yaw = 0; cam.pitch = 1.45; }
  updateCamera();
}
$('btnDraw').onclick = () => guard(async () => {
  if (!S.doll) await makeDoll(S.cur ? 'clip' : 'biped');
  setDrawMode(!S.drawMode);
});
$('btnClearTraj').onclick = () => { S.traj = { points: [] }; updateTrajLine(); };
$('trajView').addEventListener('change', () => { if (S.drawMode) setDrawMode(true); });
// 描いた点（ビューアの座標）→ 体の座標 [前, 上, 左]（体格単位・ハブが原点）
function trajQueryPoints() {
  const t = S.traj;
  if (!t.points || t.points.length < 2) throw new Error('［✏ 描く］で通り道を描いてください');
  const [hx, hy, hz] = t.hub, L = t.L || 1;
  return t.points.map(([x, y, z]) => [(z - hz) / L, (y - hy) / L, (x - hx) / L]);
}
// 結果に、描いた線（紫）と実際の通り道（橙）を重ねる。どちらも区間の始めの体の位置・向きを基準にする
function addTrajOverlay(actor, r) {
  const q = S.query, m = actor.m;
  if (!r || !q?.points) return;
  const e = m.joints.indexOf(r.effector);
  if (e < 0) return;
  const J = m.J, a = Math.round(srcToIdx(m, r.start)), b = Math.round(srcToIdx(m, r.end));
  const H = (t) => new THREE.Vector3(m.pos[(t * J + m.hub) * 3], m.pos[(t * J + m.hub) * 3 + 1], m.pos[(t * J + m.hub) * 3 + 2]);
  const F = (t) => { const f = new THREE.Vector3(m.fwd[t * 2], 0, m.fwd[t * 2 + 1]); return f.lengthSq() > 1e-9 ? f.normalize() : new THREE.Vector3(0, 0, 1); };
  const body = [];                                  // 実際の通り道（体の座標）
  for (let t = a; t <= b; t++) {
    const f = F(t), l = new THREE.Vector3(f.z, 0, -f.x);
    const rel = new THREE.Vector3(m.pos[(t * J + e) * 3], m.pos[(t * J + e) * 3 + 1], m.pos[(t * J + e) * 3 + 2]).sub(H(t));
    body.push([rel.dot(f), rel.y, rel.dot(l)]);
  }
  const axes = { front: [1, 2], side: [0, 1], top: [0, 2] }[q.view] || [0, 1, 2];
  const mean = (arr, k) => arr.reduce((s, p) => s + p[k], 0) / Math.max(arr.length, 1);
  const qp = q.points.map((p) => [p[0], p[1], r.mirrored ? -p[2] : p[2]]);
  for (let k = 0; k < 3; k++) {
    const keep = axes.includes(k) && $('trajPos').checked;
    const shift = keep ? 0 : mean(body, k) - mean(qp, k);
    qp.forEach((p) => { p[k] += shift; });
  }
  const h0 = H(a), f0 = F(a), l0 = new THREE.Vector3(f0.z, 0, -f0.x);
  const toWorld = (p) => h0.clone().addScaledVector(f0, p[0]).add(new THREE.Vector3(0, p[1], 0)).addScaledVector(l0, p[2]).toArray();
  const g = new THREE.Group();
  trajObjects(qp.map(toWorld), TRAJ_COLOR, g);
  trajObjects(body.map(toWorld), ACT_COLOR, g);
  actor.inner.add(g);
}

// ---------------------------------------------------------------------------
//  パネルの幅・畳む（ホームフォルダの設定に残す）
// ---------------------------------------------------------------------------
const LY_DEF = { left: { w: 260, min: 180, max: 520 }, right: { w: 320, min: 260, max: 620 }, timeline: { h: 92, min: 44, max: 320 } };
const LY = { left: { w: 260, collapsed: false }, right: { w: 320, collapsed: false }, timeline: { h: 92, collapsed: false }, folded: {}, tree: {} };
const RAIL = 40;
function applyLayout() {
  const lw = LY.left.collapsed ? RAIL : LY.left.w, rw = LY.right.collapsed ? RAIL : LY.right.w;
  $('layout').style.gridTemplateColumns = `${lw}px minmax(0, 1fr) ${rw}px`;
  $('left').classList.toggle('collapsed', LY.left.collapsed);
  $('right').classList.toggle('collapsed', LY.right.collapsed);
  $('btnPanelL').classList.toggle('on', !LY.left.collapsed);
  $('btnPanelR').classList.toggle('on', !LY.right.collapsed);
  $('tlCanvas').style.height = LY.timeline.h + 'px';
  $('timeline').classList.toggle('collapsed', LY.timeline.collapsed);
  $('btnPanelB').classList.toggle('on', !LY.timeline.collapsed);
  drawTimeline();
  document.querySelectorAll('[data-fold]').forEach((el) => el.classList.toggle('folded', !!LY.folded[el.id]));
}
let layoutTimer = 0;
function saveLayout() {
  clearTimeout(layoutTimer);
  layoutTimer = setTimeout(() => api('prefs', { key: 'layout', value: LY }).catch(() => {}), 400);
}
function setPanel(side, collapsed) {
  LY[side].collapsed = collapsed;
  applyLayout(); saveLayout();
}
async function loadLayout() {
  applyLayout();
  try {
    const v = (await api('prefs?' + qs({ key: 'layout' }))).value;
    if (!v) return;
    const clamp = (x, d, k) => (Number.isFinite(x) ? Math.min(d.max, Math.max(d.min, x)) : d[k]);
    for (const side of ['left', 'right']) {
      LY[side].w = clamp(v[side]?.w, LY_DEF[side], 'w');
      LY[side].collapsed = !!v[side]?.collapsed;
    }
    LY.timeline.h = clamp(v.timeline?.h, LY_DEF.timeline, 'h');
    LY.timeline.collapsed = !!v.timeline?.collapsed;
    LY.folded = v.folded && typeof v.folded === 'object' ? v.folded : {};
    LY.tree = v.tree && typeof v.tree === 'object' ? v.tree : {};
    renderClipList();
    applyLayout();
  } catch { /* 設定が読めなければ初めの配置のまま */ }
}
// 仕切りのドラッグ（細くしきると畳む。ダブルクリックで元の幅）
document.querySelectorAll('.splitter').forEach((sp) => {
  const key = sp.dataset.split, d = LY_DEF[key];
  sp.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    sp.setPointerCapture(e.pointerId);
    sp.classList.add('on'); $('layout').classList.add('dragging');
    const x0 = e.clientX, y0 = e.clientY;
    const w0 = key === 'timeline' ? (LY.timeline.collapsed ? 0 : LY.timeline.h) : (LY[key].collapsed ? RAIL : LY[key].w);
    const move = (ev) => {
      if (key === 'timeline') {
        const h = w0 - (ev.clientY - y0);
        LY.timeline.collapsed = h < d.min - 30;
        if (!LY.timeline.collapsed) LY.timeline.h = Math.min(d.max, Math.max(d.min, h));   // 畳んでも開いたときの高さは残す
      } else {
        const w = w0 + (key === 'left' ? 1 : -1) * (ev.clientX - x0);
        LY[key].collapsed = w < d.min - 60;
        if (!LY[key].collapsed) LY[key].w = Math.min(d.max, Math.max(d.min, w));
        // ビューポートを細くしすぎない
        const other = key === 'left' ? 'right' : 'left';
        const room = window.innerWidth - (LY[other].collapsed ? RAIL : LY[other].w) - 240;
        LY[key].w = Math.max(d.min, Math.min(LY[key].w, room));
      }
      applyLayout();
    };
    const up = () => {
      sp.removeEventListener('pointermove', move); sp.removeEventListener('pointerup', up); sp.removeEventListener('pointercancel', up);
      sp.classList.remove('on'); $('layout').classList.remove('dragging');
      saveLayout();
    };
    sp.addEventListener('pointermove', move); sp.addEventListener('pointerup', up); sp.addEventListener('pointercancel', up);
  });
  sp.addEventListener('dblclick', () => {
    if (key === 'timeline') { LY.timeline.h = d.h; LY.timeline.collapsed = false; }
    else { LY[key].w = d.w; LY[key].collapsed = false; }
    applyLayout(); saveLayout();
  });
});
$('btnPanelL').onclick = () => setPanel('left', !LY.left.collapsed);
$('btnPanelR').onclick = () => setPanel('right', !LY.right.collapsed);
$('btnPanelB').onclick = () => setPanel('timeline', !LY.timeline.collapsed);
// 畳んだタイムラインの細い帯: クリック・ドラッグで移動
$('tlMini').addEventListener('pointerdown', (e) => {
  if (!S.cur || e.button !== 0) return;
  const bar = $('tlMini'), seek = (ev) => {
    const r = bar.getBoundingClientRect(), m = S.cur, a = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width));
    setPlaying(false); setT(srcToIdx(m, m.src[0] + a * (m.src[m.T - 1] - m.src[0])));
  };
  bar.setPointerCapture(e.pointerId); seek(e);
  bar.onpointermove = seek;
  bar.onpointerup = bar.onpointercancel = () => { bar.onpointermove = null; };
});
document.querySelectorAll('.rail [data-open]').forEach((b) => (b.onclick = () => setPanel(b.dataset.open, false)));
document.querySelectorAll('.rail [data-rail]').forEach((b) => (b.onclick = () => $(b.dataset.rail).click()));
// カードを畳む
document.querySelectorAll('[data-fold] .fold').forEach((b) => (b.onclick = (e) => {
  e.stopPropagation();
  const el = b.closest('[data-fold]');
  LY.folded[el.id] = !LY.folded[el.id];
  if (!LY.folded[el.id]) delete LY.folded[el.id];
  applyLayout(); saveLayout();
}));

// ---------------------------------------------------------------------------
//  AI エージェントとの連動（docs/api.md）。今の選択をサーバーに知らせ、エージェントからの命令（開く・検索・選ぶ）を待つ
// ---------------------------------------------------------------------------
const rnd = (v, n = 4) => (typeof v === 'number' ? +v.toFixed(n) : v ?? null);
function uiSnapshot() {
  let clip = null, frame = null;
  if (S.cur && S.view !== 'doll') {
    if (S.joined) { const sa = seqAt(S.t); if (sa) { clip = sa.clip; frame = rnd(sa.f, 2); } }
    else { clip = S.cur.name; frame = rnd(curFrame(), 2); }
  }
  const q = S.query, o = S.origin;
  const qd = q && { mode: q.mode, clip: q.clip?.startsWith?.('<') ? null : q.clip ?? null, start: rnd(q.start), end: rnd(q.end),
    direction: q.direction ?? null, frame: rnd(q.frame), label: q.desc ?? null, total: q.total ?? null };
  return {
    view: S.view === 'doll' ? 'doll' : S.joined ? 'joined' : S.compare ? 'compare' : S.cur ? 'clip' : 'empty',
    clip, frame, range: S.range ? S.range.map((x) => rnd(x)) : null, playing: S.playing,
    origin: o && !o.chain ? { clip: o.clip, range: o.range ? o.range.map((x) => rnd(x)) : null, frame: rnd(o.frame) } : null,
    mode: mode(),
    query: qd,
    results: S.results.slice(0, 50).map((r, i) => ({ rank: i + 1, clip: r.clip, start: rnd(r.start), end: rnd(r.end),
      ...(r.cost != null ? { cost: rnd(r.cost), matched: !!r.matched } : { score: rnd(r.score) }), ...(r.src_frame != null ? { src_frame: rnd(r.src_frame) } : {}) })),
    result_count: S.results.length,
    selected: S.selResult >= 0 ? S.selResult + 1 : null,
    chain: S.chain ? S.chain.segs.map((sg) => {
      const m = S.motions.get(sg.clip), f = (x) => (x == null ? null : m ? rnd(m.src[Math.min(m.T - 1, x)]) : x);
      return { clip: sg.clip, start: f(sg.from), end: f(sg.to) };
    }) : null,
    command: uiDone,
    playback: { speed: +$('speed').value, loop: $('optLoop').checked },
    preview: { anchor: $('transAnchor').value, blend: +$('transBlend').value, align: $('transAlign').checked },
    sort: SORT.key ? { key: SORT.key, desc: SORT.desc } : null,
    tiles: $('optTiles').checked,
    history: { pos: S.nav.pos + 1, length: S.nav.list.length },
    library: { kind: SHELF.kind, value: SHELF.kind === 'name' ? null : SHELF.value || null, name: $('filterText').value || null, index: SCOPE.src || null },
    map: { open: !!MP.open, selected: [...MP.sel].slice(0, 200) },
    searches: {
      saved: SH.saved.map((h, i) => ({ n: i + 1, name: h.name || null, label: h.label || null, results: h.n ?? null, ok: forThisIndex(h) })),
      history: SH.history.slice(0, 30).map((h, i) => ({ n: i + 1, label: h.label || null, results: h.n ?? null, ok: forThisIndex(h) })),
    },
  };
}
let uiLast = '', uiLastAt = 0;
async function uiReport(force = false) {
  let st;
  try { st = JSON.stringify(uiSnapshot()); } catch (e) { return; }
  const now = Date.now();
  if (st === uiLast || (!force && S.playing && now - uiLastAt < 1000)) return;    // 再生中は 1 秒に 1 回まで
  uiLast = st; uiLastAt = now;
  try {
    await fetch('/api/ui/report', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: `{"page":${JSON.stringify(UI_PAGE)},"state":${st}}` });
  } catch (e) { uiLast = ''; }
}
// エージェントの検索の引数を検索バーと［詳細］に写す（画面から検索したときと同じく、履歴・結果の一覧・比較に出し、
// 写した条件で検索するので「条件が変わっています」にもならない）。指定の無いものは既定に戻す
function applyAgentParams(kind, p, { chain = false } = {}) {
  document.querySelector(`input[name=mode][value=${kind}]`).checked = true;
  if (kind === 'transition') {
    document.querySelector(`input[name=transDir][value=${p.direction === 'prev' ? 'prev' : 'next'}]`).checked = true;
    $('transAtCur').checked = p.frame != null;
    $('transAnywhere').checked = !!p.anywhere;
  }
  if ((kind === 'similar' || kind === 'transition') && !chain) {
    setOrigin({ clip: p.clip, range: p.start != null && p.end != null ? [+p.start, +p.end] : null, frame: p.frame ?? null });
    S.originLive = false;
  }
  if (kind === 'poses') {
    document.querySelector('input[name=poseSrc][value=clip]').checked = true;
    S.pins = (p.frames || []).map(Number); S.pinsClip = p.clip;
    $('minGap').value = p.min_gap ?? 0; $('maxGap').value = p.max_gap ?? 2; $('velW').value = p.velocity_weight ?? 0.3;
  }
  $('optTop').value = p.top ?? 10;
  $('optSkeleton').value = p.skeleton || '';
  $('optBody').value = p.body_type || '';
  $('optSearchMirror').checked = p.mirror ?? true;
  if ($('optSources').querySelector(`option[value="${CSS.escape((p.sources || [])[0] || '')}"]`)) $('optSources').value = (p.sources || [])[0] || '';
  $('weights').querySelectorAll('input').forEach((i) => { i.value = p.weights?.[i.dataset.g] ?? 1; i.nextElementSibling.textContent = (+i.value).toFixed(1); });
  $('transWeights').querySelectorAll('input').forEach((i) => { i.value = p.weights?.[i.dataset.k] ?? i.dataset.d; i.nextElementSibling.textContent = (+i.value).toFixed(2); });
  const f = p.filter || {};
  $('useFilter').checked = !!(f.tags?.length || Object.keys(f.conds || {}).length);
  if ($('useFilter').checked || kind === 'filter') {
    $('statRows').innerHTML = '';
    for (const [k, [lo, hi]] of Object.entries(f.conds || {})) {
      addStatRow(k);
      const ins = $('statRows').querySelectorAll(`input[data-k="${k}"]`), sl = $('statRows').querySelector(`select[data-k="${k}"]`);
      if (sl) sl.value = `${lo},${hi}`;
      else if (ins.length) { ins[0].value = lo ?? ''; ins[1].value = hi ?? ''; }
    }
    document.activeElement?.blur?.();
    $('filterTags').value = (f.tags || []).join(', ');
    renderStatRows();
  }
  renderPins();
}
// API でほかから（エージェントやスクリプト）中身が変わったとき、表示を合わせる
async function uiRefresh(what) {
  if (what === 'index') {
    await afterIndexChange();
    toast('インデックスが変わりました（エージェント・スクリプトから）', false, 2500);
  } else if (what === 'job') {
    await refreshState();          // 裏の処理が始まっていれば、進み具合を出して終わるまで追う
  } else if (what === 'tags') {
    await refreshState(); await loadTags();
    if (S.query?.mode === 'shelf' || SHELF.kind === 'tag') refreshShelfResults();
  } else if (what === 'collections') {
    await loadCollections();
  } else if (what === 'map') {
    MP.data = null; if (MP.open) await loadMap();
  } else {
    await refreshState(); renderInfo();
    if (SHELF.kind === 'body' || SHELF.kind === 'skel') await showShelf();
  }
}
function agentTrajectory(p) {
  document.querySelector('input[name=mode][value=trajectory]').checked = true;
  const part = `${p.part || 'upper'}:${p.side || 'any'}`;
  if (![...$('trajPart').options].some((o) => o.value === part)) throw new Error(`エージェント: 軌跡の部位 ${part} は画面で選べません`);
  $('trajPart').value = part;
  $('trajView').value = p.view || 'front';
  const dur = p.duration || [0.2, 2.0];
  $('trajDurMin').value = dur[0]; $('trajDurMax').value = dur[1];
  $('trajPos').checked = p.position ?? true;
}
function agentTrajectoryDraw(points) {
  if (!S.doll) throw new Error('エージェント: 人形が作れませんでした');
  const hub = dollP(S.doll.hub).toArray(), L = S.doll.L || 1;
  S.traj = { points: points.map(([f, u, l]) => [hub[0] + l * L, hub[1] + u * L, hub[2] + f * L]), hub, L, view: $('trajView').value, plane: strokePlane() };
  updateTrajLine();
}
// 画面の操作（再生・結果の見せ方・ライブラリ・分布マップなど）。c.op で分ける
async function uiControl(c) {
  const p = c.params || {};
  switch (c.op) {
    case 'play':
      if (p.speed != null) $('speed').value = String(p.speed);
      if (p.loop != null) $('optLoop').checked = !!p.loop;
      if (p.playing != null) { if (!S.cur) throw new Error('エージェント: 再生するクリップがありません'); setPlaying(!!p.playing); }
      return;
    case 'frame':
      if (!S.cur) throw new Error('エージェント: クリップを開いていません');
      setPlaying(false);
      if (p.to === 'start') setT(0);
      else if (p.to === 'end') setT(S.cur.T - 1);
      else if (p.step != null) step(+p.step);
      else if (p.frame != null) {
        if (S.joined) throw new Error('エージェント: つないだプレビューでは frame ではなく step・to で動かしてください');
        setT(srcToIdx(S.cur, +p.frame));
      }
      return;
    case 'range':
      if (!S.cur) throw new Error('エージェント: クリップを開いていません');
      setRange(p.clear ? null : [+p.start, +p.end]);
      return;
    case 'preview':
      if (p.anchor != null) $('transAnchor').value = p.anchor;
      if (p.blend != null) $('transBlend').value = String(p.blend);
      if (p.align != null) $('transAlign').checked = !!p.align;
      if (p.anchor != null || p.blend != null || p.align != null) $('transAnchor').dispatchEvent(new Event('change'));
      if (p.close && (S.compare || S.joined)) $('btnEndCompare').click();
      return;
    case 'results':
      if (p.sort !== undefined) {
        if (p.sort && !canSort()) throw new Error('エージェント: この結果は並べ替えられません');
        setSort(p.sort || '', p.desc);
      }
      if (p.tiles != null) setTiles(!!p.tiles);
      showTab('results');
      return;
    case 'history': {
      const i = p.pos != null ? +p.pos - 1 : S.nav.pos + (+p.step || 0);
      if (!S.nav.list[i]) throw new Error('エージェント: 操作の履歴のその位置はありません');
      await navGo(i);
      return;
    }
    case 'saved': {
      const list = p.kind === 'history' ? SH.history : SH.saved, h = list[+p.n - 1];
      if (!h) throw new Error('エージェント: その検索はありません');
      if (!forThisIndex(h)) throw new Error('エージェント: その検索は、別のインデックスで保存したものです');
      await execSearch(h);
      return;
    }
    case 'library':
      if (p.name != null) $('filterText').value = p.name;
      if (p.index !== undefined) setScope(p.index || '');
      if (p.kind && p.kind !== 'src') { Object.assign(SHELF, { kind: p.kind, value: p.value ?? '' }); markSkels(); }
      await showShelf();
      return;
    case 'map':
      if (p.open === false) { if (MP.open) await showMap(false); return; }
      if (!MP.open) await showMap(true);
      if (p.clear) clearMapSel();
      if (p.select) {
        MP.sel = new Set(p.select.filter((n) => MP.pts.some((x) => x.name === n)));
        if (!MP.sel.size) throw new Error('エージェント: 分布マップにそのクリップがありません');
        MP.group = null; updateMapSel(); updateMapButtons(); drawMap();
      }
      if (p.similar) await mapGroupSearch();
      if (p.outliers) await mapOutliers();
      return;
    case 'dupes':
      for (let i = 0; i < 1200; i++) { const j = await api('job'); renderJob(j); if (!j.running) { if (j.error) throw new Error(j.error); break; } await new Promise((r) => setTimeout(r, 250)); }
      await showDupes();
      return;
    case 'review':
      if (p.open === false) closeReview(); else await openReview();
      return;
    case 'reference': {
      const r = await api('load_fbx', { path: p.path, reference: true });
      if (p.transition) document.querySelector('input[name=mode][value=transition]').checked = true;
      else document.querySelector('input[name=mode][value=similar]').checked = true;
      await searchByReference(r);
      return;
    }
    default:
      throw new Error('エージェント: 知らない操作 ' + c.op);
  }
}
async function uiCommand(c) {
  if (c.type === 'refresh') { if (c.from !== UI_PAGE) await uiRefresh(c.what); return; }
  if (!S.state?.has_index && c.type !== 'open') return;
  if (c.type === 'open') {
    setPlaying(false);
    closeOverlays();
    await openClip(c.clip, { origin: true, range: c.start != null ? [c.start, c.end] : null, frame: c.frame });
    updateFrameUI();
    toast(`エージェント: ${clipLabel(c.clip)} を開きました`, false, 2000);
  } else if (c.type === 'control') {
    await uiControl(c);
  } else if (c.type === 'search' && c.kind === 'trajectory') {
    const p = c.params || {};
    applyAgentParams('trajectory', p);
    agentTrajectory(p);
    await onModeChanged();
    agentTrajectoryDraw(p.points || []);
    await execSearch(buildSearchSpec());
    toast('エージェントが検索しました', false, 2000);
  } else if (c.type === 'search') {
    applyAgentParams(c.kind, c.params || {});
    await onModeChanged();
    await execSearch(buildSearchSpec());
    toast('エージェントが検索しました', false, 2000);
  } else if (c.type === 'chain_add') {
    const r = S.results[c.rank - 1];
    if (!r || S.query?.mode !== 'transition') throw new Error(`エージェント: 接続の結果 ${c.rank} がありません`);
    if (S.query.direction !== 'next' || !r.matched) throw new Error('エージェント: この結果は列に足せません（［後につなぐ］の、末端が対応する候補だけ）');
    await chainAdd(c.rank - 1);
  } else if (c.type === 'chain_next') {
    if (!S.chain) throw new Error('エージェント: つなぎの列がありません');
    const p = c.params || {};
    applyAgentParams('transition', { ...p, frame: null, direction: 'next' }, { chain: true });
    S.useChain = true;
    await onModeChanged();
    await execSearch(chainSpec(false, p.frame ?? null), { record: false });
  } else if (c.type === 'chain_play') {
    if (!S.chain) throw new Error('エージェント: つなぎの列がありません');
    await openChain();
  } else if (c.type === 'chain_pop') {
    await chainPop();
  } else if (c.type === 'chain_clear') {
    chainClear();
  } else if (c.type === 'select') {
    if (!S.results[c.rank - 1]) throw new Error(`エージェント: 結果 ${c.rank} がありません`);
    showTab('results');
    await openResult(c.rank - 1);
  }
}
let uiSeq = -1, uiDone = null;     // uiDone: 最後に済ませた命令 {seq, type, ok, error}
async function uiPollLoop() {
  for (;;) {
    try {
      const res = await fetch('/api/ui/poll?' + qs({ page: UI_PAGE, after: uiSeq, wait: 25 }));
      const js = await res.json();
      if (!res.ok || js.error) throw new Error(js.error || res.statusText);
      const fresh = uiSeq >= 0;
      uiSeq = js.seq;
      if (fresh) for (const c of js.commands) {
        if (c.type === 'refresh') { await guard(() => uiCommand(c)); continue; }
        try { await uiCommand(c); uiDone = { seq: c.seq, type: c.type, ok: true, error: null }; }
        catch (e) { console.error(e); toast(e.message, true, 6000); uiDone = { seq: c.seq, type: c.type, ok: false, error: e.message }; }
        uiReport(true);                   // 終わったことをすぐ知らせる
      }
    } catch (e) {
      await new Promise((r) => setTimeout(r, 3000));      // サーバーが止まっているあいだは間をあけて待ち直す
    }
  }
}

// ---------------------------------------------------------------------------
//  起動
// ---------------------------------------------------------------------------
updateCamera();
loadLayout();
guard(async () => {
  await refreshState();
  renderWeights();
  renderTransWeights();
  renderStatRows();
  renderDollSources();
  updateModeUI();
  renderPins();
  loadSearches();
  loadCollections();
  if (!S.state.has_index) toast('［インデックスを開く…］か［作成・更新…］から始めてください', false, 6000);
  else warnStale();
  setInterval(uiReport, 400);
  uiPollLoop();
  window.addEventListener('pagehide', () => navigator.sendBeacon('/api/ui/bye', JSON.stringify({ page: UI_PAGE })));
});
requestAnimationFrame(tick);
window.__msv = { S, MP, SHELF, SCOPE, cam, scene, actors: () => actors, mapToScreen, api, openClip, openResult, runSearch, setRange, addPin, setShelf, showMap, openIndex, searchByReference, screenOf: (j) => { const rc = canvas.getBoundingClientRect(); const p = dollP(j).project(camera); return [rc.left + (p.x + 1) / 2 * rc.width, rc.top + (1 - p.y) / 2 * rc.height]; } };   // 動作確認用
