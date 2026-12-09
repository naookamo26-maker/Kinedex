# -*- coding: utf-8 -*-
"""
fbx_reader.py ― Maya や FBX SDK を使わずに、FBX ファイルから骨のアニメーションを読むモジュール（numpy だけで動く）

■ 使い方
    import fbx_reader
    scene = fbx_reader.load_fbx(r"D:/anims/walk.fbx")
    print(scene.summary())                       # テイク・骨の数・fps など
    sk = fbx_reader.sample_skeleton(scene, take=0, fps=30.0)
    sk["names"]      # 骨の名前（ネームスペースは除く）
    sk["parent_of"]  # {名前: 親の名前 or None}
    sk["P"]          # (フレーム数, 骨の数, 3) ワールド位置
    sk["src_frames"] # 各サンプルの元のフレーム番号（ファイルの fps 基準）

■ 対応している範囲
  - バイナリ FBX（バージョン 7.x、7500 以降の 64bit 形式も）と ASCII FBX。
  - 骨 = Model のうち種類が LimbNode / Limb / Root のもの。骨でない親（Null など）の変換も位置の計算には含める。
  - ローカル変換は FBX SDK と同じ式で組み立てる:
      T * Roff * Rp * Rpre * R * Rpost^-1 * Rp^-1 * Soff * Sp * S * Sp^-1
    回転順序・PreRotation・PostRotation は RotationActive が有効なときだけ使う（Blender の読み込みと同じ扱い）。
  - キーの補間: 定数・線形・3次（傾きのみ。ウェイト付きの接線は傾きだけで近似）。
    ゲーム用の FBX はたいてい毎フレームにベイクされているので、その場合は補間の差は出ない。
  - 1つのファイルに複数のテイク（AnimationStack）があれば、それぞれ別のクリップとして扱える。
    アニメーションレイヤーが複数ある場合は、最初のレイヤーだけを使う（警告を出す）。

■ 制限
  - InheritType が Rrs（親のスケールを継承しない）の骨は、親のスケールを打ち消して近似する。
  - 拘束・デフォーマー・ブレンドシェイプは読まない（骨の変換だけ）。
"""
from __future__ import annotations

import math
import re
import struct
import zlib

import numpy as np

FBX_TICKS_PER_SEC = 46186158000.0
JOINT_TYPES = ("LimbNode", "Limb", "Root")

# GlobalSettings の TimeMode → fps
_TIME_MODES = {1: 120.0, 2: 100.0, 3: 60.0, 4: 50.0, 5: 48.0, 6: 30.0, 7: 30.0, 8: 29.97, 9: 29.97,
               10: 25.0, 11: 24.0, 12: 1000.0, 13: 23.976, 15: 96.0, 16: 72.0, 17: 59.94, 18: 119.88}
# RotationOrder の値 → 軸の適用順
_ROT_ORDERS = {0: "XYZ", 1: "XZY", 2: "YZX", 3: "YXZ", 4: "ZXY", 5: "ZYX", 6: "XYZ"}

_warn_sink = None


def _warn(msg):
    if _warn_sink is not None:
        _warn_sink.append(msg)
    print("[fbx_reader] 警告: " + msg)


class FbxError(ValueError):
    pass


# =============================================================================
#  ノードの木（バイナリ・ASCII 共通）
# =============================================================================
class Node(object):
    __slots__ = ("name", "props", "children")

    def __init__(self, name, props, children):
        self.name = name
        self.props = props
        self.children = children

    def find(self, name):
        for c in self.children:
            if c.name == name:
                return c
        return None

    def find_all(self, name):
        return [c for c in self.children if c.name == name]

    def __repr__(self):
        return "Node(%s, %d props, %d children)" % (self.name, len(self.props), len(self.children))


# ---- バイナリ
_ARRAY_TYPES = {"f": ("<f4", 4), "d": ("<f8", 8), "l": ("<i8", 8), "i": ("<i4", 4), "b": ("u1", 1)}


