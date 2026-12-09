# -*- coding: utf-8 -*-
"""
transition.py ― アニメーションの接続候補の検索（A の末尾に自然につながる B の冒頭を探す）

「姿勢が近い」ことと「自然につながる」ことは同じではないので、端の 1 フレームではなく端の短い時間窓
（TRANSITION_WINDOW 秒）に直線を当てはめ、端での値（姿勢）と傾き（速さ）の両方を比べる。

  姿勢 : 同じ骨格なら末端ごとの位置（ハブの向きを基準。motion_search の詳細な特徴）、
         違う骨格なら姿勢の特徴（ハブの高さ・脚の高さと広がり・上の末端の高さと位置）
  速さ : 同じ骨格なら末端ごとの速さ（向きつき。窓の傾き）、違う骨格なら手足の速さの特徴
  移動 : ハブの前・横・上の速さと旋回の速さ（体の向きが基準なので、向き・位置の違いは見ない）と、前への加速
  接地 : 同じ骨格なら脚ごとの接地、違う骨格なら接地の割合と空中かどうか

接続コスト = 重み × 各項目の距離 の合計。小さいほどつながりやすい。確率ではなく、候補の順位を決めるための値。
順位は「補正なし」の相性で決める（ブレンドで見た目をごまかした相性にしない）。ブレンドとルートの位置合わせは
ビューアのプレビューだけで行う。

端の止まった余白（キーが同じ値のまま続くフレーム）は読み飛ばし、動きの最後（最初）を端とみなす。

検証（CMU の長いテイクを切って作った「本来つながる組」）は docs/motion_search.md。
"""
from __future__ import annotations

import numpy as np

try:
    from . import motion_search as ms
except ImportError:  # 同じフォルダに置いてスクリプトとして使うとき
    import motion_search as ms

TRANSITION_WINDOW = 0.3     # 端の時間窓（秒）。移動の加速を見る
VELOCITY_WINDOW = 0.1       # 末端の速さを見る端の時間（秒）
CONTACT_WINDOW = 0.1        # 接地を比べる端の時間（秒）
FROZEN_TOL = 0.002          # 1 フレームの末端の動きがこれ（×L）未満で、ハブも動かないなら「止まった余白」
POSE_DIMS = [4, 8, 9, 12, 13, 14, 17, 18, 19]
SPEED_DIMS = [6, 7, 10, 11, 15]
ROOT_DIMS = [0, 1, 2, 3]
CONTACT_DIMS = [5, 16]
POSE_SCALE = 0.1            # 末端の位置の差の物差し（×L）
VEL_SCALE = 1.0             # 末端の速さの差の物差し（×L/秒）
POSE_RATE_SCALE = 0.2       # 姿勢の特徴の変わる速さ（標準偏差/秒）に掛ける値
ACCEL_SCALE = 2.0           # 前への加速の差の物差し（×L/秒²）
PARTS = ("pose", "velocity", "root", "contact")
PART_NAMES = {"pose": "姿勢", "velocity": "速さ", "root": "移動", "contact": "接地"}
DEFAULT_WEIGHTS = {"pose": 1.0, "velocity": 0.5, "root": 0.5, "contact": 0.25}   # docs/motion_search.md の検証で決めた


def _fit(X, t):
    """X (W, D) に直線を当てはめ、t=0 での値と傾きを返す（t は端からの秒）。"""
    X = np.asarray(X, dtype=float)
    if len(X) < 2:
        return X[0], np.zeros(X.shape[1])
    tm = t.mean()
    dt = t - tm
    slope = (dt[:, None] * (X - X.mean(axis=0))).sum(axis=0) / max((dt * dt).sum(), 1e-12)
    value = X.mean(axis=0) - slope * tm
    return value, slope


