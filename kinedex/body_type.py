# -*- coding: utf-8 -*-
"""
body_type.py ― 骨格を「人型・準人型・非人型」に分ける

  人型  : 脚 2 本・腕 2 本・頭が 1 つで、立った姿勢で胴が縦を向く。
  準人型: 手足の役割は人型と同じだが、尾・翼・追加の腕があったり、比率が大きく違ったりする（獣人・翼のあるキャラなど）。
          決めきれないものもここに寄せる。
  非人型: 脚が 0 本・3 本以上、腕が無い、胴が水平など（四足・鳥・虫・蛇など）。

手がかりは 2 つ。
  1. 骨の構造（主）: 脚・腕の本数、胴と頭の向き、腕と脚の長さの比、余分な枝（尾・翼など）。
     指・顔・髪の骨のあるなしで区分が変わらないように、腕・脚の枝の中の骨（指）と、頭の枝の中の骨（顔・髪・耳）は数えない。
     髪・スカート・マントなど、名前で分かる飾りの骨も数えない。
  2. ファイル名・フォルダ名（従）: human / dog / werewolf などの言葉。
     構造と名前が同じならそれ、構造が準人型なら名前に従い、構造と名前が食い違えば準人型にする。

手で直した区分は、インデックスのフォルダの body_types.json に骨格（signature）ごとに保存し、自動の判定より優先する。
骨の位置はプレビュー（preview.npz）の最初のフレームから読むので、インデックスを作り直さなくても使える。
"""
from __future__ import annotations

import json
import math
import os
import re
from collections import Counter

import numpy as np

try:
    from . import motion_search as ms
except ImportError:  # 同じフォルダに置いてスクリプトとして使うとき
    import motion_search as ms

HUMAN, SEMI, OTHER = "human", "semi", "other"
TYPES = (HUMAN, SEMI, OTHER)
LABELS = {HUMAN: "人型", SEMI: "準人型", OTHER: "非人型"}
# 絞り込みで選ぶまとまり（区分そのものは分けたまま、人型には準人型を含めて選べるようにする）
GROUPS = {"humanlike": (HUMAN, SEMI), HUMAN: (HUMAN,), SEMI: (SEMI,), OTHER: (OTHER,)}
GROUP_LABELS = {"humanlike": "人型（準人型を含む）", HUMAN: "人型", SEMI: "準人型", OTHER: "非人型"}
VERSION = 1                       # body_types.json の形式
FILE_NAME = "body_types.json"

# 構造の判定のしきい値（長さは脚の長さに対する比、角度は上向きからの度）
UPRIGHT_DEG = 30.0                # 胴（股関節の中点 → 肩の中点）がこれ以内なら縦
LEANING_DEG = 60.0                # これを超えたら胴が水平（非人型）
HEAD_DEG = 35.0                   # 頭（肩の中点 → 頭のてっぺん）がこれ以内なら上に乗っている
HEAD_MIN = 0.05                   # 頭とみなす、肩の中点からの最低の高さ（頭の骨が首の付け根にある骨格もある）
ARM_MIN = 0.35                    # 腕とみなす最短の長さ
ARM_HUMAN = (0.45, 1.5)           # 人型とみなす腕の長さの範囲
ARM_WING = 2.0                    # これより長い腕で、頭が上に乗っていなければ翼とみなす（非人型。頭が乗っていれば手の長いキャラ）
EXTRA_MIN = 0.3                   # 余分な枝（尾・翼・追加の腕）とみなす最短の長さ
VOTE_CLIPS = 5                    # 1 つの骨格を判定するのに見るクリップの数（最初の姿勢で寝ているクリップなどに引きずられないように）

# 飾りの骨（髪・服・小物）。末端の骨の名前にこれがあれば、手足とも余分な枝とも数えない
ACCESSORY_RE = re.compile(r"hair|kami|ponytail|bang|skirt|cape|cloak|mantle|cloth|coat|robe|dress|ribbon|sleeve|scarf|"
                          r"bag|belt|breast|bust|weapon|sword|shield|prop|accessor|jiggle|dyn_|_dyn|phys|spring",
                          re.IGNORECASE)

# 手・腕の骨の名前。脚が 4 本でも、前の 2 本の先の骨がこの名前なら四つん這いの人型とみなす（準人型）
HAND_RE = re.compile(r"hand|arm|wrist|finger|palm|thumb|elbow", re.IGNORECASE)