# 骨の動きに使わない、大きくなりやすいオブジェクト（メッシュの頂点・スキンの重み・埋め込みの画像）。
# バイナリでは、中身（子のノード）を展開せずに飛ばす（名前などのプロパティは残す）
SKIP_OBJECTS = ("Geometry", "Deformer", "Video")


def _parse_binary(data):
    if len(data) < 27:
        raise FbxError("ファイルが短すぎます")
    try:
        return _parse_binary_body(data)
    except FbxError:
        raise
    except (struct.error, IndexError, ValueError, zlib.error, RecursionError) as e:
        raise FbxError("バイナリ FBX が壊れているか、途中で切れています（%s）" % e)


def _parse_binary_body(data):
    version = struct.unpack_from("<I", data, 23)[0]
    wide = version >= 7500
    head = struct.Struct("<QQQ" if wide else "<III")
    hsize = head.size

    def read_prop(pos):
        t = chr(data[pos])
        pos += 1
        if t == "Y":
            return struct.unpack_from("<h", data, pos)[0], pos + 2
        if t == "C":
            return bool(data[pos]), pos + 1
        if t == "I":
            return struct.unpack_from("<i", data, pos)[0], pos + 4
        if t == "F":
            return struct.unpack_from("<f", data, pos)[0], pos + 4
        if t == "D":
            return struct.unpack_from("<d", data, pos)[0], pos + 8
        if t == "L":
            return struct.unpack_from("<q", data, pos)[0], pos + 8
        if t in ("S", "R"):
            n = struct.unpack_from("<I", data, pos)[0]
            raw = bytes(data[pos + 4:pos + 4 + n])
            return (raw.decode("utf-8", "replace") if t == "S" else raw), pos + 4 + n
        if t in _ARRAY_TYPES:
            n, enc, clen = struct.unpack_from("<III", data, pos)
            pos += 12
            raw = bytes(data[pos:pos + clen])
            if len(raw) != clen:
                raise FbxError("配列の途中でファイルが終わっています（位置 %d）" % pos)
            if enc == 1:
                raw = zlib.decompress(raw)
            dt, _ = _ARRAY_TYPES[t]
            return np.frombuffer(raw, dtype=dt, count=n).copy(), pos + clen
        raise FbxError("不明なプロパティの型 '%s'（位置 %d）" % (t, pos - 1))

    def read_node(pos, parent=""):
        end, nprops, _plen = head.unpack_from(data, pos)
        pos += hsize
        if end == 0:
            return None, pos + 1
        if end > len(data) or end < pos:
            raise FbxError("ノードがファイルの外を指しています（位置 %d）" % (pos - hsize))
        nlen = data[pos]
        pos += 1
        name = bytes(data[pos:pos + nlen]).decode("ascii", "replace")
        pos += nlen
        props = []
        for _ in range(nprops):
            v, pos = read_prop(pos)
            props.append(v)
        children = []
        if parent == "Objects" and name in SKIP_OBJECTS:
            return Node(name, props, children), end
        while pos < end:
            child, pos = read_node(pos, name)
            if child is None:
                break
            children.append(child)
        return Node(name, props, children), end

    pos = 27
    top = []
    while pos + hsize < len(data):
        node, pos = read_node(pos)
        if node is None:
            break
        top.append(node)
    if not any(n.name == "Objects" for n in top):
        raise FbxError("Objects がありません（ファイルが途中で切れている可能性があります）")
    return Node("", [], top), version


# ---- ASCII
_TOKEN = re.compile(r'\s*(?:;[^\n]*|"((?:[^"\\]|\\.)*)"|([A-Za-z_][\w|]*)\s*:|(\{)|(\})|(,)|\*(\d+)|'
                    r'([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)|([A-Za-z_][\w|]*))')


def _tokenize(text):
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                return
            raise FbxError("ASCII FBX を読めません（位置 %d 付近: %r）" % (pos, text[pos:pos + 30]))
        pos = m.end()
        s, key, lb, rb, comma, star, num, word = m.groups()
        if s is not None:
            yield ("str", s)
        elif key is not None:
            yield ("key", key)
        elif lb:
            yield ("{", None)
        elif rb:
            yield ("}", None)
        elif comma:
            continue
        elif star is not None:
            yield ("star", int(star))
        elif num is not None:
            yield ("num", num)
        elif word is not None:
            yield ("word", word)