def trim_frozen(clip):
    """端の止まった余白を除いた範囲 (a, b) を返す（clip[a:b] が動いている部分。止まったポーズの 1 フレームは残す）。"""
    T = len(clip)
    if T < 3:
        return 0, T
    D = clip.detail.astype(float)
    move = np.abs(np.diff(D, axis=0)).max(axis=1) if D.shape[1] else np.zeros(T - 1)
    root = np.abs(clip.F[1:, :3]).max(axis=1) / clip.meta.get("fps", ms.SAMPLE_FPS)
    still = (move < FROZEN_TOL) & (root < FROZEN_TOL)      # still[i]: i → i+1 が止まっている
    a = 0
    while a < len(still) and still[a]:
        a += 1
    b = T
    while b - 1 > a and still[b - 2]:
        b -= 1
    if b - a < 3:          # ほとんど止まったクリップは削らない
        return 0, T
    return a, b


class Edge(object):
    """クリップの端（end=True なら末尾、False なら冒頭）の状態。
    姿勢は端のフレーム、速さは端の VELOCITY_WINDOW 秒の傾き、移動の加速は端の TRANSITION_WINDOW 秒の傾きで見る。"""

    def __init__(self, clip, end, stats, window=TRANSITION_WINDOW, vel_window=VELOCITY_WINDOW):
        fps = float(clip.meta.get("fps", ms.SAMPLE_FPS))
        a, b = trim_frozen(clip)
        edge = b - 1 if end else a
        self.frame = edge
        self.dt = 1.0 / fps

        def rows_of(sec, minimum):
            W = int(min(max(minimum, round(sec * fps) + 1), b - a))
            rows = np.arange(b - W, b) if end else np.arange(a, a + W)
            return rows, (rows - edge) / fps

        mu, sd = stats
        F = clip.F.astype(float)
        rows3, _ = rows_of(0.0, 3)            # 移動の速さ（微分でぶれる）は端の 3 フレームの平均
        Z = (F - mu) / sd
        self.pose_f = Z[edge, POSE_DIMS]
        self.contact_f = Z[edge, CONTACT_DIMS]
        rv, tv = rows_of(vel_window, 3)
        rw, tw = rows_of(window, 3)
        _, acc = _fit(F[rw][:, :1], tw)
        _, zs = _fit(Z[rv][:, POSE_DIMS], tv)       # 姿勢の特徴の変わる向き（骨格をまたいでも、動きの向きが分かる）
        self.speed_f = np.concatenate([Z[rv][:, SPEED_DIMS].mean(axis=0), zs * POSE_RATE_SCALE])
        self.root = np.concatenate([Z[rows3][:, ROOT_DIMS].mean(axis=0), acc / ACCEL_SCALE])
        D = clip.detail.astype(float)
        self.detail = D[edge] / POSE_SCALE
        _, dvel = _fit(D[rv], tv)
        self.detail_vel = dvel / VEL_SCALE
        nc = max(1, int(round(CONTACT_WINDOW * fps)))
        crow = np.arange(b - nc, b) if end else np.arange(a, a + nc)
        self.contacts = clip.contacts[crow].mean(axis=0) if clip.contacts.size else np.zeros(0)
        self.lower = np.asarray(clip.meta.get("lower", []), dtype=bool)
        self.signature = (clip.signature, clip.meta.get("hub"))
        self.name = clip.name
        self.length = len(clip)
        self.src_frame = float(clip.src_frames[edge])
        self.trimmed = (int(a), int(len(clip) - b))


def edges(index, window=TRANSITION_WINDOW):
    """インデックスの全クリップの端（名前 → (冒頭, 末尾)）。インデックスが変わるまで使い回す。"""
    stats = index.stats()
    cache = getattr(index, "_transition_edges", None)
    key = (index.packed(), window)           # packed() はインデックスが変わると作り直される
    if cache is None or cache[0][0] is not key[0] or cache[0][1] != window:
        cache = (key, {})
        index._transition_edges = cache
    out = cache[1]
    for c in index.all():
        if c.name not in out and len(c) >= 3:
            out[c.name] = (Edge(c, False, stats, window), Edge(c, True, stats, window))
    return out


def _rms(X):
    X = np.asarray(X, dtype=float)
    if X.shape[-1] == 0:
        return np.zeros(X.shape[:-1])
    return np.sqrt((X * X).mean(axis=-1))