# ファイル名・フォルダ名の言葉（英語は区切り・大文字小文字の境目で分けた語と比べる。日本語は含むかどうか）
NAME_WORDS = {
    SEMI: ("werewolf werewolves lycan lizardman lizardmen beastman beastmen anthro furry kemono angel demon devil "
           "harpy centaur minotaur satyr mermaid naga gargoyle succubus kobold",
           "獣人 人狼 人魚 天使 悪魔 ハーピー ケンタウロス ミノタウロス リザードマン コボルト"),
    HUMAN: ("human humans humanoid man men woman women male female girl girls boy boys person people "
            "soldier knight ninja samurai",
            "人間 人型 男性 女性 男の子 女の子 少女 少年 ヒト"),
    OTHER: ("dog dogs cat cats wolf wolves fox foxes horse horses deer bear bears rat rats mouse mice rabbit rabbits "
            "bird birds eagle chicken rooster raven crow owl bat bats dragon dragons snake snakes fish shark whale "
            "spider spiders insect insects bug bugs butterfly crab quadruped quad animal animals dinosaur dino raptor "
            "cow pig sheep goat lion tiger elephant piranha slime worm octopus squid frog lizard",
            "犬 猫 狼 狐 馬 鹿 熊 鼠 兎 鳥 鷲 鶏 竜 龍 ドラゴン 蛇 魚 蜘蛛 虫 蝶 四足 動物 恐竜"),
}
_NAME_EN = {w: t for t, (en, _) in NAME_WORDS.items() for w in en.split()}
_NAME_JA = [(w, t) for t, (_, ja) in NAME_WORDS.items() for w in ja.split()]
_ORDER = {SEMI: 0, HUMAN: 1, OTHER: 2}      # 1 つの名前に複数の区分の言葉があれば、準人型を先にする


def _ang(v, up):
    n = float(np.linalg.norm(v))
    if n < 1e-9:
        return 90.0
    return math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(v, up)) / n))))