def _parse_ascii(text):
    toks = list(_tokenize(text))
    i = 0

    def num(s):
        if re.match(r"^[-+]?\d+$", s):
            return int(s)
        return float(s)

    def parse_block():
        nonlocal i
        children = []
        while i < len(toks):
            t, v = toks[i]
            if t == "}":
                i += 1
                return children
            if t != "key":
                i += 1
                continue
            i += 1
            name, props, kids = v, [], []
            while i < len(toks) and toks[i][0] in ("str", "num", "word", "star"):
                tt, vv = toks[i]
                i += 1
                if tt == "str":
                    props.append(vv)
                elif tt == "num":
                    props.append(num(vv))
                elif tt == "word":
                    props.append(vv)
                elif tt == "star":         # 配列: *N { a: ... }
                    if i < len(toks) and toks[i][0] == "{":
                        i += 1
                        vals = []
                        while i < len(toks) and toks[i][0] != "}":
                            if toks[i][0] == "num":
                                vals.append(num(toks[i][1]))
                            i += 1
                        i += 1
                        arr = np.asarray(vals, dtype=np.float64 if any(isinstance(x, float) for x in vals)
                                         else np.int64)
                        props.append(arr)
                        break
            if i < len(toks) and toks[i][0] == "{":
                i += 1
                kids = parse_block()
            children.append(Node(name, props, kids))
        return children

    top = parse_block()
    ver = 7400
    hdr = next((c for c in top if c.name == "FBXHeaderExtension"), None)
    if hdr is not None and hdr.find("FBXVersion") is not None:
        ver = int(hdr.find("FBXVersion").props[0])
    return Node("", [], top), ver


def parse_file(path):
    with open(path, "rb") as f:
        data = f.read()
    if data[:20] == b"Kaydara FBX Binary  ":
        return _parse_binary(memoryview(data))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    if "FBXHeaderExtension" not in text[:4096] and "Objects" not in text:
        raise FbxError("FBX ファイルではないようです: %s" % path)
    return _parse_ascii(text)


# =============================================================================
#  シーン（Model・アニメーションカーブ・接続）
# =============================================================================
def _clean_name(s):
    if "\x00\x01" in s:
        return s.split("\x00\x01")[0]
    if "::" in s:
        return s.split("::", 1)[1]
    return s


def _props70(node):
    """Properties70 / Properties60 → {名前: [値...]}"""
    out = {}
    if node is None:
        return out
    p = node.find("Properties70") or node.find("Properties60")
    if p is None:
        return out
    for c in p.children:
        if c.name in ("P", "Property") and c.props:
            # P: name, type, type2, flags, values...（Properties60 は name, type, flags, values...）
            vals = c.props[4:] if c.name == "P" else c.props[3:]
            out[c.props[0]] = vals
    return out


def _vec3(props, name, default):
    v = props.get(name)
    if v is None or len(v) < 3:
        return np.asarray(default, dtype=float)
    return np.asarray([float(x) for x in v[:3]])


def _scalar(props, name, default):
    v = props.get(name)
    if not v:
        return default
    try:
        return type(default)(v[0]) if not isinstance(default, bool) else bool(int(v[0]))
    except (TypeError, ValueError):
        return default


