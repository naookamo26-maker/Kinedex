# -*- coding: utf-8 -*-
"""
motion_search.py ― 骨格の違うキャラクター（人型・四足・クリーチャー・メカ）をまたいで、アニメーションを検索するツール

FBX を直接読み（Maya は使わない。fbx_reader.py が必要）、骨の動きを「骨格に依存しない特徴量」にしてインデックスを作る。
AI にデータを渡さず、手作りの特徴量と近傍検索・DTW・DP だけで動く。numpy だけで動く。

■ 使い方（コマンドライン。Python 3.8 以降 + numpy）
    # 1) インデックス作成（フォルダ以下の FBX をまとめて処理。2回目以降は変更のあったファイルだけ）
    python motion_search.py build  D:/anims  D:/motion_index
    python motion_search.py info   D:/motion_index
    python motion_search.py skeleton D:/anims/dragon_walk.fbx      # 骨格の自動判定の確認（末端・左右・正面）

    # 2) 似た動きの検索（クエリは FBX かインデックス内のクリップ名。範囲は元ファイルのフレーム番号）
    python motion_search.py similar D:/motion_index D:/query/kick.fbx --start 10 --end 40 --top 20
    python motion_search.py similar D:/motion_index "hero/run_01.fbx" --other-skeletons   # 骨格の違うものだけ

    # 3) 複数ポーズの検索（クエリの中のフレームを順番に。ポーズの間隔は最大 2 秒）
    python motion_search.py poses D:/motion_index D:/query/combo.fbx --at 12 30 55 --max-gap 2.0

    # 4) タグ付け
    python motion_search.py tag auto    D:/motion_index                  # ルールで自動タグ（歩き・走り・ジャンプ…）
    python motion_search.py tag add     D:/motion_index "hero/atk_03.fbx" 20 48 "パンチ"   # 人が付けるタグ
    python motion_search.py tag suggest D:/motion_index                  # 人のタグを近い動きに広げて提案
    python motion_search.py tag find    D:/motion_index パンチ

  Python から:
    import motion_search as ms
    idx = ms.MotionIndex(r"D:/motion_index")
    q = ms.clip_from_fbx(r"D:/query/kick.fbx").slice_frames(10, 40)
    for r in ms.search_similar(idx, q, top=10):
        print(r["clip"], r["start"], r["end"], r["score"])

■ 「似ている」の定義（骨格をまたぐ共通の特徴量）
  骨の名前には頼らず、骨の木の形と位置から次を自動で決める。
  - 末端（エフェクター）: 「小さくまとまった枝」の根元（手首・足首・頭・尾の先など）。指や顔の骨はまとめて1つの末端になる。
  - ハブ: すべての末端への骨の道のりの合計が最小の骨（腰〜胸のあたり。同じ合計の骨が並ぶときは根元に近いほう）。体の中心として使う。
  - 体格 L: ハブから脚の先までの骨の道のりの中央値（脚 = 最初の姿勢で体の下のほうにある末端。脚が無ければ全末端の中央値）。
    速さ・高さはすべて L で割る（体の大きさをそろえる。腕・首・耳の数で物差しが変わらないよう、脚を基準にする）。
  - 左右: 名前（_L/_R など）→ 無ければ「同じ形の枝の組」から推定。左右の組から正面方向を毎フレーム求める。
  - 下の末端（脚）/ 上の末端（腕・頭・尾）: クリップの中での高さで分ける。地面の近くにあるだけの骨（予備の骨・小物・
    裾など）は脚にしない: 名前（NOT_LEG_WORDS）、地面に置かれた骨（root など）から生えている、左右の対が無い、
    関節の無い棒、ほかの脚が動いても動かない、を組み合わせて外す（_screen_legs）。
  - 接地: 足の骨の高さ（クリップの中で一番低いあたり）を引いてから判定する（つま先の骨が無い骨格のため）。
  - その場で足踏みするアニメ（ルートが進まない）は、着いた足が後ろへ流れる速さを「移動」とみなす。
  - IK・コントロール用の骨は名前で外す（DEFAULT_IGNORE）。メッシュやスキンの情報は使わない（骨だけの FBX でよい）。
  毎フレームの特徴量（22 次元）:
    移動（前・横・上の速さ、旋回の速さ）、ハブの高さ、脚の接地の割合・速さ・高さ・広がり・前後位置、
    空中にいるか、上の末端の速さ・高さ・届く距離・前後・左右の偏り、全身の動きの大きさ、
    羽ばたき（上の末端の上下の速さ、一番動く 2 本が同じ向きに上下するか）。
  左右反転したクエリも同時に探す（左手のパンチで右手のパンチも見つかる）。
  同じ骨格どうし（骨の名前の組が同じ）のときは、末端ごとの位置（詳細な特徴）も比べに加える。
  似た動きの検索では、体型で決まる姿勢の次元（ハブの高さ・首や尾の前後・脚の開き）は区間の平均を引いて変化だけを比べる。

■ 検索の仕組み
  似た動き : クエリと同じくらいの長さ（0.7〜1.4 倍）の区間を全クリップから要約ベクトル（前半の平均・後半の平均・ばらつき）で
             総当たりに比べて候補を集め（累積和で高速）、上位を DTW（速さの違いを吸収）で並べ替える。
  複数ポーズ: ポーズごとに全フレームとの距離を出し、「順番どおり・間隔は min〜max 秒」を満たす並びを DP で探す。
  タグ      : ルール（速さ・接地・空中・旋回・高さ）で自動タグを付ける。人が付けたタグは、その区間をクエリにした
             「似た動きの検索」で広げて「提案」として出す（人が確認して採用する）。

■ 前提・制限（v0）
  - FBX の読み込みは fbx_reader.py の制限に従う（バイナリ / ASCII、骨の変換のみ）。
    根元の骨が同じ Null（Blender のアーマチュアなど）の下に複数並ぶときは、まとめて1つの骨格にする。
    短すぎるテイク（MIN_TAKE_SEC 未満）と骨の動かないテイクはインデックスに入れない。
  - 地面は「ワールドの原点の高さ」。クリップの一番低い点が原点から大きく離れていれば、その高さを地面とみなす。
    空中でホバリングするだけのクリップでは、足が「接地」と判定されることがある。
  - 飛ぶ・泳ぐ動き（地面の無い動き）は手がかりが少なく、体型をまたぐと当たりにくい。
  - 左右の組が無い骨格（ヘビ・1本腕のメカなど）は、正面方向をファイルの正面の軸に固定する。
  - 近傍探索は総当たり（numpy）。数万クリップを超えるようなら FAISS などへの置き換えを検討する。
"""
from __future__ import annotations

import argparse
import fnmatch
import glob
import hashlib
import heapq
import json
import math
import os
import re
import sys
import threading
import time

import numpy as np

try:
    from . import fbx_reader            # パッケージ（kinedex）として読むとき
except ImportError:
    try:
        import fbx_reader
    except ImportError:  # 同じフォルダに置いて、スクリプトとして使うとき
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import fbx_reader

INDEX_VERSION = 2          # 2: 特徴量を features.npz の 1 ファイルにまとめる（1: clips/*.npz も読める）
FEATURE_VERSION = 6          # 6: 地面の近くにあるだけの骨（予備の骨など）を脚にしない
                             # 5: 腕の左右（左右で違う骨が末端になるとき）、地面に垂れる尾を脚にしない、末端までの道のり（reach）
                             # 4: ハブの選び方（道のりの合計が同じ骨は根元に近いほう）、脚の長さ（leg_chain）、名前の左右
SAMPLE_FPS = 30.0
PREVIEW_TOL = 0.02         # プレビューの骨の位置を間引くときの許す誤差（×L）。速い動きほどキーが多く残る
BUILD_SAVE_SEC = 30.0
COARSE_STRIDE = 4          # 似た動きの検索で、先に粗く見るときの窓の間隔（細かく見るときの何倍か）
COARSE_KEEP = 800          # 粗く見たあと細かく見るクリップの数（の最小）…
COARSE_KEEP_PER_CAND = 8   # …と、2 段目の候補の数に対する倍率
DEFAULT_IGNORE = ("*twist*", "*roll*", "*helper*", "*corrective*", "*_cor_*", "*adjust*", "*_end_site*",
                  # IK・コントロール用の骨（スキンには使われない。メッシュの無い骨だけの FBX でも名前で外す）
                  "ik_*", "ik-*", "ik.*", "*_ik", "*_ik_*", "*-ik", "*-ik-*", "*.ik",
                  "*ctrl*", "*_ctl", "*_ctl_*", "*control*", "*target*", "*pole*")
MIN_TAKE_SEC = 0.1         # これより短いテイク（ポーズだけのテイクなど）はインデックスに入れない
EFFECTOR_EXTENT = 0.25     # 骨格の大きさに対する、末端とみなす「まとまった枝」の広がり
CONTACT_HEIGHT = 0.08      # 地面からこの高さ（×L）以内で…
CONTACT_SPEED = 0.8        # …速さがこれ（×L/秒）未満なら接地
SIDE_SWAPS = [("_L", "_R"), ("_l", "_r"), ("L_", "R_"), ("l_", "r_"), ("Left", "Right"), ("left", "right"),
              ("_lf", "_rt"), (".L", ".R"), (".l", ".r")]

FEATURE_NAMES = [
    "移動_前", "移動_横", "移動_上", "旋回", "ハブの高さ",
    "脚_接地の割合", "脚_平均の速さ", "脚_最大の速さ", "脚_高さ", "脚_広がり",
    "上_平均の速さ", "上_最大の速さ", "上_平均の高さ", "上_最大の高さ", "上_届く距離",
    "全身の動き", "空中", "上_前後", "上_左右の偏り", "脚_前後",
    "上_上下の速さ", "左右そろった上下",
]
NF = len(FEATURE_NAMES)
MIRROR_SIGN = np.ones(NF)
MIRROR_SIGN[[1, 3, 18]] = -1.0
VELOCITY_DIMS = [0, 1, 2, 3, 6, 7, 10, 11, 15, 20, 21]
FEATURE_GROUPS = {          # 重みを部位ごとに変えるときのまとまり
    "移動": [0, 1, 2, 3],
    "高さ・姿勢": [4, 8, 12, 13, 14, 17, 18, 19, 9],
    "接地": [5, 16],
    "手足の速さ": [6, 7, 10, 11, 15],
    "羽ばたき": [20, 21],
}
SD_FLOOR = 0.05
SD_FLOOR_DIMS = {20: 0.5, 21: 0.5}   # 羽ばたきの次元は、小さな違い（腕の小さな上下）で差が付きすぎないようにする
# 体型で決まる姿勢の次元（ハブの高さ、首・尾の前後の付き方、脚の開き方・前後の位置）。似た動きの検索では
# クリップ（区間）の平均を引いて「変化」だけを比べる（体型の違いではなく、動きの違いを見る）。
# 同じ骨格どうしの姿勢の違いは、末端ごとの位置（詳細な特徴）で比べる
POSTURE_DIMS = [4, 9, 17, 19]
# 似た動きの検索で比べない、上の末端の位置の次元（高さ・届く距離・前後）。左右の偏りは左右反転の判定に要るので残す
UPPER_POSITION_DIMS = [12, 13, 14, 17]

_log_sink = None
_progress_sink = None          # 進み具合を受け取る関数 f(済んだ数, 全体の数)（ビューアの裏の処理のプログレスバー）


def _log(msg):
    if _log_sink is not None:
        _log_sink.append(msg)
    print("[motion_search] " + msg)


def _progress(i, n):
    if _progress_sink is not None:
        try:
            _progress_sink(int(i), int(n))
        except Exception:  # 進み具合の表示の失敗で処理を止めない
            pass


def _unit(v):
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return np.where(n > 1e-12, v / np.maximum(n, 1e-12), 0.0)


# =============================================================================
#  名前の左右（あれば使う。無くても動く）
# =============================================================================
_LEFT_TOKENS = {"l", "lf", "lft", "left"}
_RIGHT_TOKENS = {"r", "rt", "rgt", "right"}


def side_of_name(name):
    tokens = [t for t in re.split(r"[_\.\-:\s\d]+", name) if t]
    low = name.lower()
    tl = {t.lower() for t in tokens}
    if tl & _LEFT_TOKENS or "left" in low:
        return "L"
    if tl & _RIGHT_TOKENS or "right" in low:
        return "R"
    if re.match(r"^L[A-Z]", name) or re.search(r"[a-z]L$", name):
        return "L"
    if re.match(r"^R[A-Z]", name) or re.search(r"[a-z]R$", name):
        return "R"
    return None


def _swap_name(name):
    # 「Left」「left」を先に見る（char_LeftHand の「_L」を先に見ると char_ReftHand になる）
    for a, b in (("Left", "Right"), ("left", "right")):
        if a in name:
            return name.replace(a, b)
    for a, b in SIDE_SWAPS:
        if a in name:
            return name.replace(a, b)
    if name.startswith("Left"):
        return "Right" + name[4:]
    if re.match(r"^L[A-Z]", name):
        return "R" + name[1:]
    if re.search(r"[a-z]L$", name):
        return name[:-1] + "R"
    return None


def _drop_center_legs(legs, side):
    """左右の組になった脚が 2 本以上あり、真ん中の末端が 1 本だけなら、それ（地面に垂れる尾など）は脚に数えない。
    真ん中が 2 本以上なら、左右の組が見つからなかった脚かもしれないので残す"""
    mid = [e for e in legs if side.get(e, "C") == "C"]
    if len(mid) == 1 and len(legs) - 1 >= 2:
        return [e for e in legs if e not in mid]
    return legs


# 脚らしさの確かめ（地面の近くにあるだけの骨を脚にしない）
# 名前のこの語（骨の名前を _ . - 空白・数字・大文字の境目で切った語）が、末端から体につながるまでの骨にあれば脚にしない
NOT_LEG_WORDS = {"dummy", "aux", "spare", "prop", "props", "weapon", "wpn", "attach", "attachment", "socket", "slot",
                 "null", "locator", "footstep", "footsteps", "cam", "camera", "fx", "effect", "sword", "shield",
                 "gun", "bag", "cape", "cloak", "skirt", "robe", "coat", "cloth", "dress", "hair", "tail", "rope",
                 "chain", "belt", "sash", "ribbon", "string"}
# 名前のこの語が末端の骨か、体につながるまでの骨にあれば脚らしい（弱い疑いを打ち消す）
LEG_WORDS = {"leg", "legs", "foot", "feet", "toe", "toes", "ankle", "knee", "thigh", "calf", "shin", "heel",
             "paw", "hoof", "hooves", "upleg", "uplegs"}
LEG_GROUNDED = 0.15        # 体とつながる骨がこの高さ（×ハブの高さ）より低いなら、地面に置かれた骨の子（root の子など）
LEG_ACTIVE = 0.15          # 体とつながる骨から見た先の動きの幅（×L）。これ以上なら「動く」
LEG_SEG_MIN = 0.04         # 骨の数を数えるときの、骨の長さの下限（×骨格の大きさ。付け根のずれ・末端の骨は数えない）


def _name_words(name):
    """骨の名前 → 小文字の語の集まり（mixamorig:LeftToeBase → mixamorig, left, toe, base）"""
    out = set()
    for t in re.split(r"[_\.\-:\s\d|]+", name):
        for w in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+", t):
            out.add(w.lower())
        if t:
            out.add(t.lower())
    return out


def _screen_legs(body, cands, grounded=(), active=None):
    """脚の候補（地面の近くにある末端）から、脚らしくないものを外す。戻り値: (残す候補, {外した末端: 理由})。
    強い疑い（1 つで外す）: 名前（NOT_LEG_WORDS）、地面に置かれた骨（root など）から生えている（grounded）。
    弱い疑い（2 つで外す）: 左右の対が無い（対になった候補が 2 本以上あるとき）、
      体から地面まで関節の無い棒（骨 2 本以下で 1 本が 7 割以上。ほかの候補 2 本以上が 3 本以上の骨の鎖のとき。
      これは 2 つ分に数える）、
      動かない（active。ほかの候補が動くクリップで、体につながる骨から見てほとんど動かない）。
    脚らしい名前（LEG_WORDS）なら弱い疑いは数えない。全部外れるなら、名前で外したもの以外を残す。"""
    cands = list(cands)
    if len(cands) < 2:
        return cands, {}
    strong = {}
    for e in cands:
        w = body.not_leg_word.get(e)
        if w:
            strong[e] = "名前（%s）" % w
        elif e in grounded:
            strong[e] = "地面に置かれた骨から生えている"
    rest = [e for e in cands if e not in strong]
    partner = {}
    for a, b in body.pairs:
        partner[a], partner[b] = b, a
    paired = [e for e in rest if partner.get(e) in rest]
    chain_ok = [e for e in rest if body.leg_segments.get(e, 0) >= 3]
    moving = [e for e in rest if active is not None and active.get(e)]
    weak = {}
    for e in rest:
        if body.leg_word.get(e):
            continue
        why = []
        if e not in paired and len(paired) >= 2:
            why.append("左右の対が無い")
        if body.leg_stick.get(e) and len([o for o in chain_ok if o != e]) >= 2:
            # ほかの脚が関節のある鎖なのに、体から地面まで関節の無い棒: これだけで外す（2 つ分に数える）
            why += ["体から地面まで骨 %d 本の棒（ほかの脚は 3 本以上）" % body.leg_segments.get(e, 0)] * 2
        if active is not None and not active.get(e) and any(o != e for o in moving):
            why.append("ほかの脚が動いても動かない")
        if len(why) >= 2:
            weak[e] = "・".join(dict.fromkeys(why))
    drop = dict(strong, **weak)
    keep = [e for e in cands if e not in drop]
    if not keep:                       # 全部外れる（骨がみな root の下に並ぶ骨格など）なら、名前で外したもの以外を残す
        keep = [e for e in cands if not body.not_leg_word.get(e)] or cands
        drop = {e: r for e, r in drop.items() if e not in keep}
    return keep, drop


