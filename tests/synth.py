# -*- coding: utf-8 -*-
"""テスト用の合成モーション（人型2種・四足・ヘビ）と、FBX（ASCII・バイナリ）の書き出し。"""
import math
import numpy as np

UP = np.array([0.0, 1.0, 0.0])


def _rot_y(v, yaw):
    c, s = math.cos(yaw), math.sin(yaw)
    x, y, z = v
    return np.array([c * x + s * z, y, -s * x + c * z])


def _ik(a, c, l1, l2, bend):
    """a（付け根）と c（先端）の間の関節の位置（bend の向きに曲げる）。"""
    d = c - a
    n = np.linalg.norm(d)
    n = min(max(n, 1e-6), l1 + l2 - 1e-6)
    u = d / max(np.linalg.norm(d), 1e-9)
    x = (l1 * l1 - l2 * l2 + n * n) / (2 * n)
    h = math.sqrt(max(l1 * l1 - x * x, 0.0))
    b = bend - u * np.dot(bend, u)
    b = b / max(np.linalg.norm(b), 1e-9)
    return a + u * x + b * h


# ---------------------------------------------------------------- 足の軌跡
def _foot_track(t, period, stance, phase, speed, lift, start):
    """スタンス中は地面に止まり、スイング中に前へ進む足の前後位置と高さ。"""
    if speed <= 1e-9:
        return start, 0.0
    stride = speed * period
    tt = t / period + phase
    n = math.floor(tt)
    ph = tt - n
    base = start + (n - phase) * stride
    c = 0.5 * stance * stride            # スタンスの中央で足が腰の真下に来るように
    if ph < stance:
        return base + c, 0.0
    s = (ph - stance) / (1.0 - stance)
    return base + c + s * stride, lift * math.sin(math.pi * s)


# ---------------------------------------------------------------- 人型
BIPED_A = {
    "scale": 1.0, "leg": 90.0, "thigh": 45.0, "shin": 43.0, "spine": [10, 12, 13], "neck": 10, "head": 18,
    "shoulder_w": 18.0, "upper": 28.0, "fore": 26.0, "hand": 18.0, "hip_w": 10.0, "foot": 15.0,
    "names": "mixamo", "fps": 30.0,
}
BIPED_B = {
    "scale": 1.6, "leg": 80.0, "thigh": 40.0, "shin": 38.0, "spine": [8, 8, 9, 9, 10], "neck": 12, "head": 22,
    "shoulder_w": 22.0, "upper": 30.0, "fore": 28.0, "hand": 14.0, "hip_w": 12.0, "foot": 18.0,
    "names": "game", "fps": 24.0,
}


def _biped_names(style):
    if style == "mixamo":
        return {"root": None, "hips": "Hips", "spine": ["Spine", "Spine1", "Spine2"], "neck": "Neck",
                "head": "Head", "headtop": "HeadTop_End",
                "leg": {s: ["%sUpLeg" % s, "%sLeg" % s, "%sFoot" % s, "%sToeBase" % s] for s in ("Left", "Right")},
                "arm": {s: ["%sShoulder" % s, "%sArm" % s, "%sForeArm" % s, "%sHand" % s,
                            "%sHandIndex1" % s, "%sHandIndex2" % s, "%sHandThumb1" % s] for s in ("Left", "Right")}}
    return {"root": "root", "hips": "jnt_pelvis", "spine": ["jnt_spine_%02d" % i for i in range(1, 6)],
            "neck": "jnt_neck", "head": "jnt_head", "headtop": "jnt_head_end",
            "leg": {s: ["%s_thigh" % c, "%s_knee" % c, "%s_ankle" % c, "%s_ball" % c, "%s_toe_end" % c]
                    for s, c in (("Left", "l"), ("Right", "r"))},
            "arm": {s: ["%s_clav" % c, "%s_upperarm" % c, "%s_elbow" % c, "%s_wrist" % c, "%s_palm_end" % c]
                    for s, c in (("Left", "l"), ("Right", "r"))}}