# =============================================================================
#  1. 骨の構造
# =============================================================================
def classify_structure(body, P0):
    """motion_search.Body と最初の姿勢 {名前: 位置} → {"type", "reason", "legs", "arms", "extras", ...}"""
    u = body.up
    P = {k: np.asarray(P0[k], dtype=float) for k in body.keys}
    h = {k: float(np.dot(P[k], u)) for k in body.keys}

    def chain_len(top, e):
        return max(body.cum[m] for m in body.members[e]) - body.cum[top]

    def child_toward(a, e):
        """a の子のうち、e に向かう骨（a が e なら e）"""
        anc = body.anc[e]
        i = anc.index(a) if a in anc else 0
        return anc[i - 1] if i > 0 else e

    acc = [e for e in body.effectors if ACCESSORY_RE.search(e)]
    effs = [e for e in body.effectors if e not in acc]
    legs = [e for e in body.rest_legs if e in effs]
    out = {"legs": len(legs), "arms": 0, "extras": [], "accessories": acc, "leg_effectors": legs, "arm_effectors": []}
    if not legs:
        return dict(out, type=OTHER, reason="脚が無い")
    if len(legs) == 1:
        return dict(out, type=OTHER, reason="脚が 1 本")
    top = legs[0]
    for e in legs[1:]:
        top = body.lca(top, e) or top
    leg_len = float(np.median([chain_len(top, e) for e in legs])) or body.L
    hip_tops = [child_toward(top, e) for e in legs]
    hip_mid = np.mean([P[k] for k in hip_tops], axis=0)
    in_leg = set(m for k in hip_tops for m in body.desc[k])

    # 腕: 脚の枝の外で、長さと骨の数がそろった 2 本。脚の分かれる骨に一番近いところで分かれる組
    cand = [e for e in effs if e not in legs and e not in in_leg]
    best = None
    for i, a in enumerate(cand):
        for b in cand[i + 1:]:
            c = body.lca(a, b)
            if c is None or c in (a, b):
                continue
            la, lb = chain_len(c, a), chain_len(c, b)
            if min(la, lb) < ARM_MIN * leg_len or max(la, lb) > 1.33 * min(la, lb):
                continue
            na, nb = len(body.anc[a]) - len(body.anc[c]), len(body.anc[b]) - len(body.anc[c])
            if na != nb:
                continue
            ta, tb = child_toward(c, a), child_toward(c, b)
            lat = P[ta] - P[tb]
            lat = lat - u * np.dot(lat, u)
            key = (body.pathdist(top, c), -(la + lb))
            if np.linalg.norm(lat) < 0.02 * leg_len:     # 横に並んでいない（前後・上下に並ぶ枝）は腕にしない
                continue
            if best is None or key < best[0]:
                best = (key, a, b, c, (la + lb) / 2.0)
    if best is None:
        if _crawling_human(body, legs):
            return dict(out, type=SEMI, reason=CRAWL_REASON)
        if len(legs) >= 3:
            return dict(out, type=OTHER, reason="脚が %d 本" % len(legs))
        return dict(out, type=OTHER, reason="脚 2 本で腕が無い")
    _, a, b, c, arm_len = best
    out["arms"] = 2
    out["arm_effectors"] = [a, b]
    arm_tops = [child_toward(c, a), child_toward(c, b)]
    sh_mid = np.mean([P[k] for k in arm_tops], axis=0)
    in_arm = set(m for k in arm_tops for m in body.desc[k])
    # 頭: 腕の分かれる骨より先（腕・脚の枝を除く）で一番高い骨
    rest = [k for k in body.desc[c] if k not in in_arm and k not in in_leg]
    head = max(rest, key=lambda k: h[k]) if rest else None
    tilt = _ang(sh_mid - hip_mid, u)
    has_head = head is not None and h[head] - float(np.dot(sh_mid, u)) > HEAD_MIN * leg_len
    head_tilt = _ang(P[head] - sh_mid, u) if has_head else None
    ratio = arm_len / leg_len
    out.update(tilt=round(tilt, 1), head_tilt=None if head_tilt is None else round(head_tilt, 1), arm_ratio=round(ratio, 2))

    # 余分な枝: 脚・腕・頭への道（体の芯）から外れて伸びる枝。腕・脚の中（指）と頭の枝の中（顔・髪・耳）は数えない
    core = set()
    for e in legs + [a, b] + ([head] if head else []):
        core.update(body.anc[e])
    head_branch = set()
    if has_head:
        hc = child_toward(c, head)
        if hc not in arm_tops:
            head_branch = set(body.desc[hc])
    for e in effs:
        if e in legs or e in (a, b) or e in in_arm or e in in_leg or e in head_branch:
            continue
        q = e
        while q is not None and q not in core:
            q = body.parent[q]
        if q is None:
            continue
        if chain_len(q, e) >= EXTRA_MIN * leg_len:
            out["extras"].append(e)

    if len(legs) >= 3:
        # 脚が 4 本以上で、腕と頭が縦の胴に乗っていれば（ケンタウロスなど）準人型。3 本（尾が床に着く四足など）は非人型
        if len(legs) >= 4 and tilt <= UPRIGHT_DEG and has_head and head_tilt <= HEAD_DEG:
            return dict(out, type=SEMI, reason="脚が %d 本で、縦の胴に腕と頭がある" % len(legs))
        if _crawling_human(body, legs):
            return dict(out, type=SEMI, reason=CRAWL_REASON)
        return dict(out, type=OTHER, reason="脚が %d 本" % len(legs))
    if tilt > LEANING_DEG:
        return dict(out, type=OTHER, reason="胴が水平（%.0f°）" % tilt)
    if ratio > ARM_WING and (not has_head or head_tilt > HEAD_DEG):
        return dict(out, type=OTHER, reason="腕が脚の %.1f 倍で、頭が前に出る（翼）" % ratio)
    if has_head and head_tilt > LEANING_DEG:
        return dict(out, type=OTHER, reason="頭が前に突き出る（%.0f°）" % head_tilt)
    why = []
    if tilt > UPRIGHT_DEG:
        why.append("胴が傾く（%.0f°）" % tilt)
    if not has_head:
        why.append("頭が見つからない")
    elif head_tilt > HEAD_DEG:
        why.append("頭が前に出る（%.0f°）" % head_tilt)
    if not ARM_HUMAN[0] <= ratio <= ARM_HUMAN[1]:
        why.append("腕が脚の %.1f 倍" % ratio)
    if out["extras"]:
        why.append("余分な枝が %d 本（尾・翼・追加の腕など）" % len(out["extras"]))
    if why:
        return dict(out, type=SEMI, reason="脚 2 本・腕 2 本だが、" + "・".join(why))
    return dict(out, type=HUMAN, reason="脚 2 本・腕 2 本・頭があり、胴が縦")


