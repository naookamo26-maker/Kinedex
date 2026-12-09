# -*- coding: utf-8 -*-
"""
query.py ― 検索の入力を増やす（motion_search.py の上に乗る部分）

  1. 数値の条件  : クリップごとの数値（長さ・移動の速さ・移動距離・旋回・ジャンプの高さ・空中の時間・動きの大きさ）で絞る。
  2. 人形のポーズ: 人形（データの骨格かテンプレート）で作ったポーズを並べて、複数ポーズの検索にかける。
  3. 軌跡        : 末端（手先・足先・頭など）の通り道を体の向きを基準に描き、同じ形に動く区間を探す。

長さ・高さ・速さはすべて体格 L（ハブから脚の先までの骨の道のりの中央値。脚が無ければ末端まで）で割った値（「体格」単位）。
人も四足も同じ物差しで比べるため。
"""
from __future__ import annotations

import heapq
import math

import numpy as np

try:
    from . import motion_search as ms
except ImportError:  # 同じフォルダに置いてスクリプトとして使うとき
    import motion_search as ms

# =============================================================================
#  1. 数値の条件
# =============================================================================
STAT_DEFS = [
    # (キー, 表示名, 単位, 説明)
    ("duration", "長さ", "秒", "クリップの長さ"),
    ("speed_mean", "移動の速さ（平均）", "体格/秒", "ハブの水平の速さの平均"),
    ("speed_max", "移動の速さ（最大）", "体格/秒", "ハブの水平の速さの最大（0.3 秒でならす）"),
    ("distance", "移動距離", "体格", "ハブが水平に動いた道のり"),
    ("turn", "旋回（向きの変化）", "度", "向きの変化の合計。左回り = +、右回り = −"),
    ("turn_abs", "旋回（向きの変化の大きさ）", "度", "左右を問わない向きの変化の合計"),
    ("jump_height", "ジャンプの高さ", "体格", "ハブの高さの最大 − ふだんの高さ（中央値）"),
    ("crouch_depth", "しゃがみの深さ", "体格", "ふだんの高さ − ハブの高さの最小"),
    ("air_time", "空中の時間", "秒", "脚が全部地面から離れている時間の最長"),
    ("energy", "動きの大きさ", "体格/秒", "全身の骨の速さ（ハブに対して）の平均"),
]
STAT_KEYS = [k for k, _, _, _ in STAT_DEFS]


