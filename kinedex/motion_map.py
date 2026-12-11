# -*- coding: utf-8 -*-
"""
motion_map.py ― モーション分布マップ（クリップを特徴量で 2 次元に並べる）

クリップごとに、毎フレームの特徴量（motion_search の 22 次元）を「要約のベクトル」にし、
PCA（主成分分析）で 2 次元に落とす。numpy だけで動く（UMAP・t-SNE は使わない）。

■ 要約のベクトル（clip_descriptor）
  - 特徴量をインデックスの平均・標準偏差でそろえ（検索と同じ尺度）、次元ごとに「平均」と「ばらつき（標準偏差）」を取る。
  - 体型で決まる姿勢の次元（ハブの高さ・脚の開きなど。motion_search.POSTURE_DIMS）と、上の末端の位置の次元
    （UPPER_POSITION_DIMS）は平均を使わず、ばらつきだけを使う（骨格の違いで点が分かれないように）。
  - 左右で符号の変わる次元（横の移動・旋回・左右の偏り）は平均の絶対値を使う（左右反転した動きを同じ場所に置く）。
  - 骨格に無い部位の次元（脚の無い骨格の脚の次元など）は「動いていない（0）」ではなく欠けた値にし、ほかの次元で
    近いクリップの値で補う（脚の無い骨格だけが 1 か所に寄らないように）。

■ 軸（MapAxes）
  - 一度作った軸（要約のそろえ方と主成分）は保存し、新しいクリップはその軸に当てはめるだけにする。
    クリップを足しても、前に見た点の位置は動かない。軸を作り直すのは、ユーザーが頼んだときと、
    特徴量・要約の版が変わったときだけ。
  - 2 次元の距離は、元の特徴量の距離を完全には表さない。似ているかの判断は検索のスコアと再生で確かめる。

  Python から:
    import motion_search as ms, motion_map as mm
    idx = ms.MotionIndex("D:/motion_index")
    axes = mm.MapAxes.fit(idx.all(), idx.stats())
    xy = axes.project(idx.all())          # (N, 2)
    axes.save("D:/motion_index/map.json")
"""
from __future__ import annotations

import json
import os

import numpy as np

try:
    from . import motion_search as ms
except ImportError:
    import motion_search as ms

MAP_VERSION = 1            # 要約のベクトルの作り方・保存の形式。変えたら上げる（古い軸は作り直す）
MAP_NAME = "map.json"
IMPUTE_K = 8              # 欠けた値を埋めるときに使う、近い参照のクリップの数
IMPUTE_REF_MAX = 2000      # 参照のクリップを軸と一緒に保存する数の上限（多ければ間引く）
DESC_SD_FLOOR = 0.05       # 要約の列をそろえるときの幅の下限（ほとんど変わらない列で差が付きすぎないように）
SIGNED_DIMS = [i for i in range(ms.NF) if ms.MIRROR_SIGN[i] < 0]
NO_MEAN_DIMS = sorted(set(ms.POSTURE_DIMS) | set(ms.UPPER_POSITION_DIMS))
MEAN_DIMS = [i for i in range(ms.NF) if i not in NO_MEAN_DIMS]
LEG_DIMS = [5, 6, 7, 8, 9, 16, 19]                  # 脚（下の末端）から出す次元（脚が無ければ 0 のまま）
UPPER_DIMS = [10, 11, 12, 13, 14, 17, 18, 20, 21]   # 上の末端から出す次元


def _squash(X):
    """大きく外れた値を縮める（asinh: 0 の近くはそのまま、遠くは log のように）"""
    return np.arcsinh(X)


def descriptor_names():
    return ([ms.FEATURE_NAMES[i] + "（平均）" for i in MEAN_DIMS] +
            [n + "（ばらつき）" for n in ms.FEATURE_NAMES])


def _missing_dims(F, n_lower=None):
    """その骨格に無い部位の次元（脚の無い骨格の脚の次元・上の末端の無い骨格の上の次元）。
    「無い」ので 0 になっている値を「動いていない」と区別するため、欠けた値として扱う"""
    F = np.asarray(F)
    out = []
    no_legs = (n_lower == 0) if n_lower is not None else (len(F) and not np.any(F[:, LEG_DIMS]))
    if no_legs:
        out += LEG_DIMS
    if len(F) and not np.any(F[:, UPPER_DIMS]):
        out += UPPER_DIMS
    return out