def edge_cost(ea, eb, same=None):
    """端 ea（つなぐ元の末尾）と端 eb（つなぐ先の冒頭）の項目ごとの距離。"""
    if same is None:
        same = ea.signature == eb.signature and ea.detail.shape == eb.detail.shape
    if same:
        # 次のフレームの位置を、元の末尾の速さで先へ、先の冒頭の速さで手前へ延ばして比べる（動きの向きが逆なら離れる）
        step = ea.dt * VEL_SCALE / POSE_SCALE
        pose = 0.5 * (_rms(ea.detail + ea.detail_vel * step - eb.detail) + _rms(ea.detail - (eb.detail - eb.detail_vel * step)))
        vel = _rms(ea.detail_vel - eb.detail_vel)
        lw = ea.lower if ea.lower.any() and len(ea.lower) == len(ea.contacts) else np.ones(len(ea.contacts), bool)
        contact = float(np.abs(ea.contacts[lw] - eb.contacts[lw]).mean()) if lw.any() else 0.0
    else:
        pose = _rms(ea.pose_f - eb.pose_f)
        vel = _rms(ea.speed_f - eb.speed_f)
        contact = float(np.abs(ea.contact_f - eb.contact_f).mean()) * 0.5
    root = _rms(ea.root - eb.root)
    return {"pose": float(pose), "velocity": float(vel), "root": float(root), "contact": float(contact)}


def search_transitions(index, clip, direction="next", top=20, weights=None, same_skeleton=None,
                       exclude_self=False, window=TRANSITION_WINDOW, names=None):
    """clip（インデックスの中のクリップ名か Clip）の後（direction="next"）または前（"prev"）につながるクリップを探す。
    next: clip の末尾 → 候補の冒頭。prev: 候補の末尾 → clip の冒頭。
    same_skeleton: None=すべて / True=同じ骨格だけ / False=違う骨格だけ。names: 候補をこの名前に絞る。
    戻り値: cost の小さい順。parts は項目ごとの距離（重みを掛ける前）、weighted は重みを掛けたもの。"""
    if direction not in ("next", "prev"):
        raise ValueError("direction は next か prev です")
    w = dict(DEFAULT_WEIGHTS)
    w.update(weights or {})
    allx = edges(index, window)
    if isinstance(clip, str):
        if clip not in allx:
            raise KeyError("クリップがありません: %s" % clip)
        qname = clip
        qa, qb = allx[clip]
    else:
        qname = clip.name
        stats = index.stats()
        qa, qb = Edge(clip, False, stats, window), Edge(clip, True, stats, window)
    q = qb if direction == "next" else qa
    qfps = float((index.get(qname) if isinstance(clip, str) else clip).meta.get("fps", ms.SAMPLE_FPS))
    pool = names if names is not None else list(allx)
    out = []
    for n in pool:
        if n not in allx or (exclude_self and n == qname):
            continue
        ca, cb = allx[n]
        e_from, e_to = (q, ca) if direction == "next" else (cb, q)
        same = e_from.signature == e_to.signature and e_from.detail.shape == e_to.detail.shape
        if same_skeleton is True and not same or same_skeleton is False and same:
            continue
        parts = edge_cost(e_from, e_to, same)
        weighted = {k: w.get(k, 0.0) * v for k, v in parts.items()}
        c = index.get(n)
        cand = ca if direction == "next" else cb
        out.append({"clip": n, "file": c.meta.get("file"), "take": c.meta.get("take"),
                    "cost": float(sum(weighted.values())), "parts": parts, "weighted": weighted,
                    "same_skeleton": bool(same), "self": n == qname,
                    "frame": cand.frame, "src_frame": cand.src_frame, "sec": cand.frame / c.meta["fps"],
                    "query_frame": q.frame, "query_src_frame": q.src_frame,
                    "query_sec": q.frame / qfps})
    out.sort(key=lambda r: r["cost"])
    return out[:top] if top else out