# =============================================================================
#  骨格の自動解析（Maya・名前に非依存）
# =============================================================================
class Body(object):
    """骨の木と1つのポーズから、末端・ハブ・体格・左右の組を決める。
    parent_of: {名前: 親 or None}   P0: {名前: ワールド位置}"""

    def __init__(self, parent_of, P0, up=(0, 1, 0), fwd_default=(0, 0, 1), ignore=DEFAULT_IGNORE,
                 extent=EFFECTOR_EXTENT, include=()):
        # include: 使う骨の名前のパターン（空ならすべて）。合うものだけを残し、そこから ignore に合うものを外す。
        # 外した骨の子は、残った一番近い祖先につなぐ
        ign = [p.lower() for p in (ignore or ())]
        inc = [p.lower() for p in (include or ())]
        names = list(parent_of)
        keep = [n for n in names if (not inc or any(fnmatch.fnmatchcase(n.lower(), p) for p in inc))
                and not any(fnmatch.fnmatchcase(n.lower(), p) for p in ign)]
        if not keep:
            raise ValueError("使う骨がありません（対象にする骨・除外する骨の指定を確かめてください）")
        ks = set(keep)
        par = {}
        for n in keep:
            q = parent_of.get(n)
            while q is not None and q not in ks:
                q = parent_of.get(q)
            par[n] = q
        children = {k: [] for k in keep}
        for k in keep:
            if par[k] is not None:
                children[par[k]].append(k)
        # 一番大きな木だけを使う
        roots = [k for k in keep if par[k] is None]

        def subtree(r):
            out, st = [], [r]
            while st:
                x = st.pop()
                out.append(x)
                st.extend(children[x])
            return out

        trees = [subtree(r) for r in roots]
        tree = max(trees, key=len)
        self.ignored = sorted(set(names) - set(tree))
        depth = {}
        for k in sorted(tree, key=lambda k: self._depth(k, par)):
            depth[k] = 0 if par[k] is None else depth[par[k]] + 1
        self.keys = sorted(tree, key=lambda k: (depth[k], k))
        self.idx = {k: i for i, k in enumerate(self.keys)}
        self.parent = {k: par[k] for k in self.keys}
        self.children = {k: sorted(children[k]) for k in self.keys}
        self.up = _unit(np.asarray(up, dtype=float))
        f = np.asarray(fwd_default, dtype=float)
        self.fwd_default = _unit(f - self.up * np.dot(f, self.up))
        P = {k: np.asarray(P0[k], dtype=float) for k in self.keys}

        # 根元からの骨の道のり・子孫・広がり
        self.cum = {}
        for k in self.keys:
            p = self.parent[k]
            self.cum[k] = 0.0 if p is None else self.cum[p] + float(np.linalg.norm(P[k] - P[p]))
        desc = {}
        for k in reversed(self.keys):
            desc[k] = [k] + [d for c in self.children[k] for d in desc[c]]
        self.desc = desc
        self.anc = {}
        for k in self.keys:
            a, q = [], k
            while q is not None:
                a.append(q)
                q = self.parent[q]
            self.anc[k] = a
        # 大きさ = 末端の骨どうしの一番長い道のりの半分（地面にある root などの影響を受けない）
        leaves = [k for k in self.keys if not self.children[k]] or [self.keys[0]]
        far = max(leaves, key=lambda k: self.pathdist(leaves[0], k))
        self.size = max(max(self.pathdist(far, k) for k in leaves) * 0.5, 1e-6)
        ext = {k: max(float(np.linalg.norm(P[d] - P[k])) for d in desc[k]) for k in self.keys}

        eps = extent * self.size
        cands = [k for k in self.keys if ext[k] <= eps and (self.parent[k] is None or ext[self.parent[k]] > eps)]
        if not cands or (len(cands) == 1 and self.parent[cands[0]] is None):
            cands = [k for k in self.keys if not self.children[k]]
        # 太い枝から生えた小さな骨（小物・補助の骨など）は末端にしない:
        # 他の末端と分かれる骨から、まとまりの一番遠い骨までの道のりが短いもの
        cset = set(cands)

        def reach(e):
            a = self.parent[e]
            while a is not None and not any(d in cset and d != e for d in desc[a]):
                a = self.parent[a]
            if a is None:
                return self.size
            return max(self.cum[m] - self.cum[a] for m in desc[e])

        eff = [e for e in cands if reach(e) >= 0.15 * self.size]
        self.effectors = eff or cands
        self.hub, self.L = self._hub(self.effectors)
        self.members = {e: desc[e] for e in self.effectors}
        self.member_idx = [np.array([self.idx[m] for m in desc[e]]) for e in self.effectors]
        self.eff_idx = np.array([self.idx[e] for e in self.effectors])
        self._find_pairs(P)
        # 体格 L: 脚（最初の姿勢で体の下のほうにある末端）があれば、ハブから脚の先までの道のりの中央値。
        # 腕・首・耳などの数で物差しが変わらないようにする（人と四足で同じ物差しになる）。脚が無ければ、全末端の中央値のまま。
        self.L_all = self.L
        self._leg_shape(P)
        self.rest_legs = self._rest_legs(P)
        if self.rest_legs:
            self.L = max(float(np.median([self.pathdist(self.hub, e) for e in self.rest_legs])), 1e-6)
        else:
            # 脚が無い骨格（飛ぶ・泳ぐ・這う）: 小さな末端（顔の骨など）が多いと中央値が小さくなりすぎるので、
            # 骨格の大きさ（末端どうしの一番長い道のりの半分）の半分を下限にする（長い翼・尾の骨格のため）
            self.L = max(self.L, 0.5 * self.size)

    def _rest_legs(self, P):
        """最初の姿勢で、ハブより十分下（地面から、ハブの高さの 35% 以内）に先がある末端。"""
        u = self.up
        h = {k: float(np.dot(P[k], u)) for k in self.keys}
        low = {e: min(h[m] for m in self.members[e]) for e in self.effectors}
        h0 = min(low.values())
        span = h[self.hub] - h0
        if span < 0.3 * self.L_all:          # ハブが地面の近く（ヘビ・平たい体など）なら脚は無いとみなす
            return []
        legs = [e for e in self.effectors if low[e] - h0 < 0.35 * span]
        grounded = {e for e in legs if self.leg_attach.get(e) is not None
                    and h[self.leg_attach[e]] - h0 < LEG_GROUNDED * span}
        legs, self.rest_not_legs = _screen_legs(self, legs, grounded)
        return _drop_center_legs(legs, self.side)

    def _leg_shape(self, P):
        """末端ごとに、体とつながる骨（ほかの末端と分かれる骨）・そこから末端の一番低い骨までの骨の数・名前の手がかり。"""
        u = self.up
        effs = set(self.effectors)
        self.leg_attach, self.leg_low, self.leg_segments, self.leg_stick = {}, {}, {}, {}
        self.not_leg_word, self.leg_word = {}, {}
        self.rest_not_legs = {}
        for e in self.effectors:
            a = self.parent[e]
            while a is not None and not any(d in effs and d != e for d in self.desc[a]):
                a = self.parent[a]
            self.leg_attach[e] = a
            stem, q = [], e
            while q is not None and q != a:
                stem.append(q)
                q = self.parent[q]
            low = min(self.members[e], key=lambda m: float(np.dot(P[m], u)))
            self.leg_low[e] = low
            segs, q = [], low
            while q is not None and q != a and self.parent[q] is not None:
                segs.append(self.cum[q] - self.cum[self.parent[q]])
                q = self.parent[q]
            n = sum(1 for x in segs if x > LEG_SEG_MIN * self.size)
            self.leg_segments[e] = n
            # 関節の無い棒: 骨が 2 本以下で、1 本が全体の 7 割以上（棒の先の短い骨だけを足したもの）
            self.leg_stick[e] = bool(segs) and n <= 2 and max(segs) >= 0.7 * sum(segs)
            neg = sorted(set().union(*[_name_words(k) for k in stem]) & NOT_LEG_WORDS)
            self.not_leg_word[e] = neg[0] if neg else None
            self.leg_word[e] = bool(set().union(*[_name_words(k) for k in stem + self.members[e]]) & LEG_WORDS)

    @staticmethod
    def _depth(k, par):
        d, q = 0, par.get(k)
        while q is not None:
            d += 1
            q = par.get(q)
        return d

    def lca(self, a, b):
        sa = set(self.anc[a])
        for q in self.anc[b]:
            if q in sa:
                return q
        return None

    def pathdist(self, a, b):
        c = self.lca(a, b)
        if c is None:
            return float("inf")
        return self.cum[a] + self.cum[b] - 2.0 * self.cum[c]

    def _hub(self, effs):
        inside = set(m for e in effs for m in self.desc[e])
        cand = [k for k in self.keys if k not in inside] or [self.keys[0]]
        # 道のりの合計が同じ骨（脚 2 本・腕 2 本だけの骨格では、背骨の上の骨がみな同じ）が並ぶときは、根元に近い骨にする。
        # 位置の丸めの差で選ばれる骨が変わらないよう、少しの差は同じとみなす
        tot = {k: sum(self.pathdist(k, e) for e in effs) for k in cand}
        m = min(tot.values())
        best = min((k for k in cand if tot[k] <= m + 1e-4 * self.size), key=lambda k: (len(self.anc[k]), k))
        L = float(np.median([self.pathdist(best, e) for e in effs])) if effs else self.size
        return best, max(L, 1e-6)

    def _branch(self, top, e):
        """top から e までの骨の長さの並び。"""
        path = []
        q = e
        while q is not None and q != top:
            path.append(self.cum[q] - self.cum[self.parent[q]])
            q = self.parent[q]
        return path[::-1]

    def _find_pairs(self, P):
        """左右の組（左, 右）。名前 → 骨の木の形の順に探す。"""
        effs = list(self.effectors)
        pairs, used = [], set()
        named = False
        for e in effs:
            if side_of_name(e) == "L":
                o = _swap_name(e)
                if o in self.members and o not in used and e not in used and side_of_name(o) == "R":
                    pairs.append((e, o))
                    used |= {e, o}
                    named = True
        # 最初の姿勢で左右の腕の曲がり方が違うと、末端が「左は上腕・右は前腕」のように左右で違う骨になる。
        # 名前を入れ替えた骨が、反対側の末端の祖先か子孫なら組にする
        for e in effs:
            if e in used or side_of_name(e) != "L":
                continue
            o = _swap_name(e)
            if o is None or o not in self.idx:
                continue
            cand = [x for x in effs if x not in used and x != e and side_of_name(x) == "R"
                    and (o in self.anc[x] or x in self.anc[o])]
            if len(cand) == 1:
                pairs.append((e, cand[0]))
                used |= {e, cand[0]}
                named = True
        # 骨の木の形: 共通の祖先から同じ数・同じ長さの骨でつながり、高さが近く、横に離れている組
        u = self.up
        topo = []
        rest = [e for e in effs if e not in used]
        for i, a in enumerate(rest):
            for b in rest[i + 1:]:
                c = self.lca(a, b)
                if c is None:
                    continue
                ba, bb = self._branch(c, a), self._branch(c, b)
                if len(ba) != len(bb) or not ba:
                    continue
                la, lb = np.array(ba), np.array(bb)
                if np.any(np.abs(la - lb) > 0.15 * np.maximum(np.maximum(la, lb), 0.02 * self.L)):
                    continue
                d = P[a] - P[b]
                dh = abs(float(np.dot(d, u)))
                lat = float(np.linalg.norm(d - u * np.dot(d, u)))
                if dh > 0.25 * self.L or lat < 0.05 * self.L:
                    continue
                topo.append((float(np.abs(la - lb).sum()) / self.L + dh / self.L, a, b))
        topo.sort()
        tp = []
        for _, a, b in topo:
            if a in used or b in used:
                continue
            tp.append((a, b))
            used |= {a, b}
        # 向きをそろえる（名前の組が基準。無ければ最初の組を基準に、正面が既定の正面に近くなるよう選ぶ）
        def lat_of(a, b):
            d = P[a] - P[b]
            return d - u * np.dot(d, u)

        ref = sum((lat_of(a, b) for a, b in pairs), np.zeros(3)) if pairs else None
        out = list(pairs)
        for a, b in tp:
            if ref is None:
                ref = lat_of(a, b)
                if np.dot(np.cross(ref, u), self.fwd_default) < 0:
                    ref = -ref
            out.append((a, b) if np.dot(lat_of(a, b), ref) >= 0 else (b, a))
        self.pairs = out
        self.named_sides = named
        # 正面の計算に使う骨の組: 左右の枝が分かれたすぐ下で、横に十分離れている骨（脚の先は歩くと前後にずれるので使わない）
        self.lat_pairs = []
        for a, b in out:
            c = self.lca(a, b)
            pa = self.anc[a][:self.anc[a].index(c)][::-1] if c in self.anc[a] else [a]
            pb = self.anc[b][:self.anc[b].index(c)][::-1] if c in self.anc[b] else [b]
            pick = (a, b)
            for x, y in zip(pa, pb):
                d = P[x] - P[y]
                if np.linalg.norm(d - u * np.dot(d, u)) > 0.05 * self.L:
                    pick = (x, y)
                    break
            self.lat_pairs.append(pick)
        self.side = {e: "C" for e in effs}
        for a, b in out:
            self.side[a], self.side[b] = "L", "R"
        pos = {e: i for i, e in enumerate(effs)}
        perm = list(range(len(effs)))
        for a, b in out:
            perm[pos[a]], perm[pos[b]] = pos[b], pos[a]
        self.mirror_perm = np.array(perm)

    def signature(self):
        return hashlib.sha1(",".join(sorted(self.keys)).encode("utf-8")).hexdigest()[:12]

    def forward_series(self, P):
        """毎フレームの正面方向 (T, 3)。P: (T, J, 3)"""
        u = self.up
        T = len(P)
        if not self.pairs:
            return np.tile(self.fwd_default, (T, 1))
        ia = [self.idx[a] for a, _ in self.lat_pairs]
        ib = [self.idx[b] for _, b in self.lat_pairs]
        lat = (P[:, ia] - P[:, ib]).sum(axis=1)
        lat = lat - np.outer(lat @ u, u)
        f = np.cross(lat, u)
        n = np.linalg.norm(f, axis=1)
        ok = n > 1e-4 * self.L
        f = np.where(ok[:, None], f / np.maximum(n, 1e-12)[:, None], 0.0)
        if not ok.any():
            return np.tile(self.fwd_default, (T, 1))
        last = f[np.argmax(ok)]
        for t in range(T):
            if ok[t]:
                last = f[t]
            else:
                f[t] = last
        k = 5                                  # 軽くならす
        if T > k:
            pad = np.concatenate([np.repeat(f[:1], k // 2, 0), f, np.repeat(f[-1:], k // 2, 0)])
            c = np.cumsum(np.vstack([np.zeros((1, 3)), pad]), axis=0)
            f = (c[k:] - c[:-k]) / k
        f = f - np.outer(f @ u, u)
        return _unit(f)

    def describe(self, P0=None):
        lines = ["骨 %d 本（除外 %d）/ 大きさ %.3g / 体格 L %.3g / ハブ: %s"
                 % (len(self.keys), len(self.ignored), self.size, self.L, self.hub)]
        lines.append("末端 %d 個:" % len(self.effectors))
        for e in self.effectors:
            lines.append("  %-30s %s  骨 %d 本をまとめる / ハブからの道のり %.2f L"
                         % (e, self.side[e], len(self.members[e]), self.pathdist(self.hub, e) / self.L))
        if self.rest_not_legs:
            lines.append("脚にしなかった末端: " + ", ".join("%s（%s）" % kv for kv in self.rest_not_legs.items()))
        lines.append("左右の組: " + (", ".join("%s / %s" % p for p in self.pairs) or "なし（正面はファイルの軸に固定）")
                     + ("（名前から）" if self.named_sides else ""))
        return "\n".join(lines)


# =============================================================================
#  特徴量
# =============================================================================
def _median_filter_bool(x, k=3):
    if len(x) < k:
        return x
    pad = np.concatenate([x[:1].repeat(k // 2, 0), x, x[-1:].repeat(k // 2, 0)]).astype(int)
    s = sum(pad[i:i + len(x)] for i in range(k))
    return s * 2 > k


def _leg_motion(body, P, h, g, hub_h, fwd, left, cands):
    """脚の候補の、クリップの中での確かめ: (地面に置かれた骨から生えている候補, {候補: 動くか})。
    地面に置かれた骨: ハブが高いフレームで、体とつながる骨の高さの中央値がハブの高さの LEG_GROUNDED 倍より低い。
    動くか: 体とつながる骨から見た先の位置（体の向きが基準）の幅が LEG_ACTIVE×L 以上。"""
    L = body.L
    up_fr = hub_h > 0.4 * L
    grounded, active = set(), {}
    u = body.up
    for e in cands:
        a = body.leg_attach.get(e)
        if a is None:
            active[e] = True
            continue
        ia, il = body.idx[a], body.idx[body.leg_low[e]]
        if up_fr.any() and np.median(h[up_fr, ia] - g) < LEG_GROUNDED * np.median(hub_h[up_fr]):
            grounded.add(e)
        d = P[:, il] - P[:, ia]
        rel = np.stack([np.einsum("ti,ti->t", d, fwd), d @ u, np.einsum("ti,ti->t", d, left)], axis=1)
        span = np.percentile(rel, 95, axis=0) - np.percentile(rel, 5, axis=0)
        active[e] = bool(span.max() > LEG_ACTIVE * L)
    return grounded, active


def compute_features(body, P, fps, ground="auto"):
    """P: (T, J, 3) を body.keys の順に並べたワールド位置。
    戻り値: dict(F=(T,NF), detail=(T,3E), contacts=(T,E), lower=(E,), leg_len, ground)"""
    P = np.asarray(P, dtype=float)
    T = len(P)
    u = body.up
    L = body.L
    ih = body.idx[body.hub]
    hub = P[:, ih]
    h = P @ u
    E = len(body.effectors)
    low = np.stack([h[:, m].min(axis=1) for m in body.member_idx], axis=1)
    lowest = h.min(axis=1)
    if ground == "auto":
        g0 = float(np.percentile(lowest, 2))
        g = 0.0 if abs(g0) < 0.25 * L else g0
    else:
        g = float(ground)
    vel = np.gradient(P, axis=0) * fps if T > 1 else np.zeros_like(P)
    hv = vel[:, ih]
    fwd = body.forward_series(P)
    left = np.cross(u, fwd)
    e1 = body.fwd_default
    e2 = np.cross(u, e1)
    yaw = np.unwrap(np.arctan2(fwd @ e2, fwd @ e1))
    yaw_rate = np.gradient(yaw) * fps if T > 1 else np.zeros(T)

    hub_h = h[:, ih] - g
    med_hub = float(np.median(hub_h))
    # 脚（下の末端）= クリップの 20% 以上で地面の近くにある末端。垂れ下がった腕は地面に着かないので「上」になる。
    # 四つん這い・這う動きで手が地面に着くなら、そのクリップでは手も「脚」として扱う。
    # 最初の姿勢で脚とみなした末端は、足首だけの骨格（つま先の骨が無い）でも拾えるよう、しきい値を広げる。
    lh = low - g                                   # 末端の先の、地面からの高さ
    rest_legs = set(getattr(body, "rest_legs", ()))
    thr = np.array([0.3 if e in rest_legs else 0.15 for e in body.effectors]) * L
    near = (lh < thr).mean(axis=0)
    lower = near >= 0.2
    if not lower.any() and med_hub > 0.2 * L:
        lower = np.median(lh, axis=0) < 0.25 * med_hub
    cands = [e for e, m in zip(body.effectors, lower) if m]
    not_legs = {}
    if len(cands) >= 2 and hasattr(body, "leg_attach"):
        cands, not_legs = _screen_legs(body, cands, *_leg_motion(body, P, h, g, hub_h, fwd, left, cands))
    keep = set(_drop_center_legs(cands, body.side))
    lower = np.array([e in keep for e in body.effectors], dtype=bool)
    # 足の骨の高さを引く（つま先の骨が無い骨格では、足首が地面から浮いたまま接地する）。
    # 動きから見積もるので、短すぎる区間（人形のポーズなど）では見積もらない。
    long_enough = T >= max(6, int(round(0.5 * fps)))
    if lower.any() and long_enough:
        sole = np.zeros(E)
        sole[lower] = np.clip(np.percentile(lh[:, lower], 5, axis=0), 0.0, 0.25 * L)
        lh = lh - sole
    ve = vel[:, body.eff_idx]
    # 地面の流れ: その場で足踏みするアニメ（ルートが進まない）では、着いている足が一定の速さで後ろへ流れる。
    # ハブがほとんど進まないクリップに限り、脚がそれぞれ一番低いあたりにあるフレームの水平の速さ（中央値）を
    # 地面の流れとみなし、移動と脚の速さから引く。ルートが進むアニメでは引かない。
    flow = np.zeros(3)
    hh = hv - np.outer(hv @ u, u)
    if lower.any() and long_enough and np.linalg.norm(hh.mean(axis=0)) < 0.15 * L:
        fvs = []
        for e in np.where(lower)[0]:
            on = lh[:, e] <= np.percentile(lh[:, e], 20) + 0.02 * L
            fv = ve[on, e]
            fvs.append(fv - np.outer(fv @ u, u))
        f = np.median(np.concatenate(fvs), axis=0)
        if np.linalg.norm(f) > 0.1 * L:
            flow = f
    hv_g = hv - flow                               # 地面に対するハブの速さ
    wspeed = np.linalg.norm(ve - flow, axis=2)
    rspeed = np.linalg.norm(ve - hv[:, None], axis=2)
    # その場のアニメの着いた足は、流れの速さが一定でないことが多いので、速いほど許す幅を広げる
    tol = max(CONTACT_SPEED * L, 0.35 * float(np.linalg.norm(flow)))
    contacts = (lh < CONTACT_HEIGHT * L) & (wspeed < tol)
    for e in range(E):
        contacts[:, e] = _median_filter_bool(contacts[:, e])
    rel = P[:, body.eff_idx] - hub[:, None]
    fx = np.einsum("tei,ti->te", rel, fwd)
    ly = np.einsum("tei,ti->te", rel, left)
    uz = rel @ u
    lower_list = [e for e, m in zip(body.effectors, lower) if m]
    leg_len = float(np.median([body.pathdist(body.hub, e) for e in lower_list])) if lower_list else L

    F = np.zeros((T, NF))
    F[:, 0] = np.einsum("ti,ti->t", hv_g, fwd) / L
    F[:, 1] = np.einsum("ti,ti->t", hv_g, left) / L
    F[:, 2] = (hv @ u) / L
    F[:, 3] = yaw_rate
    F[:, 4] = hub_h / L
    lm, um = lower, ~lower
    if lm.any():
        F[:, 5] = contacts[:, lm].mean(axis=1)
        F[:, 6] = wspeed[:, lm].mean(axis=1) / L
        F[:, 7] = wspeed[:, lm].max(axis=1) / L
        F[:, 8] = lh[:, lm].mean(axis=1) / L
        F[:, 9] = np.hypot(fx[:, lm], ly[:, lm]).mean(axis=1) / L
        F[:, 16] = (contacts[:, lm].sum(axis=1) == 0).astype(float)
        F[:, 19] = fx[:, lm].mean(axis=1) / L
    if um.any():
        F[:, 10] = rspeed[:, um].mean(axis=1) / L
        F[:, 11] = rspeed[:, um].max(axis=1) / L
        F[:, 12] = uz[:, um].mean(axis=1) / L
        F[:, 13] = uz[:, um].max(axis=1) / L
        F[:, 14] = np.linalg.norm(rel[:, um], axis=2).mean(axis=1) / L
        F[:, 17] = fx[:, um].mean(axis=1) / L
        F[:, 18] = ly[:, um].mean(axis=1) / L
    F[:, 15] = np.linalg.norm(vel - hv[:, None], axis=2).mean(axis=1) / L
    # 羽ばたき: 上の末端（翼・腕・ひれ）の、ハブに対する上下の速さ。末端のまとまり全体（翼なら先まで）の平均の高さで見る。
    # 「左右そろった上下」: 一番よく上下する上の末端 2 つが、同時に同じ向きへ動くほど大きい（羽ばたきは大きな +、
    # 片手のパンチは 0 に近い）。左右の組の判定に頼らない（翼の骨の作りが左右で違うリグもある）。
    # 体の大きさ・羽ばたきの速さで桁が大きく変わるので、log で縮める。
    if um.any() and T > 1:
        zc = np.stack([h[:, m].mean(axis=1) for m in body.member_idx], axis=1) - h[:, ih][:, None]
        vz = np.gradient(zc, axis=0) * fps / L
        F[:, 20] = np.log1p(np.abs(vz[:, um]).mean(axis=1))
        ui = np.where(um)[0]
        if len(ui) >= 2:
            a, b = ui[np.argsort(-np.abs(vz[:, ui]).mean(axis=0))[:2]]
            pr = vz[:, a] * vz[:, b]
            F[:, 21] = np.sign(pr) * np.log1p(np.sqrt(np.abs(pr)))
    F = np.clip(F, -30.0, 30.0)
    detail = np.stack([fx, uz, ly], axis=2).reshape(T, 3 * E) / L
    return {"F": F.astype(np.float32), "detail": detail.astype(np.float32), "contacts": contacts,
            "lower": lower, "leg_len": leg_len, "ground": g, "not_legs": not_legs}


def mirror_features(F):
    return F * MIRROR_SIGN.astype(F.dtype)


def mirror_detail(D, perm):
    E = len(perm)
    if E == 0 or D.shape[-1] == 0:
        return D
    X = D.reshape(D.shape[:-1] + (E, 3))[..., perm, :].copy()
    X[..., 2] *= -1.0
    return X.reshape(D.shape)


# =============================================================================
#  クリップ
# =============================================================================
class Clip(object):
    """1つのアニメーション（1ファイルの1テイク）の特徴量。"""

    def __init__(self, name, meta, F, detail, contacts, src_frames, pelvis=None):
        self.name = name
        self.meta = meta
        self.F = np.asarray(F, dtype=np.float32)
        self.detail = np.asarray(detail, dtype=np.float32)
        self.contacts = np.asarray(contacts, dtype=bool)
        self.src_frames = np.asarray(src_frames, dtype=float)
        # 骨盤（脚の分かれる骨）の位置 (T, 3)。detail と同じ座標（ハブから、体の向きが基準、×L）。古いクリップは None
        self.pelvis = None if pelvis is None else np.asarray(pelvis, dtype=np.float32)

    def __len__(self):
        return len(self.F)

    @property
    def signature(self):
        return self.meta.get("signature")

    @property
    def mirror_perm(self):
        return np.asarray(self.meta.get("mirror_perm", []), dtype=int)

    def frame_to_index(self, frame):
        """元ファイルのフレーム番号 → サンプル番号"""
        return int(np.clip(np.searchsorted(self.src_frames, float(frame) - 1e-6), 0, len(self) - 1))

    def slice(self, a, b):
        a, b = max(0, int(a)), min(len(self), int(b))
        if b - a < 2:
            raise ValueError("範囲が短すぎます")
        meta = dict(self.meta)
        meta["slice"] = [a, b]
        return Clip(self.name, meta, self.F[a:b], self.detail[a:b], self.contacts[a:b], self.src_frames[a:b],
                    None if self.pelvis is None else self.pelvis[a:b])

    def slice_frames(self, start=None, end=None):
        a = 0 if start is None else self.frame_to_index(start)
        b = len(self) if end is None else self.frame_to_index(end) + 1
        return self.slice(a, b)

    def save(self, path):
        np.savez_compressed(path, F=self.F, detail=self.detail, contacts=self.contacts, src_frames=self.src_frames)

    @classmethod
    def load(cls, name, meta, path):
        with np.load(path) as z:
            return cls(name, meta, z["F"], z["detail"], z["contacts"], z["src_frames"])


def pelvis_bone(body, lower):
    """骨盤 = 脚の分かれる骨。脚はそのクリップで地面に着く末端（lower）、2 本未満なら最初の姿勢で下にある末端。
    それも 2 本未満ならハブ"""
    legs = [e for e, m in zip(body.effectors, lower) if m]
    if len(legs) < 2:
        legs = list(getattr(body, "rest_legs", []))
    if len(legs) < 2:
        return body.hub
    top = legs[0]
    for e in legs[1:]:
        top = body.lca(top, e) or top
    return top


def extract_clip(sk, name, ignore=DEFAULT_IGNORE, extra_meta=None, include=()):
    """fbx_reader.sample_skeleton の結果 → Clip"""
    names = sk["names"]
    P = sk["P"]
    P0 = {n: P[0, j] for j, n in enumerate(names)}
    body = Body(sk["parent_of"], P0, up=sk["up"], fwd_default=sk["front"], ignore=ignore, include=include)
    order = [names.index(k) for k in body.keys]
    Pb = P[:, order]
    fe = compute_features(body, Pb, sk["fps"])
    # 脚の長さ: 脚の分かれる骨から脚の先までの骨の道のりの中央値。ハブの骨（背骨・首の骨の数で変わる）に
    # よらない大きさで、背骨や首の数の違う骨格どうしの位置をそろえるのに使う（transition.py）
    legs = [e for e, m in zip(body.effectors, fe["lower"]) if m]
    leg_chain = fe["leg_len"]
    if len(legs) >= 2:
        top = legs[0]
        for e in legs[1:]:
            top = body.lca(top, e) or top
        leg_chain = float(np.median([body.pathdist(top, e) for e in legs]))
    # 骨盤（脚の分かれる骨）の、ハブからの位置を detail と同じ座標で持つ
    pel_top = pelvis_bone(body, fe["lower"])
    u = body.up
    fwd = body.forward_series(Pb)
    left = np.cross(u, fwd)
    pv_ = Pb[:, body.idx[pel_top]] - Pb[:, body.idx[body.hub]]
    pelvis = np.stack([np.einsum("ti,ti->t", pv_, fwd), pv_ @ u, np.einsum("ti,ti->t", pv_, left)], axis=1) / body.L
    e1 = body.fwd_default
    yaw0 = float(np.arctan2(fwd[0] @ np.cross(u, e1), fwd[0] @ e1))
    meta = {
        "take": sk.get("take"), "fps": sk["fps"], "src_fps": sk["src_fps"], "frames": int(len(P)),
        "start": float(sk["src_frames"][0]), "end": float(sk["src_frames"][-1]),
        "signature": body.signature(), "joints": len(body.keys), "hub": body.hub, "L": body.L,
        "effectors": list(body.effectors), "sides": [body.side[e] for e in body.effectors],
        "pairs": [list(p) for p in body.pairs], "mirror_perm": body.mirror_perm.tolist(),
        "lower": [bool(x) for x in fe["lower"]], "leg_len": fe["leg_len"], "ground": fe["ground"],
        "n_lower": int(np.sum(fe["lower"])), "leg_chain": leg_chain, "feature_version": FEATURE_VERSION,
        # 骨盤から末端までの骨の道のり（×L）。接続候補で、腕・脚の長さの違う骨格の姿勢をそろえるのに使う（transition.py）
        "reach": [round(float(body.pathdist(pel_top, e)) / body.L, 5) for e in body.effectors],
        # 冒頭の体の向きの、ファイルの正面からの角度（rad、左回り = +）。移動の向きをファイルの正面で測るのに使う（front_velocity）
        "yaw0": round(yaw0, 5),
    }
    if fe.get("not_legs"):               # 地面の近くにあったが脚にしなかった末端と、その理由
        meta["not_legs"] = dict(fe["not_legs"])
    meta.update(extra_meta or {})
    clip = Clip(name, meta, fe["F"], fe["detail"], fe["contacts"], sk["src_frames"], pelvis)
    clip.body = body
    return clip


def usable_takes(scene, prefix=None):
    """インデックスに入れるテイクの番号。短すぎるテイク（ポーズだけなど）と、骨が1本も動かないテイク
    （メッシュやカメラだけが動くテイク）は除く。"""
    try:
        ids, _ = fbx_reader.skeleton_models(scene, prefix)
    except fbx_reader.FbxError:
        return []
    bones = set(ids)
    out = []
    for i, t in enumerate(scene.takes):
        if t["stop"] - t["start"] < MIN_TAKE_SEC - 1e-9:
            continue
        if t["channels"] and not bones.intersection(t["channels"]):
            continue
        out.append(i)
    return out


def clip_from_fbx(path, take=0, fps=SAMPLE_FPS, prefix=None, ignore=DEFAULT_IGNORE, name=None, include=()):
    scene = fbx_reader.load_fbx(path)
    extra = {"file": os.path.abspath(path), "include": parse_ignore(list(include)),
             "ignore_extra": [p for p in parse_ignore(list(ignore)) if p not in DEFAULT_IGNORE]}
    if prefix:
        extra["prefix"] = prefix
    if take == 0:                       # 既定は、使えるテイクのうち最初のもの
        ok = usable_takes(scene, prefix)
        take = ok[0] if ok else 0
    sk = fbx_reader.sample_skeleton(scene, take, fps, prefix=prefix)
    return extract_clip(sk, name or os.path.basename(path), ignore, extra, include)


# =============================================================================
#  プレビュー（ビューアで結果を一覧するための、間引いた骨の位置）
# =============================================================================
def rot_to_yup(up, front):
    """ファイルの上・正面の軸 → ビューア（Y が上、Z が正面）への回転行列"""
    u = np.asarray(up, dtype=float)
    f = np.asarray(front, dtype=float)
    f = f - u * np.dot(f, u)
    f = f / max(np.linalg.norm(f), 1e-12)
    x = np.cross(u, f)
    return np.stack([x, u, f])          # 行がビューアの X, Y, Z


def viewer_pose(sk, clip):
    """sample_skeleton の結果と extract_clip の結果 → ビューア向けの骨の位置と骨の役割。
    位置は Y が上・Z が正面、体格 L で割り、床が 0。
    role: 0=ふつう, 1=末端のまとまり, 2=ハブ, 3=計算から外した骨。effector_of: 末端の番号（無ければ -1）"""
    body = clip.body
    P = sk["P"].astype(float)                       # (T, J, 3)
    R = rot_to_yup(body.up, body.fwd_default)
    L = float(body.L)
    g = float(clip.meta["ground"])
    P = (P @ R.T) / L
    P[..., 1] -= g / L
    fwd = body.forward_series(sk["P"][:, [sk["names"].index(k) for k in body.keys]]) @ R.T
    names = list(sk["names"])
    jidx = {n: i for i, n in enumerate(names)}
    parents = [jidx[sk["parent_of"].get(n)] if sk["parent_of"].get(n) in jidx else -1 for n in names]
    role = np.zeros(len(names), dtype=int)
    eff_of = np.full(len(names), -1, dtype=int)
    used = set(body.keys)
    for n in names:
        if n not in used:
            role[jidx[n]] = 3
    for ei, e in enumerate(body.effectors):
        for mbr in body.members[e]:
            role[jidx[mbr]] = 1
            eff_of[jidx[mbr]] = ei
    role[jidx[body.hub]] = 2
    return {"P": P, "fwd": fwd[:, [0, 2]], "names": names, "parents": parents, "role": role, "effector_of": eff_of,
            "effectors": [jidx[e] for e in body.effectors], "sides": [body.side[e] for e in body.effectors], "L": L}


def reduce_keys(X, tol=PREVIEW_TOL):
    """骨の位置 X (T, J, 3) を、キーのあいだを線形に補っても誤差（どの骨でも）が tol 以内になるように間引く。
    戻り値: 残すフレームの番号。速い動きのところほど多く残る（一定の fps で間引くと速い動きが崩れるため）。"""
    T = len(X)
    if T <= 2:
        return np.arange(T)
    keep = np.zeros(T, dtype=bool)
    keep[[0, T - 1]] = True
    stack = [(0, T - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        w = (np.arange(a + 1, b) - a) / float(b - a)
        mid = X[a] + w[:, None, None] * (X[b] - X[a])
        err = np.sqrt(((X[a + 1:b] - mid) ** 2).sum(axis=2)).max(axis=1)
        i = int(np.argmax(err))
        if err[i] > tol:
            m = a + 1 + i
            keep[m] = True
            stack += [(a, m), (m, b)]
    return np.flatnonzero(keep)


def make_preview(pose, tol=PREVIEW_TOL):
    """viewer_pose の結果 → プレビュー（計算から外した骨を除き、キーを間引いたもの）。
    kind: 0=ふつう, 1=左, 2=右, 3=中央（末端のまとまり）, 4=ハブ。tips: 末端の骨（プレビューの中の番号）"""
    role = pose["role"]
    kept = [j for j in range(len(role)) if role[j] != 3]
    pos = {j: i for i, j in enumerate(kept)}
    parents = []
    for j in kept:
        p = pose["parents"][j]
        while p >= 0 and p not in pos:
            p = pose["parents"][p]
        parents.append(pos.get(p, -1))
    side_kind = {"L": 1, "R": 2}
    kind = []
    for j in kept:
        if role[j] == 2:
            kind.append(4)
        elif pose["effector_of"][j] >= 0:
            kind.append(side_kind.get(pose["sides"][pose["effector_of"][j]], 3))
        else:
            kind.append(0)
    X = pose["P"][:, kept]
    keys = reduce_keys(X, tol)
    return {"keys": keys.astype(np.int32), "P": X[keys].astype(np.float16), "fwd": pose["fwd"][keys].astype(np.float16),
            "parents": np.array(parents, dtype=np.int16), "kind": np.array(kind, dtype=np.int8),
            "tips": np.array([pos[j] for j in pose["effectors"] if j in pos], dtype=np.int16)}


_PREVIEW_KEYS = ("keys", "P", "fwd", "parents", "kind", "tips")


def _write_previews(path, previews):
    """{名前: make_preview の結果} → 1 ファイル（圧縮しない npz）"""
    names = sorted(previews)
    data = {"names": np.frombuffer(json.dumps(names, ensure_ascii=False).encode("utf-8"), dtype=np.uint8)}
    for k in _PREVIEW_KEYS:
        arrs = [np.asarray(previews[n][k]) for n in names]
        data["n_" + k] = np.array([a.size for a in arrs], dtype=np.int64)
        data[k] = np.concatenate([a.reshape(-1) for a in arrs]) if arrs else np.zeros(0)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        np.savez(f, **data)
    os.replace(tmp, path)


def _read_previews(path):
    if not os.path.exists(path):
        return {}
    with np.load(path) as z:
        names = json.loads(z["names"].tobytes().decode("utf-8"))
        cols = {k: (z[k], np.concatenate([[0], np.cumsum(z["n_" + k])])) for k in _PREVIEW_KEYS}
    out = {}
    for i, n in enumerate(names):
        e = {k: a[o[i]:o[i + 1]] for k, (a, o) in cols.items()}
        J = len(e["parents"])
        e["P"] = e["P"].reshape(-1, J, 3)
        e["fwd"] = e["fwd"].reshape(-1, 2)
        out[n] = e
    return out


def _small_float(x):
    """float16 に収まれば float16 にする（特徴量は L や秒で割った値なので、ふつうは収まる）。"""
    x = np.asarray(x, dtype=np.float32)
    if x.size == 0 or float(np.nanmax(np.abs(x))) < 60000.0:
        return x.astype(np.float16)
    return x


def _write_pack(path, clips):
    """クリップの特徴量を 1 ファイル（圧縮しない npz）に書く。一時ファイルに書いてから置き換える。"""
    def cat(arrs, width, dtype):
        arrs = [np.asarray(a, dtype=dtype).reshape(-1) for a in arrs]
        return np.concatenate(arrs) if arrs else np.zeros(0, dtype=dtype)
    names = [c.name for c in clips]
    data = {
        "names": np.frombuffer(json.dumps(names, ensure_ascii=False).encode("utf-8"), dtype=np.uint8),
        "frames": np.array([len(c) for c in clips], dtype=np.int64),
        "detail_dims": np.array([c.detail.shape[1] if c.detail.ndim == 2 else 0 for c in clips], dtype=np.int64),
        "contact_dims": np.array([c.contacts.shape[1] if c.contacts.ndim == 2 else 0 for c in clips], dtype=np.int64),
        "F": _small_float(np.concatenate([c.F for c in clips]) if clips else np.zeros((0, NF))),
        "detail": _small_float(cat([c.detail for c in clips], None, np.float32)),
        "contacts": cat([c.contacts for c in clips], None, bool),
        "src_frames": cat([c.src_frames for c in clips], None, np.float64),
        # 骨盤の位置（無いクリップは 0 行）。古い版はこのキーを読まないので、形式の版は変えない
        "pelvis_dims": np.array([0 if c.pelvis is None else 3 for c in clips], dtype=np.int64),
        "pelvis": _small_float(cat([c.pelvis for c in clips if c.pelvis is not None], None, np.float32)),
    }
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        np.savez(f, **data)
    os.replace(tmp, path)


def _read_pack(path):
    """_write_pack で書いたファイル → {名前: (F, detail, contacts, src_frames, pelvis or None)}。配列は大きな配列の一部（ビュー）。"""
    with np.load(path) as z:
        names = json.loads(z["names"].tobytes().decode("utf-8"))
        T, ED, EC = z["frames"], z["detail_dims"], z["contact_dims"]
        F = z["F"].astype(np.float32)
        D = z["detail"].astype(np.float32)
        C = z["contacts"].astype(bool)
        S = z["src_frames"].astype(np.float64)
        PD = z["pelvis_dims"] if "pelvis_dims" in z.files else np.zeros(len(names), dtype=np.int64)
        PV = z["pelvis"].astype(np.float32) if "pelvis" in z.files else np.zeros(0, dtype=np.float32)
    out = {}
    r = d = c = p = 0
    for i, n in enumerate(names):
        t, ed, ec, pd = int(T[i]), int(ED[i]), int(EC[i]), int(PD[i])
        pel = PV[p:p + t * pd].reshape(t, pd) if pd else None
        out[n] = (F[r:r + t], D[d:d + t * ed].reshape(t, ed), C[c:c + t * ec].reshape(t, ec), S[r:r + t], pel)
        r, d, c, p = r + t, d + t * ed, c + t * ec, p + t * pd
    return out


# =============================================================================
#  インデックス
# =============================================================================
class MotionIndex(object):
    """フォルダに index.json（一覧）と features.npz（全クリップの特徴量をまとめたもの）を置く。

    features.npz は圧縮しない npz。全クリップの配列を縦につなげて持つ（F・detail は float16）。
    クリップを 1 本ずつ開くより速く読め、float16 で大きさがほぼ半分になる。
    初めてクリップを使うときに全部を読み、save() のときに全部を書き直す。
    古い形式（INDEX_VERSION 1: clips/*.npz）も読め、次の save() で新しい形式に移す。"""

    PACK_NAME = "features.npz"
    PREVIEW_NAME = "preview.npz"

    def __init__(self, index_dir, create=False):
        self.dir = index_dir
        self.manifest_path = os.path.join(index_dir, "index.json")
        self.pack_path = os.path.join(index_dir, self.PACK_NAME)
        self.preview_path = os.path.join(index_dir, self.PREVIEW_NAME)
        self._previews = None              # 読んだプレビュー（名前 → dict）
        self._previews_new = {}            # 足したクリップのプレビュー（save で書く）
        self.clips = {}
        self._cache = {}
        self._stats = None
        self._packed_cache = None
        self._loaded = False
        self._dirty = False
        self._legacy = False
        self.hidden = {}                   # 特徴量の版が古いので検索から外したクリップ（hide_stale。名前 → meta）
        # 作成の設定（{"include": 使う骨, "ignore": 足した除外の骨のパターン, "folder": 元の FBX のフォルダ}）。更新・作り直しでも使う
        self.build_settings = {}
        if os.path.exists(self.manifest_path):
            with open(self.manifest_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("tool") != "motion_search":
                raise ValueError("motion_search のインデックスではありません: %s" % index_dir)
            version = data.get("version", 0)
            if version not in (1, INDEX_VERSION):
                raise ValueError("インデックスの形式が古いので、作り直してください（build --force）: %s" % index_dir)
            self._legacy = version == 1
            self._dirty = self._legacy
            self.clips = data.get("clips", {})
            self.build_settings = data.get("build") or {}
        elif not create:
            raise ValueError("インデックスがありません: %s" % index_dir)

    def hide_stale(self):
        """特徴量の版が今と違うクリップを hidden に移し、検索・一覧に出さない（計算が違うので比べられない）。
        ファイルは変えない。外したあとは読むだけにする（save すると消えるので断る）。戻り値: 外している数"""
        old = [n for n, m in self.clips.items() if m.get("feature_version") != FEATURE_VERSION]
        if old:
            for n in old:
                self.hidden[n] = self.clips.pop(n)
                self._cache.pop(n, None)
            self._stats = None
            self._packed_cache = None
        return len(self.hidden)

    def _npz(self, name):
        """古い形式（INDEX_VERSION 1）のクリップごとのファイル"""
        return os.path.join(self.dir, "clips", hashlib.sha1(name.encode("utf-8")).hexdigest()[:20] + ".npz")

    def _changed(self):
        self._stats = None
        self._packed_cache = None
        self._dirty = True

    def _load_all(self):
        """まだ読んでいないクリップを、まとめたファイル（古い形式ならクリップごとのファイル）から読む。"""
        if self._loaded:
            return
        missing = [n for n in self.clips if n not in self._cache]
        if missing and self._legacy:
            for n in missing:
                self._cache[n] = Clip.load(n, self.clips[n], self._npz(n))
        elif missing:
            pack = _read_pack(self.pack_path) if os.path.exists(self.pack_path) else {}
            for n in missing:
                if n in pack:
                    self._cache[n] = Clip(n, self.clips[n], *pack[n])
                else:  # 一覧だけ書けて特徴量を書く前に止まったときなど。一覧から外す（次の build で入れ直す）
                    self.clips.pop(n)
                    self._dirty = True
        self._fill_yaw0()
        self._loaded = True

    def _fill_yaw0(self):
        """0.32.0 までに作ったクリップには冒頭の体の向き（yaw0）が無いので、プレビューの正面の向きから補う
        （次の保存で index.json に入る）。プレビューも無ければ補わない（移動の向きは体の向きで測る）"""
        old = [n for n in self.clips if "yaw0" not in self.clips[n]]
        if not old:
            return
        for n in old:
            pv = self.preview(n)
            if pv is None or len(pv.get("fwd", ())) == 0:
                continue
            fx, fz = (float(v) for v in pv["fwd"][0])     # ビューアの X（= 左）・Z（= ファイルの正面）
            if math.hypot(fx, fz) > 1e-3:
                self.clips[n]["yaw0"] = round(math.atan2(fx, fz), 5)

    def save(self):
        if self.hidden:
            raise ValueError("古い版のクリップを外して開いているインデックスは保存できません")
        os.makedirs(self.dir, exist_ok=True)
        if self._dirty:
            self._load_all()
            names = self.names()
            _write_pack(self.pack_path, [self._cache[n] for n in names])
            if self._previews_new or (self._previews or os.path.exists(self.preview_path)):
                pv = dict(self._previews if self._previews is not None else _read_previews(self.preview_path))
                pv.update(self._previews_new)
                self._previews = {n: pv[n] for n in names if n in pv}
                _write_previews(self.preview_path, self._previews)
                self._previews_new = {}
        tmp = self.manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            out = {"tool": "motion_search", "version": INDEX_VERSION, "clips": self.clips}
            if self.build_settings:
                out["build"] = self.build_settings
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.manifest_path)
        if self._dirty and self._legacy:     # 古い形式のファイルを消す
            for n in os.listdir(os.path.join(self.dir, "clips")) if os.path.isdir(os.path.join(self.dir, "clips")) else []:
                if n.endswith(".npz"):
                    os.remove(os.path.join(self.dir, "clips", n))
            try:
                os.rmdir(os.path.join(self.dir, "clips"))
            except OSError:
                pass
            self._legacy = False
        self._dirty = False

    def add(self, clip):
        self._load_all()
        self.clips[clip.name] = clip.meta
        self._cache[clip.name] = clip
        if getattr(clip, "preview", None) is not None:
            self._previews_new[clip.name] = clip.preview
        self._changed()

    def remove(self, name):
        self._load_all()
        self.clips.pop(name, None)
        self._cache.pop(name, None)
        self._previews_new.pop(name, None)
        if self._previews is not None:
            self._previews.pop(name, None)
        self._changed()

    def preview(self, name):
        """クリップのプレビュー（make_preview の形）。無ければ None（0.6.0 までに作ったインデックスなど）。"""
        if name in self._previews_new:
            return self._previews_new[name]
        if self._previews is None:
            self._previews = _read_previews(self.preview_path)
        return self._previews.get(name)

    def preview_names(self):
        """プレビューのあるクリップの名前"""
        if self._previews is None:
            self._previews = _read_previews(self.preview_path)
        return set(self._previews) | set(self._previews_new)

    def names(self):
        return sorted(self.clips)

    def get(self, name):
        if name not in self.clips:
            raise KeyError("クリップがありません: %s" % name)
        if name not in self._cache:
            self._load_all()
        return self._cache[name]

    def all(self):
        self._load_all()
        return [self._cache[n] for n in self.names()]

    def packed(self):
        """全クリップの特徴量を縦につなげたもの（検索でまとめて計算するため）。
        戻り値: dict(names, pos=名前→番号, off=(N+1,) 各クリップの開始行, F=(総フレーム, NF) float32)"""
        if self._packed_cache is None:
            clips = self.all()
            lens = np.array([len(c) for c in clips], dtype=np.int64)
            off = np.concatenate([[0], np.cumsum(lens)]).astype(np.int64)
            F = np.concatenate([c.F for c in clips]) if clips else np.zeros((0, NF), dtype=np.float32)
            self._packed_cache = {"names": [c.name for c in clips], "pos": {c.name: i for i, c in enumerate(clips)},
                                  "off": off, "F": F}
        return self._packed_cache

    def stats(self):
        """特徴量の平均と標準偏差（左右反転も含めて計算し、左右で同じ尺度にする）。"""
        if self._stats is None:
            F = self.packed()["F"]
            if not len(self.clips):
                raise ValueError("すべてのクリップが古い版の特徴量なので検索できません。インデックスを作り直してください"
                                 if getattr(self, "hidden", None) else "インデックスが空です")
            # 元と左右反転（符号を変えるだけ）を合わせた平均・標準偏差。大きな配列を作らないよう、少しずつ足す
            step = 200000
            n = 2 * len(F)
            s1 = sum(F[i:i + step].sum(axis=0, dtype=float) for i in range(0, len(F), step))
            mu = s1 * (1.0 + MIRROR_SIGN) / n
            s2 = np.zeros(NF)
            for i in range(0, len(F), step):
                X = F[i:i + step].astype(float)
                s2 += ((X - mu) ** 2).sum(axis=0) + ((X * MIRROR_SIGN - mu) ** 2).sum(axis=0)
            floor = np.full(NF, SD_FLOOR)
            floor[list(SD_FLOOR_DIMS)] = list(SD_FLOOR_DIMS.values())
            sd = np.maximum(np.sqrt(s2 / n), floor)
            self._stats = (mu, sd)
        return self._stats

    def summary(self):
        cl = list(self.clips.values())
        sigs = {}
        for m in cl:
            sigs.setdefault(m.get("signature"), []).append(m)
        secs = sum(m["frames"] / m["fps"] for m in cl)
        lines = ["インデックス: %s" % self.dir,
                 "  クリップ %d 本 / 合計 %.1f 分 / 骨格 %d 種類" % (len(cl), secs / 60.0, len(sigs))]
        for s, ms_ in sorted(sigs.items(), key=lambda kv: -len(kv[1]))[:20]:
            m = ms_[0]
            lines.append("  骨格 %s: %d 本（骨 %d / 末端 %d / 脚 %d / 例: %s）"
                         % (s, len(ms_), m["joints"], len(m["effectors"]), m["n_lower"],
                            os.path.basename(m.get("file", "?"))))
        return "\n".join(lines)


def _read_file(path, rel, prefix, fps, ignore, all_takes, mtime, size, extra=(), include=()):
    """1 つの FBX → (クリップのリスト, 警告のリスト, 読めなかったテイクのクリップ名のリスト)。インデックス作成で、
    別のプロセスでも動かす。クリップは別のプロセスから送りやすいように (名前, meta, F, detail, contacts, src_frames, preview) の組にする。
    読めなかったテイクは、前のクリップを残すために名前を返す（新しい結果に無いことを、消す理由にしない）"""
    scene = fbx_reader.load_fbx(path)
    takes = usable_takes(scene, prefix) if all_takes else [0]
    if not takes:
        raise RuntimeError("骨の動くアニメーションがありません")
    out, warns, failed = [], [], []
    for ti in takes:
        tname = scene.takes[ti]["name"]
        try:
            sk = fbx_reader.sample_skeleton(scene, ti, fps, prefix=prefix)
            name = rel if len(takes) == 1 else "%s::%s" % (rel, sk["take"])
            meta = {"file": path, "mtime": mtime, "size": size}
            if prefix:
                meta["prefix"] = prefix
            if extra:
                meta["ignore_extra"] = list(extra)
            if include:
                meta["include"] = list(include)
            c = extract_clip(sk, name, ignore, meta, include)
            pv = make_preview(viewer_pose(sk, c))
        except Exception as e:  # 1テイクの失敗でファイル全体を止めない
            warns.append("テイク '%s' をスキップ (%s)" % (tname, e))
            failed.append(rel if len(takes) == 1 else "%s::%s" % (rel, tname))
            continue
        out.append((c.name, c.meta, c.F, c.detail, c.contacts, c.src_frames, c.pelvis, pv))
    if not out:
        raise RuntimeError("読めるテイクがありません" + ("（%s）" % warns[-1] if warns else ""))
    return out, warns, failed


def parse_ignore(text):
    """除外する骨の名前のパターン（ワイルドカード * ? [ ]）を、文字列（; , 改行・空白で区切る）かリストから読む。
    大文字・小文字は区別しない。重複は外し、書いた順を保つ。"""
    if text is None:
        return []
    items = re.split(r"[;,\s]+", text) if isinstance(text, str) else [str(x) for x in text]
    out = []
    for x in items:
        x = x.strip().lower()
        if x and x not in out:
            out.append(x)
    return out


def index_ignore(index_dir):
    """インデックスに保存した、足した除外の骨のパターン（インデックスが無ければ []）"""
    return index_bones(index_dir)[1]


def index_bones(index_dir):
    """インデックスに保存した (使う骨のパターン, 足した除外の骨のパターン)（インデックスが無ければ ([], [])）"""
    try:
        bs = MotionIndex(index_dir).build_settings
    except (ValueError, OSError):
        return [], []
    return parse_ignore(bs.get("include")), parse_ignore(bs.get("ignore"))


def source_folder(index):
    """インデックスを作った FBX のフォルダ。保存していなければ（0.33.0 まで）、クリップ名 = フォルダからの相対パス なので、
    ファイルのパスから逆算する。分からなければ None"""
    folder = getattr(index, "build_settings", {}).get("folder")
    if folder:
        return folder
    for name, m in list(index.clips.items()) + list(getattr(index, "hidden", {}).items()):
        f = str(m.get("file") or "")
        fs = f.replace("\\", "/")
        for rel in (name, name.split("::")[0]):
            if rel and fs.endswith("/" + rel):
                return f[:len(f) - len(rel) - 1]
    return None


def _path_key(p):
    return os.path.normcase(os.path.normpath(os.path.abspath(p)))


def _same_folder(a, b):
    if _path_key(a) == _path_key(b):
        return True
    try:
        return os.path.samefile(a, b)       # ネットワークドライブの割り当て・リンクなど、書き方だけが違うとき
    except OSError:
        return False


class OtherFolderError(ValueError):
    """別のフォルダから作ったインデックスに、作ろうとした"""


def other_source(index_dir, folder):
    """index_dir のインデックスが folder とは別のフォルダから作ったものなら (元のフォルダ, クリップの数)。違えば None"""
    try:
        idx = MotionIndex(index_dir)
    except (ValueError, OSError):
        return None
    src = source_folder(idx) if idx.clips else None
    return (src, len(idx.clips)) if src and not _same_folder(src, folder) else None


def check_source(index_dir, folder):
    """別のフォルダから作ったインデックスなら OtherFolderError（混ぜると、同じ名前のクリップが上書きされるため）"""
    other = other_source(index_dir, folder)
    if other:
        raise OtherFolderError("この保存先は、別のフォルダ（%s）から作ったインデックスです（%d 本）。別の保存先にするか、"
                               "置き換える指定（replace）を付けてください" % other)


# ---- 改名・移動した FBX に、タグとお気に入りを付け替える -------------------------
def _same_motion(ma, a, mb, b):
    """2 つのクリップ (meta, Clip or None) が同じ中身か。特徴量を比べ、計算の条件が違って比べられなければ
    ファイルの大きさと更新日時で見る（改名・移動では変わらない）。"""
    def cond(m):
        return m.get("feature_version"), parse_ignore(m.get("ignore_extra")), parse_ignore(m.get("include"))
    if a is not None and b is not None and cond(ma) == cond(mb):
        if ma.get("signature") != mb.get("signature") or a.detail.shape != b.detail.shape or a.contacts.shape != b.contacts.shape:
            return False
        # 保存した側は float16 に落としてあるので、その誤差のぶんは同じとみなす
        return bool(np.allclose(a.src_frames, b.src_frames, atol=1e-3) and np.array_equal(a.contacts, b.contacts)
                    and np.allclose(a.F, b.F, rtol=2e-3, atol=2e-3) and np.allclose(a.detail, b.detail, rtol=2e-3, atol=2e-3))
    return bool(ma.get("size")) and ma.get("size") == mb.get("size") and ma.get("mtime") == mb.get("mtime") \
        and ma.get("take") == mb.get("take")


def _match_moved(gone, idx, names, taken, before):
    """無くなったクリップ gone {名前: (meta, Clip or None)} と同じ中身のクリップを、names から探す。
    taken: 自分のタグ・お気に入りがあるので付け替え先にしない名前。before: 更新の前からあった名前。
    同じ中身が複数あれば（腕を除外すると待機とパンチが同じになるなど）、ファイルの大きさと更新日時・ファイル名・テイクが
    同じもの、今回足したもの、フォルダが同じものの順に選び、決められなければ付け替えない。戻り値: {古い名前: 新しい名前}"""
    by_len = {}
    for n in names:
        if n not in taken:
            by_len.setdefault(idx.clips[n].get("frames"), []).append(n)

    def near(a, b):
        pa, pb = a.split("::")[0], b.split("::")[0]
        ma, mb = gone[a][0], idx.clips[b]
        return (bool(ma.get("size")) and (ma.get("size"), ma.get("mtime")) == (mb.get("size"), mb.get("mtime")),
                os.path.basename(pa).lower() == os.path.basename(pb).lower(), a.split("::")[1:] == b.split("::")[1:],
                b not in before, os.path.dirname(pa) == os.path.dirname(pb))
    cand = {}
    for g, (m, c) in gone.items():
        cand[g] = [n for n in by_len.get(m.get("frames"), []) if _same_motion(m, c, idx.clips[n], idx.get(n))]
    out = {}
    while True:
        best = None
        for g in sorted(cand):
            sc = sorted(((near(g, n), n) for n in cand[g]), reverse=True)
            if sc and (len(sc) == 1 or sc[0][0] > sc[1][0]) and (best is None or sc[0][0] > best[0]):
                best = (sc[0][0], g, sc[0][1])
        if best is None:
            return out
        out[best[1]] = best[2]
        del cand[best[1]]
        for g in cand:
            cand[g] = [n for n in cand[g] if n != best[2]]


def _carry_over(idx, gone, before):
    """無くなったクリップのタグ・お気に入りを、同じ中身の（改名・移動した）クリップに付け替える。
    付け替えられないものは、古い名前のままファイルに残して知らせる。"""
    if not gone:
        return
    col_path = os.path.join(idx.dir, "collections.json")
    with TAG_LOCK:
        try:
            store = TagStore(idx.dir)
            cols = {}
            if os.path.exists(col_path):
                with open(col_path, "r", encoding="utf-8") as f:
                    cols = json.load(f)
        except ValueError as e:          # 壊れたファイルには触らない
            _log("注意: タグ・お気に入りのファイルが読めないので、改名したクリップに付け替えません (%s)" % e)
            return
        lists = list((cols.get("collections") or {}).values())
        sections = [(k, d) for k, d in store.data.items() if isinstance(d, dict)]
        mine = set(x["clip"] for lst in lists for x in lst)
        for k, d in sections:
            if k not in ("auto", "suggested"):
                mine.update(n for n, lst in d.items() if lst)
        has = mine | set(n for _, d in sections for n, lst in d.items() if lst)
        moved = _match_moved({n: v for n, v in gone.items() if n in has}, idx, idx.names(), mine, before)
        if moved:
            for k, d in sections:
                for old, new in moved.items():
                    lst = d.pop(old, None)
                    if lst and not d.get(new):    # 自動タグ・提案は、付け替え先にあればそちらを残す
                        d[new] = lst
            for lst in lists:
                for x in lst:
                    x["clip"] = moved.get(x["clip"], x["clip"])
            store.save()
            if lists:
                _write_json(col_path, cols)
    n = sum(1 for o in moved if o in mine)
    if n:
        ex = next(o for o in sorted(moved) if o in mine)
        _log("改名・移動した %d 本に、タグ・お気に入りを付け替えました（例: %s → %s）" % (n, ex, moved[ex]))
    lost = sorted(o for o in gone if o in mine and o not in moved)
    if lost:
        _log("注意: タグ・お気に入りの付いた %d 本が無くなり、同じ中身のクリップも決められません（%s%s）。"
             "タグは古い名前のまま残っています" % (len(lost), "、".join(lost[:3]), " など" if len(lost) > 3 else ""))


def _can_spawn():
    """子プロセス（spawn）で Python を起こせるか。Maya などに組み込まれた Python では、sys.executable が
    Python ではない（maya.exe など）ので、並べて読まない（mayapy は Python として起こせる）。"""
    if getattr(sys, "frozen", False):        # exe（PyInstaller）は自分を子プロセスとして起こす
        return True
    exe = os.path.basename(sys.executable or "").lower()
    return exe.startswith("python") or exe.startswith("mayapy") or exe.startswith("pypy")


def default_workers():
    """インデックス作成で FBX を読むプロセスの数（CPU のコア数。多すぎるとメモリを使うので 8 まで）"""
    return max(1, min(os.cpu_count() or 1, 8))


def build_index(folder, index_dir, patterns=("*.fbx",), recursive=True, prefix=None, fps=SAMPLE_FPS,
                force=False, ignore=DEFAULT_IGNORE, all_takes=True, prune=True, workers=None, extra_ignore=None,
                include=None, replace=False):
    """フォルダ以下の FBX からインデックスを作る（変更のないファイルは飛ばす）。
    extra_ignore: ignore に足す除外の骨の名前のパターン（文字列かリスト。parse_ignore）。インデックスに保存し、
    None なら前に保存したものを使う。前と変わったら、すべてのファイルを読み直す。
    include: 使う骨の名前のパターン（空ならすべて。合うものだけを残し、そこから除外する）。extra_ignore と同じく保存する。
    別のフォルダから作ったインデックスなら OtherFolderError。replace が真なら、folder のクリップだけに置き換える。
    改名・移動した FBX には、同じ中身のクリップを探してタグとお気に入りを付け替える。
    workers: FBX を並べて読むプロセスの数（None = default_workers()、1 = 並べない）。ファイルは 1 本ずつ独立して読めるので、
    コアの数に近い分だけ速くなる（ネットワーク上のファイルは読み込みの速さで頭打ちになる）。"""
    folder = os.path.abspath(folder)
    if not replace:
        check_source(index_dir, folder)
    idx = MotionIndex(index_dir, create=True)
    # 置き換えの途中で止まっても、次にまた別のフォルダと分かるように、終わるまでは元のフォルダを残す
    idx.build_settings["folder"] = (source_folder(idx) if idx.clips else None) or folder
    old_extra = parse_ignore(idx.build_settings.get("ignore"))
    extra = old_extra if extra_ignore is None else parse_ignore(extra_ignore)
    old_inc = parse_ignore(idx.build_settings.get("include"))
    inc = old_inc if include is None else parse_ignore(include)
    # 読み直すのは、クリップごとに残したパターンが違うもの（途中で止めても続きから）
    if (extra != old_extra or inc != old_inc) and idx.clips:
        _log("使う骨・除外する骨が変わったので、すべて読み直します（使う: %s / 除外: %s）"
             % ("; ".join(inc) or "すべて", "; ".join(extra) or "なし"))
    for key, val in (("ignore", extra), ("include", inc)):
        if val:
            idx.build_settings[key] = val
        else:
            idx.build_settings.pop(key, None)
    ignore = tuple(ignore or ()) + tuple(p for p in extra if p not in (ignore or ()))
    files = []
    for p in patterns:
        files += glob.glob(os.path.join(folder, "**", p) if recursive else os.path.join(folder, p),
                           recursive=recursive)
        files += glob.glob(os.path.join(folder, "**", p.upper()) if recursive else os.path.join(folder, p.upper()),
                           recursive=recursive)
    files = sorted(set(os.path.abspath(f) for f in files))
    if not files:
        raise RuntimeError("FBX が見つかりません: %s" % folder)
    seen = set()
    gone = {}                                       # 外したクリップ（名前 → (meta, Clip)）。タグの付け替え先を探すのに使う

    def drop(n):
        m = idx.clips.get(n)
        if m is None:                               # 特徴量を読んだときに一覧から外れたもの
            return
        try:
            gone[n] = (m, idx.get(n))
        except KeyError:                            # 特徴量のファイルに無いクリップ
            gone[n] = (m, None)
        idx.remove(n)

    before = set(idx.clips)
    by_file = {}
    for n, m in idx.clips.items():
        if m.get("file"):
            by_file.setdefault(os.path.normcase(m["file"]), []).append(n)
    has_preview = idx.preview_names()
    n_new = n_skip = n_fail = 0
    t_start = time.time()
    todo = []                                       # (番号, パス, 相対パス, stat, 前のクリップ名)
    for i, path in enumerate(files):
        rel = os.path.relpath(path, folder).replace("\\", "/")
        st = os.stat(path)
        prev = by_file.get(os.path.normcase(path), [])
        if not force and prev and all(m.get("mtime") == st.st_mtime and m.get("size") == st.st_size
                                      and m.get("feature_version") == FEATURE_VERSION and n in has_preview
                                      and parse_ignore(m.get("ignore_extra")) == extra
                                      and parse_ignore(m.get("include")) == inc
                                      and n.split("::")[0] == rel     # 上・下のフォルダに置き換えると名前が変わる
                                      for n, m in ((n, idx.clips[n]) for n in prev)):
            seen.update(prev)
            n_skip += 1
            continue
        # 前のクリップは、新しく読めたときだけ置き換える（読めなければ前のまま残す）
        todo.append((i, path, rel, st, prev))

    def args(t):
        i, path, rel, st, _prev = t
        return (path, rel, prefix, fps, ignore, all_takes, st.st_mtime, st.st_size, extra, inc)

    t_saved = [time.time()]
    n_done = [0]
    _progress(0, len(todo))

    def done(t, res, err):
        nonlocal n_new, n_fail
        i, path, rel, st, prev = t
        n_done[0] += 1
        _progress(n_done[0], len(todo))
        head = "(%d/%d) %s" % (i + 1, len(files), rel)
        if err is not None:
            n_fail += 1
            seen.update(prev)                       # 前のクリップは残す（次の作成で読み直す）
            _log("%s: スキップ (%s)%s" % (head, err, "。前のクリップを残します" if prev else ""))
        else:
            clips, warns, failed = res
            for w in warns:
                _log("%s: %s" % (head, w))
            new_names = set(c[0] for c in clips)
            for n in prev:
                if n in new_names:
                    continue
                if n in failed:                     # 読めなかったテイクは前のクリップを残す（次の作成で読み直す）
                    seen.add(n)
                    _log("%s: 前のクリップ %s を残します" % (head, n))
                else:                               # 読めた結果、テイクが減った・名前が変わった
                    drop(n)
            for name, meta, F, D, C, S, PL, pv in clips:
                c = Clip(name, meta, F, D, C, S, PL)
                c.preview = pv
                idx.add(c)
                seen.add(name)
            n_new += 1
            m = clips[-1][1]
            _log("%s  %d フレーム / 骨 %d / 末端 %d" % (head, m["frames"], m["joints"], len(m["effectors"])))
        if time.time() - t_saved[0] > BUILD_SAVE_SEC:   # 途中で止まっても、そこまでの分が残るように
            idx.save()
            t_saved[0] = time.time()

    workers = default_workers() if workers is None else max(1, int(workers))
    workers = min(workers, len(todo))
    if workers > 1 and not _can_spawn():
        _log("子プロセスを起こせない環境（%s）なので、1 つずつ読みます" % os.path.basename(sys.executable or "?"))
        workers = 1
    pool = None
    if workers > 1:
        try:
            import concurrent.futures as cf
            import multiprocessing
            # spawn に決める（Linux の既定の fork は、ビューアのようにスレッドのあるプロセスを写すと止まることがある。
            # Windows・macOS はもともと spawn）
            pool = cf.ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"))
        except Exception as e:  # プロセスを作れない環境では、1 つずつ読む
            _log("並べて読めないので、1 つずつ読みます (%s)" % e)
    if pool is not None:
        _log("%d 本を %d プロセスで読みます" % (len(todo), workers))
        rest = []
        with pool:
            futs = {pool.submit(_read_file, *args(t)): t for t in todo}
            for f in cf.as_completed(futs):
                t = futs[f]
                try:
                    done(t, f.result(), None)
                except cf.BrokenExecutor:
                    rest.append(t)          # プロセスが落ちたものは、あとで 1 つずつ読み直す
                except Exception as e:  # 1ファイルの失敗で全体を止めない
                    done(t, None, e)
        todo = sorted(rest)
        if todo:
            _log("並べて読めなかった %d 本を、1 つずつ読みます" % len(todo))
    for t in todo:
        try:
            res = _read_file(*args(t))
        except Exception as e:  # 1ファイルの失敗で全体を止めない
            done(t, None, e)
            continue
        done(t, res, None)
    # フォルダの中のファイルだけ（/a/b を作り直すときに /a/bc のクリップを消さない）。置き換えるときは、読んだもののほかすべて
    inside = os.path.normcase(folder.rstrip("\\/") + os.sep)
    rest = [n for n in idx.clips if n not in seen]
    out = [n for n in rest if not os.path.normcase(str(idx.clips[n].get("file", ""))).startswith(inside)]
    if replace or prune:
        for n in rest if replace else set(rest) - set(out):
            drop(n)
    if out and not replace:                         # 0.33.0 までに混ざったもの
        _log("注意: 別のフォルダから作ったクリップが %d 本混ざっています（例: %s）。分けるには、新しい保存先に作ってください"
             % (len(out), idx.clips[out[0]].get("file")))
    idx.build_settings["folder"] = folder
    _carry_over(idx, gone, before)
    idx.save()
    _log("完了: 追加・更新 %d / 変更なし %d / 失敗 %d（%.1f 秒）" % (n_new, n_skip, n_fail, time.time() - t_start))
    return idx


# =============================================================================
#  検索の共通部分
# =============================================================================
def default_weights(groups=None):
    """groups: {"移動": 2.0, "接地": 0.5, ...} で、まとまりごとに重みを変える。"""
    w = np.ones(NF)
    for g, val in (groups or {}).items():
        if g not in FEATURE_GROUPS:
            raise ValueError("不明な重みのまとまり: %s（%s）" % (g, ", ".join(FEATURE_GROUPS)))
        w[FEATURE_GROUPS[g]] = float(val)
    return w


def _z(F, stats, w):
    mu, sd = stats
    return ((np.asarray(F, dtype=float) - mu) / sd) * w


def _center_posture(Z):
    """体型で決まる姿勢の次元から、クリップ（区間）の平均を引く。"""
    Z = np.array(Z, dtype=float, copy=True)
    if len(Z):
        Z[:, POSTURE_DIMS] -= Z[:, POSTURE_DIMS].mean(axis=0)
    return Z


def _prefix(Z):
    c = np.vstack([np.zeros((1, Z.shape[1])), np.cumsum(Z, axis=0)])
    c2 = np.vstack([np.zeros((1, Z.shape[1])), np.cumsum(Z * Z, axis=0)])
    return c, c2


def _seg_summary(c, c2, starts, m):
    """区間 [s, s+m) の要約: 前半の平均・後半の平均・ばらつき"""
    s = np.asarray(starts)
    h = max(m // 2, 1)
    mid, e = s + h, s + m
    a = (c[mid] - c[s]) / h
    b = (c[e] - c[mid]) / max(m - h, 1)
    mean = (c[e] - c[s]) / m
    var = (c2[e] - c2[s]) / m - mean * mean
    return np.hstack([a, b, np.sqrt(np.maximum(var, 0.0))])


def _shift(x, k, fill=np.inf):
    if k <= 0:
        return x
    out = np.empty_like(x)
    out[:k] = fill
    out[k:] = x[:-k]
    return out


def subseq_dtw(cost, penalty=0.1):
    """部分列 DTW。cost: (m, n) クエリ m フレーム × 候補 n フレーム。
    1 ステップでクエリを 1 つ進め、候補を 0〜2 フレーム進める（速さ 0〜2 倍。0 と 2 は少し罰する）。
    戻り値: (平均コスト, 候補の開始, 候補の終了)"""
    m, n = cost.shape
    prev = cost[0].copy()
    start = np.arange(n)
    for i in range(1, m):
        d1, s1 = _shift(prev, 1), _shift(start, 1, 0)
        d0, s0 = prev + penalty, start
        d2, s2 = _shift(prev, 2) + penalty, _shift(start, 2, 0)
        D = np.vstack([d1, d0, d2])
        k = np.argmin(D, axis=0)
        best = D[k, np.arange(n)]
        start = np.choose(k, [s1, s0, s2])
        prev = cost[i] + best
    e = int(np.argmin(prev))
    return float(prev[e] / m), int(start[e]), e


DTW_CELLS = 1500000        # まとめて DTW するときの、1 回の (候補 × クエリ × 候補のフレーム) の大きさ


def _dtw_many(cost, penalty=0.1):
    """subseq_dtw を、同じクエリの B 個の候補についてまとめて行う（Python の繰り返しがクエリの長さぶんだけになる）。
    cost: (m, B, n)。候補の長さが n に足りないところは inf にしておく（候補は後ろへだけ進むので、結果に影響しない）。
    戻り値: (平均コスト, 候補の開始, 候補の終了)（それぞれ (B,)）"""
    m, B, n = cost.shape
    prev = cost[0].copy()
    start = np.tile(np.arange(n), (B, 1))
    for i in range(1, m):
        # 同じ値なら 1 フレーム進む・進まない・2 フレーム進む の順に選ぶ（subseq_dtw と同じ）
        best, src = _shift_right(prev, 1, np.inf), _shift_right(start, 1, 0)
        d = prev + penalty
        t = d < best
        best, src = np.where(t, d, best), np.where(t, start, src)
        d = _shift_right(prev, 2, np.inf) + penalty
        t = d < best
        start = np.where(t, _shift_right(start, 2, 0), src)
        prev = np.where(t, d, best) + cost[i]
    e = np.argmin(prev, axis=1)
    k = np.arange(B)
    return prev[k, e] / m, start[k, e], e


def _shift_right(x, k, fill):
    out = np.empty_like(x)
    out[:, :k] = fill
    out[:, k:] = x[:, :-k]
    return out


def _pair_cost_many(A, B):
    """_pair_cost を、(m, D) と (b, n, D) についてまとめて行う。戻り値: (m, b, n)"""
    b, n, D = B.shape
    X = B.reshape(b * n, D)
    d2 = (A * A).sum(1)[:, None] + (X * X).sum(1)[None, :] - 2.0 * (A @ X.T)
    return np.sqrt(np.maximum(d2, 0.0) / D).reshape(len(A), b, n)


def _score_candidates(query, qz, cands, stats, w, detail_weight):
    """似た動きの検索の 2 段目: 候補 [(d, Clip, 開始, 長さ, 反転)] を DTW で比べる。
    戻り値: 候補の順に、[(スコア, クリップの中の開始, 終了, 同じ骨格か)]"""
    m = len(query)
    pad = max(m // 4, 2)
    mean = {}                                 # クリップごとの、体型で決まる姿勢の次元の平均（_center_posture と同じ）
    groups = {}
    for i, (_, c, s, mm, mir) in enumerate(cands):
        a, b = max(0, s - pad), min(len(c), s + mm + pad)
        same = c.signature == query.signature
        E = c.detail.shape[1]
        use = same and detail_weight > 0 and query.detail.shape[1] == E and E > 0
        groups.setdefault((mir, use), []).append((b - a, i, c, a, b, same))
    out = [None] * len(cands)
    for (mir, use), lst in groups.items():
        Zq, Dq = next((Z, D) for mi, Z, D in qz if mi == mir)
        lst.sort(key=lambda x: x[:2])         # 長さの近いものをまとめて、余白を減らす
        k = 0
        while k < len(lst):
            size = max(1, DTW_CELLS // (m * lst[-1][0]))
            part = lst[k:k + size]
            k += size
            n = part[-1][0]
            F = np.zeros((len(part), n, NF))
            mu = np.zeros((len(part), 1, len(POSTURE_DIMS)))
            for j, (ln, _, c, a, b, _) in enumerate(part):
                F[j, :ln] = c.F[a:b]
                if c.name not in mean:
                    mean[c.name] = _z(c.F, stats, w)[:, POSTURE_DIMS].mean(axis=0)
                mu[j, 0] = mean[c.name]
            Z = _z(F, stats, w)
            Z[:, :, POSTURE_DIMS] -= mu
            cost = _pair_cost_many(Zq, Z)
            if use:
                D = np.zeros((len(part), n, Dq.shape[1]))
                for j, (ln, _, c, a, b, _) in enumerate(part):
                    D[j, :ln] = c.detail[a:b]
                cost += detail_weight * _pair_cost_many(Dq.astype(float), D) / 0.3
            lens = np.array([x[0] for x in part])
            cost[:, np.arange(n)[None, :] >= lens[:, None]] = np.inf
            score, js, je = _dtw_many(cost)
            for j, (_, i, _, a, _, same) in enumerate(part):
                out[i] = (float(score[j]), a + int(js[j]), a + int(je[j]), same)
    return out


def _pair_cost(A, B):
    """(m, D) と (n, D) の行どうしの距離 / sqrt(D)"""
    d2 = (A * A).sum(1)[:, None] + (B * B).sum(1)[None, :] - 2.0 * A @ B.T
    return np.sqrt(np.maximum(d2, 0.0) / A.shape[1])


def _overlap(a0, a1, b0, b1):
    return max(0, min(a1, b1) - max(a0, b0))


def _result(clip, a, b, score, mirrored, same, **kw):
    fr = clip.src_frames
    r = {"clip": clip.name, "file": clip.meta.get("file"), "take": clip.meta.get("take"),
         "start": float(fr[a]), "end": float(fr[min(b, len(fr) - 1)]),
         "start_sec": a / clip.meta["fps"], "end_sec": min(b, len(fr) - 1) / clip.meta["fps"],
         "score": float(score), "mirrored": bool(mirrored), "same_skeleton": bool(same)}
    r.update(kw)
    return r


def _name_test(patterns):
    """名前のパターンのどれかに合うかを調べる関数。ワイルドカードの無いものは集合で調べる
    （ビューアは絞り込んだクリップの名前を全部並べて渡すので、1 つずつ照らすと本数の 2 乗の時間がかかる）"""
    exact, globs = set(), []
    for p in patterns:
        if re.search(r"[*?\[]", re.sub(r"\[[*?\[]\]", "", p)):
            globs.append(p)
        else:
            exact.add(re.sub(r"\[([*?\[])\]", r"\1", p))
    return lambda name: name in exact or any(fnmatch.fnmatchcase(name, p) for p in globs)


def _filter_clips(index, query, same_skeleton=None, exclude=None, include=None):
    out = []
    drop, keep = _name_test(exclude or []), _name_test(include or [])
    for c in index.all():
        same = query is not None and c.signature == query.signature
        if same_skeleton is True and not same:
            continue
        if same_skeleton is False and same:
            continue
        if exclude and drop(c.name):
            continue
        if include and not keep(c.name):
            continue
        out.append(c)
    return out


def _filter_ids(index, query, same_skeleton=None, exclude=None, include=None):
    """_filter_clips と同じ条件で、index.packed() の中の番号を返す。"""
    pos = index.packed()["pos"]
    return [pos[c.name] for c in _filter_clips(index, query, same_skeleton, exclude, include)]


def _pooled(index, P):
    """全クリップの特徴量を、時間の方向に P フレームずつ平均したもの（粗く見るとき用。packed() と同じ形）。
    packed() と一緒に作り直す（インデックスが変わったら捨てる）。"""
    pk = index.packed()
    key = "pool%d" % P
    if key not in pk:
        off, F = pk["off"], pk["F"]
        lens = np.diff(off)
        lp = (lens + P - 1) // P
        offp = np.concatenate([[0], np.cumsum(lp)]).astype(np.int64)
        grp = np.repeat(offp[:-1], lens) + (np.arange(len(F)) - np.repeat(off[:-1], lens)) // P
        if len(F):
            starts = np.flatnonzero(np.r_[True, np.diff(grp) != 0])   # grp は 0, 0, 0, 0, 1, 1, … と並ぶ
            S_ = np.add.reduceat(F, starts, axis=0, dtype=float) / np.diff(np.r_[starts, len(F)])[:, None]
        else:
            S_ = np.zeros((0, F.shape[1]))
        pk[key] = {"off": offp, "F": S_.astype(np.float32)}
    return pk[key]


def _chunks(index, ids, max_rows, pk=None):
    """選んだクリップを、合計の行数が max_rows 前後のまとまりに分けてつなげる。
    pk: packed() の代わりに使う {"off", "F"}（_pooled の結果など）
    戻り値（まとまりごと）: (クリップの番号, まとまりの中の各クリップの開始行, 長さ, つなげた F)"""
    pk = pk or index.packed()
    off = pk["off"]
    ids = np.asarray(ids, dtype=np.int64)
    if not len(ids):
        return
    lens = off[ids + 1] - off[ids]
    group = np.cumsum(lens) // max(int(max_rows), 1)
    for g in np.unique(group):
        k = ids[group == g]
        ln = lens[group == g]
        st = np.concatenate([[0], np.cumsum(ln)[:-1]]).astype(np.int64)
        rows = np.repeat(off[k] - st, ln) + np.arange(int(ln.sum()), dtype=np.int64)
        yield k, st, ln, pk["F"][rows]


def _cumsum0(Z):
    """先頭に 0 の行を足した累積和（列ごとに連続したメモリで計算するほうが速い）"""
    c = np.zeros((len(Z) + 1, Z.shape[1]))
    c[1:] = np.cumsum(np.asfortranarray(Z), axis=0)
    return c


def _window_min(C, loc, st, ln, lo, hi):
    """各行 t について、同じクリップの中の C[t - o]（lo <= o <= hi）の最小値と、その行 t - o。
    同じ値なら o の小さいほう。範囲が無ければ inf。lo・hi は行ごと（ふつうは全部同じ）。"""
    R = len(C)
    if R and lo.min() == lo.max() and hi.min() == hi.max():
        l, h = int(lo[0]), int(hi[0])
        # クリップの前に h 個の inf を挟み、窓がほかのクリップにかからないようにする
        pos = np.arange(R) + np.repeat(np.arange(1, len(st) + 1), ln) * h
        Cp = np.full(R + len(st) * h, np.inf)
        Cp[pos] = C
        # 窓 Cp[pos - h : pos - l + 1] の最小を、長さ 2^k の窓の最小（倍々に作る）2 つから求める
        W = h - l + 1
        k = int(math.floor(math.log2(W)))
        v, q = Cp, np.arange(len(Cp))
        for lv in range(k):
            step = 1 << lv
            v1, q1, v2, q2 = v[:-step], q[:-step], v[step:], q[step:]
            take2 = (v2 < v1) | ((v2 == v1) & (q2 > q1))     # 同じ値なら後ろ（o が小さいほう）
            v, q = np.where(take2, v2, v1), np.where(take2, q2, q1)
        a, b = pos - h, pos - h + W - (1 << k)
        v1, q1, v2, q2 = v[a], q[a], v[b], q[b]
        take2 = (v2 < v1) | ((v2 == v1) & (q2 > q1))
        M, qb = np.where(take2, v2, v1), np.where(take2, q2, q1)
        return M, np.arange(R) - (pos - qb)
    M = np.full(R, np.inf)
    arg = np.zeros(R, dtype=np.int64)
    for o in range(int(lo.min()) if R else 1, (int(hi.max()) if R else 0) + 1):
        if o >= R:
            break
        sh = np.full(R, np.inf)
        sh[o:] = C[:-o]
        sh[(loc < o) | (o < lo) | (o > hi)] = np.inf
        better = sh < M
        M = np.where(better, sh, M)
        arg = np.where(better, np.arange(R) - o, arg)
    return M, arg


def _local_index(st, ln):
    """まとまりの各行の、クリップの中での番号"""
    return np.arange(int(ln.sum()), dtype=np.int64) - np.repeat(st, ln)


def _scan_summaries(index, ids, stats, w, qsum, scales, stride, clip_min=False, pk=None, min_len=6):
    """似た動きの検索の 1 段目: 選んだクリップのすべての窓（長さ scales・間隔 stride）の要約ベクトルとクエリの距離。
    戻り値: clip_min なら ids の順に各クリップの最小の距離。そうでなければ、組（クリップ・長さ）ごとに近い 8 つの
    (距離, クリップの番号, 開始, 長さ, 反転) の配列。"""
    found = []                                            # (d, クリップの番号, 開始, 長さ, 反転)
    dmin = np.full(len(ids), np.inf)
    pos_of = {k: i for i, k in enumerate(ids)}
    max_rows = 5000                                       # 小さく分けたほうがキャッシュに収まって速い
    for k, st, ln, Fc in _chunks(index, ids, max_rows, pk):
        Z = _z(Fc, stats, w)
        pm = np.add.reduceat(Z[:, POSTURE_DIMS], st, axis=0) / ln[:, None]
        Z[:, POSTURE_DIMS] -= np.repeat(pm, ln, axis=0)
        cs = _cumsum0(Z)
        cs2 = _cumsum0(Z * Z)
        # (クリップ, 区間の長さ) の組。クリップより長い長さは、クリップの長さに縮めて 1 回だけ使う
        pc, pmm = [], []
        for sc in scales:
            sel = np.nonzero(ln > sc)[0]
            pc.append(sel)
            pmm.append(np.full(len(sel), sc, dtype=np.int64))
        sel = np.nonzero((ln <= max(scales)) & (ln >= min_len))[0]
        pc.append(sel)
        pmm.append(ln[sel])
        pc, pmm = np.concatenate(pc), np.concatenate(pmm)
        if not len(pc):
            continue
        cnt = (ln[pc] - pmm) // stride + 1
        pr = np.repeat(np.arange(len(pc)), cnt)
        s_loc = (np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)) * stride
        g = st[pc[pr]] + s_loc
        mm = pmm[pr]
        h = np.maximum(mm // 2, 1)
        e = g + mm
        c0, ch, ce = np.take(cs, g, axis=0), np.take(cs, g + h, axis=0), np.take(cs, e, axis=0)
        X = np.empty((len(g), 3 * NF))                    # 窓の要約: 前半の平均・後半の平均・標準偏差
        X[:, :NF] = (ch - c0) / h[:, None]
        X[:, NF:2 * NF] = (ce - ch) / np.maximum(mm - h, 1)[:, None]
        mean = (ce - c0) / mm[:, None]
        del c0, ch, ce
        var = (np.take(cs2, e, axis=0) - np.take(cs2, g, axis=0)) / mm[:, None] - mean * mean
        X[:, 2 * NF:] = np.sqrt(np.maximum(var, 0.0))
        del var, mean
        xx = np.einsum("ij,ij->i", X, X)
        grp_first = np.repeat(np.cumsum(cnt) - cnt, cnt)        # 組（pr）は並んでいる。各組の最初の行
        for mir, q in qsum:
            d = np.sqrt(np.maximum(xx - 2.0 * (X @ q) + float(q @ q), 0.0) / (3 * NF))
            if clip_min:
                cm = np.full(len(k), np.inf)
                np.minimum.at(cm, pc[pr], d)
                ix = [pos_of[int(x)] for x in k]
                dmin[ix] = np.minimum(dmin[ix], cm)
                continue
            o = np.lexsort((d, pr))                       # 組ごとに d の小さい順
            o = o[np.arange(len(o)) - grp_first < 8]      # 組ごとに上位 8 つ
            found.append((d[o], k[pc[pr[o]]], s_loc[o], mm[o], np.full(len(o), mir)))
    if clip_min:
        return dmin
    if found:
        return [np.concatenate(x) for x in zip(*found)]
    return [np.zeros(0)] * 5


# =============================================================================
#  検索 1: 似た動き
# =============================================================================
def search_similar(index, query, top=20, weights=None, speed_range=(0.7, 1.4), mirror=True,
                   detail_weight=1.0, same_skeleton=None, exclude=None, include=None, per_clip=2,
                   candidates=None, upper_position=False, coarse=True):
    """query: Clip（slice で範囲を切ったもの）。似た区間を score の小さい順に返す。
    same_skeleton: None=すべて / True=同じ骨格だけ / False=違う骨格だけ
    detail_weight : 同じ骨格どうしのとき、末端の位置の比較をどれだけ足すか
    upper_position: False なら上の末端の位置の次元（UPPER_POSITION_DIMS）を比べない（腕・翼・首の形で決まり、
                    体型をまたぐと動きより形の差が大きく出るため）coarse        : クリップが多いとき、先に粗く見て近いクリップだけを細かく見る（速い。結果はほぼ変わらない）
    """
    m = len(query)
    if m < 6:
        raise ValueError("クエリが短すぎます（%d フレーム）" % m)
    stats = index.stats()
    w = np.ones(NF) if weights is None else np.array(weights, dtype=float)
    if not upper_position:
        w[UPPER_POSITION_DIMS] = 0.0
    variants = [(False, query.F, query.detail)]
    if mirror:
        variants.append((True, mirror_features(query.F), mirror_detail(query.detail, query.mirror_perm)))
    qz = [(mir, _center_posture(_z(F, stats, w)), D) for mir, F, D in variants]
    qsum = [(mir, _seg_summary(*_prefix(Z), [0], m)[0]) for mir, Z, _ in qz]
    scales = sorted(set(max(6, int(round(m * s))) for s in np.linspace(speed_range[0], speed_range[1], 5)))
    stride = max(1, m // 8)
    qname = query.name
    qslice = query.meta.get("slice")

    # 1段目: 要約ベクトルで候補を集める（クリップをまとめて計算する）
    K = candidates or max(top * 4, 40)
    pk = index.packed()
    ids = _filter_ids(index, query, same_skeleton, exclude, include)
    order_of = {k: i for i, k in enumerate(ids)}          # 同点のときの並び（今までと同じ、名前の順）
    # クリップが多いときは、先に粗く（窓をまばらに・長さを少なく）見て、近いクリップだけを細かく見る
    keep = max(COARSE_KEEP, COARSE_KEEP_PER_CAND * K)
    if coarse and len(ids) > keep:
        # COARSE_STRIDE フレームずつ平均した特徴量で、窓の長さも間隔もその単位にする
        P = COARSE_STRIDE
        cs_ = sorted(set(max(2, int(round(sc / P))) for sc in (scales[::2] if len(scales) > 2 else scales)))
        dmin = _scan_summaries(index, ids, stats, w, qsum, cs_, stride, clip_min=True, pk=_pooled(index, P),
                               min_len=max(2, 6 // P))
        sel = np.argsort(dmin, kind="stable")[:keep]
        ids = [ids[i] for i in sorted(sel)]
    fd, fk, fs, fm, fmir = _scan_summaries(index, ids, stats, w, qsum, scales, stride)
    # クリップごとに、重なる区間を除いて残す。最小の d の小さいクリップから見て、上位 K に入りえなくなったら止める
    o = np.lexsort((fmir, fm, fs, fd, fk))
    fd, fk, fs, fm, fmir = fd[o], fk[o], fs[o], fm[o], fmir[o]
    bounds = np.flatnonzero(np.diff(fk)) + 1 if len(fk) else np.zeros(0, dtype=int)
    starts_ = np.concatenate([[0], bounds]).astype(int) if len(fk) else np.zeros(0, dtype=int)
    ends_ = np.concatenate([bounds, [len(fk)]]).astype(int) if len(fk) else np.zeros(0, dtype=int)
    clip_order = sorted(range(len(starts_)), key=lambda j: (fd[starts_[j]], order_of[int(fk[starts_[j]])]))
    cands, worst = [], []                                  # worst: 残した d の小さい K 個（符号を逆にした最大ヒープ）
    for j in clip_order:
        i0, i1 = starts_[j], ends_[j]
        if len(worst) >= K and fd[i0] > -worst[0]:
            break
        c = index.get(pk["names"][int(fk[i0])])
        kept = []
        for i in range(i0, i1):
            d, s_, mm_, mir = float(fd[i]), int(fs[i]), int(fm[i]), bool(fmir[i])
            if c.name == qname and qslice and _overlap(s_, s_ + mm_, qslice[0], qslice[1]) > 0.3 * mm_:
                continue
            if any(_overlap(s_, s_ + mm_, s2, s2 + m2) > 0.5 * min(mm_, m2) for _, s2, m2, _ in kept):
                continue
            kept.append((d, s_, mm_, mir))
            if len(kept) >= per_clip * 2:
                break
        for n_, (d, s_, mm_, mir) in enumerate(kept):
            cands.append((d, order_of[int(fk[i0])], n_, c, s_, mm_, mir))
            heapq.heappush(worst, -d)
            if len(worst) > K:
                heapq.heappop(worst)
    cands.sort(key=lambda x: x[:3])
    cands = [(d, c, s_, mm_, mir) for d, _, _, c, s_, mm_, mir in cands[:K]]

    # 2段目: DTW で並べ替え
    results = [_result(c, a, b, score, mir, same, prefilter=d0) for (d0, c, _, _, mir), (score, a, b, same)
               in zip(cands, _score_candidates(query, qz, cands, stats, w, detail_weight))]
    results.sort(key=lambda r: r["score"])
    out, per = [], {}                                      # per: クリップごとの、残した結果
    for r in results:
        mine = per.setdefault(r["clip"], [])
        if len(mine) >= per_clip:
            continue
        if any(_overlap(o["start"], o["end"], r["start"], r["end"]) >
               0.5 * min(o["end"] - o["start"], r["end"] - r["start"]) for o in mine):
            continue
        mine.append(r)
        out.append(r)
        if len(out) >= top:
            break
    return out


# =============================================================================
#  検索 2: 複数ポーズを順に満たす動き
# =============================================================================
def poses_from_clip(clip, frames):
    """クリップの中のフレーム（元ファイルのフレーム番号）→ ポーズのリスト"""
    out = []
    for f in frames:
        i = clip.frame_to_index(f)
        out.append({"F": clip.F[i].astype(float), "detail": clip.detail[i].astype(float),
                    "signature": clip.signature, "mirror_perm": clip.mirror_perm, "frame": float(f),
                    "clip": clip.name, "index": i})
    return out


def search_poses(index, poses, min_gap=0.0, max_gap=2.0, top=20, weights=None, velocity_weight=0.3,
                 detail_weight=1.0, mirror=True, same_skeleton=None, exclude=None, include=None, per_clip=1,
                 exclude_self=True):
    """poses: poses_from_clip の結果。各ポーズを順番どおりに、間隔 min_gap〜max_gap 秒で満たす区間を探す。
    min_gap / max_gap は数値（全区間共通）か、ポーズの数 - 1 個のリスト。"""
    n = len(poses)
    if n < 1:
        raise ValueError("ポーズがありません")
    stats = index.stats()
    w = np.ones(NF) if weights is None else np.asarray(weights, dtype=float).copy()
    w[VELOCITY_DIMS] *= velocity_weight
    gmin = list(min_gap) if isinstance(min_gap, (list, tuple)) else [min_gap] * max(n - 1, 0)
    gmax = list(max_gap) if isinstance(max_gap, (list, tuple)) else [max_gap] * max(n - 1, 0)
    sig = poses[0].get("signature")
    variants = [False, True] if mirror else [False]

    class _Q(object):
        signature = sig
    pk = index.packed()
    ids = _filter_ids(index, _Q, same_skeleton, exclude, include)
    order_of = {k: i for i, k in enumerate(ids)}
    zq = {mir: [_z((mirror_features(p["F"]) if mir else p["F"])[None, :], stats, w)[0] for p in poses]
          for mir in variants}
    dq = {mir: [mirror_detail(p["detail"][None, :], np.asarray(p["mirror_perm"]))[0] if mir else p["detail"]
                for p in poses] for mir in variants}
    results = []
    best = []                     # スコアの小さい top 個（符号を逆にした最大ヒープ）
    for k, st, ln, Fc in _chunks(index, ids, 50000):
        clips = [index.get(pk["names"][int(i)]) for i in k]
        Zc = _z(Fc, stats, w)
        R = len(Zc)
        loc = _local_index(st, ln)
        fps_r = np.repeat(np.array([c.meta["fps"] for c in clips], dtype=float), ln)
        same_c = np.array([c.signature == sig for c in clips], dtype=bool)
        # 末端の位置を比べるのは、同じ骨格で末端の数も同じクリップだけ（同じ骨格でも、最初の姿勢で末端の判定が変わることがある）
        ed = len(poses[0]["detail"])
        det_c = same_c & np.array([c.detail.shape[1] == ed for c in clips], dtype=bool)
        use_detail = detail_weight > 0 and bool(det_c.any()) and ed > 0
        if use_detail:
            same_rows = np.repeat(det_c, ln)
            Dc = np.concatenate([clips[j].detail for j in np.flatnonzero(det_c)]).astype(float)
        # 距離はまとめて行列の積で: |z - q|^2 = |z|^2 - 2 z・q + |q|^2（ポーズと反転の組をいっぺんに）
        combos = [(mir, i) for mir in variants for i in range(n)]
        zz = np.einsum("ij,ij->i", Zc, Zc)
        Qm = np.stack([zq[mir][i] for mir, i in combos], axis=1)
        Dz = np.sqrt(np.maximum(zz[:, None] - 2.0 * (Zc @ Qm) + (Qm * Qm).sum(axis=0)[None, :], 0.0) / NF)
        if use_detail:
            dd = np.einsum("ij,ij->i", Dc, Dc)
            Qd = np.stack([dq[mir][i] for mir, i in combos], axis=1)
            Dd = np.sqrt(np.maximum(dd[:, None] - 2.0 * (Dc @ Qd) + (Qd * Qd).sum(axis=0)[None, :], 0.0) / ed)
            Dz[same_rows] += detail_weight * Dd / 0.3
        Cm, backm = {}, {}
        for mir in variants:
            dist = [Dz[:, combos.index((mir, i))] for i in range(n)]
            C = dist[0].copy()
            back = []
            for i in range(1, n):
                lo = np.maximum(1, np.floor(gmin[i - 1] * fps_r)).astype(np.int64)
                hi = np.maximum(lo, np.ceil(gmax[i - 1] * fps_r)).astype(np.int64)
                M, arg = _window_min(C, loc, st, ln, lo, hi)
                C = dist[i] + M
                back.append(arg)
            Cm[mir], backm[mir] = C, back
        cmin = np.minimum.reduce([np.minimum.reduceat(Cm[mir], st) for mir in variants])
        for j in sorted(range(len(k)), key=lambda j: (cmin[j], order_of[int(k[j])])):
            if len(best) >= top and cmin[j] / n > -best[0]:
                break
            c, a0, T = clips[j], int(st[j]), int(ln[j])
            fps = c.meta["fps"]
            same = bool(same_c[j])
            best_for_clip = []
            for mir in variants:
                C = Cm[mir][a0:a0 + T]
                order = np.argsort(C)
                for e in order:
                    if not np.isfinite(C[e]):
                        break
                    path = [int(e)]
                    for arg in reversed(backm[mir]):
                        path.append(int(arg[a0 + path[-1]]) - a0)
                    path.reverse()
                    if any(_overlap(path[0], path[-1] + 1, r[1][0], r[1][-1] + 1) > 0 for r in best_for_clip):
                        continue
                    if exclude_self and c.name == poses[0].get("clip") and \
                            _overlap(path[0], path[-1] + 1, poses[0]["index"], poses[-1]["index"] + 1) > 0:
                        continue
                    best_for_clip.append((float(C[e]) / n, path, mir))
                    if len(best_for_clip) >= per_clip * 2:
                        break
            best_for_clip.sort(key=lambda x: x[0])
            for score, path, mir in best_for_clip[:per_clip]:
                pad = int(0.25 * fps)
                a, b = max(0, path[0] - pad), min(T - 1, path[-1] + pad)
                r = _result(c, a, b, score, mir, same, pose_frames=[float(c.src_frames[q]) for q in path])
                results.append((score, order_of[int(k[j])], len(results), r))
                heapq.heappush(best, -score)
                if len(best) > top:
                    heapq.heappop(best)
    results.sort(key=lambda x: x[:3])
    return [r for _, _, _, r in results[:top]]



# =============================================================================
#  タグ付け
# =============================================================================
TAG_RULES = {
    "idle_speed": 0.15,       # 脚の長さ/秒 未満で「静止」
    "idle_energy": 0.35,
    "walk_max": 3.0,          # これ以上なら（空中が無くても）「走り」
    "run_flight": 0.08,       # 0.6 秒の中で空中の割合がこれ以上なら「走り」
    "jump_air": 0.25,         # 秒。これ以上続く空中は「ジャンプ」
    "turn_angle": 350.0,      # 度。同じ向きに回り続けてこれ以上（1 回転。ならしと区間の端で少し小さく測るぶんを引く）で「旋回」
    "turn_min_rate": 0.3,     # rad/秒。これより速く回っている間を、ひと続きの回転とみなす
    "backward": 0.3,          # 脚の長さ/秒。正面と逆へこれより速く動くと「後退」
    "strafe": 0.3,            # 脚の長さ/秒。横の速さが前後より大きく、これより速いと「横移動」
    "crouch": 0.7,            # ハブの高さ / 脚の長さ がこれ未満で「しゃがみ」
    "prone": 0.35,            # これ未満で「伏せ」
    "action_speed": 1.5,      # 上の末端の速さ（脚の長さ/秒）がこれ以上で「上半身の動作」
    "min_dur": 0.25,          # 秒
    "fill_gap": 0.15,         # 秒
}
TAG_NAMES = ("静止", "歩き", "走り", "ジャンプ", "旋回", "後退", "横移動", "しゃがみ", "伏せ", "上半身の動作", "ループ", "単発")
LOOP_TAGS = ("ループ", "単発")   # クリップ全体に付ける（末尾から冒頭へそのままつながるか。transition.loop_check）


def _smooth(x, k):
    if k <= 1 or len(x) < k:
        return x
    pad = np.concatenate([np.repeat(x[:1], k // 2), x, np.repeat(x[-1:], k - 1 - k // 2)])
    c = np.concatenate([[0.0], np.cumsum(pad)])
    return (c[k:] - c[:-k]) / k


def _dilate(mask, k):
    out = mask.copy()
    for o in range(1, k + 1):
        out[o:] |= mask[:-o]
        out[:-o] |= mask[o:]
    return out


def _segments(mask, fps, min_dur, fill_gap):
    mask = np.asarray(mask, dtype=bool).copy()
    T = len(mask)
    g = int(round(fill_gap * fps))
    i = 0
    while i < T:                      # 短い切れ目を埋める
        if not mask[i]:
            j = i
            while j < T and not mask[j]:
                j += 1
            if 0 < i and j < T and j - i <= g:
                mask[i:j] = True
            i = j
        else:
            i += 1
    segs = []
    i = 0
    while i < T:
        if mask[i]:
            j = i
            while j < T and mask[j]:
                j += 1
            if (j - i) / fps >= min_dur:
                segs.append((i, j - 1))
            i = j
        else:
            i += 1
    return segs


def front_velocity(clip):
    """ハブの水平の速さを、ファイルの正面（ふつうは Z+）を前とした (前, 左) で返す（L/秒、フレームごと）。
    アニメーションはファイルの正面を向いて作られることが多いので、クリップの冒頭の体の向きをファイルの正面と
    みなす。その後の向きの変化（旋回）は体の向きから取るので、振り向いてから歩く動きは前進のまま。
    体の向きの推定（左右の組から求める）が冒頭からずれていても、前進・後退・横移動を取り違えない。
    冒頭の体の向き（meta の yaw0）が無いクリップは、体の向きに対する速さをそのまま返す"""
    F = clip.F
    d = clip.meta.get("yaw0")
    if d is None:
        return F[:, 0].astype(float), F[:, 1].astype(float)
    c, s = math.cos(d), math.sin(d)
    vf, vl = F[:, 0].astype(float), F[:, 1].astype(float)
    return vf * c - vl * s, vf * s + vl * c


def _full_turns(yaw_rate, fps, r):
    """同じ向きに回り続けて、r["turn_angle"] 度以上回った区間のマスク（「旋回」は 1 回転以上だけに付ける）"""
    yaw_rate = np.asarray(yaw_rate, dtype=float)
    T = len(yaw_rate)
    out = np.zeros(T, dtype=bool)
    k = max(1, int(round(0.3 * fps)))
    ys = _smooth(yaw_rate, k)
    pad = k // 2 + 1                                # ならしで端がぼやけるぶん、角度は少し広く測る
    for sign in (1.0, -1.0):
        for a, b in _segments(sign * ys > r["turn_min_rate"], fps, 0.0, 0.3):
            a0, b0 = max(0, a - pad), min(T, b + pad + 1)
            seg = sign * yaw_rate[a0:b0]
            if math.degrees(seg[seg > 0].sum() / fps) >= r["turn_angle"]:
                out[a:b + 1] = True
    return out


def auto_tags(clip, rules=None):
    """ルールによる自動タグ。戻り値: [{"tag", "start", "end"}]（元ファイルのフレーム番号）"""
    r = dict(TAG_RULES)
    r.update(rules or {})
    F = clip.F.astype(float)
    fps = clip.meta["fps"]
    k = max(1, int(round(0.3 * fps)))
    s = clip.meta["L"] / max(clip.meta["leg_len"], 1e-9)          # L 単位 → 脚の長さ単位
    has_lower = clip.meta.get("n_lower", 0) > 0
    ff, fl = front_velocity(clip)
    vf, vl = _smooth(ff, k) * s, _smooth(fl, k) * s
    speed = np.hypot(vf, vl)
    energy = _smooth(F[:, 15], k) * s
    yaw = _smooth(F[:, 3], k)
    hr = _smooth(F[:, 4], k) * s
    air = F[:, 16] > 0.5 if has_lower else np.zeros(len(F), dtype=bool)
    air_frac = _smooth(air.astype(float), max(1, int(round(0.6 * fps))))
    act = _smooth(F[:, 11], 3) * s
    jump = np.zeros(len(F), dtype=bool)
    for a, b in _segments(air, fps, r["jump_air"], 0.0):
        pad = int(round(0.15 * fps))
        jump[max(0, a - pad):b + pad + 1] = True
    moving = speed >= r["idle_speed"]
    run = has_lower & moving & ~jump & ((air_frac >= r["run_flight"]) | (speed >= r["walk_max"]))
    masks = {
        "静止": (speed < r["idle_speed"]) & (energy < r["idle_energy"]) & (np.abs(yaw) < 0.3),
        "歩き": (has_lower & moving & ~run & ~jump) if has_lower else np.zeros(len(F), dtype=bool),
        "走り": run,
        "ジャンプ": jump,
        "旋回": _full_turns(F[:, 3], fps, r),
        "後退": (vf < -r["backward"]) & (speed > r["idle_speed"]),
        "横移動": (np.abs(vl) > np.abs(vf)) & (speed > r["strafe"]),
        "しゃがみ": has_lower & (hr < r["crouch"]) & (hr >= r["prone"]) & ~air,
        "伏せ": hr < r["prone"],
        "上半身の動作": _dilate(act > r["action_speed"], int(round(0.15 * fps))) & (speed < 0.3),
    }
    out = []
    for tag, m in masks.items():
        md = 0.5 if tag == "静止" else r["min_dur"]
        for a, b in _segments(m, fps, md, r["fill_gap"]):
            out.append({"tag": tag, "start": float(clip.src_frames[a]), "end": float(clip.src_frames[b]),
                        "source": "auto"})
    lp = loop_check(clip)
    if lp is not None:
        out.append({"tag": LOOP_TAGS[0] if lp["loop"] else LOOP_TAGS[1], "start": float(clip.src_frames[0]),
                    "end": float(clip.src_frames[-1]), "source": "auto"})
    out.sort(key=lambda t: (t["start"], t["tag"]))
    return out


def loop_check(clip):
    """末尾から冒頭へそのままつながるか（transition.loop_check）。transition.py が無いとき（このファイルだけを
    写して使うとき）は None"""
    try:
        from . import transition as tr
    except ImportError:
        try:
            import transition as tr
        except ImportError:
            return None
    return tr.loop_check(clip)


# tags.json を「読み直す → 一部を変える → 保存する」までを 1 つにまとめるロック。
# ビューアの手動編集と、裏で動く自動タグ・提案が、互いの変更を古い中身で上書きしないようにする。
TAG_LOCK = threading.RLock()


def _write_json(path, data):
    """JSON を一時ファイルに書いてから置き換える（一時ファイルは書く人ごとに別の名前にする）。"""
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


class TagStore(object):
    """インデックスのフォルダの tags.json。user = 人が付けたタグ、auto = ルール、suggested = 提案。"""

    def __init__(self, index_dir):
        self.path = os.path.join(index_dir, "tags.json")
        self.data = {"user": {}, "auto": {}, "suggested": {}}
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                self.data.update(json.load(f))

    def save(self):
        _write_json(self.path, self.data)

    def add(self, clip, start, end, tag):
        self.data["user"].setdefault(clip, []).append({"tag": tag, "start": float(start), "end": float(end),
                                                        "source": "user"})

    def remove(self, clip, tag, start=None):
        lst = self.data["user"].get(clip, [])
        self.data["user"][clip] = [t for t in lst if not (t["tag"] == tag and (start is None or t["start"] == start))]

    def accept(self, clip, tag, start=None):
        """提案を人のタグとして採用する。"""
        sug = self.data["suggested"].get(clip, [])
        keep = []
        for t in sug:
            if t["tag"] == tag and (start is None or abs(t["start"] - float(start)) < 1e-6):
                self.add(clip, t["start"], t["end"], tag)
            else:
                keep.append(t)
        self.data["suggested"][clip] = keep

    def all_tags(self, sources=("user", "auto", "suggested")):
        for src in sources:
            for clip, lst in self.data.get(src, {}).items():
                for t in lst:
                    yield clip, t

    def find(self, tag, sources=("user", "auto", "suggested")):
        out = [dict(t, clip=c) for c, t in self.all_tags(sources) if t["tag"] == tag]
        order = {"user": 0, "auto": 1, "suggested": 2}
        out.sort(key=lambda t: (order.get(t.get("source"), 3), -t.get("confidence", 1.0), t["clip"], t["start"]))
        return out

    def tag_names(self):
        return sorted({t["tag"] for _, t in self.all_tags()})


def tag_store(index):
    """インデックスのタグ。index に tag_store() があればそれを使う（複数のインデックスをまとめたときなど）。"""
    f = getattr(index, "tag_store", None)
    return f() if callable(f) else TagStore(index.dir)


def save_tag_section(index, src, value):
    """tags.json の src（"auto"・"suggested" など）だけを value にして保存する。
    ほかの領域（人が付けたタグなど）は、保存の直前に読み直した最新の中身を残す。"""
    with TAG_LOCK:
        store = tag_store(index)
        old = store.data.get(src) or {}
        # 古い版なので検索から外しているクリップのものは、計算できないので前のまま残す
        keep = {n: old[n] for n in getattr(index, "hidden", {}) if n in old}
        store.data[src] = dict(keep, **value)
        store.save()
        return store


def tag_index_auto(index, rules=None):
    auto = {}
    clips = list(index.all())
    for k, c in enumerate(clips):            # 重い計算はロックの外で行う
        _progress(k, len(clips))
        tags = auto_tags(c, rules)
        if tags:
            auto[c.name] = tags
    _progress(len(clips), len(clips))
    return save_tag_section(index, "auto", auto)


SUGGEST_SAMPLE = 500        # タグの提案: ふつうの動きとの近さ（スコアの中央値）を見積もるクリップの数。これ以下なら全部を比べる
SUGGEST_CANDIDATES = 400    # タグの提案: まず細かく比べる、近い区間の数。遠い側にも合いそうなものがあれば、すべてを比べる
SUGGEST_MARGIN = 1.25       # タグの提案: 「合いそう」とみなすスコアの余裕（一致度の下限に当たるスコアの何倍まで見るか）


def _spread_example(index, q, min_confidence):
    """タグの例 q に似た区間を集める。戻り値: (search_similar の結果, 全クリップのスコアの中央値)。近い区間が無ければ ([], 0)。
    クリップが多いときは、中央値を一部のクリップから見積もり、一致度が min_confidence に届く区間が、
    近い SUGGEST_CANDIDATES 個の遠い側にはもう無ければ、そこで止める（すべてを細かく比べると、例の数だけ長くかかるため）。
    まだありそうなら、すべてのクリップを比べる。"""
    n = len(index.clips)

    def search(k, clips, **kw):
        return search_similar(index, q, top=8 * clips, per_clip=8, candidates=k, upper_position=True, **kw)

    def middle(res):
        best = {}
        for r in res:
            best[r["clip"]] = min(best.get(r["clip"], np.inf), r["score"])
        return float(np.median(list(best.values()))) if len(res) >= 3 else 0.0
    if n <= SUGGEST_SAMPLE:
        res = search(16 * n, n)
        return res, middle(res)
    pick = np.random.default_rng(0).choice(n, SUGGEST_SAMPLE, replace=False)      # 毎回同じクリップを選ぶ
    names = index.names()
    names = [re.sub(r"([*?\[])", r"[\1]", names[i]) for i in pick]
    bg = middle(search(16 * SUGGEST_SAMPLE, SUGGEST_SAMPLE, include=names))
    res = search(SUGGEST_CANDIDATES, n)
    far = sorted(res, key=lambda r: r["prefilter"])[-max(1, len(res) // 4):]
    if any(r["score"] < bg * (1.0 - min_confidence) * SUGGEST_MARGIN for r in far):
        res = search(16 * n, n)
        bg = middle(res)
    return res, bg


def suggest_tags(index, min_confidence=0.7, max_per_example=None):
    """人が付けたタグ（user）を、似た動きの区間に広げて提案（suggested）を作る。
    タグの付いた区間をそれぞれクエリにして「似た動きの検索」を行い（短い動作もそのままの長さで比べる）、
      一致度（confidence） = 1 - (その区間のスコア / 全クリップのスコアの中央値)
    とする（ふつうの動きと比べて、どれだけ近いか）。同じタグの例が複数あれば、一番高い一致度を使う。
    一致度は相対的な値で、正しい確率として校正したものではない。"""
    user = tag_store(index).data["user"]      # 計算に使う人のタグ（保存のときは読み直す）
    examples = [(cn, t) for cn, lst in user.items() for t in lst if cn in index.clips]
    if not examples:
        _log("人が付けたタグがありません。先に tag add でタグを付けてください。")
        return save_tag_section(index, "suggested", {})
    hits = {}                                # (tag, clip) → [[start, end, conf, n]]
    for k, (cn, t) in enumerate(examples):
        _progress(k, len(examples))
        c = index.get(cn)
        a, b = c.frame_to_index(t["start"]), c.frame_to_index(t["end"]) + 1
        if b - a < 6:
            mid = (a + b) // 2
            a, b = max(0, mid - 3), min(len(c), mid + 3)
        if b - a < 6:
            continue
        q = c.slice(a, b)
        res, bg = _spread_example(index, q, min_confidence)
        if bg <= 1e-9:
            continue
        for r in res[:max_per_example or len(res)]:
            conf = 1.0 - r["score"] / bg
            if conf < min_confidence:
                continue
            if any(u_["tag"] == t["tag"] and _overlap(r["start"], r["end"], u_["start"], u_["end"]) >
                   0.5 * max(r["end"] - r["start"], 1e-9) for u_ in user.get(r["clip"], [])):
                continue
            lst = hits.setdefault((t["tag"], r["clip"]), [])
            for h in lst:
                if _overlap(h[0], h[1], r["start"], r["end"]) > 0:
                    h[0], h[1] = min(h[0], r["start"]), max(h[1], r["end"])
                    h[2] = max(h[2], conf)
                    h[3] += 1
                    break
            else:
                lst.append([r["start"], r["end"], conf, 1])
    _progress(len(examples), len(examples))
    n_sug = 0
    sug = {}
    for (tag, cn), lst in sorted(hits.items()):
        for s0, e0, conf, cnt in lst:
            sug.setdefault(cn, []).append(
                {"tag": tag, "start": float(s0), "end": float(e0), "source": "suggested",
                 "confidence": round(float(conf), 3), "examples": int(cnt)})
            n_sug += 1
    store = save_tag_section(index, "suggested", sug)
    _log("提案 %d 件（タグの例 %d 件から）" % (n_sug, len(examples)))
    return store


# =============================================================================
#  コマンドライン
# =============================================================================
def _load_query(index, q, take=0, prefix=None):
    if os.path.exists(q):
        return clip_from_fbx(q, take=take, prefix=prefix)
    if index is not None and q in index.clips:
        return index.get(q)
    raise SystemExit("クエリが見つかりません（FBX のパスか、インデックス内のクリップ名）: %s" % q)


def _fmt(r, i):
    extra = ""
    if "pose_frames" in r:
        extra = "  ポーズ: " + ", ".join("%.0f" % f for f in r["pose_frames"])
    return "%3d. %.3f  %s  %.0f〜%.0f%s%s%s" % (
        i + 1, r["score"], r["clip"], r["start"], r["end"], "  [左右反転]" if r["mirrored"] else "",
        "" if r["same_skeleton"] else "  [別の骨格]", extra)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="motion_search", description="骨格をまたぐモーション検索")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build", help="インデックス作成")
    p.add_argument("folder")
    p.add_argument("index")
    p.add_argument("--prefix", default=None, help="骨の名前の prefix（省略可）")
    p.add_argument("--force", action="store_true", help="すべて作り直す")
    p.add_argument("--first-take-only", action="store_true")
    p.add_argument("--include", default=None,
                   help="使う骨の名前（ワイルドカード。; で区切って複数。例: \"*hips*;*spine*;*leg*;*arm*;*hand*;*foot*;*head*;*neck*\"）。"
                        "合う骨だけを残す。インデックスに保存し、省略すると前のものを使う")
    p.add_argument("--ignore", default=None,
                   help="除外する骨の名前（ワイルドカード。; で区切って複数。例: \"*finger*;*_weapon*\"）。インデックスに保存し、省略すると前のものを使う")
    p.add_argument("--replace", action="store_true",
                   help="別のフォルダから作ったインデックスを、このフォルダのクリップだけに置き換える（同じ名前のクリップのタグは引き継ぐ）")
    p.add_argument("--workers", type=int, default=None, help="FBX を並べて読むプロセスの数（既定: CPU のコア数、8 まで。1 で並べない）")
    p = sub.add_parser("info", help="インデックスの概要")
    p.add_argument("index")
    p = sub.add_parser("skeleton", help="FBX の骨格の自動判定を表示")
    p.add_argument("fbx")
    p.add_argument("--prefix", default=None)
    for name in ("similar", "poses"):
        p = sub.add_parser(name, help="似た動きの検索" if name == "similar" else "複数ポーズの検索")
        p.add_argument("index")
        p.add_argument("query", help="FBX のパスか、インデックス内のクリップ名")
        p.add_argument("--take", type=int, default=0)
        p.add_argument("--top", type=int, default=20)
        p.add_argument("--no-mirror", action="store_true")
        g = p.add_mutually_exclusive_group()
        g.add_argument("--same-skeleton", action="store_true", help="同じ骨格だけ")
        g.add_argument("--other-skeletons", action="store_true", help="違う骨格だけ")
        p.add_argument("--weight", action="append", default=[], help="例: 移動=2 / 接地=0.5")
        p.add_argument("--json", action="store_true", help="結果を JSON で出力")
        if name == "similar":
            p.add_argument("--start", type=float, default=None, help="元ファイルのフレーム番号")
            p.add_argument("--end", type=float, default=None)
        else:
            p.add_argument("--at", type=float, nargs="+", required=True, help="ポーズにするフレーム番号（順番どおり）")
            p.add_argument("--min-gap", type=float, default=0.0, help="秒")
            p.add_argument("--max-gap", type=float, default=2.0, help="秒")
    p = sub.add_parser("tag", help="タグ付け")
    p.add_argument("action", choices=["auto", "add", "remove", "suggest", "accept", "find", "list"])
    p.add_argument("index")
    p.add_argument("args", nargs="*")
    p.add_argument("--min-confidence", type=float, default=0.7,
                   help="提案に出す一致度の下限（0〜1。ほかのクリップと比べた相対的な近さで、確率ではない）")
    a = ap.parse_args(argv)

    if a.cmd == "build":
        try:
            build_index(a.folder, a.index, prefix=a.prefix, force=a.force, all_takes=not a.first_take_only, extra_ignore=a.ignore,
                        include=a.include, workers=a.workers, replace=a.replace)
        except OtherFolderError as e:
            sys.exit(str(e).replace("（replace）", "（--replace）"))
        return
    if a.cmd == "skeleton":
        c = clip_from_fbx(a.fbx, prefix=a.prefix)
        print(c.body.describe())
        print("脚（下の末端）: " + (", ".join(e for e, l in zip(c.meta["effectors"], c.meta["lower"]) if l) or "なし"))
        if c.meta.get("not_legs"):
            print("脚にしなかった末端: " + ", ".join("%s（%s）" % kv for kv in c.meta["not_legs"].items()))
        return
    idx = MotionIndex(a.index)
    if idx.hide_stale():
        print("古い版の特徴量のクリップ %d 本を外しています。build で作り直してください" % len(idx.hidden), file=sys.stderr)
    if a.cmd == "info":
        print(idx.summary())
        return
    if a.cmd in ("similar", "poses"):
        w = default_weights({kv.split("=")[0]: float(kv.split("=")[1]) for kv in a.weight})
        same = True if a.same_skeleton else (False if a.other_skeletons else None)
        q = _load_query(idx, a.query, a.take)
        if a.cmd == "similar":
            q = q.slice_frames(a.start, a.end)
            res = search_similar(idx, q, top=a.top, weights=w, mirror=not a.no_mirror, same_skeleton=same)
        else:
            res = search_poses(idx, poses_from_clip(q, a.at), min_gap=a.min_gap, max_gap=a.max_gap, top=a.top,
                               weights=w, mirror=not a.no_mirror, same_skeleton=same)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1))
        else:
            for i, r in enumerate(res):
                print(_fmt(r, i))
        return
    if a.cmd == "tag":
        store = TagStore(idx.dir)
        if a.action == "auto":
            store = tag_index_auto(idx)
            n = sum(len(v) for v in store.data["auto"].values())
            print("自動タグ %d 件" % n)
        elif a.action == "add":
            clip, s, e, tag = a.args
            store.add(clip, float(s), float(e), tag)
            store.save()
        elif a.action == "remove":
            store.remove(a.args[0], a.args[1])
            store.save()
        elif a.action == "suggest":
            suggest_tags(idx, min_confidence=a.min_confidence)
        elif a.action == "accept":
            store.accept(a.args[0], a.args[1], float(a.args[2]) if len(a.args) > 2 else None)
            store.save()
        elif a.action == "find":
            for t in store.find(a.args[0]):
                print("%-9s %s  %.0f〜%.0f%s" % (t.get("source"), t["clip"], t["start"], t["end"],
                                                 "  一致度 %.2f" % t["confidence"] if "confidence" in t else ""))
        elif a.action == "list":
            for t in store.tag_names():
                print("%s  %d 件" % (t, len(store.find(t))))


if __name__ == "__main__":
    main()