def _smooth(x, k):
    if k <= 1 or len(x) < k:
        return x
    c = np.cumsum(np.concatenate([[0.0], np.pad(x, (k // 2, k - 1 - k // 2), mode="edge")]))
    return (c[k:] - c[:-k]) / k


def clip_stats(clip):
    """クリップ（または slice した区間）の数値。単位は STAT_DEFS のとおり。"""
    F = clip.F.astype(float)
    fps = float(clip.meta["fps"])
    T = len(F)
    k = max(1, int(round(0.3 * fps)))
    speed = np.hypot(F[:, 0], F[:, 1])
    sp = _smooth(speed, k)
    yaw = F[:, 3]
    hub = F[:, 4]
    med = float(np.median(hub))
    air = F[:, 16] > 0.5 if clip.meta.get("n_lower", 0) > 0 else np.zeros(T, dtype=bool)
    best = cur = 0
    for a in air:
        cur = cur + 1 if a else 0
        best = max(best, cur)
    return {
        "duration": (T - 1) / fps,
        "speed_mean": float(speed.mean()),
        "speed_max": float(sp.max()),
        "distance": float(speed.sum() / fps),
        "turn": float(math.degrees(yaw.sum() / fps)),
        "turn_abs": float(math.degrees(np.abs(yaw).sum() / fps)),
        "jump_height": float(max(0.0, hub.max() - med)),
        "crouch_depth": float(max(0.0, med - hub.min())),
        "air_time": best / fps,
        "energy": float(F[:, 15].mean()),
    }


def _match(stats, conds):
    for key, rng in (conds or {}).items():
        if key not in stats:
            raise ValueError("不明な条件: %s（%s）" % (key, ", ".join(STAT_KEYS)))
        lo, hi = (rng or [None, None]) + [None] * (2 - len(rng or []))
        v = stats[key]
        if lo is not None and v < float(lo):
            return False
        if hi is not None and v > float(hi):
            return False
    return True


def filter_clips(index, conds=None, tags=None, tag_sources=("user", "auto"), names=None, cache=None):
    """条件に合うクリップの一覧 [{"clip", "stats", "tags"}]。
    conds: {"speed_mean": [最小, 最大], ...}（片方は None で可）
    tags : このタグをすべて持つクリップだけ（人のタグと自動タグ）"""
    store = ms.tag_store(index) if tags else None
    out = []
    for name in (names or index.names()):
        if cache is not None and name in cache:
            st = cache[name]
        else:
            st = clip_stats(index.get(name))
            if cache is not None:
                cache[name] = st
        if not _match(st, conds):
            continue
        have = []
        if store is not None:
            have = {t["tag"] for src in tag_sources for t in store.data.get(src, {}).get(name, [])}
            if not all(t in have for t in tags):
                continue
        out.append({"clip": name, "stats": st, "tags": sorted(have)})
    return out


# =============================================================================
#  人形（ポーズを作るための骨格）
# =============================================================================
def _mirror_side(spec):
    """左（+X）だけ書いた骨を右にも作る。spec: [(名前, 親, (x, y, z)), ...]。名前の 'Left' を 'Right' に。"""
    out = []
    for n, p, pos in spec:
        out.append((n, p, pos))
        if "Left" in n:
            out.append((n.replace("Left", "Right"), p.replace("Left", "Right") if p else p,
                        (-pos[0], pos[1], pos[2])))
    return out


# ビューアの座標: Y が上、+Z が正面、+X が体の左。単位はだいたいメートル（大きさは検索に効かない）。
_BIPED = _mirror_side([
    ("Hips", None, (0, 0.95, 0)), ("Spine", "Hips", (0, 1.1, 0)), ("Chest", "Spine", (0, 1.3, 0)),
    ("Neck", "Chest", (0, 1.5, 0)), ("Head", "Neck", (0, 1.62, 0.02)), ("HeadTop", "Head", (0, 1.78, 0.02)),
    ("LeftShoulder", "Chest", (0.06, 1.45, 0)), ("LeftArm", "LeftShoulder", (0.18, 1.43, 0)),
    ("LeftForeArm", "LeftArm", (0.3, 1.18, -0.02)), ("LeftHand", "LeftForeArm", (0.38, 0.95, 0.02)),
    ("LeftHandTip", "LeftHand", (0.41, 0.85, 0.03)),
    ("LeftUpLeg", "Hips", (0.1, 0.92, 0)), ("LeftLeg", "LeftUpLeg", (0.1, 0.5, 0.01)),
    ("LeftFoot", "LeftLeg", (0.1, 0.08, 0)), ("LeftToe", "LeftFoot", (0.1, 0.02, 0.13)),
])
_QUAD = _mirror_side([
    ("Hips", None, (0, 0.85, -0.45)), ("Spine", "Hips", (0, 0.9, -0.05)), ("Chest", "Spine", (0, 0.9, 0.35)),
    ("Neck", "Chest", (0, 1.1, 0.6)), ("Head", "Neck", (0, 1.22, 0.75)), ("Nose", "Head", (0, 1.15, 0.97)),
    ("Tail1", "Hips", (0, 0.9, -0.65)), ("Tail2", "Tail1", (0, 0.82, -0.9)), ("Tail3", "Tail2", (0, 0.7, -1.12)),
    ("LeftFrontLeg", "Chest", (0.17, 0.82, 0.38)), ("LeftFrontKnee", "LeftFrontLeg", (0.17, 0.45, 0.4)),
    ("LeftFrontFoot", "LeftFrontKnee", (0.17, 0.07, 0.38)), ("LeftFrontToe", "LeftFrontFoot", (0.17, 0.02, 0.47)),
    ("LeftHindLeg", "Hips", (0.17, 0.8, -0.45)), ("LeftHindKnee", "LeftHindLeg", (0.17, 0.45, -0.32)),
    ("LeftHindFoot", "LeftHindKnee", (0.17, 0.07, -0.5)), ("LeftHindToe", "LeftHindFoot", (0.17, 0.02, -0.4)),
])
_BIRD = _mirror_side([
    ("Hips", None, (0, 0.55, 0)), ("Spine", "Hips", (0, 0.65, 0.1)), ("Neck", "Spine", (0, 0.85, 0.2)),
    ("Head", "Neck", (0, 0.97, 0.26)), ("Beak", "Head", (0, 0.96, 0.4)),
    ("Tail", "Hips", (0, 0.55, -0.22)), ("TailTip", "Tail", (0, 0.5, -0.45)),
    ("LeftWing1", "Spine", (0.12, 0.7, 0.08)), ("LeftWing2", "LeftWing1", (0.4, 0.74, 0.04)),
    ("LeftWing3", "LeftWing2", (0.68, 0.74, -0.02)), ("LeftWingTip", "LeftWing3", (0.9, 0.72, -0.08)),
    ("LeftThigh", "Hips", (0.07, 0.48, 0.02)), ("LeftShin", "LeftThigh", (0.07, 0.26, 0.06)),
    ("LeftFoot", "LeftShin", (0.07, 0.04, 0.0)), ("LeftToe", "LeftFoot", (0.07, 0.01, 0.1)),
])
TEMPLATES = {"biped": ("人型", _BIPED), "quadruped": ("四足", _QUAD), "bird": ("鳥", _BIRD)}


def template(key):
    label, spec = TEMPLATES[key]
    return {"key": key, "label": label, "joints": [n for n, _, _ in spec],
            "parents": [next((i for i, (m, _, _) in enumerate(spec) if m == p), -1) for _, p, _ in spec],
            "positions": [list(map(float, pos)) for _, _, pos in spec]}


def make_body(joints, parents, P0, ignore=ms.DEFAULT_IGNORE):
    """人形の骨格（ビューアの座標: Y が上・+Z が正面）→ motion_search.Body"""
    parent_of = {n: (joints[p] if p >= 0 else None) for n, p in zip(joints, parents)}
    P0 = np.asarray(P0, dtype=float)
    return ms.Body(parent_of, {n: P0[i] for i, n in enumerate(joints)}, up=(0, 1, 0), fwd_default=(0, 0, 1),
                   ignore=ignore)


def describe_skeleton(joints, parents, P0, body=None):
    """骨ごとの役割（0=ふつう, 1=末端のまとまり, 2=ハブ, 3=計算から外した骨）と末端の一覧（ビューアの色分け用）"""
    body = body or make_body(joints, parents, P0)
    jidx = {n: i for i, n in enumerate(joints)}
    role = [0 if n in body.idx else 3 for n in joints]
    eff_of = [-1] * len(joints)
    for ei, e in enumerate(body.effectors):
        for m in body.members[e]:
            role[jidx[m]] = 1
            eff_of[jidx[m]] = ei
    role[jidx[body.hub]] = 2
    return {"role": role, "effector_of": eff_of, "hub": jidx[body.hub], "L": float(body.L),
            "effectors": [{"name": e, "side": body.side[e], "joint": jidx[e]} for e in body.effectors],
            "signature": body.signature()}


# =============================================================================
#  2. 人形のポーズ
# =============================================================================
def doll_poses(joints, parents, rest, poses, fps=30.0):
    """人形で作ったポーズ（ビューアの座標。床が Y=0）→ search_poses に渡すポーズのリスト。
    ポーズごとに同じ姿勢を 3 フレーム並べて特徴量を出し（速さは 0）、真ん中のフレームを使う。
    脚かどうかは基準の姿勢（rest）で決める（蹴りのポーズで上げた足も「脚」のままにする）。"""
    if not poses:
        raise ValueError("ポーズがありません")
    rest = np.asarray(rest, dtype=float)
    body = make_body(joints, parents, rest)
    order = [joints.index(k) for k in body.keys]
    frames = [rest] * (3 * len(poses))
    mids = []
    for p in poses:
        p = np.asarray(p, dtype=float).reshape(len(joints), 3)
        mids.append(len(frames) + 1)
        frames += [p, p, p]
    P = np.stack(frames)[:, order]
    fe = ms.compute_features(body, P, fps, ground=0.0)
    out = []
    for i, t in enumerate(mids):
        out.append({"F": fe["F"][t].astype(float), "detail": fe["detail"][t].astype(float),
                    "signature": body.signature(), "mirror_perm": body.mirror_perm, "frame": float(i),
                    "clip": "<人形>", "index": i})
    return out


def search_doll_poses(index, joints, parents, rest, poses, **kw):
    kw.setdefault("velocity_weight", 0.0)        # 人形のポーズは止まっているので、速さは比べない
    return ms.search_poses(index, doll_poses(joints, parents, rest, poses), exclude_self=False, **kw)


# =============================================================================
#  3. 軌跡
# =============================================================================
AXES = {"front": (1, 2), "side": (0, 1), "top": (0, 2), "3d": (0, 1, 2)}   # 比べる軸（前・上・左 のうち）
AXIS_NAMES = {"front": "正面から（上下・左右）", "side": "横から（前後・上下）", "top": "上から（前後・左右）",
              "3d": "立体（前後・上下・左右）"}
N_POINTS = 24


def _resample(pts, n=N_POINTS):
    """折れ線を道のりで等間隔に n 点へ"""
    pts = np.asarray(pts, dtype=float)
    if len(pts) < 2:
        raise ValueError("軌跡の点が足りません")
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    if s[-1] <= 1e-9:
        raise ValueError("軌跡が短すぎます")
    u = np.linspace(0, s[-1], n)
    return np.stack([np.interp(u, s, pts[:, k]) for k in range(pts.shape[1])], axis=1)


def _select_effectors(meta, part, side):
    """part: "upper" / "lower" / "any"、side: "L" / "R" / "C" / "any" → [(末端の番号, 反転か)]"""
    sides = meta.get("sides", [])
    lower = meta.get("lower", [False] * len(sides))
    out = []
    for e, (sd, lo) in enumerate(zip(sides, lower)):
        if part == "upper" and lo or part == "lower" and not lo:
            continue
        if side in ("any", None) or sd == side:
            out.append((e, False))
        elif side in ("L", "R") and sd == {"L": "R", "R": "L"}[side]:
            out.append((e, True))                  # 反対側の末端を左右反転して比べる
    return out


TRAJ_BATCH = 20000          # 軌跡の検索で、まとめて計算する窓の数（多いほど速いが、メモリを使う）
TRAJ_COARSE_STRIDE = 3      # 先に粗く見るときの窓の間隔（細かく見るときの何倍か）
TRAJ_COARSE_KEEP = 400      # 粗く見たあと細かく見るクリップの数（の最小。top の 20 倍とのうち大きいほう）


def _traj_windows(TR, S, gst, m, Q, position, k_keep, grp, sub=1):
    """つなげた末端の通り道 TR（S はその道のりの累積。つなぎ目では増えない）の中の窓（開始 gst・長さ m フレーム）を、
    道のりで等間隔の N 点に取り直し、描いた線 Q との距離を出す。
    sub: 線の点を何個おきに使うか（粗く見るとき 2 など）
    戻り値: 組（grp）ごとに近い k_keep 個の (距離, 窓の番号)。"""
    out_d, out_i = [], []
    u = np.linspace(0, 1, N_POINTS)[None, ::sub]
    Q = Q[::sub]
    for a in range(0, len(gst), TRAJ_BATCH):
        g = gst[a:a + TRAJ_BATCH]
        s0, s1 = S[g], S[g + m - 1]
        tot = s1 - s0
        ok = np.flatnonzero(tot > 0.05)                       # ほとんど動かない区間は除く
        if not len(ok):
            continue
        g, s0, tot = g[ok], s0[ok], tot[ok]
        tgt = s0[:, None] + u * tot[:, None]                  # (S, N) 取り直す点の道のり
        j = np.searchsorted(S, tgt, side="right") - 1
        j = np.clip(j, g[:, None], (g + m - 2)[:, None])
        x0, x1 = S[j], S[j + 1]
        t = np.clip(np.where(x1 > x0, (tgt - x0) / np.where(x1 > x0, x1 - x0, 1.0), 1.0), 0.0, 1.0)[..., None]
        R = TR[j] * (1 - t) + TR[j + 1] * t                   # (S, N, k)
        if not position:
            R = R - R.mean(axis=1, keepdims=True)
        out_d.append(np.linalg.norm(R - Q[None], axis=2).mean(axis=1))
        out_i.append(a + ok)
    if not out_d:
        return np.zeros(0), np.zeros(0, dtype=np.int64)
    d, wi = np.concatenate(out_d), np.concatenate(out_i)
    o = np.lexsort((wi, d, grp[wi]))                          # 組ごとに近い順（同じ距離なら前の窓）
    gs = grp[wi][o]
    first = np.r_[0, np.flatnonzero(np.diff(gs)) + 1]
    rank = np.arange(len(o)) - np.repeat(first, np.diff(np.r_[first, len(o)]))
    o = o[rank < k_keep]
    return d[o], wi[o]


def _traj_scan(clips, use, Q, axes, part, side, mirror, duration, position, stride, k_keep, stride_mult=1, sub=1):
    """clips のうち use の番号のクリップで、末端の通り道をつなげて窓をまとめて計算する（fps が同じクリップごと）。
    戻り値: {クリップの番号: [(距離, 開始, 終了, 末端, 反転)]}（末端・長さの組ごとに近い k_keep 個）"""
    groups = {}
    for ci in use:
        c = clips[ci]
        T = len(c)
        E = len(c.meta.get("sides", []))
        if E == 0 or T < 4:
            continue
        D = c.detail.astype(float).reshape(T, E, 3)          # [前, 上, 左] / L
        sel = _select_effectors(c.meta, part, side if mirror or side == "any" else side)
        if not mirror:
            sel = [(e, m) for e, m in sel if not m]
        g = groups.setdefault(float(c.meta["fps"]), {"tr": [], "info": []})
        for e, mir in sel:
            tr = D[:, e].copy()
            if mir:
                tr[:, 2] *= -1.0                            # 反対側の末端は左右を返して比べる
            g["tr"].append(tr[:, axes])
            g["info"].append((ci, e, mir))
    cands = {}
    for fps, g in groups.items():
        if not g["tr"]:
            continue
        TR = np.concatenate(g["tr"])
        ln = np.array([len(t) for t in g["tr"]], dtype=np.int64)
        off = np.r_[0, np.cumsum(ln)[:-1]].astype(np.int64)
        seg = np.r_[0.0, np.linalg.norm(np.diff(TR, axis=0), axis=1)]
        seg[off] = 0.0                                     # つなぎ目（通り道の始め）では道のりを足さない
        S = np.cumsum(seg)
        lens = sorted({max(3, int(round(d * fps))) for d in np.linspace(duration[0], duration[1], 8)})
        st = (stride or max(1, int(round(fps / 15.0)))) * stride_mult
        for m in lens:
            cnt = np.where(ln >= m, (ln - m) // st + 1, 0)
            if not cnt.sum():
                continue
            trk = np.repeat(np.arange(len(ln)), cnt)
            loc = (np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)) * st
            d, wi = _traj_windows(TR, S, off[trk] + loc, m, Q, position, k_keep, trk, sub)
            for dd, w_ in zip(d.tolist(), wi.tolist()):
                ci, e, mir = g["info"][trk[w_]]
                a = int(loc[w_])
                cands.setdefault(ci, []).append((dd, a, a + m - 1, e, mir))
    return cands


def search_trajectory(index, points, part="upper", side="R", view="front", duration=(0.2, 2.0),
                      position=True, top=20, per_clip=2, mirror=True, include=None, stride=None, coarse=True):
    """points: 末端の通り道（体の座標・体格単位: [前, 上, 左]、ハブが原点）。描いた順が時間の順。
    view    : 比べる軸（AXES）。描いた面の奥行きは比べない。
    position: False なら位置を問わず形だけを比べる（重心をそろえる）。
    coarse  : クリップが多いとき、先に粗く見て近いクリップだけを細かく見る（速い。結果はほぼ変わらない）
    score   : 軌跡どうしの平均の距離（体格単位）。小さいほど近い。
    すべてのクリップの末端の通り道をつなげ、道のりの累積を先に出しておき、窓をまとめて計算する。"""
    axes = list(AXES[view])
    Q = _resample(np.asarray(points, dtype=float)[:, :3])[:, axes]
    if not position:
        Q = Q - Q.mean(axis=0)
    names = list(include if include is not None else index.names())
    clips = [index.get(n) for n in names]
    use = list(range(len(clips)))
    keep = max(TRAJ_COARSE_KEEP, 20 * top)
    if coarse and len(clips) > keep:
        # 先に粗く（窓をまばらに・線の点を半分に）見て、近いクリップだけを細かく見る
        cc = _traj_scan(clips, use, Q, axes, part, side, mirror, duration, position, stride, 1,
                        stride_mult=TRAJ_COARSE_STRIDE, sub=2)
        best = sorted((min(v)[0], ci) for ci, v in cc.items())[:keep]
        use = sorted(ci for _, ci in best)
    cands = _traj_scan(clips, use, Q, axes, part, side, mirror, duration, position, stride, per_clip * 4)
    # クリップごとに、重なる区間を除いて per_clip 個まで。最も近い候補の近いクリップから見て、上位に入りえなくなったら止める
    results, worst = [], []
    for ci in sorted(cands, key=lambda ci: (min(cands[ci])[0], ci)):
        cl = sorted(cands[ci], key=lambda x: x[0])
        if len(worst) >= top and cl[0][0] > -worst[0]:
            break
        c = clips[ci]
        kept = []
        for score, a, b, e, mir in cl:
            if any(ms._overlap(a, b + 1, a2, b2 + 1) > 0.3 * (b - a + 1) for _, a2, b2, _, _ in kept):
                continue
            kept.append((score, a, b, e, mir))
            if len(kept) >= per_clip:
                break
        for score, a, b, e, mir in kept:
            results.append(ms._result(c, a, b, score, mir, False, effector=c.meta["effectors"][e]))
            heapq.heappush(worst, -score)
            if len(worst) > top:
                heapq.heappop(worst)
    results.sort(key=lambda r: r["score"])
    return results[:top]


def trajectory_of(clip, effector, start=None, end=None):
    """クリップの末端の通り道（体の座標・体格単位）。ビューアで結果と描いた線を重ねて見るとき用。"""
    E = len(clip.meta["effectors"])
    e = clip.meta["effectors"].index(effector)
    D = clip.detail.reshape(len(clip), E, 3)
    a = 0 if start is None else clip.frame_to_index(start)
    b = len(clip) if end is None else clip.frame_to_index(end) + 1
    return D[a:b, e].astype(float)