def clip_descriptor(F, stats, n_lower=None):
    """毎フレームの特徴量 F (T, NF) → 要約のベクトル。stats: (平均, 標準偏差)（MotionIndex.stats() の形）。
    n_lower: 脚の数（clip.meta["n_lower"]）。0 なら脚の次元を欠けた値（NaN）にする（None なら値から判断する）"""
    mu, sd = stats
    Z = (np.asarray(F, dtype=float) - np.asarray(mu, dtype=float)) / np.asarray(sd, dtype=float)
    if not len(Z):
        Z = np.zeros((1, ms.NF))
    m = Z.mean(axis=0)
    m[SIGNED_DIMS] = np.abs(m[SIGNED_DIMS])
    v = Z.std(axis=0)
    miss = _missing_dims(F, n_lower)
    if miss:
        m[miss] = np.nan
        v[miss] = np.nan
    return np.concatenate([m[MEAN_DIMS], v])


def descriptors(clips, stats):
    if not clips:
        return np.zeros((0, len(MEAN_DIMS) + ms.NF))
    return np.stack([clip_descriptor(c.F, stats, (c.meta or {}).get("n_lower")) for c in clips])


def _normalize(D, center, scale, ref=None):
    """列をそろえ、外れた値を縮める。欠けた値（NaN）は、ある次元だけで比べて近い参照のクリップ（無い部位の無い
    クリップ）IMPUTE_K 本の平均で埋める（脚の無い骨格を、ほかの次元の動きが近い脚のある骨格のそばに置く）。
    参照が無ければ 0（＝その列の中央値）にする"""
    X = _squash((D - center) / scale)
    miss = np.isnan(X)
    if not miss.any():
        return X
    if ref is None or not len(ref):
        return np.where(miss, 0.0, X)
    X = X.copy()
    for i in np.flatnonzero(miss.any(axis=1)):
        m = miss[i]
        d = ((ref[:, ~m] - X[i, ~m]) ** 2).sum(axis=1)
        nn = np.argsort(d)[:IMPUTE_K]
        X[i, m] = ref[nn][:, m].mean(axis=0)
    return X