def biped_motion(kind, cfg, dur=4.0, hand="Right", yaw0=0.0, offset=(0, 0, 0), turn_speed=1.5):
    """kind: idle / walk / walk_fast / run / jump / wave / punch / turn（turn_speed rad/秒でその場で回る）"""
    nm = _biped_names(cfg["names"])
    sc = cfg["scale"]
    fps = cfg["fps"]
    T = int(dur * fps) + 1
    parent = {}
    if nm["root"]:
        parent[nm["root"]] = None
        parent[nm["hips"]] = nm["root"]
    else:
        parent[nm["hips"]] = None
    prev = nm["hips"]
    for j in nm["spine"]:
        parent[j] = prev
        prev = j
    chest = prev
    parent[nm["neck"]] = chest
    parent[nm["head"]] = nm["neck"]
    parent[nm["headtop"]] = nm["head"]
    for s in ("Left", "Right"):
        L = nm["leg"][s]
        parent[L[0]] = nm["hips"]
        for a, b in zip(L[:-1], L[1:]):
            parent[b] = a
        A = nm["arm"][s]
        parent[A[0]] = chest
        parent[A[1]] = A[0]
        parent[A[2]] = A[1]
        parent[A[3]] = A[2]
        for extra in A[4:]:
            parent[extra] = A[3]
        if len(A) > 5:
            parent[A[5]] = A[4]
    names = sorted(parent)
    P = np.zeros((T, len(names), 3))
    ix = {n: i for i, n in enumerate(names)}
    leg = cfg["leg"]
    spine_len = sum(cfg["spine"])
    params = {"idle": (0.0, 1.0, 0.6), "walk": (1.3 * leg / 90 * 100, 1.05, 0.62),
              "walk_fast": (1.8 * leg / 90 * 100, 0.9, 0.6), "run": (4.0 * leg / 90 * 100, 0.7, 0.35),
              "jump": (0.0, 1.0, 0.6), "wave": (0.0, 1.0, 0.6), "punch": (0.0, 1.0, 0.6),
              "turn": (0.0, 1.0, 0.6)}
    speed, period, stance = params[kind]
    speed_cm = speed                          # cm/s（スケール前）
    for f in range(T):
        t = f / fps
        yaw = yaw0
        if kind == "turn":
            yaw += turn_speed * t
        hip_h = leg * 0.97
        z = speed_cm * t
        air = 0.0
        if kind == "jump":
            ph = t % 2.0
            if ph < 0.4:
                hip_h -= 25 * math.sin(math.pi * ph / 0.8)
            elif ph < 0.9:
                s = (ph - 0.4) / 0.5
                air = 60 * 4 * s * (1 - s)
                hip_h -= 25 * (1 - min(1, s * 4)) * 0
            elif ph < 1.3:
                hip_h -= 25 * math.sin(math.pi * (ph - 0.9) / 0.8)
        if kind == "run":
            ph = (t / period) % 0.5
            hip_h += 4 * math.cos(4 * math.pi * t / period)
        if kind in ("walk", "walk_fast"):
            hip_h -= 2 * math.cos(4 * math.pi * t / period)
        if kind in ("idle", "wave", "punch"):
            hip_h += 0.5 * math.sin(2 * math.pi * 0.3 * t)
        hips = np.array([0.0, hip_h + air, z])
        pos = {}
        pos[nm["hips"]] = hips
        if nm["root"]:
            pos[nm["root"]] = np.array([0.0, 0.0, z])
        # 背骨
        p = hips.copy()
        lean = 0.15 if kind == "run" else 0.03
        for j, l in zip(nm["spine"], cfg["spine"]):
            p = p + l * np.array([0.0, math.cos(lean), math.sin(lean)])
            pos[j] = p
        c = pos[chest]
        pos[nm["neck"]] = c + np.array([0, cfg["neck"], 1.0])
        pos[nm["head"]] = pos[nm["neck"]] + np.array([0, 6.0, 1.0])
        pos[nm["headtop"]] = pos[nm["head"]] + np.array([0, cfg["head"], 0.0])
        # 脚
        for s, sign, phase in (("Left", 1, 0.0), ("Right", -1, 0.5)):
            Lg = nm["leg"][s]
            hj = hips + np.array([sign * cfg["hip_w"], -8.0, 0.0])
            if kind in ("walk", "walk_fast", "run"):
                fz, fh = _foot_track(t, period, stance, phase, speed_cm, 12.0 if kind != "run" else 22.0, 0.0)
                ankle = np.array([sign * cfg["hip_w"], 8.0 + fh, fz])
            elif kind == "turn":
                fh = 8.0 * max(0.0, math.sin(2 * math.pi * (t / 0.8 + phase)))
                ankle = np.array([sign * cfg["hip_w"], 8.0 + fh, 0.0])
            else:
                ankle = np.array([sign * cfg["hip_w"], 8.0 + air * 0.9, 0.0])
            knee = _ik(hj, ankle, cfg["thigh"], cfg["shin"], np.array([0, 0, 1.0]))
            pos[Lg[0]], pos[Lg[1]], pos[Lg[2]] = hj, knee, ankle
            pos[Lg[3]] = ankle + np.array([0, -6.0, cfg["foot"] * 0.7])
            if len(Lg) > 4:
                pos[Lg[4]] = ankle + np.array([0, -8.0, cfg["foot"]])
        # 腕
        for s, sign, phase in (("Left", 1, 0.5), ("Right", -1, 0.0)):
            A = nm["arm"][s]
            sh = c + np.array([sign * cfg["shoulder_w"], 0.0, 0.0])
            pos[A[0]] = c + np.array([sign * 4.0, 0.0, 0.0])
            pos[A[1]] = sh
            reach = cfg["upper"] + cfg["fore"]
            swing = 0.0
            if kind in ("walk", "walk_fast", "run"):
                swing = (0.5 if kind != "run" else 0.9) * math.sin(2 * math.pi * (t / period + phase))
            wrist = sh + reach * 0.95 * np.array([0.1 * sign, -math.cos(swing), math.sin(swing)])
            if kind == "wave" and s == hand:
                wrist = sh + np.array([sign * 15 + 12 * math.sin(2 * math.pi * 1.5 * t), reach * 0.9, 8.0])
            if kind == "punch" and s == hand:
                ph = (t % 1.0)
                ext = math.exp(-((ph - 0.3) / 0.08) ** 2)
                wrist = sh + np.array([-sign * 5, -10 + 10 * ext, 15 + 35 * ext])
            if kind == "run":
                wrist = sh + np.array([0.1 * sign * reach, -0.5 * reach, 0.5 * reach * (0.5 + swing)])
            elbow = _ik(sh, wrist, cfg["upper"], cfg["fore"], np.array([0, 0, -1.0]))
            pos[A[2]], pos[A[3]] = elbow, wrist
            d = (wrist - elbow) / max(np.linalg.norm(wrist - elbow), 1e-9)
            for k, extra in enumerate(A[4:]):
                pos[extra] = wrist + d * cfg["hand"] * (0.5 + 0.25 * k) + np.array([0, 0, 1.0 * k])
        for n_, v in pos.items():
            v = _rot_y(v, yaw) * sc + np.asarray(offset)
            P[f, ix[n_]] = v
    return {"names": names, "parent_of": parent, "P": P, "fps": fps}