CRAWL_REASON = "脚 4 本だが、前の 2 本の先が手・腕の名前（四つん這いの人型とみなす）"


def _crawling_human(body, legs):
    """床に着いた 4 本が、同じ骨から分かれる 2 本ずつに分かれ、片方の 2 本の先の骨が手・腕の名前で、
    もう片方はそうでないとき True（最初の姿勢が四つん這いの人型。手・腕の名前を付けた四足のリグは少ない）"""
    if len(legs) != 4:
        return False
    groups = {}
    for e in legs:
        q = body.parent[e]
        while q is not None and not any(o in body.desc[q] for o in legs if o != e):
            q = body.parent[q]
        groups.setdefault(q, []).append(e)
    if len(groups) != 2 or any(len(g) != 2 for g in groups.values()):
        return False
    hand = [all(HAND_RE.search(e) for e in g) for g in groups.values()]
    none = [not any(HAND_RE.search(e) for e in g) for g in groups.values()]
    return (hand[0] and none[1]) or (hand[1] and none[0])


def classify_skeleton(parent_of, P0, up=(0, 1, 0), front=(0, 0, 1), ignore=ms.DEFAULT_IGNORE):
    """骨の木 {名前: 親} と最初の姿勢 {名前: 位置} → classify_structure の結果"""
    body = ms.Body(parent_of, P0, up=up, fwd_default=front, ignore=ignore)
    return classify_structure(body, P0)


def classify_preview(pv, effector_names=()):
    """プレビュー（make_preview の形。Y が上）の最初のフレーム → classify_structure の結果。
    末端の骨には、インデックスに残っている末端の名前を付ける（飾りの骨を名前で外すため）。"""
    parents = [int(p) for p in pv["parents"]]
    names = ["_j%d" % i for i in range(len(parents))]
    for i, t in enumerate(pv["tips"]):
        if i < len(effector_names):
            names[int(t)] = "%s_j%d" % (effector_names[i], int(t))   # 同じ名前の末端があっても重ならないように
    X = np.asarray(pv["P"][0], dtype=float)
    parent_of = {n: (names[p] if p >= 0 else None) for n, p in zip(names, parents)}
    return classify_skeleton(parent_of, {n: X[i] for i, n in enumerate(names)}, ignore=())


# =============================================================================
#  2. ファイル名・フォルダ名
# =============================================================================
def _words(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^A-Za-z]+", text.lower()) if w]


def name_hint(text):
    """ファイル名・フォルダ名 → (区分, 見つけた言葉) か (None, None)"""
    found = {}
    for w in _words(text or ""):
        t = _NAME_EN.get(w)
        if t and t not in found:
            found[t] = w
    for w, t in _NAME_JA:
        if w in (text or "") and t not in found:
            found[t] = w
    if not found:
        return None, None
    t = min(found, key=lambda x: _ORDER[x])
    return t, found[t]


def clip_name_text(name, meta):
    """クリップの名前（インデックスのフォルダからの相対パス）と、ファイルの置き場所の近いフォルダ 2 つ"""
    f = str((meta or {}).get("file") or "").replace("\\", "/").split("/")
    return " ".join([name] + f[-3:])


def combine(struct_type, name_type):
    """構造と名前の区分 → (区分, 理由)"""
    if name_type is None or name_type == struct_type:
        return struct_type, None
    if struct_type == SEMI:
        return name_type, "構造は準人型だが、名前に従う"
    return SEMI, "構造（%s）と名前（%s）が食い違うので準人型" % (LABELS[struct_type], LABELS[name_type])