class MapAxes(object):
    """分布マップの軸。要約のそろえ方（stats・列の平均と標準偏差）と主成分を持ち、保存できる。"""

    def __init__(self, stats, center, scale, components, variance, total_variance, offset=None, n_clips=0,
                 ref=None):
        self.stats = (np.asarray(stats[0], dtype=float), np.asarray(stats[1], dtype=float))
        self.center = np.asarray(center, dtype=float)
        self.scale = np.asarray(scale, dtype=float)
        self.offset = np.zeros_like(self.center) if offset is None else np.asarray(offset, dtype=float)
        self.components = np.asarray(components, dtype=float)      # (次元, 要約の長さ)
        self.variance = np.asarray(variance, dtype=float)          # 主成分ごとの分散
        self.total_variance = float(total_variance)
        self.n_clips = int(n_clips)
        self.ref = np.zeros((0, len(self.center))) if ref is None else np.asarray(ref, dtype=float).reshape(-1, len(self.center))

    @classmethod
    def fit(cls, clips, stats, dims=2):
        """クリップから軸を作る（PCA）。clips: Clip のリスト（F を持つもの）"""
        D = descriptors(clips, stats)
        if len(D) < 2:
            raise ValueError("分布マップには 2 本以上のクリップが要ります")
        # 列をそろえる: 中央値と四分位範囲（外れたクリップ数本に軸を引っ張られないように）
        # 欠けた値（無い部位の次元）は、ある値だけで中央値・幅を出し、そろえたあとは中央値（0）に置く
        with np.errstate(invalid="ignore"):
            nan_col = np.isnan(D).all(axis=0)
            Dc = np.where(nan_col, 0.0, D)
            center = np.nanmedian(Dc, axis=0)
            q75, q25 = np.nanpercentile(Dc, [75, 25], axis=0)
        scale = np.maximum((q75 - q25) / 1.349, DESC_SD_FLOOR)
        # 欠けた値を埋める参照: 欠けの無いクリップ（多ければ等間隔に間引く。軸と一緒に保存する）
        full = np.flatnonzero(~np.isnan(D).any(axis=1))
        if len(full) > IMPUTE_REF_MAX:
            full = full[np.linspace(0, len(full) - 1, IMPUTE_REF_MAX).round().astype(int)]
        ref = np.round(_squash((D[full] - center) / scale), 4)
        X = _normalize(D, center, scale, ref)
        X_mean = X.mean(axis=0)
        X = X - X_mean
        _, s, Vt = np.linalg.svd(X, full_matrices=False)
        var = s ** 2 / max(len(X) - 1, 1)
        comps = Vt[:dims]
        # 符号を決める（作り直しても向きが反転しないよう、各主成分で絶対値の一番大きい係数を + にする）
        for k in range(len(comps)):
            if comps[k][np.argmax(np.abs(comps[k]))] < 0:
                comps[k] = -comps[k]
        return cls(stats, center, scale, comps, var[:dims], var.sum(), offset=X_mean, n_clips=len(D), ref=ref)

    @property
    def explained(self):
        """主成分ごとの寄与率（0〜1）"""
        return self.variance / max(self.total_variance, 1e-12)

    def normalized(self, clips):
        """クリップの要約を、この軸のそろえ方でそろえる → (N, 要約の長さ)。2 次元に落とす前の空間（群の検索・外れ値に使う）"""
        return _normalize(descriptors(clips, self.stats), self.center, self.scale, self.ref)

    def project(self, clips, X=None):
        """クリップを軸に当てはめる → (N, dims)。X: normalized() の結果があれば渡す"""
        if X is None:
            X = self.normalized(clips)
        return (X - self.offset) @ self.components.T

    def loadings(self, top=4):
        """主成分ごとに、効いている要約の次元（名前と係数）を大きい順に"""
        names = descriptor_names()
        out = []
        for c in self.components:
            order = np.argsort(-np.abs(c))[:top]
            out.append([{"name": names[i], "weight": float(c[i])} for i in order])
        return out

    def to_dict(self):
        return {"tool": "kinedex_map", "version": MAP_VERSION, "feature_version": ms.FEATURE_VERSION,
                "method": "pca", "n_clips": self.n_clips,
                "stats": [self.stats[0].tolist(), self.stats[1].tolist()],
                "center": self.center.tolist(), "scale": self.scale.tolist(), "offset": self.offset.tolist(),
                "components": self.components.tolist(), "variance": self.variance.tolist(),
                "total_variance": self.total_variance, "ref": self.ref.tolist()}

    @classmethod
    def from_dict(cls, d):
        """保存した軸を読む。版が違えば None（作り直す）"""
        if (not isinstance(d, dict) or d.get("tool") != "kinedex_map" or d.get("version") != MAP_VERSION
                or d.get("feature_version") != ms.FEATURE_VERSION):
            return None
        return cls(d["stats"], d["center"], d["scale"], d["components"], d["variance"], d["total_variance"],
                   d.get("offset"), d.get("n_clips", 0), d.get("ref"))

    def save(self, path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path):
        """保存した軸を読む。無い・版が違う・壊れているときは None"""
        try:
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        except (OSError, ValueError, KeyError, TypeError):
            return None


def build_map(index, axes=None, refit=False, path=None):
    """インデックスの全クリップの点を返す。軸が無い（または refit）ときは作り、path があれば保存する。
    戻り値: dict(names, xy=(N, 2), X=(N, 要約の長さ) のそろえた要約, axes, refit=作り直したか)"""
    if axes is None and path and not refit:
        axes = MapAxes.load(path)
    clips = index.all()
    made = False
    if axes is None or refit:
        axes = MapAxes.fit(clips, index.stats())
        made = True
        if path:
            axes.save(path)
    X = axes.normalized(clips)
    return {"names": [c.name for c in clips], "xy": axes.project(clips, X), "X": X, "axes": axes, "refit": made}


# ---- 選んだクリップ群 ---------------------------------------------------------
# 2 次元の近さではなく、そろえた要約の空間（normalized()、平面に落とす前）の距離で比べる。

def _dist(X, Y):
    """(N, d) と (k, d) の距離 → (N, k)"""
    d2 = (X ** 2).sum(1)[:, None] + (Y ** 2).sum(1)[None, :] - 2.0 * X @ Y.T
    return np.sqrt(np.maximum(d2, 0.0))