# ---------------------------------------------------------------- 四足（名前に意味が無い）
def quad_motion(kind, dur=4.0, fps=30.0, scale=0.01):
    """kind: idle / walk / run / jump。単位は m（scale=0.01）で、人型の cm と大きさが違う。"""
    names = []
    parent = {}

    def add(p):
        n = "bone_%03d" % len(names)
        names.append(n)
        parent[n] = p
        return n

    pelvis = add(None)
    sp = [add(pelvis)]
    sp.append(add(sp[-1]))
    chest = add(sp[-1])
    neck = [add(chest)]
    neck.append(add(neck[-1]))
    head = add(neck[-1])
    snout = add(head)
    tail = [add(pelvis)]
    for _ in range(4):
        tail.append(add(tail[-1]))
    legs = {}
    for key, base in (("LH", pelvis), ("RH", pelvis), ("LF", chest), ("RF", chest)):
        a = add(base)
        b = add(a)
        c = add(b)
        d = add(c)
        e = add(d)
        legs[key] = [a, b, c, d, e]
    T = int(dur * fps) + 1
    ix = {n: i for i, n in enumerate(names)}
    P = np.zeros((T, len(names), 3))
    H = 60.0
    params = {"idle": (0.0, 1.0, 0.7), "walk": (90.0, 1.0, 0.7), "run": (300.0, 0.5, 0.35), "jump": (0.0, 1.0, 0.7)}
    speed, period, stance = params[kind]
    phases = {"LH": 0.0, "LF": 0.25, "RH": 0.5, "RF": 0.75} if kind == "walk" else \
        {"LH": 0.0, "RF": 0.0, "RH": 0.5, "LF": 0.5}
    for f in range(T):
        t = f / fps
        z = speed * t
        h = H
        air = 0.0
        if kind == "jump":
            ph = t % 2.0
            if ph < 0.4:
                h -= 15 * math.sin(math.pi * ph / 0.8)
            elif ph < 0.9:
                s = (ph - 0.4) / 0.5
                air = 40 * 4 * s * (1 - s)
            elif ph < 1.3:
                h -= 15 * math.sin(math.pi * (ph - 0.9) / 0.8)
        if kind == "run":
            h += 3 * math.cos(4 * math.pi * t / period)
        if kind == "idle":
            h += 0.5 * math.sin(2 * math.pi * 0.3 * t)
        pos = {}
        pos[pelvis] = np.array([0.0, h + air, z])
        pos[sp[0]] = pos[pelvis] + [0, 2, 15]
        pos[sp[1]] = pos[sp[0]] + [0, 2, 15]
        pos[chest] = pos[sp[1]] + [0, 1, 15]
        pos[neck[0]] = pos[chest] + [0, 12, 8]
        pos[neck[1]] = pos[neck[0]] + [0, 10, 6]
        pos[head] = pos[neck[1]] + [0, 5, 6]
        pos[snout] = pos[head] + [0, -3, 15]
        for i, j in enumerate(tail):
            pos[j] = pos[pelvis] + [3 * math.sin(2 * math.pi * 0.5 * t + i) * i * 0.3, 2 - i * 2, -8 - 9 * i]
        for key, J in legs.items():
            sign = 1 if key[0] == "L" else -1
            top = pos[pelvis] if key[1] == "H" else pos[chest]
            hj = top + np.array([sign * 9, -5, 0])
            if speed > 0:
                fz, fh = _foot_track(t, period, stance, phases[key], speed, 10.0, 0.0)
                fz += (pos[chest][2] - pos[pelvis][2]) if key[1] == "F" else 0.0
                paw = np.array([sign * 9, 4 + fh, fz])
            else:
                paw = np.array([sign * 9, 4 + air * 0.9, top[2]])
            knee = _ik(hj, paw + [0, 12, 0], 26, 24, np.array([0, 0, -1.0 if key[1] == "H" else 1.0]))
            pos[J[0]] = hj
            pos[J[1]] = knee
            pos[J[2]] = paw + [0, 12, 0]
            pos[J[3]] = paw
            pos[J[4]] = paw + [0, -4, 5]
        for n_, v in pos.items():
            P[f, ix[n_]] = np.asarray(v) * scale
    return {"names": sorted(names), "parent_of": parent, "P": P[:, [ix[n] for n in sorted(names)]], "fps": fps}