# =============================================================================
#  3. インデックスのすべての骨格
# =============================================================================
def classify_index(index, cache=None):
    """インデックス（MultiIndex でもよい）→ {signature: {"type", "auto", "struct", "name", "word", "reason", "clips"}}。
    構造は代表のクリップ（最大 VOTE_CLIPS 本）の多数決。名前は、同じ区分の言葉が半分を超えるクリップにあるときだけ使う。手で直した区分（override）は入れない。
    cache: {(signature, 代表のクリップ名...): 構造の結果} を渡すと使い回す。"""
    groups = {}
    for n, m in index.clips.items():
        groups.setdefault(m.get("signature"), []).append(n)
    out = {}
    for sig, names in groups.items():
        names = sorted(names)
        reps = [n for n in names if re.search(r"idle|wait|stand|待機|立ち", n, re.IGNORECASE)][:VOTE_CLIPS]
        reps += [n for n in names if n not in reps][:VOTE_CLIPS - len(reps)]
        key = (sig,) + tuple(reps)
        res = cache.get(key) if cache is not None else None
        if res is None:
            res = []
            for n in reps:
                pv = index.preview(n)
                if pv is None:
                    continue
                try:
                    res.append(classify_preview(pv, index.clips[n].get("effectors", [])))
                except Exception as e:      # 変わった骨格でも、ほかの骨格の判定は続ける
                    ms._log("骨格の区分を判定できません（%s）: %s" % (n, e))
            if cache is not None:
                cache[key] = res
        if res:
            cnt = Counter(r["type"] for r in res)
            top = max(cnt.values())
            st = [t for t in TYPES if cnt[t] == top]
            st = st[0] if len(st) == 1 else SEMI       # 同数なら準人型
            sr = next(r for r in res if r["type"] == st) if st in cnt else res[0]
        else:
            st, sr = SEMI, {"reason": "プレビューが無い（0.6.0 より前のインデックス）"}
        found = [name_hint(clip_name_text(n, index.clips[n])) for n in names]
        hints = Counter(t for t, _ in found if t)
        nt, word = None, None
        if hints:
            k_t, k = hints.most_common(1)[0]
            if k * 2 > len(names):          # 名前の言葉が半分を超えるクリップにあるときだけ使う（割れているときも使わない）
                nt = k_t
                word = Counter(w for t, w in found if t == nt).most_common(1)[0][0]
        t, why = combine(st, nt)
        reason = "骨: " + sr["reason"] + ("（%d 本中 %d 本）" % (len(res), cnt[st]) if len(res) > 1 else "")
        if nt:
            reason += " / 名前: 「%s」→ %s" % (word, LABELS[nt])
        if why:
            reason += " / " + why
        out[sig] = {"type": t, "auto": t, "struct": st, "name": nt, "word": word, "reason": reason, "clips": len(names)}
    return out


# =============================================================================
#  4. 手で直した区分（インデックスのフォルダの body_types.json）
# =============================================================================
class OverrideStore(object):
    """{"version": 1, "body_types": {signature: "human" | "semi" | "other"}}。
    ワークスペースでは、その骨格のクリップがあるインデックスすべてに書く（読むときは先に見つかったもの）。"""

    def __init__(self, index):
        parts = getattr(index, "parts", None)
        self.parts = [(idx, set(m.get("signature") for m in idx.clips.values())) for _, idx in parts] if parts \
            else [(index, None)]
        self.data = {}
        for idx, _ in self.parts:
            for sig, t in self._read(idx.dir).items():
                self.data.setdefault(sig, t)

    @staticmethod
    def _path(d):
        return os.path.join(d, FILE_NAME) if d else None

    @classmethod
    def _read(cls, d):
        p = cls._path(d)
        if not p or not os.path.exists(p):
            return {}
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {k: v for k, v in (data.get("body_types") or {}).items() if v in TYPES}

    def set(self, sig, t):
        """t が None なら自動の判定に戻す"""
        if t is not None and t not in TYPES:
            raise ValueError("不明な区分: %s" % t)
        for idx, sigs in self.parts:
            if sigs is not None and sig not in sigs:
                continue
            cur = self._read(idx.dir)
            if t is None:
                cur.pop(sig, None)
            else:
                cur[sig] = t
            ms._write_json(self._path(idx.dir), {"version": VERSION, "body_types": cur})
        if t is None:
            self.data.pop(sig, None)
        else:
            self.data[sig] = t


def body_types(index, cache=None):
    """classify_index に手で直した区分を重ねたもの"""
    res = classify_index(index, cache)
    for sig, t in OverrideStore(index).data.items():
        if sig in res:
            res[sig]["type"] = t
            res[sig]["override"] = t
    return res