class Curve(object):
    """1本のアニメーションカーブ（時刻は秒）。"""

    def __init__(self, times, values, flags=None, slopes=None, default=0.0):
        self.t = np.asarray(times, dtype=float)
        self.v = np.asarray(values, dtype=float)
        n = len(self.t)
        self.flags = np.asarray(flags if flags is not None else np.full(n, 0x04), dtype=np.int64)
        self.slopes = slopes            # (n, 2) [右の傾き, 次のキーの左の傾き]（値/秒）or None
        self.default = float(default)

    def __len__(self):
        return len(self.t)

    def evaluate(self, ts):
        ts = np.asarray(ts, dtype=float)
        n = len(self.t)
        if n == 0:
            return np.full(ts.shape, self.default)
        if n == 1:
            return np.full(ts.shape, self.v[0])
        j = np.clip(np.searchsorted(self.t, ts, side="right") - 1, 0, n - 2)
        t0, t1 = self.t[j], self.t[j + 1]
        v0, v1 = self.v[j], self.v[j + 1]
        dt = np.maximum(t1 - t0, 1e-12)
        s = np.clip((ts - t0) / dt, 0.0, 1.0)
        out = v0 + (v1 - v0) * s                       # 線形
        fl = self.flags[j]
        const = (fl & 0x02) != 0
        cubic = ((fl & 0x08) != 0) & ~const
        if self.slopes is not None and cubic.any():
            m0 = self.slopes[j, 0] * dt
            m1 = self.slopes[j, 1] * dt
            s2, s3 = s * s, s * s * s
            h = (2 * s3 - 3 * s2 + 1) * v0 + (s3 - 2 * s2 + s) * m0 + (-2 * s3 + 3 * s2) * v1 + (s3 - s2) * m1
            out = np.where(cubic, h, out)
        if const.any():
            out = np.where(const & (s < 1.0), v0, out)
        out = np.where(ts <= self.t[0], self.v[0], out)
        out = np.where(ts >= self.t[-1], self.v[-1], out)
        return out

    @property
    def start(self):
        return float(self.t[0]) if len(self.t) else None

    @property
    def end(self):
        return float(self.t[-1]) if len(self.t) else None


def _read_curve(node, default):
    def arr(name):
        c = node.find(name)
        return None if c is None or not c.props else np.asarray(c.props[0])

    kt = arr("KeyTime")
    kv = arr("KeyValueFloat")
    if kv is None:
        kv = arr("KeyValue")
    if kt is None or kv is None or len(kt) == 0:
        return Curve([], [], default=default)
    times = kt.astype(np.float64) / FBX_TICKS_PER_SEC
    n = min(len(times), len(kv))
    times, kv = times[:n], kv[:n].astype(float)
    flags_a, data_a, ref_a = arr("KeyAttrFlags"), arr("KeyAttrDataFloat"), arr("KeyAttrRefCount")
    flags = slopes = None
    if flags_a is not None and ref_a is not None and len(flags_a) == len(ref_a):
        ref = np.asarray(ref_a, dtype=np.int64)
        idx = np.repeat(np.arange(len(ref)), ref)
        if len(idx) >= n:
            idx = idx[:n]
            flags = np.asarray(flags_a, dtype=np.int64)[idx]
            if data_a is not None and len(data_a) >= 4 * len(ref):
                d = np.asarray(data_a, dtype=np.float64)
                if d.dtype.kind in "iu":       # バイナリでは float32 の配列。念のため
                    d = d.astype(float)
                d = d.reshape(-1, 4)[:len(ref)]
                slopes = d[idx][:, :2]
    order = np.argsort(times, kind="stable")
    times, kv = times[order], kv[order]
    if flags is not None:
        flags = flags[order]
    if slopes is not None:
        slopes = slopes[order]
    return Curve(times, kv, flags, slopes, default=default)