def snake_motion(dur=4.0, fps=30.0):
    names = ["seg%02d" % i for i in range(12)]
    parent = {n: (names[i - 1] if i else None) for i, n in enumerate(names)}
    T = int(dur * fps) + 1
    P = np.zeros((T, 12, 3))
    for f in range(T):
        t = f / fps
        for i in range(12):
            P[f, i] = [10 * math.sin(2 * math.pi * (0.8 * t - i / 6.0)), 2.0, 50 * t - 12 * i]
    return {"names": names, "parent_of": parent, "P": P, "fps": fps}


# ---------------------------------------------------------------- ASCII FBX の書き出し
def write_ascii_fbx(path, sk, take="Take 001", up_axis=1, armature=None):
    """位置だけのアニメーション（回転 0、Lcl Translation = 親との差）を ASCII FBX に書く。
    armature: 名前を渡すと、その名前の Null を原点に置き、根元の骨をすべてその下に入れる（Blender の書き出しと同じ形）。"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(ascii_fbx_text(sk, take, up_axis, armature))


def ascii_fbx_text(sk, take="Take 001", up_axis=1, armature=None, geometry=0):
    """write_ascii_fbx の中身（文字列）。geometry: 頂点の数を渡すと、骨に使わないメッシュ（Geometry）も足す。"""
    names, parent, P, fps = sk["names"], sk["parent_of"], sk["P"], sk["fps"]
    T = len(P)
    ix = {n: i for i, n in enumerate(names)}
    tick = 46186158000
    times = [int(round(f * tick / fps)) for f in range(T)]
    mode = {30.0: 6, 24.0: 11, 60.0: 3}[float(fps)]
    out = ["; FBX 7.4.0 project file", "FBXHeaderExtension:  {", "\tFBXVersion: 7400", "}",
           "GlobalSettings:  {", "\tVersion: 1000", "\tProperties70:  {",
           '\t\tP: "UpAxis", "int", "Integer", "",%d' % up_axis,
           '\t\tP: "UpAxisSign", "int", "Integer", "",1',
           '\t\tP: "FrontAxis", "int", "Integer", "",2',
           '\t\tP: "FrontAxisSign", "int", "Integer", "",1',
           '\t\tP: "TimeMode", "enum", "", "",%d' % mode, "\t}", "}", "Objects:  {"]
    conns = []
    nid = [100000]

    def new_id():
        nid[0] += 1
        return nid[0]

    mid = {n: new_id() for n in names}
    arm_id = 0
    if armature:
        arm_id = new_id()
        out += ['\tModel: %d, "Model::%s", "Null" {' % (arm_id, armature), "\t\tVersion: 232", "\t}"]
        conns.append('\tC: "OO",%d,0' % arm_id)
    for n in names:
        p = parent[n]
        rel = P[0, ix[n]] - (P[0, ix[p]] if p else 0)
        out += ['\tModel: %d, "Model::%s", "LimbNode" {' % (mid[n], n), "\t\tVersion: 232", "\t\tProperties70:  {",
                '\t\tP: "Lcl Translation", "Lcl Translation", "", "A",%r,%r,%r' % tuple(float(x) for x in rel),
                "\t\t}", "\t}"]
        conns.append('\tC: "OO",%d,%d' % (mid[n], mid[p] if p else arm_id))
    sid, lid = new_id(), new_id()
    out += ['\tAnimationStack: %d, "AnimStack::%s", "" {' % (sid, take), "\t\tProperties70:  {",
            '\t\t\tP: "LocalStart", "KTime", "Time", "",0',
            '\t\t\tP: "LocalStop", "KTime", "Time", "",%d' % times[-1], "\t\t}", "\t}",
            '\tAnimationLayer: %d, "AnimLayer::BaseLayer", "" {' % lid, "\t}"]
    conns.append('\tC: "OO",%d,%d' % (lid, sid))
    for n in names:
        p = parent[n]
        rel = P[:, ix[n]] - (P[:, ix[p]] if p else 0)
        cn = new_id()
        out += ['\tAnimationCurveNode: %d, "AnimCurveNode::T", "" {' % cn, "\t\tProperties70:  {"]
        for a in range(3):
            out.append('\t\t\tP: "d|%s", "Number", "", "A",%r' % ("XYZ"[a], float(rel[0, a])))
        out += ["\t\t}", "\t}"]
        conns.append('\tC: "OO",%d,%d' % (cn, lid))
        conns.append('\tC: "OP",%d,%d, "Lcl Translation"' % (cn, mid[n]))
        for a in range(3):
            cid = new_id()
            out += ['\tAnimationCurve: %d, "AnimCurve::", "" {' % cid, "\t\tDefault: 0", "\t\tKeyVer: 4009",
                    "\t\tKeyTime: *%d {" % T, "\t\t\ta: " + ",".join(str(x) for x in times), "\t\t}",
                    "\t\tKeyValueFloat: *%d {" % T, "\t\t\ta: " + ",".join("%.6g" % x for x in rel[:, a]), "\t\t}",
                    "\t\tKeyAttrFlags: *1 {", "\t\t\ta: 260", "\t\t}",
                    "\t\tKeyAttrDataFloat: *4 {", "\t\t\ta: 0,0,0,0", "\t\t}",
                    "\t\tKeyAttrRefCount: *1 {", "\t\t\ta: %d" % T, "\t\t}", "\t}"]
            conns.append('\tC: "OP",%d,%d, "d|%s"' % (cid, cn, "XYZ"[a]))
    if geometry:
        gid = new_id()
        out += ['\tGeometry: %d, "Geometry::Body", "Mesh" {' % gid,
                "\t\tVertices: *%d {" % (3 * geometry), "\t\t\ta: " + ",".join(["0.5"] * (3 * geometry)), "\t\t}",
                "\t}"]
    out += ["}", "Connections:  {"] + conns + ["}"]
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- バイナリ FBX の書き出し
_BIN_ARRAYS = {"KeyTime": "l", "KeyValueFloat": "f", "KeyAttrFlags": "i", "KeyAttrDataFloat": "f",
               "KeyAttrRefCount": "i", "Vertices": "d"}
_BIN_DTYPES = {"f": "<f4", "d": "<f8", "l": "<i8", "i": "<i4"}


def write_binary_fbx(path, sk, version=7400, compress=True, take="Take 001", up_axis=1, armature=None, geometry=0):
    """write_ascii_fbx と同じ中身をバイナリ FBX で書く（version: 7400 は 32 ビット、7500 以上は 64 ビットの位置）。
    compress: 配列を zlib で圧縮する。名前は "Model::Hips" ではなく、バイナリの形 "Hips\\x00\\x01Model" にする。"""
    import struct
    import zlib
    try:
        from kinedex import fbx_reader
    except ImportError:
        import fbx_reader
    root, _ = fbx_reader._parse_ascii(ascii_fbx_text(sk, take, up_axis, armature, geometry))
    for n in root.children:
        if n.name == "FBXHeaderExtension":
            n.find("FBXVersion").props[0] = int(version)
    wide = version >= 7500
    head = struct.Struct("<QQQ" if wide else "<III")
    null = b"\0" * head.size

    def prop(node, i, v):
        if isinstance(v, np.ndarray):
            t = _BIN_ARRAYS.get(node.name) or ("d" if v.dtype.kind == "f" else "l")
            raw = np.ascontiguousarray(v, dtype=_BIN_DTYPES[t]).tobytes()
            enc = 0
            if compress:
                raw, enc = zlib.compress(raw), 1
            return t.encode() + struct.pack("<III", len(v), enc, len(raw)) + raw
        if isinstance(v, str):
            if "::" in v and node.name not in ("P", "C"):       # "Model::Hips" → "Hips\x00\x01Model"
                cls, nm = v.split("::", 1)
                v = nm + "\x00\x01" + cls
            b = v.encode("utf-8")
            return b"S" + struct.pack("<I", len(b)) + b
        if isinstance(v, bool):
            return b"C" + struct.pack("<B", v)
        if isinstance(v, int):
            big = abs(v) >= 2 ** 31 or (node.name == "C" and i > 0) or (i == 0 and node.name in OBJECT_NODES)
            return b"L" + struct.pack("<q", v) if big else b"I" + struct.pack("<i", v)
        return b"D" + struct.pack("<d", float(v))

    def node_bytes(node, offset):
        name = node.name.encode("ascii")
        props = b"".join(prop(node, i, v) for i, v in enumerate(node.props))
        body_start = offset + head.size + 1 + len(name) + len(props)
        kids, pos = [], body_start
        for c in node.children:
            b = node_bytes(c, pos)
            kids.append(b)
            pos += len(b)
        if node.children or not node.props:
            kids.append(null)
            pos += len(null)
        return head.pack(pos, len(node.props), len(props)) + struct.pack("<B", len(name)) + name + props + b"".join(kids)

    out = bytearray(b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", int(version)))
    for n in root.children:
        out += node_bytes(n, len(out))
    out += null + b"\0" * 160                 # 終わりの印と、足（読み手は使わない）
    with open(path, "wb") as f:
        f.write(bytes(out))


OBJECT_NODES = ("Model", "AnimationStack", "AnimationLayer", "AnimationCurveNode", "AnimationCurve", "Geometry")


def edit_skeleton(sk, drop=(), add=None, in_place=False):
    """合成モーションを、実データでよくある形に変える（テスト用）。
    drop: 外す骨（子は外した骨の親へつなぐ）。add: {名前: (親, 親からのずれ)} 骨を足す。
    in_place: ハブの水平の移動を全体から引く（その場で足踏みするゲーム用のアニメ）。"""
    names = [n for n in sk["names"] if n not in drop]
    par = {}
    for n in names:
        q = sk["parent_of"][n]
        while q is not None and q in drop:
            q = sk["parent_of"][q]
        par[n] = q
    P = sk["P"][:, [sk["names"].index(n) for n in names]].copy()
    if in_place:
        root = P[:, 0].copy()
        root[:, 1] = 0.0
        P -= root[:, None, :] - root[:1, None, :]
    for n, (p, off) in (add or {}).items():
        P = np.concatenate([P, P[:, names.index(p)][:, None] + np.asarray(off, dtype=float)], axis=1)
        names.append(n)
        par[n] = p
    out = dict(sk)
    out.update(names=names, parent_of=par, P=P)
    return out


def reshape_skeleton(sk, scale=None, lean=None, tail=None, prefix=""):
    """同じ動きを、比率・姿勢・枝の違う骨格（準人型）に移す（テスト用）。骨の向きはそのままで長さを変える。
    scale: {骨の名前の頭: 倍率}（親からその骨までの長さ。名前が複数の頭に当たれば最初のもの）。
           根元の骨（Hips）を変えると、床からの高さと水平の移動を同じ倍率にする（脚と同じ倍率なら足が滑らない）。
    lean: (骨, 角度) その骨から先を、腰の左右の軸のまわりに前へ傾ける。
    tail: (親, 長さ, 垂れる角度) 親から後ろへ伸びる 4 本の骨の尾（左右に揺れる）。prefix: 骨の名前の頭に付ける"""
    scale = scale or {}
    names, par = sk["names"], sk["parent_of"]
    P = sk["P"]
    T = len(P)
    ix = {n: i for i, n in enumerate(names)}
    up = np.array([0.0, 1.0, 0.0])
    lat = P[:, ix["LeftUpLeg"]] - P[:, ix["RightUpLeg"]]
    lat[:, 1] = 0
    lat /= np.linalg.norm(lat, axis=1, keepdims=True)
    fwd = np.cross(lat, up)

    def rot(axis, ang):
        K = np.zeros((len(axis), 3, 3))
        x, y, z = axis[:, 0], axis[:, 1], axis[:, 2]
        K[:, 0, 1], K[:, 0, 2], K[:, 1, 0], K[:, 1, 2], K[:, 2, 0], K[:, 2, 1] = -z, y, z, -x, -y, x
        a = np.asarray(ang, dtype=float).reshape(-1, 1, 1)
        return np.eye(3)[None] + np.sin(a) * K + (1 - np.cos(a)) * (K @ K)

    under = set()
    if lean:
        for n in names:
            q = n
            while q is not None and q != lean[0]:
                q = par[q]
            if q is not None:
                under.add(n)
        R = rot(lat, np.full(T, np.radians(lean[1])))
    new = {}

    def visit(n):
        if n in new:
            return
        p = par[n]
        if p is None:
            new[n] = P[:, ix[n]] * scale.get(n, 1.0)       # 根元の骨は、床からの高さと水平の移動を倍にする
            return
        visit(p)
        v = P[:, ix[n]] - P[:, ix[p]]
        f = next((x for k, x in scale.items() if n.startswith(k)), 1.0)
        if n in under:
            v = np.einsum("tij,tj->ti", R, v)
        new[n] = new[p] + f * v
    for n in names:
        visit(n)
    out_par = dict(par)
    order = list(names)
    if tail:
        tp, length, droop = tail
        d0 = -fwd * np.cos(np.radians(droop)) - up[None] * np.sin(np.radians(droop))
        t = np.arange(T) / float(sk.get("fps", 30.0))
        pos, prev = new[tp], tp
        for k in range(4):
            phi = np.radians(12.0) * np.sin(2 * np.pi * t + 0.6 * k) * (k + 1) / 4.0
            pos = pos + np.einsum("tij,tj->ti", rot(np.tile(up, (T, 1)), phi), d0) * length / 4.0
            n = "Tail%d" % (k + 1)
            new[n] = pos.copy()
            out_par[n] = prev
            prev = n
            order.append(n)
    ren = lambda n: None if n is None else prefix + n
    out = dict(sk)
    out.update(names=[ren(n) for n in order], parent_of={ren(n): ren(out_par[n]) for n in order},
               P=np.stack([new[n] for n in order], axis=1))
    return out


def bird_motion(kind, dur=3.0, fps=30.0, freq=3.0):
    """鳥（翼2本・頭・尾・たたんだ脚2本）。kind: fly（左右そろって羽ばたく）/ glide（翼を広げたまま）"""
    T = int(dur * fps) + 1
    names = ["body", "neck", "head", "tail", "tail_end", "l_thigh", "l_foot", "r_thigh", "r_foot"]
    parent = {"body": None, "neck": "body", "head": "neck", "tail": "body", "tail_end": "tail",
              "l_thigh": "body", "l_foot": "l_thigh", "r_thigh": "body", "r_foot": "r_thigh"}
    for sd in ("l", "r"):
        for i, n in enumerate(("wing1", "wing2", "wing3")):
            names.append("%s_%s" % (sd, n))
            parent["%s_%s" % (sd, n)] = "body" if i == 0 else "%s_wing%d" % (sd, i)
    P = np.zeros((T, len(names), 3))
    ix = {n: i for i, n in enumerate(names)}
    for t in range(T):
        tt = t / fps
        b = np.array([0.0, 100.0, 30.0 * tt])                     # 前へ飛ぶ
        P[t, ix["body"]] = b
        P[t, ix["neck"]] = b + [0, 5, 10]
        P[t, ix["head"]] = b + [0, 8, 16]
        P[t, ix["tail"]] = b + [0, 0, -10]
        P[t, ix["tail_end"]] = b + [0, -1, -18]
        for sd, sg in (("l", 1.0), ("r", -1.0)):
            P[t, ix["%s_thigh" % sd]] = b + [3 * sg, -4, -2]
            P[t, ix["%s_foot" % sd]] = b + [3 * sg, -8, -6]
            a = (0.9 * math.sin(2 * math.pi * freq * tt)) if kind == "fly" else 0.1
            for i in range(3):
                r = 8.0 * (i + 1)
                P[t, ix["%s_wing%d" % (sd, i + 1)]] = b + [sg * r * math.cos(a), r * math.sin(a), 0]
    return {"names": names, "parent_of": parent, "P": P, "fps": fps}