def group_profile(X, members, top=3):
    """選んだクリップ群の要約。X: (N, d) のそろえた要約、members: 行の番号。
    戻り値: dict(representative=重心に一番近いメンバーの行, spread=メンバーどうしの距離の平均,
    traits=[{name, z}]: 全体と比べて群の平均がずれている要約の次元（z は全体の標準偏差を単位にしたずれ）)"""
    members = np.asarray(members, dtype=int)
    if not len(members):
        raise ValueError("クリップを 1 本以上選んでください")
    G = X[members]
    c = G.mean(axis=0)
    rep = int(members[np.argmin(((G - c) ** 2).sum(axis=1))])
    spread = _mean_pair_dist(G)
    sd = np.maximum(X.std(axis=0), 1e-6)
    z = (c - X.mean(axis=0)) / sd
    names = descriptor_names()
    order = np.argsort(-np.abs(z))[:top]
    return {"representative": rep, "spread": spread,
            "traits": [{"name": names[i], "z": float(z[i])} for i in order if abs(z[i]) >= 0.5]}


def group_scores(X, members):
    """選んだクリップ群に近い順の距離 → (N,)。それぞれのクリップから、近いほうの半分のメンバーまでの距離の平均。
    重心だけで比べると、いくつかのまとまりにまたがる群（同じ動作の別のスタイルなど）で、どのまとまりにも
    近くない「あいだ」のクリップが上に来る。一番近い 1 本だけだと、1 本に似たものばかりになる"""
    members = np.asarray(members, dtype=int)
    if not len(members):
        raise ValueError("クリップを 1 本以上選んでください")
    G = X[members]
    k = max(1, (len(members) + 1) // 2)
    out = np.empty(len(X))
    for a, b in _blocks(len(X), len(G)):            # N×(選んだ数) を一度に持たない
        d = _dist(X[a:b], G)
        if k < d.shape[1]:
            d = np.partition(d, k - 1, axis=1)[:, :k]
        out[a:b] = np.sort(d, axis=1).mean(axis=1)  # 並べてから足す（ブロックに分けても同じ値になるように）
    return out


GROUP_BLOCK = 1 << 22     # 群の距離を、一度にこの要素数（float64 で 32MB）までに分けて計算する


def _blocks(n, m, size=None):
    """n 行 × m 列の距離を、行のブロック (a, b) に分ける"""
    step = max(1, int((size or GROUP_BLOCK) // max(1, m)))
    return [(a, min(n, a + step)) for a in range(0, n, step)]


def _mean_pair_dist(G):
    """メンバーどうしの距離の平均（i < j の組）。全部の組を一度に持たないよう、行のブロックずつ足す"""
    n = len(G)
    if n < 2:
        return 0.0
    total = 0.0
    for a, b in _blocks(n, n):
        d = _dist(G[a:b], G)
        r = np.arange(a, b)[:, None]
        total += float(d[np.arange(n)[None, :] > r].sum())
    return total / (n * (n - 1) / 2)


# ---- 外れ値の候補 -------------------------------------------------------------
OUTLIER_K = 5             # 近いクリップの数（この本数までの距離の平均で、ほかから離れているかを見る）


def isolation(X, k=OUTLIER_K, block=1024):
    """クリップごとの「ほかから離れている度合い」→ (N,)。近い k 本までの距離の平均を、全体の中央値で割った値
    （1 がふつう、大きいほど離れている）。X: そろえた要約。N×N を一度に持たないよう block 行ずつ計算する"""
    X = np.asarray(X, dtype=float)
    n = len(X)
    if n < 2:
        return np.ones(n)
    k = max(1, min(k, n - 1))
    out = np.empty(n)
    for a in range(0, n, block):
        d = _dist(X[a:a + block], X)
        d[np.arange(len(d)), np.arange(a, a + len(d))] = np.inf      # 自分は除く
        out[a:a + block] = np.sort(np.partition(d, k - 1, axis=1)[:, :k], axis=1).mean(axis=1)
    med = float(np.median(out))
    return out / med if med > 0 else np.ones(n)


def outlier_reasons(X, i, k=OUTLIER_K, top=2):
    """クリップ i が近いクリップから離れている理由: 近い k 本の平均との差が大きい要約の次元（全体の標準偏差を単位に）"""
    d = _dist(X[i:i + 1], X)[0]
    d[i] = np.inf
    nn = np.argsort(d)[:max(1, min(k, len(X) - 1))]
    sd = np.maximum(X.std(axis=0), 1e-6)
    z = (X[i] - X[nn].mean(axis=0)) / sd
    names = descriptor_names()
    return [{"name": names[j], "z": float(z[j])} for j in np.argsort(-np.abs(z))[:top]]
