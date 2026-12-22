# -*- coding: utf-8 -*-
"""motion_search / fbx_reader のテスト（Maya 不要）。 python tests/test_motion_search.py"""
import json
import math
import os
import shutil
import sys
import tempfile
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "kinedex"))
sys.path.insert(0, HERE)
import body_type as bt  # noqa: E402
import fbx_reader  # noqa: E402
import motion_map as mm  # noqa: E402
import motion_search as ms  # noqa: E402
import query as qy  # noqa: E402
import transition as tr  # noqa: E402
import workspace as ws  # noqa: E402
import synth  # noqa: E402

FAILS = []


def check(cond, msg):
    print(("  OK   " if cond else "  NG   ") + msg)
    if not cond:
        FAILS.append(msg)


def make_data(root):
    d = os.path.join(root, "anims")
    for sub in ("heroA", "heroB", "quad", "misc"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    for k in ("idle", "walk", "walk_fast", "run", "jump", "wave", "punch", "turn"):
        synth.write_ascii_fbx(os.path.join(d, "heroA", k + ".fbx"), synth.biped_motion(k, synth.BIPED_A))
    synth.write_ascii_fbx(os.path.join(d, "heroA", "wave_left.fbx"),
                          synth.biped_motion("wave", synth.BIPED_A, hand="Left"))
    for k in ("idle", "walk", "run", "jump", "wave", "punch"):
        synth.write_ascii_fbx(os.path.join(d, "heroB", k + ".fbx"),
                              synth.biped_motion(k, synth.BIPED_B, yaw0=0.7, offset=(300, 0, -200)))
    for k in ("idle", "walk", "run", "jump"):
        synth.write_ascii_fbx(os.path.join(d, "quad", k + ".fbx"), synth.quad_motion(k))
    synth.write_ascii_fbx(os.path.join(d, "misc", "snake.fbx"), synth.snake_motion())
    return d


def test_reader(root):
    print("[FBX の読み込み]")
    sk = synth.biped_motion("walk", synth.BIPED_B)
    p = os.path.join(root, "rt.fbx")
    synth.write_ascii_fbx(p, sk)
    sc = fbx_reader.load_fbx(p)
    out = fbx_reader.sample_skeleton(sc, 0, fps=24.0)
    order = [sk["names"].index(n) for n in out["names"]]
    err = np.abs(out["P"] - sk["P"][:, order]).max()
    check(err < 1e-3, "ASCII FBX の位置が元と一致（最大誤差 %.2e）" % err)
    out30 = fbx_reader.sample_skeleton(sc, 0, fps=30.0)
    check(abs(len(out30["P"]) - (4.0 * 30 + 1)) <= 1, "24fps のファイルを 30fps でサンプリング（%d フレーム）" % len(out30["P"]))
    # 回転・PreRotation の計算（手計算と比較）
    m = {"props": {"Lcl Translation": [1.0, 2.0, 3.0], "Lcl Rotation": [0.0, 90.0, 0.0],
                   "PreRotation": [90.0, 0.0, 0.0], "RotationActive": [1]}}
    M, _ = fbx_reader.local_matrices(m, None, np.array([0.0]))
    v = M[0] @ np.array([1.0, 0, 0, 1])
    # Rpre(X90) * R(Y90) * x = Rx90 * (0,0,-1) = (0, 1, 0)  → + T
    check(np.allclose(v[:3], [1.0, 3.0, 3.0], atol=1e-9), "PreRotation と回転の掛ける順（%s）" % np.round(v[:3], 6))
    m["props"]["RotationActive"] = [0]
    M, _ = fbx_reader.local_matrices(m, None, np.array([0.0]))
    v = M[0] @ np.array([1.0, 0, 0, 1])
    check(np.allclose(v[:3], [1.0, 2.0, 2.0], atol=1e-9), "RotationActive=0 なら PreRotation を使わない")
    c = fbx_reader.Curve([0.0, 1.0], [0.0, 10.0], flags=[0x02, 0x02])
    check(np.allclose(c.evaluate([0.5, 1.0]), [0.0, 10.0]), "定数補間")


def test_body():
    print("[骨格の自動解析]")
    q = synth.quad_motion("walk")
    clip = ms.extract_clip(dict(q, src_frames=np.arange(len(q["P"])), src_fps=30.0, up=np.array([0, 1.0, 0]),
                                front=np.array([0, 0, 1.0])), "quad")
    b = clip.body
    print("   " + b.describe().replace("\n", "\n   "))
    check(len(b.effectors) == 6, "四足の末端 = 足4 + 頭 + 尾（%d 個）" % len(b.effectors))
    check(len(b.pairs) == 2, "名前が無くても左右の組を2つ見つける（%d 組）" % len(b.pairs))
    check(sum(clip.meta["lower"]) == 4, "脚（下の末端）が4本（%d 本）" % sum(clip.meta["lower"]))
    fwd = b.forward_series(clip.body and q["P"][:, [q["names"].index(k) for k in b.keys]])
    check(np.mean(fwd[:, 2]) > 0.95, "正面 = +Z（平均 %.2f）" % np.mean(fwd[:, 2]))
    sn = synth.snake_motion()
    c2 = ms.extract_clip(dict(sn, src_frames=np.arange(len(sn["P"])), src_fps=30.0, up=np.array([0, 1.0, 0]),
                              front=np.array([0, 0, 1.0])), "snake")
    check(len(c2.body.effectors) >= 1 and np.isfinite(c2.F).all(), "脚の無い骨格（ヘビ）でも特徴量を作れる")


def _clip(sk, name, a=0, b=None):
    P = sk["P"][a:b]
    return ms.extract_clip(dict(sk, P=P, src_frames=np.arange(len(P), dtype=float), src_fps=30.0,
                                up=np.array([0, 1.0, 0]), front=np.array([0, 0, 1.0])), name)


def test_hub_tie():
    print("[ハブの選び方]")
    # 頭の無い骨格（脚 2・腕 2）では、背骨の上の骨の「末端までの道のりの合計」がみな同じ。最初の姿勢が違っても同じ骨を選ぶ
    sk = synth.edit_skeleton(synth.biped_motion("walk", synth.BIPED_A), drop=("Neck", "Head", "HeadTop_End"))
    hubs = set(_clip(sk, "w", a).body.hub for a in range(0, 100, 7))
    check(hubs == {"Hips"}, "ハブはどの区間でも根元に近い骨（%s）" % sorted(hubs))


def test_transition():
    print("[接続候補]")
    sk = synth.biped_motion("walk", synth.BIPED_A, dur=6.0)
    idx = ms.MotionIndex(tempfile.mkdtemp(prefix="ms_tr_"), create=True)
    cuts = [0, 50, 100, 181]
    for i in range(3):
        idx.add(_clip(sk, "walk_%d" % i, cuts[i], cuts[i + 1]))
    rev = dict(sk, P=sk["P"][cuts[0]:cuts[1]][::-1].copy())
    idx.add(_clip(rev, "walk_0_reversed"))          # 末尾の姿勢から始まるが、動きの向きが逆
    for k in ("idle", "run", "jump", "wave", "punch"):
        idx.add(_clip(synth.biped_motion(k, synth.BIPED_A), k))
    res = tr.search_transitions(idx, "walk_0", top=5, exclude_self=True)
    names = [r["clip"] for r in res]
    print("   walk_0 の後: " + ", ".join("%s %.2f" % (r["clip"], r["cost"]) for r in res))
    check(names[0] == "walk_1", "末尾の後に本来つながる区間が 1 位（%s）" % names[0])
    check(names.index("walk_0_reversed") > 0, "姿勢が同じで動きが逆の区間は 1 位にならない")
    rr = next(r for r in res if r["clip"] == "walk_0_reversed")
    check(rr["parts"]["velocity"] > res[0]["parts"]["velocity"] * 1.2, "逆向きの区間は速さの差が大きい（%.2f と %.2f）"
          % (rr["parts"]["velocity"], res[0]["parts"]["velocity"]))
    check(set(res[0]["parts"]) == set(tr.PARTS) and abs(sum(res[0]["weighted"].values()) - res[0]["cost"]) < 1e-9,
          "内訳（姿勢・速さ・移動・接地）の合計がコスト")
    prev = tr.search_transitions(idx, "walk_2", direction="prev", top=3, exclude_self=True)
    check(prev[0]["clip"] == "walk_1", "前につながる区間（%s）" % prev[0]["clip"])
    loop = tr.search_transitions(idx, "walk_1", top=50)
    check(any(r["self"] for r in loop), "自分自身（ループ）も候補に入る")
    # exclude_self は、中身がまったく同じクリップ（コピー）も外す
    idc = ms.MotionIndex(tempfile.mkdtemp(prefix="ms_trc_"), create=True)
    for nm, (a, b) in (("w0", (0, 50)), ("w0_copy", (0, 50)), ("w1", (50, 100))):
        idc.add(_clip(sk, nm, a, b))
    names = [r["clip"] for r in tr.search_transitions(idc, "w0", top=0, exclude_self=True)]
    check(names == ["w1"], "自分自身とコピーは候補に入らない（%s）" % names)
    # 端の止まった余白（同じキーが続く）は読み飛ばす
    P = np.concatenate([sk["P"][:50], np.repeat(sk["P"][49:50], 20, axis=0)])
    held = _clip(dict(sk, P=P), "held")
    st = tr.ClipStates(held, idx.stats())
    check((st.a, st.b) == (0, 50) and st.end() == 49, "末尾の止まった 20 フレームを読み飛ばす（動いている範囲 %d〜%d）" % (st.a, st.b))
    r2 = tr.search_transitions(idx, held, top=1, exclude_self=True)
    check(r2[0]["clip"] == "walk_1", "余白の付いたクリップからも本来の続きが 1 位（%s）" % r2[0]["clip"])
    # 途中からつなぐ・候補の途中に入る: 合成の歩きは繰り返しなので、だんだん速くなる歩き（同じ瞬間が二度ない）にする。
    # warp_a の 89 フレーム目の続きは、60 フレーム目から切った warp_b の 30 フレーム目
    T = len(sk["P"])
    u = (T - 1) * (np.arange(T) / (T - 1.0)) ** 1.4
    i0 = np.floor(u).astype(int).clip(0, T - 2)
    f = (u - i0)[:, None, None]
    wk = dict(sk, P=sk["P"][i0] * (1 - f) + sk["P"][i0 + 1] * f)
    idx.add(_clip(wk, "warp_a", 0, 110))
    idx.add(_clip(wk, "warp_b", 60, 181))
    r3 = tr.search_transitions(idx, "warp_a", frame=89, top=3, exclude_self=True, anywhere=True)
    print("   warp_a の 89 フレーム目の後（途中も）: " + ", ".join("%s@%d %.2f" % (r["clip"], r["frame"], r["cost"]) for r in r3))
    check(r3[0]["clip"] == "warp_b" and abs(r3[0]["frame"] - 30) <= 1, "途中の点の続きを、候補の途中も含めて見つける（%s の %d）"
          % (r3[0]["clip"], r3[0]["frame"]))
    idx.add(_clip(sk, "walk_mid", 30, 120))
    r4 = tr.search_transitions(idx, "walk_2", frame=29, top=50, anywhere=True)
    mine = [r for r in r4 if r["self"]]
    check(all(abs(r["frame"] - 29) >= tr.SELF_GAP * 30 for r in mine), "同じクリップでは、つなぐ点のそばは候補にしない")
    pv = tr.search_transitions(idx, "walk_mid", direction="prev", top=3, exclude_self=True, anywhere=True)
    check(pv[0]["clip"].startswith(("walk_", "warp_")) and pv[0]["matched"], "前につなぐ・候補の途中から出る（%s の %d）"
          % (pv[0]["clip"], pv[0]["frame"]))
    # 背骨・首の骨の数と骨の名前が違う骨格（同じ動き）: 末端の役割で対応させて比べる
    rig2 = synth.edit_skeleton(sk, drop=("Spine1", "Neck", "LeftShoulder", "RightShoulder"))
    ren = lambda n: None if n is None else "rig2_" + n
    rig2 = dict(rig2, names=[ren(n) for n in rig2["names"]], parent_of={ren(k): ren(v) for k, v in rig2["parent_of"].items()})
    idx.add(_clip(rig2, "rig2_walk_1", cuts[1], cuts[2]))
    c1, c2 = idx.get("walk_1"), idx.get("rig2_walk_1")
    check(c1.signature != c2.signature, "骨の名前・数が違う骨格は別の骨格になる")
    r5 = tr.search_transitions(idx, "walk_0", top=0, exclude_self=True)
    rr = next(r for r in r5 if r["clip"] == "rig2_walk_1")
    print("   別の骨格の本来の続き: %d 位 %.2f（同じ骨格 %.2f）" % (r5.index(rr) + 1, rr["cost"], r5[0]["cost"]))
    check(rr["matched"] and not rr["same_skeleton"] and r5.index(rr) <= 1, "別の骨格の本来の続きも末端の位置で比べて上位（%d 位）"
          % (r5.index(rr) + 1))
    check(abs(c2.meta["leg_chain"] / c1.meta["leg_chain"] - 1) < 0.02, "脚の長さは背骨の骨の数によらない（%.3f / %.3f）"
          % (c2.meta["leg_chain"], c1.meta["leg_chain"]))
    # 脚の数の違う骨格（四足）は、骨格をまたぐ特徴で比べる
    idx.add(_clip(synth.quad_motion("walk"), "quad_walk"))
    allr = tr.search_transitions(idx, "walk_0", top=0)
    q = next(r for r in allr if r["clip"] == "quad_walk")
    check(not q["same_skeleton"] and not q["matched"] and np.isfinite(q["cost"]), "脚の数の違う骨格は、骨格をまたぐ特徴で比べる")
    other = tr.search_transitions(idx, "walk_0", top=0, same_skeleton=False)
    check(sorted(r["clip"] for r in other) == ["quad_walk", "rig2_walk_1"], "違う骨格だけに絞れる")
    check(ms._swap_name("rig2_LeftHand") == "rig2_RightHand", "名前の左右: 頭に「_」の付く名前でも Left を Right に")
    check(tr.match_slots([("lower", "L", 0), ("lower", "R", 0), ("upper", "L", 0), ("upper", "R", 0)],
                         [("lower", "L", 0), ("upper", "C", 0), ("lower", "R", 0), ("upper", "L", 0), ("upper", "R", 0)])
          is not None, "頭が末端に入るかどうかの違い（4 個と 5 個）は対応させる")
    # 入り口を区間に限る（タグの区間など）。区間の無いクリップは候補にしない
    w1 = idx.get("walk_1")
    f0, f1 = float(w1.src_frames[10]), float(w1.src_frames[25])
    rs = tr.search_transitions(idx, "walk_0", top=0, spans={"walk_1": [(f0, f1)]})
    check([r["clip"] for r in rs] == ["walk_1"] and rs[0]["frame"] == 10, "区間に限ると、区間の頭から入る")
    rs = tr.search_transitions(idx, "walk_0", top=0, anywhere=True, spans={"walk_1": [(f0, f1)]})
    check(10 <= rs[0]["frame"] <= 25, "区間に限って途中にも入るなら、区間の中のどこかに入る（%d）" % rs[0]["frame"])
    rs = tr.search_transitions(idx, "walk_0", top=0, direction="prev", spans={"walk_1": [(f0, f1)]})
    check(rs[0]["frame"] == 25, "前につなぐなら、区間の終わりから出る")


def _beast(sk, prefix="beast_", tail=True, lean=20.0):
    """同じ動きの準人型（脚が 0.75 倍で腕が相対的に長い・前かがみ・地面に垂れる尾）"""
    leg = {k: 0.75 for k in ("Hips", "LeftUpLeg", "RightUpLeg", "LeftLeg", "RightLeg", "LeftFoot", "RightFoot",
                             "LeftToe", "RightToe")}
    return synth.reshape_skeleton(sk, scale=leg, lean=("Spine", lean),
                                  tail=("Hips", 0.8 * 90.0, 55.0) if tail else None, prefix=prefix)


def test_semi_human():
    print("[準人型と人型の接続]")
    # 左右で違う骨が末端になる（左腕だけ肘を折りたたんだ最初の姿勢）: 名前から左右の組にする
    sk = synth.biped_motion("idle", synth.BIPED_A)
    P = sk["P"][0].copy()
    ix = {k: i for i, k in enumerate(sk["names"])}
    el, sh = P[ix["LeftForeArm"]], P[ix["LeftArm"]]
    for k in ("LeftHand", "LeftHandIndex1", "LeftHandIndex2", "LeftHandThumb1"):
        P[ix[k]] = el + (sh - el) * 0.8 + (P[ix[k]] - P[ix["LeftHand"]]) * 0.2
    b = ms.Body(sk["parent_of"], {k: P[i] for i, k in enumerate(sk["names"])})
    arms = [e for e in b.effectors if "Arm" in e or "Hand" in e]
    check(len(arms) == 2 and arms[0][:4] != arms[1][:4] and sorted(b.side[e] for e in arms) == ["L", "R"],
          "左右で違う骨が末端でも、左右の組にする（%s）" % ", ".join("%s=%s" % (e, b.side[e]) for e in arms))
    # 地面に垂れる尾は脚にしない
    walk = synth.biped_motion("walk", synth.BIPED_A, dur=6.0)
    bw = _clip(_beast(walk), "beast")
    legs = [e for e, m in zip(bw.meta["effectors"], bw.meta["lower"]) if m]
    check(sorted(legs) == ["beast_LeftFoot", "beast_RightFoot"], "地面に垂れる尾は脚に数えない（%s）" % legs)
    check(len(bw.meta.get("reach") or []) == len(bw.meta["effectors"]) and bw.pelvis is not None
          and bw.pelvis.shape == (len(bw), 3), "骨盤の位置と、骨盤から末端までの道のりを持つ")
    # 比率・姿勢・尾の違う骨格へ移した本来の続きを見つける
    idx = ms.MotionIndex(tempfile.mkdtemp(prefix="ms_semi_"), create=True)
    cuts = [0, 50, 100, 181]
    beast = _beast(walk)
    for i in range(3):
        idx.add(_clip(walk, "human_%d" % i, cuts[i], cuts[i + 1]))
        idx.add(_clip(beast, "beast_%d" % i, cuts[i], cuts[i + 1]))
    for k in ("idle", "run", "jump", "wave", "punch"):
        idx.add(_clip(synth.biped_motion(k, synth.BIPED_A), k))
        idx.add(_clip(_beast(synth.biped_motion(k, synth.BIPED_A)), "beast_" + k))
    res = tr.search_transitions(idx, "human_0", top=0, exclude_self=True, same_skeleton=False)
    names = [r["clip"] for r in res]
    print("   人の歩きの後（違う骨格）: " + ", ".join("%s %.2f" % (r["clip"], r["cost"]) for r in res[:4]))
    check(names[0] == "beast_1" and res[0]["matched"], "人 → 準人型: 本来の続きが 1 位（%s）" % names[0])
    res = tr.search_transitions(idx, "beast_0", top=0, exclude_self=True, same_skeleton=False)
    check(res[0]["clip"] == "human_1", "準人型 → 人: 本来の続きが 1 位（%s）" % res[0]["clip"])
    # 同じ骨格どうしの比べ方は変わらない
    same = tr.search_transitions(idx, "human_0", top=1, exclude_self=True, same_skeleton=True)
    check(same[0]["clip"] == "human_1", "同じ骨格どうしも本来の続きが 1 位（%s）" % same[0]["clip"])
    # 末端の役割で比べた候補を、骨格をまたぐ特徴で比べた候補より先に並べる
    idx.add(_clip(synth.quad_motion("walk"), "quad_walk"))
    allr = tr.search_transitions(idx, "human_0", top=0, exclude_self=True)
    m = [r["matched"] for r in allr]
    check(not m[-1] and m == sorted(m, reverse=True), "役割で比べた候補が先、骨格をまたぐ候補が後")
    # 骨盤の位置はインデックスに保存して読み直せる
    idx.save()
    idx2 = ms.MotionIndex(idx.dir)
    c2 = idx2.get("beast_1")
    check(c2.pelvis is not None and np.allclose(c2.pelvis, idx.get("beast_1").pelvis, atol=2e-3),
          "骨盤の位置を保存して読み直せる")


def _with_bones(sk, bones):
    """骨を足す。bones: {名前: (親, f(P, ix) → (T, 3) の世界の位置)}"""
    names, par, P = list(sk["names"]), dict(sk["parent_of"]), sk["P"]
    ix = {n: i for i, n in enumerate(names)}
    extra = []
    for n, (p, fn) in bones.items():
        extra.append(fn(P, ix))
        names.append(n)
        par[n] = p
    return dict(sk, names=names, parent_of=par, P=np.concatenate([P, np.stack(extra, 1)], 1))


def test_spare_legs():
    print("[地面の近くにあるだけの骨を脚にしない]")

    def follow(bone, off):            # 親と一緒に動く（地面の上の決まった高さ）
        def f(P, ix):
            q = P[:, ix[bone]] + np.asarray(off, dtype=float)
            q[:, 1] = off[1]
            return q
        return f

    def legs_of(sk, fps):
        c = ms.extract_clip(dict(sk, src_frames=np.arange(len(sk["P"])), src_fps=fps, up=np.array([0, 1.0, 0]),
                                 front=np.array([0, 0, 1.0])), "x")
        return sorted(e for e, m in zip(c.meta["effectors"], c.meta["lower"]) if m), c

    cases = [
        ("root の下に左右の予備の骨（名前に手がかり無し）", "root",
         {"Bone_L": ("root", follow("root", (25, 0, 30))), "Bone_R": ("root", follow("root", (-25, 0, 30)))}),
        ("root の下に真ん中の予備の骨 2 本", "root",
         {"Bone01": ("root", follow("root", (0, 0, 30))), "Bone02": ("root", follow("root", (0, 2, -30)))}),
        ("腰から地面まで伸びる左右の棒", "hips",
         {"Sub_L": ("jnt_pelvis", follow("jnt_pelvis", (20, 0, -15))),
          "Sub_R": ("jnt_pelvis", follow("jnt_pelvis", (-20, 0, -15)))}),
        ("腰の子で、地面に置いたままの骨 2 本", "hips",
         {"BoneA": ("jnt_pelvis", lambda P, ix: np.tile([5.0, 0, 0], (len(P), 1))),
          "BoneB": ("jnt_pelvis", lambda P, ix: np.tile([-5.0, 0, 0], (len(P), 1)))}),
        ("名前（weapon・Footsteps）", "hips",
         {"weapon_L": ("jnt_pelvis", follow("jnt_pelvis", (20, 0, -15))),
          "Footsteps": ("jnt_pelvis", follow("jnt_pelvis", (0, 0, 0)))}),
    ]
    for kind in ("walk", "idle"):
        sk = synth.biped_motion(kind, synth.BIPED_B)
        for label, _, bones in cases:
            legs, c = legs_of(_with_bones(sk, bones), 24.0)
            check(legs == ["l_ankle", "r_ankle"] and sorted(c.body.rest_legs) == ["l_ankle", "r_ankle"]
                  and set(bones) <= set(c.body.rest_not_legs),
                  "%s・%s → 脚は 2 本（%s / 最初の姿勢 %s）" % (kind, label, legs, sorted(c.body.rest_legs)))
    # その場の歩き（root も止まる）でも外す。外した理由をクリップに残す
    sk = synth.edit_skeleton(_with_bones(synth.biped_motion("walk", synth.BIPED_B), cases[0][2]), in_place=True)
    legs, c = legs_of(sk, 24.0)
    check(legs == ["l_ankle", "r_ankle"] and "地面に置かれた骨" in c.meta.get("not_legs", {}).get("Bone_L", ""),
          "その場の歩きでも外し、理由を残す（%s / %s）" % (legs, c.meta.get("not_legs")))
    check("脚にしなかった末端" in c.body.describe(), "骨格の説明に、脚にしなかった末端を出す")
    # 名前の手がかり無しでも、ほかの脚が歩くのに動かない・左右の対の無い骨は外す（腰の子で腰と一緒に動く骨）
    legs, c = legs_of(_with_bones(synth.biped_motion("walk", synth.BIPED_A), {
        "Extra1": ("Hips", follow("Hips", (0, 0, -25))), "Extra2": ("Spine", follow("Spine", (0, 0, 25)))}), 30.0)
    check(legs == ["LeftFoot", "RightFoot"], "腰・背骨と一緒に動くだけの骨は外す（%s / %s）" % (legs, c.meta.get("not_legs")))
    # 関節のある鎖でも、左右の対が無く、ほかの脚が歩くのに動かない骨は外す
    chain = {"Ex1": ("Hips", follow("Hips", (0, 45, -20))), "Ex2": ("Ex1", follow("Hips", (0, 20, -25))),
             "Ex3": ("Ex2", follow("Hips", (0, 0, -22)))}
    legs, c = legs_of(_with_bones(synth.biped_motion("walk", synth.BIPED_A), chain), 30.0)
    why = " ".join(c.meta.get("not_legs", {}).values())
    check(legs == ["LeftFoot", "RightFoot"] and "左右の対が無い" in why and "動かない" in why,
          "関節のある鎖でも、対が無く動かない骨は外す（%s / %s）" % (legs, why))
    # 本物の脚は外さない: 四足・地面に垂れる尾の準人型・その場の歩き
    q = synth.quad_motion("walk")
    legs, c = legs_of(q, 30.0)
    check(len(legs) == 4 and not c.meta.get("not_legs"), "四足の脚は 4 本のまま（%d 本）" % len(legs))
    for k in ("idle", "jump"):
        legs, c = legs_of(synth.biped_motion(k, synth.BIPED_A), 30.0)
        check(legs == ["LeftFoot", "RightFoot"], "人型の %s の脚は 2 本のまま（%s）" % (k, legs))
    check(ms._name_words("mixamorig:LeftToeBase") >= {"left", "toe", "base"}
          and "foot" not in ms._name_words("Bip01 Footsteps") and "footsteps" in ms._name_words("Bip01 Footsteps"),
          "名前を語に分ける（mixamorig:LeftToeBase・Bip01 Footsteps）")


def test_loop():
    print("[ループ・単発]")
    sk = synth.biped_motion("walk", synth.BIPED_A, dur=6.0)      # 合成の歩きは 63 フレームで 1 周（2 歩）
    for a, b, why in ((0, 63, "ちょうど 1 周"), (0, 64, "1 周＋末尾に冒頭と同じポーズ"), (10, 73, "途中から 1 周"),
                      (0, 127, "2 周")):
        r = tr.loop_check(_clip(sk, "w", a, b))
        check(r["loop"], "歩き（%s）はループ（%.2f）" % (why, r["score"]))
    for a, b in ((0, 80), (0, 50), (5, 90)):
        r = tr.loop_check(_clip(sk, "w", a, b))
        check(not r["loop"], "歩きを周期の途中で切ると単発（%d〜%d、%.2f）" % (a, b, r["score"]))
    r = tr.loop_check(_clip(synth.quad_motion("walk"), "q"))
    check(r["loop"], "四足の歩き（4 周）もループ（%.2f）" % r["score"])
    # 末尾の止まった余白は読み飛ばして判定する
    P = np.concatenate([sk["P"][:64], np.repeat(sk["P"][63:64], 20, axis=0)])
    check(tr.loop_check(_clip(dict(sk, P=P), "held"))["loop"], "末尾が止まったまま続いても、動きの最後で判定する")
    # 止まって終わるクリップでも、冒頭と姿勢がずれていれば単発
    P = np.concatenate([sk["P"][:40], np.repeat(sk["P"][39:40], 20, axis=0)])
    P = np.concatenate([np.repeat(sk["P"][:1], 10, axis=0), P])
    check(not tr.loop_check(_clip(dict(sk, P=P), "stop"))["loop"], "止まって始まり止まって終わっても、姿勢が違えば単発")
    still = dict(sk, P=np.repeat(sk["P"][:1], 30, axis=0))
    check(tr.loop_check(_clip(still, "still")) is None, "全く動かないクリップは判定しない")
    tags = {t["tag"]: t for t in ms.auto_tags(_clip(sk, "w", 0, 63))}
    check("ループ" in tags and "単発" not in tags and tags["ループ"]["start"] == 0 and tags["ループ"]["end"] == 62,
          "自動タグ「ループ」はクリップ全体に付く")
    check("単発" in {t["tag"] for t in ms.auto_tags(_clip(sk, "w", 0, 80))}, "自動タグ「単発」")


def test_real_world(root):
    """公開データで見つかった、実データによくある形"""
    print("[実データによくある形]")
    sk = synth.biped_motion("walk", synth.BIPED_B)
    # 1) Blender の書き出し: アーマチュアの Null の下に、根元の骨が複数並ぶ
    split = synth.edit_skeleton(sk, drop=["root", "jnt_pelvis"])
    p = os.path.join(root, "split.fbx")
    synth.write_ascii_fbx(p, split, armature="Armature")
    sc = fbx_reader.load_fbx(p)
    ids, _ = fbx_reader.skeleton_models(sc)
    check(len(ids) == len(split["names"]) + 1, "Null の下に分かれた骨を1つにまとめる（%d 本 / %d 本 + Null）"
          % (len(ids), len(split["names"])))
    c = ms.clip_from_fbx(p)
    check(sum(c.meta["lower"]) == 2 and len(c.meta["effectors"]) == 5, "まとめた骨格で脚2本・末端5個（%d・%d）"
          % (sum(c.meta["lower"]), len(c.meta["effectors"])))
    # 2) 短いテイク・骨の動かないテイクは、そのテイクだけ飛ばす
    sc.takes.append({"name": "Pose", "start": 0.0, "stop": 1 / 30.0, "channels": sc.takes[0]["channels"]})
    sc.takes.append({"name": "MeshOnly", "start": 0.0, "stop": 1.0, "channels": {-1: {}}})
    check(ms.usable_takes(sc) == [0], "短いテイク・骨の動かないテイクを外す（%s）" % ms.usable_takes(sc))
    # 3) IK・コントロール用の骨は名前で外す（メッシュが無くても）
    ik = synth.edit_skeleton(sk, add={"IK_foot_l": ("root", (10.0, 0.0, 20.0)), "foot_ctrl_r": ("root", (-10.0, 0.0, 20.0))})
    c = ms.extract_clip(dict(ik, src_frames=np.arange(len(ik["P"])), src_fps=24.0, up=np.array([0, 1.0, 0]),
                             front=np.array([0, 0, 1.0])), "ik")
    check(not any(k in c.body.keys for k in ("IK_foot_l", "foot_ctrl_r")), "IK・コントロールの骨を外す")
    # 4) つま先の骨が無く、その場で足踏みする歩きも「歩き」になり、前へ進む速さが出る
    ref = ms.extract_clip(dict(sk, src_frames=np.arange(len(sk["P"])), src_fps=24.0, up=np.array([0, 1.0, 0]),
                               front=np.array([0, 0, 1.0])), "ref")
    ank = synth.edit_skeleton(sk, drop=["l_ball", "l_toe_end", "r_ball", "r_toe_end"], in_place=True)
    c = ms.extract_clip(dict(ank, src_frames=np.arange(len(ank["P"])), src_fps=24.0, up=np.array([0, 1.0, 0]),
                             front=np.array([0, 0, 1.0])), "ankle")
    tags = {t["tag"] for t in ms.auto_tags(c)}
    check("歩き" in tags and "ジャンプ" not in tags, "足首だけ・その場の歩き →「歩き」（%s）" % sorted(tags))
    v0, v1 = float(np.median(ref.F[:, 0])), float(np.median(c.F[:, 0]))
    check(abs(v1 - v0) < 0.25 * v0, "その場の歩きの前への速さが、進む歩きと近い（%.2f / %.2f）" % (v1, v0))
    check(abs(ref.meta["L"] - c.meta["L"]) < 0.1 * ref.meta["L"], "つま先の有無で体格 L がほぼ変わらない（%.1f / %.1f）"
          % (c.meta["L"], ref.meta["L"]))


def test_flight():
    print("[羽ばたき]")
    def clip(sk, name):
        return ms.extract_clip(dict(sk, src_frames=np.arange(len(sk["P"])), src_fps=sk["fps"],
                                    up=np.array([0, 1.0, 0]), front=np.array([0, 0, 1.0])), name)
    fly, glide = clip(synth.bird_motion("fly"), "fly"), clip(synth.bird_motion("glide"), "glide")
    walk = clip(synth.biped_motion("walk", synth.BIPED_A), "walk")
    f = {k: c.F[:, 20:22].mean(axis=0) for k, c in (("fly", fly), ("glide", glide), ("walk", walk))}
    print("   上下の速さ・左右そろった上下: " + ", ".join("%s %.2f %.2f" % (k, v[0], v[1]) for k, v in f.items()))
    check(f["fly"][0] > 3 * max(f["glide"][0], f["walk"][0]), "羽ばたきは上の末端の上下が速い")
    check(f["fly"][1] > 3 * max(f["glide"][1], f["walk"][1]), "羽ばたきは左右がそろって上下する")
    check(np.allclose(ms.mirror_features(fly.F)[:, 20:22], fly.F[:, 20:22]), "羽ばたきの次元は左右反転で変わらない")


def top_names(res, n):
    return [r["clip"] for r in res[:n]]


def test_search(idx):
    print("[似た動きの検索]")
    q = idx.get("heroA/walk.fbx").slice_frames(15, 75)
    res = ms.search_similar(idx, q, top=10)
    for i, r in enumerate(res[:6]):
        print("   " + ms._fmt(r, i))
    # 脚の長さでそろえた物差しでは、人型B の同じ速さの歩きは、人型A の速い歩きより近い
    check(top_names(res, 1)[0] in ("heroA/walk.fbx", "heroB/walk.fbx"), "歩き（同じクリップの別の区間か人型B）が1位")
    names = top_names(res, 10)
    k = names.index("heroA/walk_fast.fbx") if "heroA/walk_fast.fbx" in names else len(names)
    check(set(names[:k]) == {"heroA/walk.fbx", "heroB/walk.fbx"}, "人型A・B の歩きが、速い歩きより上（%s）" % names[:k + 1])
    res_o = ms.search_similar(idx, q, top=10, same_skeleton=False)
    for i, r in enumerate(res_o[:5]):
        print("   " + ms._fmt(r, i))
    check(top_names(res_o, 1)[0] == "heroB/walk.fbx", "別の骨格では、人型B の歩きが1位")
    res_q = ms.search_similar(idx, q, top=10, include=["quad/*"], per_clip=1)
    check(top_names(res_q, 1)[0] == "quad/walk.fbx", "四足だけで探すと「歩き」が1位（%s）" % top_names(res_q, 3))

    q = idx.get("heroA/run.fbx").slice_frames(10, 70)
    res_o = ms.search_similar(idx, q, top=20, same_skeleton=False)
    check(top_names(res_o, 1)[0] == "heroB/run.fbx", "走りのクエリ → 人型B の走りが1位（%s）" % top_names(res_o, 1)[0])
    res_q = ms.search_similar(idx, q, top=10, include=["quad/*"], per_clip=1)
    check(top_names(res_q, 1)[0] == "quad/run.fbx", "走りのクエリ → 四足だけなら走りが1位（%s）" % top_names(res_q, 3))

    q = idx.get("heroA/wave.fbx").slice_frames(20, 70)
    res = ms.search_similar(idx, q, top=10)
    for i, r in enumerate(res[:5]):
        print("   " + ms._fmt(r, i))
    hit = next((r for r in res if r["clip"] == "heroA/wave_left.fbx"), None)
    check(hit is not None and hit["mirrored"], "右手を振るクエリ → 左手を振るクリップが「左右反転」で見つかる")
    res_o = ms.search_similar(idx, q, top=10, same_skeleton=False)
    check(top_names(res_o, 1)[0] == "heroB/wave.fbx", "手を振る → 人型B の手を振るが1位（%s）" % top_names(res_o, 1)[0])

    q = idx.get("heroA/punch.fbx").slice_frames(0, 45)
    res_o = ms.search_similar(idx, q, top=10, same_skeleton=False)
    check(top_names(res_o, 1)[0] == "heroB/punch.fbx", "パンチ → 人型B のパンチが1位（%s）" % top_names(res_o, 1)[0])


def test_poses(idx):
    print("[複数ポーズの検索]")
    qc = idx.get("heroA/jump.fbx")
    poses = ms.poses_from_clip(qc, [9, 20, 33])             # しゃがむ → 空中 → 着地
    res = ms.search_poses(idx, poses, max_gap=1.0, top=10, same_skeleton=False)
    for i, r in enumerate(res[:5]):
        print("   " + ms._fmt(r, i))
    check(top_names(res, 1)[0] == "heroB/jump.fbx", "しゃがむ→空中→着地 で人型B のジャンプが1位")
    res_q = ms.search_poses(idx, poses, max_gap=1.0, top=10, include=["quad/*"])
    check(top_names(res_q, 1)[0] == "quad/jump.fbx", "四足だけならジャンプが1位（%s）" % top_names(res_q, 3))
    r = res[0]
    pf = r["pose_frames"]
    check(pf[0] < pf[1] < pf[2], "見つかったポーズのフレームが順番どおり（%s）" % pf)
    res2 = ms.search_poses(idx, poses, min_gap=0.0, max_gap=0.1, top=5, same_skeleton=False)
    check(not res2 or res2[0]["score"] > res[0]["score"], "間隔の制約を厳しくすると一致度が下がる")


def test_tags(idx):
    print("[タグ付け]")
    expect = {"heroA/idle.fbx": "静止", "heroA/walk.fbx": "歩き", "heroA/run.fbx": "走り",
              "heroA/jump.fbx": "ジャンプ", "heroB/walk.fbx": "歩き",
              "heroB/run.fbx": "走り", "quad/walk.fbx": "歩き", "quad/run.fbx": "走り", "quad/jump.fbx": "ジャンプ",
              "quad/idle.fbx": "静止", "heroA/punch.fbx": "上半身の動作"}
    for name, tag in expect.items():
        c = idx.get(name)
        tags = ms.auto_tags(c)
        cover = sum(t["end"] - t["start"] for t in tags if t["tag"] == tag) / max(c.src_frames[-1] - c.src_frames[0], 1)
        need = 0.3 if tag == "ジャンプ" else (0.15 if tag == "上半身の動作" else 0.4)
        check(cover > need, "%s → 「%s」（クリップの %.0f%%）  他: %s" % (name, tag, 100 * cover,
              ", ".join(sorted({t["tag"] for t in tags} - {tag}))))
    wrong = [t["tag"] for t in ms.auto_tags(idx.get("heroA/walk.fbx")) if t["tag"] in ("走り", "ジャンプ")]
    check(not wrong, "歩きに「走り」「ジャンプ」が付かない")
    turn = {t["tag"] for t in ms.auto_tags(idx.get("heroA/turn.fbx"))}
    check("旋回" not in turn, "1 回転に届かない（約 344 度）その場の回転には「旋回」が付かない（%s）" % sorted(turn))
    # 0.32.0 までのインデックス（冒頭の体の向きが無い）は、プレビューの正面の向きから補う
    old = ms.MotionIndex(idx.dir)
    want = {n: old.clips[n]["yaw0"] for n in old.names()}
    for n in old.names():
        old.clips[n].pop("yaw0")
    old._fill_yaw0()
    diff = max(abs(math.remainder(old.clips[n].get("yaw0", 99) - want[n], 2 * math.pi)) for n in want)
    check(diff < 0.05, "古いインデックスの冒頭の体の向きをプレビューから補う（ずれ最大 %.3f rad）" % diff)
    ms.tag_index_auto(idx)
    store = ms.TagStore(idx.dir)
    store.data["user"] = {}
    store.add("heroA/wave.fbx", 0, 120, "手を振る")
    for st in (6, 36, 66, 96):                       # パンチの瞬間だけ
        store.add("heroA/punch.fbx", st, st + 8, "パンチ")
    store.add("heroA/walk.fbx", 0, 120, "歩く")
    store.save()
    store = ms.suggest_tags(idx)
    sug = store.data["suggested"]
    for c, lst in sorted(sug.items()):
        print("   提案: %s  %s" % (c, ", ".join("%s(%.0f〜%.0f, %.2f)" % (t["tag"], t["start"], t["end"], t["confidence"])
                                             for t in lst)))
    check(any(t["tag"] == "手を振る" for t in sug.get("heroB/wave.fbx", [])), "「手を振る」が人型B の手を振るに提案される")
    check(any(t["tag"] == "手を振る" for t in sug.get("heroA/wave_left.fbx", [])), "「手を振る」が左手版にも提案される")
    check(any(t["tag"] == "パンチ" for t in sug.get("heroB/punch.fbx", [])), "「パンチ」が人型B のパンチに提案される")
    bad = [(c, t["tag"]) for c, lst in sug.items() for t in lst
           if (t["tag"] == "手を振る" and "wave" not in c) or (t["tag"] == "パンチ" and "punch" not in c)]
    check(not bad, "的外れな提案が無い（%s）" % bad)
    store.accept("heroB/wave.fbx", "手を振る")
    check(any(t["tag"] == "手を振る" for t in store.data["user"].get("heroB/wave.fbx", [])), "提案を採用できる")
    store.save()
    # 自動タグの計算の途中で人がタグを付けても、自動タグの保存で消えない（0.9.0）
    orig = ms.auto_tags
    edited = []

    def auto_tags_with_edit(c, rules=None):
        if not edited:
            st = ms.TagStore(idx.dir)
            st.add("heroA/idle.fbx", 0, 10, "途中で付けた")
            st.save()
            edited.append(1)
        return orig(c, rules)

    ms.auto_tags = auto_tags_with_edit
    try:
        ms.tag_index_auto(idx)
    finally:
        ms.auto_tags = orig
    st = ms.TagStore(idx.dir)
    check(any(t["tag"] == "途中で付けた" for t in st.data["user"].get("heroA/idle.fbx", [])) and st.data["auto"],
          "自動タグの途中で付けた人のタグが残る")
    check(any(t["tag"] == "手を振る" for t in st.data["user"].get("heroB/wave.fbx", [])), "採用したタグも残る")
    check(not [f for f in os.listdir(idx.dir) if f.endswith(".tmp")], "一時ファイルが残らない")


def test_storage(root, index_dir):
    print("[インデックスの保存形式]")
    idx = ms.MotionIndex(index_dir)
    check(os.path.exists(os.path.join(index_dir, "features.npz")) and not os.path.exists(os.path.join(index_dir, "clips")),
          "特徴量は features.npz の 1 ファイル")
    names = idx.names()
    ref = {n: idx.get(n) for n in names}
    # 古い形式（INDEX_VERSION 1: clips/*.npz）を作り、読めること・次の保存で移ることを確かめる
    old = os.path.join(root, "index_v1")
    os.makedirs(os.path.join(old, "clips"))
    for n in names:
        ref[n].save(idx._npz(n).replace(index_dir, old))
    import json
    with open(os.path.join(old, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"tool": "motion_search", "version": 1, "clips": idx.clips}, f, ensure_ascii=False)
    v1 = ms.MotionIndex(old)
    c = v1.get(names[0])
    check(np.array_equal(c.F, ref[names[0]].F), "古い形式（clips/*.npz）のインデックスも読める")
    v1.save()
    v2 = ms.MotionIndex(old)
    check(not os.path.exists(os.path.join(old, "clips")) and len(v2.all()) == len(names), "保存すると新しい形式に移る")
    ok = all(np.allclose(v2.get(n).F, ref[n].F, rtol=2e-3, atol=2e-3) and
             np.allclose(v2.get(n).detail, ref[n].detail, rtol=2e-3, atol=2e-3) and
             v2.get(n).detail.shape == ref[n].detail.shape and
             np.array_equal(v2.get(n).contacts, ref[n].contacts) and
             np.array_equal(v2.get(n).src_frames, ref[n].src_frames) for n in names)
    check(ok, "保存して読み直しても同じ（F・detail は float16 の誤差の範囲）")
    # 一覧にあって特徴量に無いクリップ（書き込みの途中で止まったときなど）は一覧から外す
    with open(os.path.join(old, "index.json"), "r", encoding="utf-8") as f:
        data = json.load(f)
    data["clips"]["missing.fbx"] = data["clips"][names[0]]
    with open(os.path.join(old, "index.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    v3 = ms.MotionIndex(old)
    check(len(v3.all()) == len(names) and "missing.fbx" not in v3.clips, "特徴量の無いクリップは一覧から外す")
    v3.remove(names[0])
    v3.save()
    check(len(ms.MotionIndex(old).all()) == len(names) - 1, "消したクリップは保存後も消えている")


def test_duplicates(idx):
    print("[重複の検出]")
    import copy
    import query as qy

    class Extra(object):          # インデックスに、コピー・速さ違い・左右反転を足したもの
        def __init__(self):
            src = idx.get("heroA/punch.fbx")
            self.x = {}
            for name, f in (("copy", lambda F: F), ("fast", lambda F: F[np.linspace(0, len(F) - 1, int(len(F) * 0.85)).round().astype(int)]),
                            ("mirror", ms.mirror_features)):
                c = copy.copy(src)
                c.name = "extra/" + name
                c.F = f(src.F)
                c.src_frames = src.src_frames[:len(c.F)]
                self.x[c.name] = c

        def names(self):
            return idx.names() + sorted(self.x)

        def stats(self):
            return idx.stats()

        def get(self, n):
            return self.x.get(n) or idx.get(n)

    res = qy.find_duplicates(Extra())
    pairs = {frozenset((r["a"], r["b"])): r for r in res}
    pair = lambda a, b: pairs.get(frozenset((a, b)))
    for r in res:
        print("   %-22s ↔ %-22s %.3f%s%s" % (r["a"], r["b"], r["score"], " 反転" if r["mirrored"] else "",
                                            " 同一" if r["identical"] else ""))
    check((pair("extra/copy", "heroA/punch.fbx") or {}).get("identical"), "コピーを同一として見つける")
    check(pair("extra/fast", "heroA/punch.fbx"), "速さだけ違うものを見つける")
    check((pair("extra/mirror", "heroA/punch.fbx") or {}).get("mirrored"), "左右反転したものを見つける")
    check(pair("heroA/wave.fbx", "heroA/wave_left.fbx"), "左右の手を入れ替えた wave を見つける")
    check(not [r for r in res if {r["a"], r["b"]} == {"heroA/walk.fbx", "heroA/run.fbx"}], "歩きと走りは重複にしない")
    check(not [r for r in res if {r["a"], r["b"]} == {"heroA/walk.fbx", "heroA/walk_fast.fbx"}], "歩幅の違う歩きは重複にしない")


def test_map(idx, root):
    print("[分布マップ]")
    clips = idx.all()
    names = [c.name for c in clips]
    axes = mm.MapAxes.fit(clips, idx.stats())
    xy = axes.project(clips)
    check(xy.shape == (len(clips), 2) and np.isfinite(xy).all(), "全クリップが 2 次元の点になる（%s）" % (xy.shape,))
    ev = axes.explained
    check(0 < ev[1] <= ev[0] < 1, "寄与率が大きい順（%.2f, %.2f）" % tuple(ev))
    P = dict(zip(names, xy))
    d = lambda a, b: float(np.linalg.norm(P[a] - P[b]))
    D = mm.descriptors(clips, idx.stats())
    Dn = dict(zip(names, D))
    check(np.allclose(Dn["heroA/wave.fbx"], Dn["heroA/wave_left.fbx"], atol=0.2),
          "右手と左手で手を振る動きは、要約がほぼ同じ（左右反転を同じ場所に置く）")
    check(d("heroA/walk.fbx", "heroB/walk.fbx") < d("heroA/walk.fbx", "heroA/jump.fbx"),
          "人型A・B の歩きは、A の歩きとジャンプより近い（%.2f < %.2f）"
          % (d("heroA/walk.fbx", "heroB/walk.fbx"), d("heroA/walk.fbx", "heroA/jump.fbx")))
    # 骨格に無い部位: ヘビ（脚なし）の脚の次元は欠けた値にし、近いクリップの値で補う
    snake = idx.get("misc/snake.fbx")
    ds = mm.clip_descriptor(snake.F, idx.stats(), snake.meta.get("n_lower"))
    check(snake.meta.get("n_lower") == 0 and np.isnan(ds).sum() > 0, "脚の無い骨格の脚の次元は欠けた値（%d 個）" % np.isnan(ds).sum())
    check(np.isfinite(P["misc/snake.fbx"]).all(), "欠けた値は補って点にする")
    check(len(axes.ref) > 0 and not np.isnan(axes.ref).any(), "補うための参照のクリップを軸に持つ（%d 本）" % len(axes.ref))
    # 軸の保存と読み直し・版の違い
    path = os.path.join(root, "map.json")
    axes.save(path)
    ax2 = mm.MapAxes.load(path)
    check(ax2 is not None and np.allclose(ax2.project(clips), xy), "保存した軸を読み直すと同じ点になる")
    dd = axes.to_dict()
    dd["feature_version"] = ms.FEATURE_VERSION - 1
    check(mm.MapAxes.from_dict(dd) is None, "特徴量の版が違う軸は使わない（作り直す）")
    check(mm.MapAxes.load(os.path.join(root, "nothing.json")) is None, "軸のファイルが無ければ None")
    # 軸を固定すると、クリップを足しても前の点は動かない（作り直したときだけ動く）
    sub = [c for c in clips if not c.name.startswith("quad/")]
    ax_sub = mm.MapAxes.fit(sub, idx.stats())
    before = ax_sub.project(sub)
    after = ax_sub.project(clips)[[names.index(c.name) for c in sub]]
    check(np.allclose(before, after), "あとから足したクリップは、今の軸に当てはめるだけ（前の点は動かない）")
    r1 = mm.build_map(idx, path=os.path.join(root, "map2.json"))
    r2 = mm.build_map(idx, path=os.path.join(root, "map2.json"))
    check(r1["refit"] and not r2["refit"] and np.allclose(r1["xy"], r2["xy"]), "2 回目は保存した軸を使う")
    # 選んだ群: 代表・特徴・群に近いクリップ（平面ではなく、そろえた要約の空間で比べる）
    X = axes.normalized(clips)
    check(np.allclose(axes.project(clips, X), xy), "そろえた要約を渡しても同じ点になる")
    walks = [names.index("heroA/walk.fbx"), names.index("heroB/walk.fbx")]
    prof = mm.group_profile(X, walks)
    check(prof["representative"] in walks and prof["spread"] > 0, "代表は選んだクリップの 1 本（%s）" % names[prof["representative"]])
    check(prof["traits"] and all(abs(t["z"]) >= 0.5 for t in prof["traits"]), "全体とずれている特徴を返す（%s）"
          % ", ".join("%s %+.1f" % (t["name"], t["z"]) for t in prof["traits"]))
    sc = mm.group_scores(X, walks)
    sc[walks] = np.inf
    check(names[int(np.argmin(sc))] == "heroA/walk_fast.fbx", "歩き 2 本に一番近いのは速い歩き（%s）" % names[int(np.argmin(sc))])
    one = mm.group_scores(X, [names.index("heroA/jump.fbx")])
    one[names.index("heroA/jump.fbx")] = np.inf
    check(names[int(np.argmin(one))] == "heroB/jump.fbx", "1 本だけ選んでも探せる（ジャンプ → %s）" % names[int(np.argmin(one))])
    check(mm.group_profile(X, [3])["spread"] == 0.0, "1 本の群はばらつき 0")
    try:
        mm.group_profile(X, [])
        check(False, "空の群はエラー")
    except ValueError:
        check(True, "空の群はエラー")
    # 距離をブロックに分けても、全部を一度に計算したときと同じ値になる
    rng = np.random.default_rng(1)
    Y = rng.normal(size=(300, X.shape[1]))
    mem = rng.choice(len(Y), 120, replace=False)
    full = np.sort(mm._dist(Y, Y[mem]), axis=1)[:, :60].mean(axis=1)
    pair = float(mm._dist(Y[mem], Y[mem])[np.triu_indices(len(mem), 1)].mean())
    keep = mm.GROUP_BLOCK
    mm.GROUP_BLOCK = 500                                # 細かいブロックに分ける
    try:
        blk, spread = mm.group_scores(Y, mem), mm.group_profile(Y, mem)["spread"]
    finally:
        mm.GROUP_BLOCK = keep
    check(np.allclose(blk, full) and abs(spread - pair) < 1e-9,
          "群に近い順・群のばらつきを、ブロックに分けても同じ値で出す（差 %.1e・%.1e）"
          % (np.abs(blk - full).max(), abs(spread - pair)))
    # 外れ値の候補: ほかから離れたクリップ
    iso = mm.isolation(X)
    check(iso.shape == (len(clips),) and abs(np.median(iso) - 1) < 1e-9, "離れ具合は全体の中央値で 1 になる")
    check(np.allclose(iso, mm.isolation(X, block=3)), "区切って計算しても同じ")
    Xo = np.vstack([X, X[0] + 25.0])
    io = mm.isolation(Xo)
    check(int(np.argmax(io)) == len(X) and io[-1] > 3, "ほかから遠い点が一番離れている（%.1f 倍）" % io[-1])
    rs = mm.outlier_reasons(Xo, len(X))
    check(len(rs) == 2 and all(r["z"] > 0 for r in rs), "離れている理由の特徴を返す（%s）" % ", ".join(r["name"] for r in rs))
    t0 = time.time()
    big = [ms.Clip("c%d" % i, {}, np.random.RandomState(i).randn(60, ms.NF).astype(np.float32), np.zeros((60, 3)),
                   np.zeros((60, 1), bool), np.arange(60.0)) for i in range(3000)]
    mm.MapAxes.fit(big, idx.stats()).project(big)
    check(time.time() - t0 < 10, "3000 本でも速く並べられる（%.2f 秒）" % (time.time() - t0))


def test_move_tags():
    print("[移動の向き（ファイルの正面）・旋回のタグ]")
    cfg = synth.BIPED_A

    def tags(sk):
        c = _clip(sk, "m")
        out = {}
        for t in ms.auto_tags(c):
            out[t["tag"]] = out.get(t["tag"], 0.0) + (t["end"] - t["start"]) / max(c.src_frames[-1], 1)
        return c, out

    walk = synth.biped_motion("walk", cfg)
    c, t = tags(walk)
    check("後退" not in t and "横移動" not in t, "Z+ へ歩く →「後退」「横移動」が付かない（%s）" % sorted(t))
    check(abs(c.meta["yaw0"]) < 0.1, "冒頭の体の向きがファイルの正面に近い（%.2f rad）" % c.meta["yaw0"])
    c, t = tags(dict(walk, P=walk["P"][::-1].copy()))
    check(t.get("後退", 0) > 0.5 and "横移動" not in t, "Z+ を向いて −Z へ歩く →「後退」（%s）" % sorted(t))
    # 体の向きの推定が逆を向いていても（前後の速さが逆に出ても）、冒頭の向きをファイルの正面とみなすので後退にしない
    c0, _ = tags(walk)
    flip = ms.Clip(c0.name, dict(c0.meta), c0.F.copy(), c0.detail, c0.contacts, c0.src_frames)
    flip.F[:, 0] *= -1.0
    flip.F[:, 1] *= -1.0
    flip.meta["yaw0"] = c0.meta["yaw0"] + math.pi
    vf, vl = ms.front_velocity(flip)
    check(np.median(vf) > 0 and "後退" not in {x["tag"] for x in ms.auto_tags(flip)},
          "体の向きの推定が冒頭から逆でも、Z+ への歩きは後退にならない")
    # 体を +X に向けて +X へ歩く: ファイルの正面（Z+）に対しては横（+X は左）
    c, t = tags(synth.biped_motion("walk", cfg, yaw0=math.pi / 2))
    vf, vl = ms.front_velocity(c)
    check(t.get("横移動", 0) > 0.5 and np.median(vl) > 0, "+X へ動く → ファイルの正面に対して「横移動」（左。%s）" % sorted(t))
    st = qy.clip_stats(c)["direction"]
    check(st is not None and abs(st - 90) < 15, "数値の条件の移動の向きもファイルの正面で測る（%.0f 度）" % (st or 0))
    # 旋回: 1 回転以上だけ
    _, t = tags(synth.biped_motion("turn", cfg, turn_speed=3.0))
    check(t.get("旋回", 0) > 0.5, "その場で約 2 回転 →「旋回」（クリップの %.0f%%）" % (100 * t.get("旋回", 0)))
    _, t = tags(synth.biped_motion("turn", cfg, dur=3.0, turn_speed=1.5))
    check("旋回" not in t, "半回転ほど（約 260 度）では「旋回」が付かない（%s）" % sorted(t))
    _, t = tags(synth.biped_motion("turn", cfg, dur=2.2, turn_speed=3.0))
    check(t.get("旋回", 0) > 0.5, "速く 1 回転（約 380 度）→「旋回」（%s）" % sorted(t))


def test_stats_direction():
    print("[移動の向き・向こう側の範囲の条件]")

    class Fake:
        def __init__(self, fwd, left):
            self.F = np.zeros((61, ms.NF), np.float32)
            self.F[:, 0], self.F[:, 1] = fwd, left
            self.meta = {"fps": 30.0, "n_lower": 2}

    d = {k: qy.clip_stats(Fake(*v))["direction"] for k, v in
         {"前": (1, 0), "左": (0, 1), "右": (0, -1), "後ろ": (-1, 0), "その場": (0.01, 0)}.items()}
    check(abs(d["前"]) < 1 and abs(d["左"] - 90) < 1 and abs(d["右"] + 90) < 1 and abs(abs(d["後ろ"]) - 180) < 1,
          "前 0・左 +90・右 −90・後ろ ±180 度")
    check(d["その場"] is None, "ほとんど動かないときは値なし")
    back = {"direction": [135, -135]}
    check(qy._match({"direction": 179.0}, back) and qy._match({"direction": -170.0}, back)
          and not qy._match({"direction": 0.0}, back), "最小 > 最大は向こう側（後ろ）")
    check(not qy._match({"direction": None}, {"direction": [-45, 45]}), "値なしは条件に合わない")


def test_window_min():
    print("[区間の最小（複数ポーズの検索の DP）]")
    rng = np.random.default_rng(0)
    ln = np.array([1, 7, 30, 3, 50])
    st = np.concatenate([[0], np.cumsum(ln)[:-1]])
    R = int(ln.sum())
    C = rng.integers(0, 5, R).astype(float)          # 同じ値が多い
    C[rng.random(R) < 0.1] = np.inf
    loc = ms._local_index(st, ln)
    ok = True
    cases = [(np.full(R, lo), np.full(R, hi)) for lo, hi in [(1, 1), (1, 4), (3, 9), (2, 60)]]
    cases.append((np.repeat([1, 2, 1, 3, 1], ln), np.repeat([4, 5, 9, 3, 8], ln)))   # クリップごとに fps が違うとき
    for lo_r, hi_r in cases:
        M, arg = ms._window_min(C, loc, st, ln, lo_r, hi_r)
        for t in range(R):
            best, ba = np.inf, None
            for o in range(lo_r[t], hi_r[t] + 1):
                if loc[t] >= o and C[t - o] < best:
                    best, ba = C[t - o], t - o
            ok = ok and M[t] == best and (ba is None or arg[t] == ba)
    check(ok, "クリップをまたがず、同じ値なら近いほうを選ぶ（ループで求めた値と同じ）")


def test_binary(root):
    print("[バイナリ FBX]")
    sk = synth.biped_motion("walk", synth.BIPED_B)
    p = os.path.join(root, "bin.fbx")
    for ver, comp in ((7400, True), (7400, False), (7500, True), (7700, True)):
        synth.write_binary_fbx(p, sk, version=ver, compress=comp, geometry=2000)
        sc = fbx_reader.load_fbx(p)
        out = fbx_reader.sample_skeleton(sc, 0, fps=24.0)
        order = [sk["names"].index(n) for n in out["names"]]
        err = np.abs(out["P"] - sk["P"][:, order]).max()
        check(sc.version == ver and err < 1e-3, "バイナリ %d（%s）の位置が元と一致（最大誤差 %.2e）"
              % (ver, "配列を圧縮" if comp else "圧縮なし", err))
    root_node, _ = fbx_reader.parse_file(p)
    geo = [n for n in root_node.find("Objects").children if n.name == "Geometry"]
    check(len(geo) == 1 and not geo[0].children and geo[0].props[2] == "Mesh",
          "メッシュ（Geometry）の頂点の配列は展開しない")
    with open(p, "rb") as f:
        data = f.read()
    bad = os.path.join(root, "bad.fbx")
    for label, b in (("途中で切れた（半分）", data[:len(data) // 2]), ("途中で切れた（終わり近く）", data[:len(data) - 400]),
                     ("ヘッダーだけ", data[:27]), ("ノードの位置が壊れた", data[:27] + b"\xff" * 12 + data[39:])):
        with open(bad, "wb") as f:
            f.write(b)
        try:
            fbx_reader.load_fbx(bad)
            check(False, "%s FBX はエラーにする" % label)
        except fbx_reader.FbxError as e:
            check(True, "%s FBX はわかるエラーにする（%s）" % (label, e))
        except Exception as e:
            check(False, "%s FBX は FbxError にする（%s: %s）" % (label, type(e).__name__, e))


def test_rebuild_failure(root):
    print("[インデックスの更新の失敗]")
    d = os.path.join(root, "upd")
    os.makedirs(os.path.join(d, "a"))
    os.makedirs(os.path.join(root, "upd2"))
    good = os.path.join(d, "a", "walk.fbx")
    synth.write_ascii_fbx(good, synth.biped_motion("walk", synth.BIPED_A))
    synth.write_ascii_fbx(os.path.join(d, "a", "run.fbx"), synth.biped_motion("run", synth.BIPED_A))
    synth.write_ascii_fbx(os.path.join(root, "upd2", "jump.fbx"), synth.biped_motion("jump", synth.BIPED_A))
    ix = os.path.join(root, "upd_index")
    ms.build_index(d, ix, workers=1)
    old = ms.MotionIndex(ix)                          # 0.33.0 までのように、別のフォルダのクリップが混ざった状態にする
    old.add(ms.clip_from_fbx(os.path.join(root, "upd2", "jump.fbx")))
    old.save()
    before = ms.MotionIndex(ix).get("a/walk.fbx").F.copy()
    for name in ("walk.fbx", "run.fbx"):              # 同じパスを壊れたファイルで置き換える
        p = os.path.join(d, "a", name)
        with open(p, "wb") as f:
            f.write(b"Kaydara FBX Binary  \x00\x1a\x00" + b"\xe8\x1c\x00\x00" + b"\x00" * 40)
        os.utime(p, (time.time() + 5, time.time() + 5))
    for workers in (1, 2):
        got = []
        ms._progress_sink = lambda i, n: got.append((i, n))
        try:
            ms.build_index(d, ix, workers=workers)
        finally:
            ms._progress_sink = None
        check(got and got[0] == (0, 2) and got[-1] == (2, 2) and [x for x, _ in got] == sorted(x for x, _ in got),
              "作成の進み具合を、読む本数のうち済んだ数で返す（%d プロセス: %s）" % (workers, got))
        idx = ms.MotionIndex(ix)
        check("a/walk.fbx" in idx.clips and "a/run.fbx" in idx.clips and np.array_equal(idx.get("a/walk.fbx").F, before),
              "読めなくなったファイルの前のクリップは残す（%d プロセス）" % workers)
    check("jump.fbx" in idx.clips, "名前の似た別のフォルダ（upd2）のクリップは消さない")
    synth.write_ascii_fbx(good, synth.biped_motion("run", synth.BIPED_A))   # 直したら置き換わる
    os.utime(good, (time.time() + 10, time.time() + 10))
    idx = ms.build_index(d, ix, workers=1)
    check(not np.array_equal(idx.get("a/walk.fbx").F, before), "読めるファイルに直すと新しい中身に置き換わる")


def test_partial_takes(root):
    print("[複数テイクの一部が読めないときの更新]")
    d = os.path.join(root, "takes")
    os.makedirs(d)
    p = os.path.join(d, "hero.fbx")
    synth.write_ascii_fbx(p, synth.biped_motion("walk", synth.BIPED_A))
    ix = os.path.join(root, "takes_index")
    opt = {"takes": ("Walk", "Run", "Attack"), "fail": set()}
    load0, sample0 = fbx_reader.load_fbx, fbx_reader.sample_skeleton

    def load(path, *a, **k):                       # 1 本の FBX を、同じ動きのテイクが並んだものに見せる
        sc = load0(path, *a, **k)
        t0 = sc.takes[0]
        sc.takes[:] = [dict(t0, name=n) for n in opt["takes"]]
        return sc

    def sample(scene, take, *a, **k):
        if scene.takes[take]["name"] in opt["fail"]:
            raise RuntimeError("読めないテイク（テスト）")
        return sample0(scene, take, *a, **k)

    def rebuild(motion=None, fail=(), takes=None):
        if motion:
            synth.write_ascii_fbx(p, synth.biped_motion(motion, synth.BIPED_A))
        t = time.time() + 5 + len(os.listdir(root))
        os.utime(p, (t, t))
        opt["fail"] = set(fail)
        if takes:
            opt["takes"] = takes
        return ms.build_index(d, ix, workers=1)

    fbx_reader.load_fbx, fbx_reader.sample_skeleton = load, sample
    try:
        idx = ms.build_index(d, ix, workers=1)
        names = ["hero.fbx::%s" % n for n in ("Walk", "Run", "Attack")]
        check(sorted(idx.clips) == sorted(names), "テイクごとにクリップにする（%s）" % sorted(idx.clips))
        saved = ms.MotionIndex(ix)                # 比べるのは保存した値（保存で精度を落とすため）
        before = {n: saved.get(n).F.copy() for n in names}
        rebuild("run", fail=["Attack"])
        idx = ms.MotionIndex(ix)
        check(names[2] in idx.clips and np.array_equal(idx.get(names[2]).F, before[names[2]]),
              "1 つのテイクだけ読めないとき、そのテイクの前のクリップを残す")
        check(all(not np.array_equal(idx.get(n).F, before[n]) for n in names[:2]),
              "読めたテイクだけ新しい中身に置き換わる")
        kept = {n: idx.get(n).F.copy() for n in names}
        rebuild("jump", fail=["Walk", "Run", "Attack"])
        idx = ms.MotionIndex(ix)
        check(sorted(idx.clips) == sorted(names) and all(np.array_equal(idx.get(n).F, kept[n]) for n in names),
              "すべてのテイクが読めないとき、前のクリップをすべて残す")
        idx = rebuild(takes=("Walk", "Run"))
        check(sorted(idx.clips) == sorted(names[:2]), "読めた結果、無くなったテイクのクリップは消す（%s）" % sorted(idx.clips))
        idx = ms.MotionIndex(ix)
        check(sorted(idx.clips) == sorted(names[:2]), "保存したインデックスにも反映する")
    finally:
        fbx_reader.load_fbx, fbx_reader.sample_skeleton = load0, sample0


def test_other_folder(root):
    print("[別のフォルダから作ったインデックス]")
    a, b, ix = (os.path.join(root, "src", n) for n in ("a", "b", "index"))
    for d, kinds in ((a, ("idle", "walk", "run")), (b, ("walk", "jump"))):
        os.makedirs(os.path.join(d, "sub"))
        for k in kinds:
            synth.write_ascii_fbx(os.path.join(d, "sub", k + ".fbx"),
                                  synth.biped_motion(k if d == a else "punch", synth.BIPED_A))
    ms.build_index(a, ix, workers=1)
    before = ms.MotionIndex(ix).get("sub/walk.fbx").F.copy()
    try:
        ms.build_index(b, ix, workers=1)
        err = None
    except ms.OtherFolderError as e:
        err = str(e)
    idx = ms.MotionIndex(ix)
    check(err and a in err and len(idx.clips) == 3 and np.array_equal(idx.get("sub/walk.fbx").F, before),
          "別のフォルダから作ろうとすると断り、元のインデックスを変えない")
    with open(idx.manifest_path, encoding="utf-8") as f:     # 0.33.0 までのインデックスには、元のフォルダの記録が無い
        data = json.load(f)
    data.pop("build")
    with open(idx.manifest_path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    check(ms.other_source(ix, b) == (a, 3) and ms.other_source(ix, os.path.join(a, ".")) is None,
          "元のフォルダの記録が無くても、クリップのパスから見分ける")
    idx = ms.build_index(b, ix, workers=1, replace=True)
    check(sorted(idx.clips) == ["sub/jump.fbx", "sub/walk.fbx"] and ms.source_folder(ms.MotionIndex(ix)) == b,
          "置き換えると、新しいフォルダのクリップだけになる（%s）" % sorted(idx.clips))
    st = ms.TagStore(ix)
    st.add("sub/jump.fbx", 0, 10, "跳ぶ")
    st.save()
    os.rename(os.path.join(b, "sub", "walk.fbx"), os.path.join(b, "sub", "other.fbx"))
    synth.write_ascii_fbx(os.path.join(b, "sub", "other.fbx"), synth.biped_motion("run", synth.BIPED_A))
    idx = ms.build_index(os.path.join(b, "sub"), ix, workers=1, replace=True)
    check(sorted(idx.clips) == ["jump.fbx", "other.fbx"] and "jump.fbx" in ms.TagStore(ix).data["user"],
          "下のフォルダに置き換えると、名前を付け直してタグも付いていく（%s）" % sorted(idx.clips))


def test_renamed(root):
    print("[改名・移動した FBX のタグとお気に入り]")
    d, ix = os.path.join(root, "ren"), os.path.join(root, "ren_index")
    os.makedirs(os.path.join(d, "x"))
    for k in ("idle", "walk", "run", "jump", "punch"):
        synth.write_ascii_fbx(os.path.join(d, k + ".fbx"), synth.biped_motion(k, synth.BIPED_A))
    for n in ("twin1", "twin2"):                      # 中身がまったく同じ 2 本
        synth.write_ascii_fbx(os.path.join(d, n + ".fbx"), synth.biped_motion("walk", synth.BIPED_B))
    ms.build_index(d, ix, workers=1)
    st = ms.TagStore(ix)
    for n in ("idle", "walk", "run", "jump", "punch", "twin1", "twin2"):
        st.add(n + ".fbx", 0, 30, "T-" + n)
    st.data["rejected"] = {"walk.fbx": [{"tag": "走る", "start": 0.0, "end": 9.0}]}
    st.save()
    cs = ws.CollectionStore(ix)
    cs.add("良い", "walk.fbx", 0, 30)
    cs.add("良い", "idle.fbx", 0, 30)
    cs.save()

    def mv(a, b):
        os.rename(os.path.join(d, a), os.path.join(d, b))
    mv("walk.fbx", "aruki.fbx")                       # 改名
    mv("run.fbx", "x/run.fbx")                        # 移動
    mv("jump.fbx", "x/tobu.fbx")                      # 両方
    os.utime(os.path.join(d, "x", "tobu.fbx"), (1, 1))    # 更新日時が変わっても、中身で見分ける
    os.remove(os.path.join(d, "punch.fbx"))           # 消した
    mv("twin1.fbx", "x/twin1.fbx")                    # 同じ中身の 2 本は、ファイル名で見分ける
    mv("twin2.fbx", "x/twin2.fbx")
    log = []
    ms._log_sink = log
    try:
        ms.build_index(d, ix, workers=1)
    finally:
        ms._log_sink = None
    tags = {c: [t["tag"] for t in lst] for c, lst in ms.TagStore(ix).data["user"].items() if lst}
    check(tags == {"idle.fbx": ["T-idle"], "aruki.fbx": ["T-walk"], "x/run.fbx": ["T-run"], "x/tobu.fbx": ["T-jump"],
                   "x/twin1.fbx": ["T-twin1"], "x/twin2.fbx": ["T-twin2"], "punch.fbx": ["T-punch"]},
          "同じ中身のクリップにタグを付け替え、消したものは残す（%s）" % tags)
    check(ms.TagStore(ix).data["rejected"].keys() == {"aruki.fbx"}, "却下した提案も付け替える")
    check([x["clip"] for x in ws.CollectionStore(ix).collections["良い"]] == ["aruki.fbx", "idle.fbx"], "お気に入りも付け替える")
    check(any(x.startswith("改名・移動した 5 本") for x in log) and any(x.startswith("注意: ") and "punch.fbx" in x for x in log),
          "付け替えた数と、付け替えられなかったものを知らせる")
    for n in ("x/twin1.fbx", "x/twin2.fbx"):          # どちらがどちらか決められない改名（更新日時も変わった）
        mv(n, n.replace("twin", "zz"))
        os.utime(os.path.join(d, n.replace("twin", "zz")), (5, 5))
    del log[:]
    ms._log_sink = log
    try:
        ms.build_index(d, ix, workers=1)
    finally:
        ms._log_sink = None
    left = ms.TagStore(ix).data["user"]
    check("x/twin1.fbx" in left and "x/twin2.fbx" in left and any(x.startswith("注意: ") for x in log),
          "同じ中身が複数あって決められないときは、付け替えずに知らせる")
    p = os.path.join(d, "aruki.fbx")                  # 改名と一緒に計算の条件が変わっても、大きさと更新日時で見分ける
    s = os.stat(p)
    mv("aruki.fbx", "walk.fbx")
    ms.build_index(d, ix, workers=1, extra_ignore="*ToeBase")
    check(os.stat(os.path.join(d, "walk.fbx")).st_mtime == s.st_mtime and "walk.fbx" in ms.TagStore(ix).data["user"],
          "除外する骨を一緒に変えても付け替える")
    with open(os.path.join(ix, "tags.json"), "w", encoding="utf-8") as f:
        f.write("{")
    mv("walk.fbx", "w2.fbx")
    check("w2.fbx" in ms.build_index(d, ix, workers=1).clips, "tags.json が壊れていても、インデックスは更新する")


    # 腕を除外すると待機とパンチの特徴量が同じになる。今回足したものを選ぶ
    d2, ix2 = os.path.join(root, "ren2"), os.path.join(root, "ren2_index")
    os.makedirs(d2)
    for k in ("idle", "punch"):
        synth.write_ascii_fbx(os.path.join(d2, k + ".fbx"), synth.biped_motion(k, synth.BIPED_A))
    ms.build_index(d2, ix2, workers=1, extra_ignore="*hand*;*head*;*fore*")
    st = ms.TagStore(ix2)
    st.add("idle.fbx", 0, 30, "待機OK")
    st.save()
    os.rename(os.path.join(d2, "idle.fbx"), os.path.join(d2, "taiki.fbx"))
    os.utime(os.path.join(d2, "taiki.fbx"), (1, 1))
    ms.build_index(d2, ix2, workers=1)
    check("taiki.fbx" in ms.TagStore(ix2).data["user"], "特徴量が同じ別のクリップがあっても、改名したほうに付け替える")


def test_stale(root):
    print("[古い版の特徴量]")
    d, ix = os.path.join(root, "stale"), os.path.join(root, "stale_index")
    os.makedirs(d)
    for k in ("idle", "walk", "run", "jump"):
        synth.write_ascii_fbx(os.path.join(d, k + ".fbx"), synth.biped_motion(k, synth.BIPED_A))
    idx = ms.build_index(d, ix, workers=1)
    ms.tag_index_auto(idx)
    auto = ms.TagStore(ix).data["auto"]
    for n in ("walk.fbx", "run.fbx"):
        idx.clips[n]["feature_version"] = ms.FEATURE_VERSION - 1
    idx.save()
    w = ws.Workspace()
    w.add(ix)
    for _ in range(2):                                # 開き直しても数は同じ
        got, status = w.open()
        check(sorted(got.clips) == ["idle.fbx", "jump.fbx"] and (status[0]["clips"], status[0]["stale"]) == (4, 2),
              "インデックスが 1 つでも、古い版のクリップを外して数を知らせる（%s）" % status[0]["stale"])
    q = got.get("idle.fbx")
    names = {r["clip"] for r in ms.search_similar(got, q, top=20)}
    check(names and names <= {"idle.fbx", "jump.fbx"}, "検索にも出ない（%s）" % sorted(names))
    ms.tag_index_auto(got)
    check(ms.TagStore(ix).data["auto"] == auto, "自動タグを付け直しても、外したクリップの分は残す")
    try:
        got.save()
        ok = False
    except ValueError:
        ok = True
    check(ok and len(ms.MotionIndex(ix).clips) == 4, "外したまま保存して消さない")
    got, status = w.open(multi=True)
    check(len(got.clips) == 2 and len(got.hidden) == 2 and status[0]["stale"] == 2, "まとめて開くときも同じ")
    for m in idx.clips.values():
        m["feature_version"] = ms.FEATURE_VERSION - 1
    idx._dirty = True
    idx.save()
    w.forget()
    got, status = w.open()
    try:
        ms.search_similar(got, q)
        err = ""
    except ValueError as e:
        err = str(e)
    check(not got.clips and status[0]["source"] == d and "作り直" in err, "すべて古ければ、作り直すように知らせる")


def test_batch():
    print("[まとめて計算]")
    rng = np.random.default_rng(3)
    ok = True
    for m in (6, 9, 31):
        lens = [2, 3, 7, 20, 41]
        costs = [np.round(rng.random((m, n)), 1) for n in lens]      # 丸めて、同じ値の選び方も比べる
        C = np.full((m, len(lens), max(lens)), np.inf)
        for j, c in enumerate(costs):
            C[:, j, :c.shape[1]] = c
        got = ms._dtw_many(C)
        ok = ok and all((float(got[0][j]), int(got[1][j]), int(got[2][j])) == ms.subseq_dtw(c) for j, c in enumerate(costs))
    check(ok, "候補をまとめた DTW は、1 つずつの DTW と同じ")
    A = rng.random((9, 5))
    B = rng.random((4, 12, 5))
    check(np.allclose(ms._pair_cost_many(A, B), np.stack([ms._pair_cost(A, b) for b in B], axis=1)), "距離もまとめて同じ値になる")

    clips = [_clip(synth.biped_motion(k, cfg, dur=d), "%s_%s_%s" % (k, i, d))
             for k in ("walk", "jump") for i, cfg in enumerate((synth.BIPED_A, synth.BIPED_B)) for d in (0.1, 0.2, 0.4, 2.0)]
    clips += [_clip(synth.quad_motion("walk", dur=d), "quad%s" % d) for d in (0.3, 2.0)] + [_clip(synth.snake_motion(), "snake")]
    stats = (np.zeros(ms.NF), np.ones(ms.NF))
    bad = []
    for c, s in zip(clips, tr.ClipStates.many(clips, stats)):
        one = tr.ClipStates(c, stats)
        for k, v in one.__dict__.items():
            if not np.array_equal(np.asarray(v, dtype=object if k in ("slots", "signature") else None),
                                  np.asarray(getattr(s, k), dtype=object if k in ("slots", "signature") else None)):
                bad.append((c.name, k))
    check(not bad, "接続の状態は、まとめても 1 本ずつでも同じ（短いクリップ・四足・脚の無い骨格も。%s）" % bad[:3])

    t = ms._name_test(["a[[]1].fbx", "b[*].fbx", "walk*", "x[12].fbx"])
    check(t("a[1].fbx") and t("b*.fbx") and not t("bb.fbx") and t("walk_3") and t("x1.fbx") and not t("x3.fbx"),
          "名前の絞り込みは、ワイルドカードの無いものとあるものを一緒に使える")


def test_suggest_large(idx):
    print("[本数が多いときのタグの提案]")
    q = idx.get(idx.names()[0]).slice(0, 40)
    keep = ms.SUGGEST_SAMPLE, ms.SUGGEST_CANDIDATES
    try:
        res, bg = ms._spread_example(idx, q, 0.3)
        want = {(r["clip"], r["start"], r["end"]) for r in res if r["score"] <= 0.7 * bg}
        ms.SUGGEST_SAMPLE, ms.SUGGEST_CANDIDATES = 12, 8       # 少ない本数でも、一部から見積もる道を通す
        res2, bg2 = ms._spread_example(idx, q, 0.3)
    finally:
        ms.SUGGEST_SAMPLE, ms.SUGGEST_CANDIDATES = keep
    got = {(r["clip"], r["start"], r["end"]) for r in res2 if r["score"] <= 0.7 * bg2}
    check(want and got == want, "候補を絞っても、同じ区間を提案する（%d 件・中央値 %.2f と %.2f）" % (len(want), bg, bg2))


def test_ignore(root):
    print("[除外する骨]")
    check(ms.parse_ignore("*Finger*; *_weapon* ,\n *finger*  ik_?") == ["*finger*", "*_weapon*", "ik_?"],
          "; , 改行・空白で区切り、小文字にして重複を外す")
    check(ms.parse_ignore(["A*", "", "a*"]) == ["a*"] and ms.parse_ignore(None) == [], "リストも読む")
    d = os.path.join(root, "ign")
    os.makedirs(d)
    synth.write_ascii_fbx(os.path.join(d, "walk.fbx"), synth.biped_motion("walk", synth.BIPED_A))
    ix = os.path.join(root, "ign_index")
    n0 = ms.build_index(d, ix, workers=1).clips["walk.fbx"]["joints"]
    idx = ms.build_index(d, ix, workers=1, extra_ignore="*ToeBase; *HANDINDEX2")
    m = idx.clips["walk.fbx"]
    check(m["joints"] == n0 - 4 and m["ignore_extra"] == ["*toebase", "*handindex2"],
          "ワイルドカードで足した骨を外して読み直す（骨 %d → %d）" % (n0, m["joints"]))
    check(ms.index_ignore(ix) == ["*toebase", "*handindex2"], "足した除外をインデックスに保存する")
    got = []
    ms._progress_sink = lambda i, n: got.append((i, n))
    try:
        idx = ms.build_index(d, ix, workers=1)
    finally:
        ms._progress_sink = None
    check(got == [(0, 0)] and idx.clips["walk.fbx"]["joints"] == n0 - 4,
          "指定しないで更新すると、保存した除外のまま変更なしで飛ばす（%s）" % got)
    idx = ms.build_index(d, ix, workers=1, extra_ignore="")
    check(idx.clips["walk.fbx"]["joints"] == n0 and "ignore_extra" not in idx.clips["walk.fbx"] and ms.index_ignore(ix) == [],
          "除外を空にすると、もとの骨で読み直す")
    inc = ["hips", "spine*", "neck", "head", "*upleg", "*leg", "*foot", "*arm", "*forearm", "*hand"]
    c = ms.clip_from_fbx(os.path.join(d, "walk.fbx"), include=inc)
    import fnmatch
    check(all(any(fnmatch.fnmatchcase(k.lower(), p) for p in inc) for k in c.body.keys) and len(c.body.keys) < n0
          and len(c.body.effectors) >= 5, "対象にする骨に合う骨だけを使い、外した骨の子は親につなぐ（骨 %d → %d・末端 %d）"
          % (n0, len(c.body.keys), len(c.body.effectors)))
    idx = ms.build_index(d, ix, workers=1, include="\n".join(inc), extra_ignore="*Foot")
    m = idx.clips["walk.fbx"]
    check(m["joints"] == len(c.body.keys) - 2 and ms.index_bones(ix) == (inc, ["*foot"]),
          "対象と除外を一緒に使い、インデックスに保存する（骨 %d）" % m["joints"])
    idx = ms.build_index(d, ix, workers=1, include="", extra_ignore="")
    check(idx.clips["walk.fbx"]["joints"] == n0 and ms.index_bones(ix) == ([], []), "対象を空にすると、すべての骨に戻す")


def _spec_type(spec):
    r = bt.classify_skeleton({n: p for n, p, _ in spec}, {n: np.array(x, float) for n, _, x in spec})
    return r["type"], r


def test_body_type(idx, root):
    print("[骨格の区分（人型・準人型・非人型）]")
    check(_spec_type(qy._BIPED)[0] == bt.HUMAN, "人形の人型 → 人型")
    check(_spec_type(qy._QUAD)[0] == bt.OTHER, "人形の四足 → 非人型")
    # 指・顔・髪（名前の無いものも）・スカートの骨を足しても人型のまま
    fingers = []
    for f, dz in [("Thumb", .03), ("Index", .015), ("Middle", 0), ("Ring", -.015), ("Pinky", -.03)]:
        fingers += [("Left%s1" % f, "LeftHand", (0.40, 0.9, dz)), ("Left%s2" % f, "Left%s1" % f, (0.41, 0.86, dz)),
                    ("Left%s3" % f, "Left%s2" % f, (0.42, 0.83, dz))]
    face = [("Jaw", "Head", (0, 1.6, 0.08)), ("LeftEye", "Head", (0.03, 1.68, 0.09)), ("LeftBrow", "Head", (0.03, 1.71, 0.1))]
    hair = [("Strand1", "Head", (0, 1.7, -0.08)), ("Strand2", "Strand1", (0, 1.5, -0.12)), ("Strand3", "Strand2", (0, 1.25, -0.14)),
            ("LeftTw1", "Head", (0.08, 1.72, -0.03)), ("LeftTw2", "LeftTw1", (0.15, 1.45, -0.05)),
            ("LeftTw3", "LeftTw2", (0.16, 1.1, -0.05))]
    skirt = [("LeftSkirtF1", "Hips", (0.1, 0.9, 0.12)), ("LeftSkirtF2", "LeftSkirtF1", (0.15, 0.55, 0.16))]
    for nm, ex in [("指", fingers), ("顔", face), ("髪（名前なし）", hair), ("スカート", skirt), ("すべて", fingers + face + hair + skirt)]:
        t, r = _spec_type(list(qy._BIPED) + qy._mirror_side(ex))
        check(t == bt.HUMAN, "人型に%sの骨を足しても人型（%s）" % (nm, r["reason"]))
    # 首・肩（鎖骨）・つま先・頭の先の骨が無くても人型のまま（親は残った一番近い骨につなぎ直す）
    for nm, drop in [("首", ("Neck",)), ("肩", ("LeftShoulder", "RightShoulder")), ("つま先", ("LeftToe", "RightToe")),
                     ("首・肩・つま先・頭の先", ("Neck", "LeftShoulder", "RightShoulder", "LeftToe", "RightToe", "HeadTop"))]:
        spec = []
        for n, par, pos in qy._BIPED:
            if n in drop:
                continue
            while par in drop:
                par = next(q for m, q, _ in qy._BIPED if m == par)
            spec.append((n, par, pos))
        t, r = _spec_type(spec)
        check(t == bt.HUMAN, "人型から%sの骨を外しても人型（%s）" % (nm, r["reason"]))
    # 四つん這いの人型（手も床に着く）: 前の 2 本の先が手の名前なら準人型。同じ形で名前が脚なら四足（非人型）のまま
    crawl = {"Hips": (0, .75, 0), "Spine": (0, .8, .18), "Chest": (0, .82, .4), "Neck": (0, .85, .58), "Head": (0, .9, .7),
             "HeadTop": (0, .95, .85), "LeftShoulder": (.06, .8, .52), "LeftArm": (.18, .78, .52), "LeftForeArm": (.2, .45, .55),
             "LeftHand": (.2, .1, .56), "LeftHandTip": (.2, .02, .62), "LeftUpLeg": (.1, .72, 0), "LeftLeg": (.1, .3, .15),
             "LeftFoot": (.1, .08, -.25), "LeftToe": (.1, .02, -.33)}
    spec = qy._mirror_side([(n, p, crawl[n]) for n, p, _ in qy._BIPED if "Right" not in n])
    t, r = _spec_type(spec)
    check(t == bt.SEMI, "四つん這いの人型 → 準人型（%s）" % r["reason"])
    paw = lambda n: n and n.replace("Hand", "FrontPaw").replace("Arm", "FrontLeg")
    t, r = _spec_type([(paw(n), paw(p), x) for n, p, x in spec])
    check(t == bt.OTHER, "同じ形で前脚の名前が脚なら非人型（%s）" % r["reason"])
    tail = [("Tail1", "Hips", (0, 0.9, -0.15)), ("Tail2", "Tail1", (0, 0.7, -0.35)), ("Tail3", "Tail2", (0, 0.5, -0.5))]
    wings = [("LeftWing1", "Chest", (0.08, 1.4, -0.1)), ("LeftWing2", "LeftWing1", (0.4, 1.6, -0.2)),
             ("LeftWing3", "LeftWing2", (0.8, 1.7, -0.25))]
    check(_spec_type(list(qy._BIPED) + tail)[0] == bt.SEMI, "尾のある人型 → 準人型")
    check(_spec_type(list(qy._BIPED) + qy._mirror_side(wings))[0] == bt.SEMI, "翼のある人型 → 準人型")
    # ファイル名・フォルダ名の手がかり
    check(bt.name_hint("chars/Werewolf_Run.fbx")[0] == bt.SEMI, "werewolf → 準人型")
    check(bt.name_hint("anim/dogWalk.fbx") == (bt.OTHER, "dog"), "dogWalk → 非人型（大文字の境目で分ける）")
    check(bt.name_hint("human/angel_girl.fbx")[0] == bt.SEMI, "人型と準人型の言葉が両方あれば準人型")
    check(bt.name_hint("combat/manual.fbx")[0] is None, "語の一部（combat・manual）は使わない")
    check(bt.name_hint("キャラ/犬_歩き.fbx")[0] == bt.OTHER, "日本語の名前（犬）")
    check(bt.combine(bt.HUMAN, None) == (bt.HUMAN, None), "名前の手がかりが無ければ構造のまま")
    check(bt.combine(bt.SEMI, bt.HUMAN)[0] == bt.HUMAN, "構造が準人型なら名前に従う")
    check(bt.combine(bt.HUMAN, bt.OTHER)[0] == bt.SEMI, "構造と名前が食い違えば準人型")
    # インデックス（プレビューの骨から判定）
    res = bt.classify_index(idx)
    by_dir = {}
    for n, m in idx.clips.items():
        by_dir[n.split("/")[0]] = res[m["signature"]]["type"]
    check(by_dir == {"heroA": bt.HUMAN, "heroB": bt.HUMAN, "quad": bt.OTHER, "misc": bt.OTHER},
          "合成のクリップ: 人型 2 種類・四足・ヘビ（%s）" % by_dir)
    d = os.path.join(root, "flyer")
    os.makedirs(os.path.join(d, "anims"), exist_ok=True)
    synth.write_ascii_fbx(os.path.join(d, "anims", "flap.fbx"), synth.bird_motion("fly"))
    bidx = ms.build_index(os.path.join(d, "anims"), os.path.join(d, "index"))
    r = list(bt.classify_index(bidx).values())[0]
    check(r["type"] == bt.OTHER, "鳥（翼 2 本・頭が前・脚 2 本）→ 非人型（%s）" % r["reason"])
    # 手で直した区分は body_types.json に残り、自動の判定より優先する
    sig = idx.clips["quad/walk.fbx"]["signature"]
    bt.OverrideStore(idx).set(sig, bt.SEMI)
    r = bt.body_types(ms.MotionIndex(idx.dir))[sig]
    check(r["type"] == bt.SEMI and r["auto"] == bt.OTHER and r["override"] == bt.SEMI, "手で直した区分が残る")
    bt.OverrideStore(idx).set(sig, None)
    check("override" not in bt.body_types(idx)[sig], "自動の判定に戻す")


def main():
    root = tempfile.mkdtemp(prefix="ms_test_")
    try:
        test_reader(root)
        test_body()
        test_hub_tie()
        test_transition()
        test_semi_human()
        test_spare_legs()
        test_loop()
        test_batch()
        test_real_world(root)
        test_flight()
        test_binary(root)
        test_rebuild_failure(root)
        test_partial_takes(root)
        test_ignore(root)
        test_other_folder(root)
        test_renamed(root)
        test_stale(root)
        data = make_data(root)
        print("[インデックス作成]")
        idx = ms.build_index(data, os.path.join(root, "index"))
        print("   " + idx.summary().replace("\n", "\n   "))
        check(len(idx.clips) == 20, "20 本のクリップ（%d）" % len(idx.clips))
        idx2 = ms.build_index(data, os.path.join(root, "index"))
        check(len(idx2.clips) == 20, "2回目は変更なしで飛ばす")
        idx = ms.MotionIndex(os.path.join(root, "index"))
        test_storage(root, os.path.join(root, "index"))
        test_window_min()
        test_move_tags()
        test_stats_direction()
        test_search(idx)
        test_poses(idx)
        test_tags(idx)
        test_suggest_large(idx)
        test_duplicates(idx)
        test_map(idx, root)
        test_body_type(idx, root)
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print()
    print("失敗 %d 件" % len(FAILS) if FAILS else "すべて OK")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