class FbxScene(object):
    def __init__(self, path):
        self.path = path
        root, self.version = parse_file(path)
        self.warnings = []
        objs = root.find("Objects")
        if objs is None:
            raise FbxError("Objects がありません（FBX が壊れているか、形式が古すぎます）: %s" % path)
        gs = _props70(root.find("GlobalSettings"))
        self.up_axis = _scalar(gs, "UpAxis", 1)
        self.up_sign = _scalar(gs, "UpAxisSign", 1)
        self.front_axis = _scalar(gs, "FrontAxis", 2)
        self.front_sign = _scalar(gs, "FrontAxisSign", 1)
        self.unit_scale = _scalar(gs, "UnitScaleFactor", 1.0)
        mode = _scalar(gs, "TimeMode", 0)
        self.fps = _TIME_MODES.get(mode) or (_scalar(gs, "CustomFrameRate", 30.0) if mode == 14 else None)
        if not self.fps or self.fps <= 0:
            self.fps = 30.0
        self._time_span = (_scalar(gs, "TimeSpanStart", 0), _scalar(gs, "TimeSpanStop", 0))

        # 既定値のテンプレート（Definitions → ObjectType "Model" → PropertyTemplate "FbxNode"）
        self._template = {}
        defs = root.find("Definitions")
        if defs is not None:
            for ot in defs.find_all("ObjectType"):
                if ot.props and ot.props[0] == "Model":
                    for pt in ot.find_all("PropertyTemplate"):
                        self._template.update(_props70(pt))

        self.models = {}       # id → {name, type, props, parent}
        curve_nodes = {}       # id → {props, curves: {"d|X": Curve}}
        curves = {}            # id → node
        stacks = {}            # id → {name, props}
        layers = {}            # id → {name}
        for o in objs.children:
            if not o.props:
                continue
            oid = o.props[0]
            if o.name == "Model":
                mtype = o.props[2] if len(o.props) > 2 else ""
                props = dict(self._template)
                props.update(_props70(o))
                self.models[oid] = {"id": oid, "name": _clean_name(o.props[1]), "type": mtype,
                                    "props": props, "parent": None}
            elif o.name == "AnimationCurveNode":
                curve_nodes[oid] = {"props": _props70(o), "curves": {}, "model": None, "attr": None,
                                    "layer": None, "name": _clean_name(o.props[1])}
            elif o.name == "AnimationCurve":
                curves[oid] = o
            elif o.name == "AnimationStack":
                stacks[oid] = {"name": _clean_name(o.props[1]), "props": _props70(o)}
            elif o.name == "AnimationLayer":
                layers[oid] = {"name": _clean_name(o.props[1]), "stack": None}

        conns = root.find("Connections")
        for c in (conns.children if conns is not None else []):
            if c.name not in ("C", "Connect") or len(c.props) < 3:
                continue
            kind, child, parent = c.props[0], c.props[1], c.props[2]
            prop = c.props[3] if len(c.props) > 3 else None
            if kind == "OO":
                if child in self.models and parent in self.models:
                    self.models[child]["parent"] = parent
                elif child in curve_nodes and parent in layers:
                    curve_nodes[child]["layer"] = parent
                elif child in layers and parent in stacks:
                    layers[child]["stack"] = parent
            elif kind == "OP":
                if child in curve_nodes and parent in self.models:
                    curve_nodes[child]["model"] = parent
                    curve_nodes[child]["attr"] = prop
                elif child in curves and parent in curve_nodes:
                    cn = curve_nodes[parent]
                    key = prop or ""
                    dflt = cn["props"].get(key, [0.0])
                    cn["curves"][key] = _read_curve(curves[child], float(dflt[0]) if dflt else 0.0)

        # テイクごとに、骨 → {"T"/"R"/"S": [cx, cy, cz]}
        self.takes = []
        layer_order = {}
        for lid, l in layers.items():
            layer_order.setdefault(l["stack"], []).append(lid)
        for sid, st in stacks.items():
            lids = layer_order.get(sid, [])
            if not lids:
                continue
            if len(lids) > 1:
                self._warn("テイク '%s' にアニメーションレイヤーが %d 個あります。最初のレイヤーだけを使います。"
                           % (st["name"], len(lids)))
            use = lids[0]
            chans = {}
            for cn in curve_nodes.values():
                if cn["layer"] != use or cn["model"] is None:
                    continue
                attr = {"Lcl Translation": "T", "Lcl Rotation": "R", "Lcl Scaling": "S"}.get(cn["attr"])
                if attr is None:
                    continue
                trio = []
                for ax in ("X", "Y", "Z"):
                    cv = cn["curves"].get("d|" + ax)
                    if cv is None:
                        d = cn["props"].get("d|" + ax)
                        cv = Curve([], [], default=float(d[0])) if d else None
                    trio.append(cv)
                chans.setdefault(cn["model"], {})[attr] = trio
            t0 = (st["props"].get("LocalStart") or [None])[0]
            t1 = (st["props"].get("LocalStop") or [None])[0]
            keys = [c for ch in chans.values() for trio in ch.values() for c in trio if c is not None and len(c)]
            k0 = min((c.start for c in keys), default=None)
            k1 = max((c.end for c in keys), default=None)
            start = float(t0) / FBX_TICKS_PER_SEC if t0 is not None else k0
            stop = float(t1) / FBX_TICKS_PER_SEC if t1 is not None else k1
            if start is None or stop is None or stop <= start:
                start, stop = k0, k1
            if start is None or stop is None:
                continue
            self.takes.append({"name": st["name"], "start": start, "stop": stop, "channels": chans})
        # 骨が1本も動かないテイク（空の "Take 001" など）は除く。アニメーションの多いテイクを先頭に
        moving = [t for t in self.takes if t["channels"]]
        self.takes = sorted(moving or self.takes, key=lambda t: (-len(t["channels"]), t["name"]))

    def _warn(self, msg):
        self.warnings.append(msg)
        _warn(msg)

    # ---- 軸
    def up_vector(self):
        v = np.zeros(3)
        v[int(self.up_axis) % 3] = 1.0 if self.up_sign >= 0 else -1.0
        return v

    def front_vector(self):
        v = np.zeros(3)
        v[int(self.front_axis) % 3] = 1.0 if self.front_sign >= 0 else -1.0
        if abs(float(np.dot(v, self.up_vector()))) > 0.5:      # 壊れた設定への保険
            v = np.array([0.0, 0.0, 1.0]) if self.up_axis != 2 else np.array([0.0, -1.0, 0.0])
        return v

    def joints(self, types=JOINT_TYPES):
        return [m for m in self.models.values() if m["type"] in types]

    def summary(self):
        lines = ["%s  (FBX %d, %.3f fps, up=%s)" % (self.path, self.version, self.fps,
                                                    "XYZ"[int(self.up_axis) % 3])]
        lines.append("  骨: %d / Model: %d" % (len(self.joints()), len(self.models)))
        for i, t in enumerate(self.takes):
            lines.append("  テイク %d: %s  %.3f〜%.3f 秒（%d フレーム）, アニメーションのある Model %d"
                         % (i, t["name"], t["start"], t["stop"], int(round((t["stop"] - t["start"]) * self.fps)) + 1,
                            len(t["channels"])))
        return "\n".join(lines)


