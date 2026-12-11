# -*- coding: utf-8 -*-
"""
transition.py ― アニメーションの接続候補の検索（A のある点のあとに、自然につながる B の入り口を探す）

「姿勢が近い」ことと「自然につながる」ことは同じではないので、つなぐ点の 1 フレームだけでなく、その前後の
短い時間の動き（速さ・移動の加速）も比べる。つなぐ元の点はクリップの末尾（既定）か途中の任意のフレーム、
入り口は候補の冒頭（既定）か候補の途中のどこでもよい（一番つながる点を探す）。

  姿勢 : 末端ごとの位置（体の向きが基準）。末端は役割（脚・上の末端 × 左・右・中央）で対応を取るので、
         末端の数・背骨や首の骨の数が違う骨格どうしでも比べられる（「同じ系統」の骨格）。
         同じ骨格どうしは、脚の先の中心からの位置を脚の長さでそろえて比べる。違う骨格どうしは、腕・脚・胴の長さと
         姿勢の癖によらない形で比べる: 末端ごとに「骨盤からの位置 ÷ 骨盤からその末端までの骨の道のり」＋
         「脚の先の中心から骨盤 ÷ 脚の長さ」から、その骨格の平均の姿勢（インデックスの全クリップ）を引く
  速さ : 末端ごとの速さ（向きつき。つなぐ点の前／後 VELOCITY_WINDOW 秒の傾き）
  移動 : ハブの前・横・上の速さと旋回の速さと、前への加速（向き・位置の違いは見ない）
  接地 : 脚ごとの接地（移動の速さと接地は、つなぐ点の 1 フレームで比べる）
  脚の数が違うなど、末端の役割が対応しない骨格（人と四足など）は、骨格をまたぐ特徴（motion_search の 22 次元の
  うち姿勢・手足の速さ・接地の次元）で比べる。

接続コスト = 重み × 各項目の距離 の合計。小さいほどつながりやすい。確率ではなく、候補の順位を決めるための値。
末端の役割で比べた候補を先に並べ、骨格をまたぐ特徴で比べた候補は後に並べる（コストの物差しが違うため）。
順位は「補正なし」の相性で決める。ブレンドとルートの位置合わせはビューアのプレビューだけで行う。

端の止まった余白（キーが同じ値のまま続くフレーム）は読み飛ばし、動きの最後（最初）を端とみなす。

検証（CMU の長いテイクを切って作った「本来つながる組」）は docs/motion_search.md。
"""
from __future__ import annotations

import numpy as np

try:
    from . import motion_search as ms
except ImportError:  # 同じフォルダに置いてスクリプトとして使うとき
    import motion_search as ms

TRANSITION_WINDOW = 0.3     # 移動の加速を見る時間（秒）
VELOCITY_WINDOW = 0.1       # 末端の速さを見る時間（秒）
FROZEN_TOL = 0.002          # 1 フレームの末端の動きがこれ（×L）未満で、ハブも動かないなら「止まった余白」
SELF_GAP = 1.0              # 同じクリップの途中に入る候補は、つなぐ点からこの秒数以上離れたものだけ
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
LOOP_SCORE = 1.5            # loop_check: つなぎ目の加速度が、そばの加速度のこの倍未満ならループ（docs/motion_search.md）
LOOP_WINDOW = 0.33          # loop_check: つなぎ目のそばとして見る時間（秒。末尾と冒頭のそれぞれ）
LOOP_FLOOR = 0.05           # loop_check: そばの加速度に足す値（POSE_SCALE 単位/フレーム²。止まって終わるクリップ用）
LOOP_STILL = 1e-3           # loop_check: 1 フレームの動きがどこでもこれ（POSE_SCALE 単位）未満なら、全く動かない
LOOP_MIN_FRAMES = 6
POSE_NORM = 1.0             # 比率によらない姿勢に掛ける値（docs/motion_search.md の検証で決めた）
HABIT_PRIOR = 300           # 骨格の姿勢の癖: これだけのフレーム数ぶん、全骨格の平均に寄せる
DEFAULT_WEIGHTS = {"pose": 1.0, "velocity": 0.5, "root": 0.5, "contact": 0.25}   # docs/motion_search.md の検証で決めた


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


