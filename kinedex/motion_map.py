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
DESC_SD_FLOOR = 0.05       # 要約の列をそろえるときの幅の下限（ほとんど変わらない列で差が付きすぎないように）
SIGNED_DIMS = [i for i in range(ms.NF) if ms.MIRROR_SIGN[i] < 0]
NO_MEAN_DIMS = sorted(set(ms.POSTURE_DIMS) | set(ms.UPPER_POSITION_DIMS))
MEAN_DIMS = [i for i in range(ms.NF) if i not in NO_MEAN_DIMS]


def _squash(X):
    """大きく外れた値を縮める（asinh: 0 の近くはそのまま、遠くは log のように）"""
    return np.arcsinh(X)


def descriptor_names():
    return ([ms.FEATURE_NAMES[i] + "（平均）" for i in MEAN_DIMS] +
            [n + "（ばらつき）" for n in ms.FEATURE_NAMES])


def clip_descriptor(F, stats):
    """毎フレームの特徴量 F (T, NF) → 要約のベクトル。stats: (平均, 標準偏差)（MotionIndex.stats() の形）"""
    mu, sd = stats
    Z = (np.asarray(F, dtype=float) - np.asarray(mu, dtype=float)) / np.asarray(sd, dtype=float)
    if not len(Z):
        Z = np.zeros((1, ms.NF))
    m = Z.mean(axis=0)
    m[SIGNED_DIMS] = np.abs(m[SIGNED_DIMS])
    return np.concatenate([m[MEAN_DIMS], Z.std(axis=0)])


def descriptors(clips, stats):
    if not clips:
        return np.zeros((0, len(MEAN_DIMS) + ms.NF))
    return np.stack([clip_descriptor(c.F, stats) for c in clips])


class MapAxes(object):
    """分布マップの軸。要約のそろえ方（stats・列の平均と標準偏差）と主成分を持ち、保存できる。"""

    def __init__(self, stats, center, scale, components, variance, total_variance, offset=None, n_clips=0):
        self.stats = (np.asarray(stats[0], dtype=float), np.asarray(stats[1], dtype=float))
        self.center = np.asarray(center, dtype=float)
        self.scale = np.asarray(scale, dtype=float)
        self.offset = np.zeros_like(self.center) if offset is None else np.asarray(offset, dtype=float)
        self.components = np.asarray(components, dtype=float)      # (次元, 要約の長さ)
        self.variance = np.asarray(variance, dtype=float)          # 主成分ごとの分散
        self.total_variance = float(total_variance)
        self.n_clips = int(n_clips)

    @classmethod
    def fit(cls, clips, stats, dims=2):
        """クリップから軸を作る（PCA）。clips: Clip のリスト（F を持つもの）"""
        D = descriptors(clips, stats)
        if len(D) < 2:
            raise ValueError("分布マップには 2 本以上のクリップが要ります")
        # 列をそろえる: 中央値と四分位範囲（外れたクリップ数本に軸を引っ張られないように）
        center = np.median(D, axis=0)
        q75, q25 = np.percentile(D, [75, 25], axis=0)
        scale = np.maximum((q75 - q25) / 1.349, DESC_SD_FLOOR)
        X = _squash((D - center) / scale)
        X_mean = X.mean(axis=0)
        X = X - X_mean
        _, s, Vt = np.linalg.svd(X, full_matrices=False)
        var = s ** 2 / max(len(X) - 1, 1)
        comps = Vt[:dims]
        # 符号を決める（作り直しても向きが反転しないよう、各主成分で絶対値の一番大きい係数を + にする）
        for k in range(len(comps)):
            if comps[k][np.argmax(np.abs(comps[k]))] < 0:
                comps[k] = -comps[k]
        return cls(stats, center, scale, comps, var[:dims], var.sum(), offset=X_mean, n_clips=len(D))

    @property
    def explained(self):
        """主成分ごとの寄与率（0〜1）"""
        return self.variance / max(self.total_variance, 1e-12)

    def project(self, clips):
        """クリップを軸に当てはめる → (N, dims)"""
        D = descriptors(clips, self.stats)
        return (_squash((D - self.center) / self.scale) - self.offset) @ self.components.T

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
                "total_variance": self.total_variance}

    @classmethod
    def from_dict(cls, d):
        """保存した軸を読む。版が違えば None（作り直す）"""
        if (not isinstance(d, dict) or d.get("tool") != "kinedex_map" or d.get("version") != MAP_VERSION
                or d.get("feature_version") != ms.FEATURE_VERSION):
            return None
        return cls(d["stats"], d["center"], d["scale"], d["components"], d["variance"], d["total_variance"],
                   d.get("offset"), d.get("n_clips", 0))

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
    戻り値: dict(names, xy=(N, 2), axes, refit=作り直したか)"""
    if axes is None and path and not refit:
        axes = MapAxes.load(path)
    clips = index.all()
    made = False
    if axes is None or refit:
        axes = MapAxes.fit(clips, index.stats())
        made = True
        if path:
            axes.save(path)
    return {"names": [c.name for c in clips], "xy": axes.project(clips), "axes": axes, "refit": made}