def load_fbx(path):
    return FbxScene(path)


# =============================================================================
#  変換の計算
# =============================================================================
def _euler_mats(deg, order="XYZ"):
    """deg: (N, 3) 度。order の順に適用する回転（列ベクトル規約）→ (N, 3, 3)"""
    r = np.radians(np.asarray(deg, dtype=float).reshape(-1, 3))
    N = len(r)
    mats = {}
    for i, ax in enumerate("XYZ"):
        c, s = np.cos(r[:, i]), np.sin(r[:, i])
        M = np.zeros((N, 3, 3))
        if ax == "X":
            M[:, 0, 0] = 1; M[:, 1, 1] = c; M[:, 1, 2] = -s; M[:, 2, 1] = s; M[:, 2, 2] = c
        elif ax == "Y":
            M[:, 1, 1] = 1; M[:, 0, 0] = c; M[:, 0, 2] = s; M[:, 2, 0] = -s; M[:, 2, 2] = c
        else:
            M[:, 2, 2] = 1; M[:, 0, 0] = c; M[:, 0, 1] = -s; M[:, 1, 0] = s; M[:, 1, 1] = c
        mats[ax] = M
    out = mats[order[0]]
    for ax in order[1:]:
        out = mats[ax] @ out         # 先に適用するものが右
    return out


def _mat4(R=None, t=None, s=None, N=1):
    M = np.tile(np.eye(4), (N, 1, 1))
    if R is not None:
        M[:, :3, :3] = R
    if s is not None:
        M[:, :3, :3] = M[:, :3, :3] * np.asarray(s).reshape(-1, 1, 3)
    if t is not None:
        M[:, :3, 3] = np.asarray(t).reshape(-1, 3)
    return M