def _slope(X, W, fps, backward):
    """各フレームで終わる（backward）／始まる W フレームに直線を当てはめた傾き（/秒）。端は端の値をのばす。"""
    X = np.asarray(X, dtype=float)
    T = len(X)
    W = int(max(2, min(W, T)))
    k = np.arange(W) - (W - 1) / 2.0
    w = k / (k * k).sum() * fps
    pad = ((W - 1, 0) if backward else (0, W - 1),) + ((0, 0),) * (X.ndim - 1)
    Xp = np.pad(X, pad, mode="edge")
    out = np.zeros_like(X)
    for i in range(W):
        out += w[i] * Xp[i:i + T]
    return out


def _half(X, out):
    """出口はその点と次のフレームの、入り口は前のフレームとその点の平均（つなぎ目の半フレームの所の値）。
    クリップの端で隣が無ければ、その点の値。出口の点と入り口の点のあいだ（つなぎ目）の同じ瞬間で比べるため。"""
    X = np.asarray(X, dtype=float)
    nb = np.concatenate([X[1:], X[-1:]]) if out else np.concatenate([X[:1], X[:-1]])
    return 0.5 * (X + nb)


def _rate(X, W, fps, out):
    """つなぎ目（出口と次のフレームのあいだ／前のフレームと入り口のあいだ）での変わる速さ（/秒）。前後のデータが
    あれば点を中心にした W フレーム（奇数にする）の傾き、クリップの端で足りなければ、出口（out）はその点までの、
    入り口はその点からの W フレームの傾き。（片側だけの傾きだと、本来の続きでも加速の途中ではずれる）"""
    X = np.asarray(X, dtype=float)
    T = len(X)
    h = max(1, int(W) // 2)
    k = np.arange(-h, h + 1, dtype=float)
    w = k / (k * k).sum() * fps
    pad = ((h, h),) + ((0, 0),) * (X.ndim - 1)
    Xp = np.pad(X, pad, mode="edge")
    cen = sum(w[i] * Xp[i:i + T] for i in range(2 * h + 1))
    side = _slope(X, 2 * h + 1, fps, out)
    t = np.arange(T)
    use = (t + h <= T - 1) if out else (t - h >= 0)
    return _half(np.where(use.reshape((T,) + (1,) * (X.ndim - 1)), cen, side), out)


def slots(meta, detail=None):
    """末端の役割: [(脚か上か, 左右, 同じ役割の中の順番)]。同じ役割が 2 つ以上（四足の左の脚など）なら、
    前にあるほうから並べる（クリップの中の前後の位置の中央値）。"""
    lower = meta.get("lower") or []
    sides = meta.get("sides") or []
    E = len(sides)
    fx = np.zeros(E)
    if detail is not None and E and detail.shape[1] == 3 * E:
        fx = np.median(np.asarray(detail, dtype=float).reshape(len(detail), E, 3)[:, :, 0], axis=0)
    keys = [("lower" if (lower[e] if e < len(lower) else False) else "upper", sides[e]) for e in range(E)]
    out = [None] * E
    for k in set(keys):
        idx = sorted([e for e in range(E) if keys[e] == k], key=lambda e: -fx[e])
        for r, e in enumerate(idx):
            out[e] = (k[0], k[1], r)
    return out


def match_slots(sa, sb):
    """2 つのクリップの末端の役割の対応。戻り値: (A の番号, B の番号) か、対応しなければ None。
    脚はすべて対応し、上の末端は 2 つ以上（片方に 1 つしか無ければそれ）が対応すること。"""
    pa = {s: i for i, s in enumerate(sa)}
    pb = {s: i for i, s in enumerate(sb)}
    la = {s for s in sa if s[0] == "lower"}
    lb = {s for s in sb if s[0] == "lower"}
    if not la or la != lb:
        return None
    common = sorted(s for s in sa if s in pb)
    up = [s for s in common if s[0] == "upper"]
    need = min(2, sum(1 for s in sa if s[0] == "upper"), sum(1 for s in sb if s[0] == "upper"))
    if len(up) < need:
        return None
    return np.array([pa[s] for s in common]), np.array([pb[s] for s in common])


class ClipStates(object):
    """クリップの全フレームの「つなぐ点」としての状態（出口 = その点までの動き、入り口 = その点からの動き）。"""

    def __init__(self, clip, stats, window=TRANSITION_WINDOW, vel_window=VELOCITY_WINDOW):
        fps = float(clip.meta.get("fps", ms.SAMPLE_FPS))
        self.name = clip.name
        self.fps = fps
        self.dt = 1.0 / fps
        self.T = len(clip)
        self.a, self.b = trim_frozen(clip)
        self.src_frames = clip.src_frames
        self.signature = (clip.signature, clip.meta.get("hub"))
        self.rig = clip.signature
        E = len(clip.meta.get("sides") or [])
        self.slots = slots(clip.meta, clip.detail)
        lower = np.array([s[0] == "lower" for s in self.slots], dtype=bool)
        self.lower = lower
        D = clip.detail.astype(float).reshape(self.T, E, 3) if E else np.zeros((self.T, 0, 3))
        reach = np.asarray(clip.meta.get("reach") or [], dtype=float)
        pel = getattr(clip, "pelvis", None)
        self.normalized = (pel is not None and len(pel) == self.T and len(reach) == E and E > 0
                           and bool(np.all(reach > 1e-6)) and bool(lower.any()))
        Wv = max(2, int(round(vel_window * fps)) + 1)
        Wr = max(3, int(round(window * fps)) + 1)
        lc = float(clip.meta.get("leg_chain") or 0.0)
        L = float(clip.meta.get("L") or 0.0)
        leg = lc / L if lc > 0 and L > 0 else 1.0
        if self.normalized:
            # 違う骨格どうしで比べる形（腕・脚・胴の長さが違っても、同じ動きなら同じ値になる）:
            #   末端ごとに「骨盤からの位置 ÷ 骨盤からその末端までの骨の道のり」＋「脚の先の中心から骨盤 ÷ 脚の長さ」
            # 骨格ごとの姿勢の癖（前かがみなど）は finish() で引く
            pv = np.asarray(pel, dtype=float)[:, None]
            Dn = ((D - pv) / reach[None, :, None] + (pv - D[:, lower].mean(axis=1)[:, None]) / leg) * POSE_NORM
            # 癖を出すための和と数だけ持ち、フレームごとの Dn は持たない（finish() は Pn から癖を引き直す）
            Nm = Dn.astype(np.float32)[self.a:self.b].astype(float)
            self.habit_sum, self.habit_n = Nm.sum(axis=0), len(Nm)
            self.habit = np.zeros((E, 3))                  # Pn から引いてある癖
            self.Pn = (Dn / POSE_SCALE).astype(np.float32)
            self.Voutn = (_rate(Dn, Wv, fps, True) / VEL_SCALE).astype(np.float32)
            self.Vinn = (_rate(Dn, Wv, fps, False) / VEL_SCALE).astype(np.float32)
        # 同じ骨格どうしで比べる形: 脚の先の中心からの位置を、脚の長さでそろえる
        if lower.any():
            D = (D - D[:, lower].mean(axis=1)[:, None]) / leg
        self.P = (D / POSE_SCALE).astype(np.float32)
        self.Vout = (_rate(D, Wv, fps, True) / VEL_SCALE).astype(np.float32)      # 出口での速さ
        self.Vin = (_rate(D, Wv, fps, False) / VEL_SCALE).astype(np.float32)      # 入り口での速さ
        if not self.normalized:
            self.Pn, self.Voutn, self.Vinn = self.P, self.Vout, self.Vin
        # 移動の速さと接地は、つなぐ点の 1 フレームで比べる（前後の数フレームの平均にすると、本来の続きでも
        # 加速・踏み切りの途中では出口と入り口の値がずれ、途中に入る検索で本来の続きが上に来にくい）
        self.C = (clip.contacts.astype(float) if clip.contacts.size else np.zeros((self.T, E))).astype(np.float32)
        mu, sd = stats
        F = clip.F.astype(float)
        Z = (F - mu) / sd
        self.pose_f = Z[:, POSE_DIMS].astype(np.float32)
        self.contact_f = Z[:, CONTACT_DIMS].astype(np.float32)
        rate_out = _rate(Z[:, POSE_DIMS], Wv, fps, True) * POSE_RATE_SCALE
        rate_in = _rate(Z[:, POSE_DIMS], Wv, fps, False) * POSE_RATE_SCALE
        self.speed_out = np.concatenate([_half(Z[:, SPEED_DIMS], True), rate_out], axis=1).astype(np.float32)
        self.speed_in = np.concatenate([_half(Z[:, SPEED_DIMS], False), rate_in], axis=1).astype(np.float32)
        acc_out = _rate(F[:, :1], Wr, fps, True) / ACCEL_SCALE
        acc_in = _rate(F[:, :1], Wr, fps, False) / ACCEL_SCALE
        self.root_out = np.concatenate([_half(Z[:, ROOT_DIMS], True), acc_out], axis=1).astype(np.float32)
        self.root_in = np.concatenate([_half(Z[:, ROOT_DIMS], False), acc_in], axis=1).astype(np.float32)

    def finish(self, habits):
        """骨格の姿勢の癖（habits の、この骨格・末端の役割の平均の姿勢）を引いた姿勢にする"""
        if not self.normalized:
            return self
        h = np.stack([habit_of(habits, self.rig, s) for s in self.slots]) if self.slots else np.zeros((0, 3))
        self.Pn = (self.Pn + (self.habit - h)[None] / POSE_SCALE).astype(np.float32)
        self.habit = h
        return self

    def end(self):
        """末尾（止まった余白を除く）のサンプル番号"""
        return self.b - 1

    def start(self):
        """冒頭（止まった余白を除く）のサンプル番号"""
        return self.a

    def moving(self):
        """止まった余白を除いた、すべてのサンプル番号（途中に入る・途中から出る候補）"""
        return np.arange(self.a, self.b)


def make_habits(cstates):
    """骨格（と末端の役割）ごとの平均の姿勢の和と数: {"rig": {(骨格, 役割): (和, 数)}, "all": {役割: (和, 数)}}"""
    rig, allr = {}, {}
    for c in cstates:
        if not c.normalized:
            continue
        for e, s in enumerate(c.slots):
            for d, k in ((rig, (c.rig, s)), (allr, s)):
                sm, n = d.get(k, (np.zeros(3), 0))
                d[k] = (sm + c.habit_sum[e], n + c.habit_n)
    return {"rig": rig, "all": allr}


def habit_of(habits, signature, slot):
    """骨格の姿勢の癖（その骨格・役割の平均の姿勢）。フレームが少ない骨格は、全骨格の平均に寄せる
    （1〜2 本のクリップの平均は、その動きの姿勢そのものになってしまうため）"""
    sg, ng = habits["all"].get(slot, (np.zeros(3), 0))
    g = sg / ng if ng else np.zeros(3)
    sr, nr = habits["rig"].get((signature, slot), (np.zeros(3), 0))
    return (sr + HABIT_PRIOR * g) / (nr + HABIT_PRIOR)


def states(index, window=TRANSITION_WINDOW):
    """インデックスの全クリップの状態（名前 → ClipStates）。インデックスが変わるまで使い回す。"""
    stats = index.stats()
    cache = getattr(index, "_transition_states", None)
    pk = index.packed()                      # packed() はインデックスが変わると作り直される
    if cache is None or cache[0] is not pk or cache[1] != window:
        cache = (pk, window, {}, None)
        index._transition_states = cache
    out = cache[2]
    added = False
    for c in index.all():
        if c.name not in out and len(c) >= 3:
            out[c.name] = ClipStates(c, stats, window)
            added = True
    if added or cache[3] is None:
        habits = make_habits(out.values())
        for c in out.values():
            c.finish(habits)
        cache = (cache[0], cache[1], out, habits)
        index._transition_states = cache
    return out


def habits_of(index, window=TRANSITION_WINDOW):
    """states() と同じときに作った、骨格ごとの姿勢の癖"""
    states(index, window)
    return index._transition_states[3]


def _rms(X):
    X = np.asarray(X, dtype=float)
    if X.shape[-1] == 0:
        return np.zeros(X.shape[:-1])
    return np.sqrt((X * X).mean(axis=-1))


def pair_costs(sa, ta, sb, tb, pairs="auto"):
    """出口（sa のサンプル ta）から入り口（sb のサンプル tb）への項目ごとの距離。ta か tb のどちらかは配列でもよい。
    pairs: match_slots(sa.slots, sb.slots) の結果（"auto" なら求める。None なら骨格をまたぐ特徴で比べる）。
    戻り値: ({項目: 配列}, 末端の役割で比べたか)"""
    ta = np.atleast_1d(np.asarray(ta, dtype=int))
    tb = np.atleast_1d(np.asarray(tb, dtype=int))
    if isinstance(pairs, str):
        pairs = match_slots(sa.slots, sb.slots)
    n = max(len(ta), len(tb))
    out = {}
    if pairs is not None:
        ia, ib = pairs
        # 違う骨格どうしは、比率と姿勢の癖によらない形で比べる（同じ骨格どうしは、脚の長さでそろえた位置）
        nz = sa.rig != sb.rig and sa.normalized and sb.normalized
        PA = (sa.Pn if nz else sa.P)[ta][:, ia].reshape(len(ta), -1).astype(float)
        VA = (sa.Voutn if nz else sa.Vout)[ta][:, ia].reshape(len(ta), -1).astype(float)
        PB = (sb.Pn if nz else sb.P)[tb][:, ib].reshape(len(tb), -1).astype(float)
        VB = (sb.Vinn if nz else sb.Vin)[tb][:, ib].reshape(len(tb), -1).astype(float)
        # 次のフレームの位置を、元の速さで先へ、先の速さで手前へ延ばして比べる（動きの向きが逆なら離れる）
        step = sa.dt * VEL_SCALE / POSE_SCALE
        out["pose"] = 0.5 * (_rms(PA + VA * step - PB) + _rms(PA - (PB - VB * step)))
        out["velocity"] = _rms(VA - VB)
        la = sa.lower[ia]
        if la.any():
            out["contact"] = np.abs(sa.C[ta][:, ia[la]] - sb.C[tb][:, ib[la]]).mean(axis=1)
        else:
            out["contact"] = np.zeros(n)
    else:
        out["pose"] = _rms(sa.pose_f[ta] - sb.pose_f[tb])
        out["velocity"] = _rms(sa.speed_out[ta] - sb.speed_in[tb])
        out["contact"] = np.abs(sa.contact_f[ta] - sb.contact_f[tb]).mean(axis=1) * 0.5
    out["root"] = _rms(sa.root_out[ta] - sb.root_in[tb])
    return {k: np.broadcast_to(v, (n,)) for k, v in out.items()}, pairs is not None


def _seam_accel(P, k):
    """末尾の 2 フレーム → 冒頭の k 番目からの 2 フレームと並べたときの、つなぎ目の 2 つの加速度（2 階差分）の大きいほう"""
    seq = np.concatenate([P[-2:], P[k:k + 2]])
    return float(_rms(seq[2:] - 2 * seq[1:-1] + seq[:-2]).max())


def loop_check(clip):
    """末尾から冒頭へ、そのままつながるか（ループか）を調べる。
    末端の位置（接続候補の「姿勢」と同じもの）を、末尾の後ろに冒頭を続けて並べ、つなぎ目の加速度（2 階差分）を、
    つなぎ目のそば（末尾と冒頭の LOOP_WINDOW 秒）の加速度の最大と比べる。つなぎ目で姿勢が
    飛ぶ・動きの向きが急に変わると大きくなる。そばの動きと比べるので、止まって終わるクリップの小さなずれも拾い、
    接地・踏み切りのような急な動きがつなぎ目のそばにあるループは、それを基準にする。
      score = つなぎ目の加速度 / (そばの加速度の最大 + LOOP_FLOOR)
    冒頭は 1 フレーム目と 2 フレーム目の、つながるほうを使う（末尾と冒頭に同じポーズを入れる作り方があるため）。
    端の止まった余白は除く。速さ・移動の特徴は使わない（クリップの端では片側の差分になり、ループでも合わない）。
    戻り値: {"score", "loop": score < LOOP_SCORE, "frame": 入り口のサンプル番号}。短すぎる・全く動かなければ None"""
    T = len(clip)
    E = len(clip.meta.get("sides") or [])
    if T < LOOP_MIN_FRAMES or not E:
        return None
    a, b = trim_frozen(clip)
    if b - a < LOOP_MIN_FRAMES:
        return None
    sl = slots(clip.meta, clip.detail)
    lower = np.array([x[0] == "lower" for x in sl], dtype=bool)
    D = clip.detail.astype(float).reshape(T, E, 3)[a:b]
    if lower.any():                          # ClipStates と同じく、脚の先の中心から、脚の長さでそろえた位置
        D = D - D[:, lower].mean(axis=1)[:, None]
        lc, L = float(clip.meta.get("leg_chain") or 0.0), float(clip.meta.get("L") or 0.0)
        if lc > 0 and L > 0:
            D = D * (L / lc)
    P = D / POSE_SCALE
    if _rms(np.diff(P, axis=0)).max() < LOOP_STILL:
        return None                          # 全く動かない
    fps = float(clip.meta.get("fps", ms.SAMPLE_FPS))
    W = max(2, int(round(LOOP_WINDOW * fps)))
    A = _rms(P[2:] - 2 * P[1:-1] + P[:-2])
    typ = float(np.concatenate([A[:W], A[-W:]]).max())
    k = min((0, 1), key=lambda k: _seam_accel(P, k))
    score = _seam_accel(P, k) / (typ + LOOP_FLOOR)
    return {"score": score, "loop": bool(score < LOOP_SCORE), "frame": int(a + k)}


def span_frames(c, spans, anywhere, nxt):
    """区間 spans（元ファイルのフレーム）の中の入り口（出口）にするサンプル番号。anywhere なら区間の中の動いている
    サンプル（無ければ区間の中のすべて）、でなければ区間ごとに頭（nxt）か終わりの 1 つ"""
    src = np.asarray(c.src_frames, dtype=np.float64)
    out = []
    mv = set(int(t) for t in c.moving())
    for a, b in spans:
        idx = np.nonzero((src >= a - 1e-6) & (src <= b + 1e-6))[0]
        if not len(idx):
            continue
        if anywhere:
            m = [int(t) for t in idx if int(t) in mv]
            out.extend(m or [int(t) for t in idx])
        else:
            out.append(int(idx[0] if nxt else idx[-1]))
    return np.array(sorted(set(out)), dtype=np.int64)


def search_transitions(index, clip, direction="next", top=20, weights=None, same_skeleton=None,
                       exclude_self=False, window=TRANSITION_WINDOW, names=None, frame=None, anywhere=False,
                       per_clip=1, self_gap=SELF_GAP, spans=None):
    """clip（インデックスの中のクリップ名か Clip）の後（direction="next"）または前（"prev"）につながるクリップを探す。
    next: clip の出口 → 候補の入り口。prev: 候補の出口 → clip の入り口。
    frame   : つなぐ点（clip のサンプル番号）。None なら末尾（next）／冒頭（prev）
    anywhere: True なら候補の途中のサンプルも入り口（出口）にする（クリップごとに一番つながる点。per_clip 個まで）
    same_skeleton: None=すべて / True=同じ骨格だけ / False=違う骨格だけ。names: 候補をこの名前に絞る。
    exclude_self: True なら clip 自身と、中身がまったく同じクリップ（コピー）を候補にしない。
    戻り値: 末端の役割で比べた候補（matched）を先に、それぞれ cost の小さい順。parts は項目ごとの距離（重みを掛ける前）、weighted は重みを掛けたもの。
    matched: 末端の役割で比べたか（False なら骨格をまたぐ特徴で比べた）。
    spans   : {クリップ名: [(最初, 最後), ...]}（元ファイルのフレーム）。あれば、そのクリップの入り口（出口）をこの区間に
              限る（タグの区間など）。anywhere なら区間の中のどこか、でなければ区間の頭（prev なら区間の終わり）。
              区間が無いクリップは候補にしない
    pairs: 対応した末端の番号の組 [クエリの番号, 候補の番号]"""
    if direction not in ("next", "prev"):
        raise ValueError("direction は next か prev です")
    nxt = direction == "next"
    w = dict(DEFAULT_WEIGHTS)
    w.update(weights or {})
    allx = states(index, window)
    if isinstance(clip, str):
        if clip not in allx:
            raise KeyError("クリップがありません: %s" % clip)
        q = allx[clip]
    else:
        q = ClipStates(clip, index.stats(), window)
        hb = habits_of(index, window)
        if q.normalized and not any(k[0] == q.rig for k in hb["rig"]):
            # インデックスに無い骨格（ドロップした FBX など）は、このクリップ自身を足した癖を使う
            hb = make_habits(list(allx.values()) + [q])
        q.finish(hb)
    qname = q.name
    if frame is None:
        qt = q.end() if nxt else q.start()
    else:
        qt = int(np.clip(int(round(frame)), 0, q.T - 1))
    pool = names if names is not None else list(allx)
    out = []
    pair_cache = {}
    for n in pool:
        if n not in allx or (exclude_self and n == qname):
            continue
        c = allx[n]
        if exclude_self and c.P.shape == q.P.shape and np.array_equal(c.P, q.P):
            continue                       # 中身が同じクリップ（コピー・書き出し直し）も自分と同じに扱う
        same = c.signature == q.signature and c.P.shape[1] == q.P.shape[1]
        if same_skeleton is True and not same or same_skeleton is False and same:
            continue
        if spans is not None:
            cand = span_frames(c, spans.get(n) or [], anywhere, nxt)
        else:
            cand = c.moving() if anywhere else np.array([c.start() if nxt else c.end()])
        if n == qname and anywhere:        # 同じクリップでは、つなぐ点のそば（そのまま続く所）は外す
            cand = cand[np.abs(cand - qt) >= self_gap * q.fps]
        if not len(cand):
            continue
        key = (tuple(q.slots), tuple(c.slots))
        if key not in pair_cache:
            pair_cache[key] = match_slots(q.slots, c.slots)
        pairs = pair_cache[key]
        if nxt:
            parts, matched = pair_costs(q, qt, c, cand, pairs)
        else:
            parts, matched = pair_costs(c, cand, q, qt, None if pairs is None else (pairs[1], pairs[0]))
        cost = sum(w.get(k, 0.0) * parts[k] for k in PARTS)
        picked = []
        for i in np.argsort(cost, kind="stable"):
            if len(picked) >= max(1, per_clip):
                break
            if all(abs(int(cand[i]) - int(cand[j])) >= self_gap * c.fps for j in picked):
                picked.append(i)
        meta = index.get(n).meta
        for i in picked:
            p = {k: float(parts[k][i]) for k in PARTS}
            t = int(cand[i])
            out.append({"clip": n, "file": meta.get("file"), "take": meta.get("take"),
                        "cost": float(cost[i]), "parts": p, "weighted": {k: w.get(k, 0.0) * p[k] for k in PARTS},
                        "same_skeleton": bool(same), "matched": bool(matched), "self": n == qname,
                        "pairs": [[int(a), int(b)] for a, b in zip(*pairs)] if pairs is not None else [],
                        "frame": t, "src_frame": float(c.src_frames[t]), "sec": t / c.fps,
                        "query_frame": int(qt), "query_src_frame": float(q.src_frames[qt]), "query_sec": qt / q.fps})
    # 末端の役割で比べた候補を先に並べる（骨格をまたぐ特徴で比べたコストは物差しが違い、低く出やすいので混ぜない）
    out.sort(key=lambda r: (not r["matched"], r["cost"]))
    return out[:top] if top else out