def _channel(props, chans, attr, prop_name, default, ts):
    base = _vec3(props, prop_name, default)
    trio = chans.get(attr) if chans else None
    out = np.tile(base, (len(ts), 1))
    if trio:
        for i, c in enumerate(trio):
            if c is not None:
                out[:, i] = c.evaluate(ts) if len(c) else c.default
    return out


def local_matrices(model, chans, ts):
    """1つの Model のローカル変換 (N, 4, 4)。"""
    p = model["props"]
    N = len(ts)
    T = _channel(p, chans, "T", "Lcl Translation", (0, 0, 0), ts)
    R = _channel(p, chans, "R", "Lcl Rotation", (0, 0, 0), ts)
    S = _channel(p, chans, "S", "Lcl Scaling", (1, 1, 1), ts)
    active = _scalar(p, "RotationActive", False)
    order = _ROT_ORDERS.get(_scalar(p, "RotationOrder", 0), "XYZ") if active else "XYZ"
    pre = _vec3(p, "PreRotation", (0, 0, 0)) if active else np.zeros(3)
    post = _vec3(p, "PostRotation", (0, 0, 0)) if active else np.zeros(3)
    roff, rp = _vec3(p, "RotationOffset", (0, 0, 0)), _vec3(p, "RotationPivot", (0, 0, 0))
    soff, sp = _vec3(p, "ScalingOffset", (0, 0, 0)), _vec3(p, "ScalingPivot", (0, 0, 0))

    M = _mat4(t=T, N=N)
    M = M @ _mat4(t=roff + rp)
    if np.any(pre):
        M = M @ _mat4(R=_euler_mats(pre)[0])
    M = M @ _mat4(R=_euler_mats(R, order), N=N)
    if np.any(post):
        M = M @ _mat4(R=_euler_mats(post)[0].T)
    M = M @ _mat4(t=-rp)
    M = M @ _mat4(t=soff + sp)
    M = M @ _mat4(s=S, N=N)
    M = M @ _mat4(t=-sp)
    return M, S


def world_matrices(scene, take, ts, model_ids=None):
    """指定の Model（と、その祖先すべて）のワールド変換 {id: (N, 4, 4)}。"""
    chans_all = take["channels"] if take else {}
    need = set(model_ids if model_ids is not None else scene.models)
    for mid in list(need):
        q = scene.models[mid]["parent"]
        while q is not None and q not in need:
            need.add(q)
            q = scene.models[q]["parent"]
    world, scale = {}, {}

    def calc(mid):
        if mid in world:
            return world[mid]
        m = scene.models[mid]
        L, S = local_matrices(m, chans_all.get(mid), ts)
        par = m["parent"]
        if par is not None and par in need:
            W = calc(par)
            if int(_scalar(m["props"], "InheritType", 1)) == 2:     # Rrs: 親のスケールを継承しない
                ps = scale[par]
                inv = np.zeros((len(ts), 4, 4))
                inv[:, 0, 0], inv[:, 1, 1], inv[:, 2, 2], inv[:, 3, 3] = 1 / ps[:, 0], 1 / ps[:, 1], 1 / ps[:, 2], 1
                W = W @ inv
            M = W @ L
        else:
            M = L
        world[mid] = M
        scale[mid] = S
        return M

    import sys
    old = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old, 10000))
    try:
        for mid in need:
            calc(mid)
    finally:
        sys.setrecursionlimit(old)
    return world


# =============================================================================
#  骨格のサンプリング
# =============================================================================
def _strip_ns(name):
    return name.split(":")[-1]


def skeleton_models(scene, prefix=None, types=JOINT_TYPES):
    """骨の Model のうち、一番大きくつながったまとまりを返す（[id], {id: 親 id or None}）。
    骨の根元が複数あり、同じ Null（Blender のアーマチュアなど）の下に並んでいるときは、その Null を根元の骨として1つにまとめる。"""
    cache = scene.__dict__.setdefault("_skeleton_cache", {})
    key = (prefix, tuple(types))
    if key in cache:
        ids, jp = cache[key]
        return list(ids), dict(jp)
    joints = {m["id"]: m for m in scene.joints(types)}
    if prefix:
        pl = prefix.lower()
        joints = {k: m for k, m in joints.items() if _strip_ns(m["name"]).lower().startswith(pl)
                  or m["name"].lower().startswith(pl)}
    if not joints:
        raise FbxError("骨（%s）が見つかりません: %s" % ("/".join(types), scene.path))
    jparent = {}
    for k, m in joints.items():
        q = m["parent"]
        while q is not None and q not in joints:
            q = scene.models[q]["parent"]
        jparent[k] = q
    root_of = {}
    for k in joints:
        r = k
        while jparent[r] is not None:
            r = jparent[r]
        root_of[k] = r
    groups = {}
    for k, r in root_of.items():
        groups.setdefault(r, []).append(k)
    # 同じ Null の真下にある根元どうしをまとめた候補
    under = {}
    for r in groups:
        a = joints[r]["parent"]
        if a is not None and scene.models[a]["type"] == "Null":
            under.setdefault(a, []).append(r)
    best_root = max(groups, key=lambda r: len(groups[r]))
    best = groups[best_root]
    anchor = None
    for a, rs in under.items():
        if len(rs) > 1 and sum(len(groups[r]) for r in rs) + 1 > len(best):
            anchor = a
            best = [a] + [k for r in rs for k in groups[r]]
    out = {k: jparent.get(k) for k in best}
    if anchor is not None:
        out[anchor] = None
        for r in under[anchor]:
            out[r] = anchor
        rest = len(groups) - len(under[anchor])
        if rest:
            scene._warn("骨のまとまりが %d 個あります。'%s' の下の %d 個をまとめて使います（%d 本）。"
                        % (len(groups), scene.models[anchor]["name"], len(under[anchor]), len(best)))
    elif len(groups) > 1:
        scene._warn("骨のまとまりが %d 個あります。一番大きいもの（%d 本）を使います。" % (len(groups), len(best)))
    cache[key] = (list(best), dict(out))
    return list(best), out


def sample_skeleton(scene, take=0, fps=30.0, prefix=None, start=None, stop=None):
    """テイクを一定の fps でサンプリングし、骨のワールド位置を返す。
    take: 番号かテイク名。start/stop: 秒（省略時はテイクの範囲）。"""
    if not scene.takes:
        raise FbxError("アニメーション（テイク）がありません: %s" % scene.path)
    if isinstance(take, str):
        tk = next((t for t in scene.takes if t["name"] == take), None)
        if tk is None:
            raise FbxError("テイク '%s' がありません" % take)
    else:
        tk = scene.takes[take]
    t0 = tk["start"] if start is None else float(start)
    t1 = tk["stop"] if stop is None else float(stop)
    n = int(math.floor((t1 - t0) * fps + 1e-6)) + 1
    if n < 2:
        raise FbxError("テイク '%s' が短すぎます" % tk["name"])
    ts = t0 + np.arange(n) / float(fps)
    ids, jparent = skeleton_models(scene, prefix)
    world = world_matrices(scene, tk, ts, ids)
    names = {}
    used = set()
    for k in ids:
        nm = _strip_ns(scene.models[k]["name"])
        base, i = nm, 1
        while nm in used:
            i += 1
            nm = "%s#%d" % (base, i)
        used.add(nm)
        names[k] = nm
    order = sorted(ids, key=lambda k: names[k])
    P = np.stack([world[k][:, :3, 3] for k in order], axis=1)
    return {"names": [names[k] for k in order],
            "parent_of": {names[k]: (names[jparent[k]] if jparent[k] is not None else None) for k in order},
            "P": P, "times": ts, "src_frames": ts * scene.fps, "fps": float(fps), "src_fps": scene.fps,
            "up": scene.up_vector(), "front": scene.front_vector(), "take": tk["name"],
            "unit_scale": scene.unit_scale}
