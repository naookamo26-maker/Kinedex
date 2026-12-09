# -*- coding: utf-8 -*-
"""
workspace.py ― 複数のインデックスをまとめて検索する（ワークスペース）

キャラクターやプロジェクトごとに分けたインデックスを、1 つのインデックスのように扱う。
  - Workspace     : 使うインデックスの一覧（ファイル *.kinedex.json に保存できる）と、共有するタグ名の一覧
  - MultiIndex    : 複数の MotionIndex を 1 つに見せる。クリップ名は「ラベル/元の名前」
  - MultiTagStore : 各インデックスの tags.json をまとめて読み、保存のときに元のインデックスへ書き分ける

特徴量の平均・標準偏差（MotionIndex.stats）は全インデックスを合わせて計算するので、
どのインデックスの結果も同じ物差しの点数で並ぶ。特徴量の版（FEATURE_VERSION）が今と違うクリップは混ぜない
（次元が違うと比べられない）。そのインデックスは作り直しを促す。

motion_search.py と同じフォルダに写せば単独でも使える（標準ライブラリと numpy だけに依存する）。

    import workspace as ws
    w = ws.Workspace()
    w.add("D:/charA/_motion_index"); w.add("D:/charB/_motion_index")
    idx, status = w.open()                 # idx は motion_search の検索関数にそのまま渡せる
    w.save("D:/project/all.kinedex.json")
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import re
import time
import unicodedata

try:
    from . import motion_search as ms
except ImportError:  # 同じフォルダに置いてスクリプトとして使うとき
    import motion_search as ms

LOAD_THREADS = 8                       # インデックスを並べて読むスレッドの数
SEP = "/"                              # クリップ名の「ラベル/元の名前」の区切り
SUFFIX = ".kinedex.json"               # ワークスペースのファイルの拡張子
TOOL = "kinedex_workspace"
VERSION = 1
_GENERIC = {"motion_index", "index", "kinedex", "kinedex_index"}


# =============================================================================
#  ラベル・タグ名
# =============================================================================
def clean_label(s):
    """ラベルに使えない文字（区切りの / など）を _ に替える。"""
    s = re.sub(r"[/\\*?\[\]]", "_", str(s or "")).strip()
    return s or "index"


def default_label(index_dir):
    """インデックスのフォルダ名。既定の名前（_motion_index など）なら、その上のフォルダ名を使う。"""
    d = os.path.normpath(os.path.abspath(index_dir))
    base = os.path.basename(d)
    if base.startswith("_") or base.lower() in _GENERIC:
        base = os.path.basename(os.path.dirname(d)) or base
    return clean_label(base)


def tag_key(tag):
    """タグ名の揺れ（全角・半角、大文字・小文字、空白）を無視して比べるためのキー"""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(tag))).strip().casefold()


def canonical_tag(tag, known):
    """すでにあるタグ名（known）と揺れだけが違うなら、そちらの名前にそろえる。無ければ表記を整えた名前。"""
    k = tag_key(tag)
    for t in sorted(known):
        if tag_key(t) == k:
            return t
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(tag))).strip()


def source_folder(index):
    """インデックスを作った FBX のフォルダ（クリップ名 = フォルダからの相対パス なので、ファイルのパスから逆算する）。"""
    for name, m in index.clips.items():
        f = str(m.get("file") or "")
        fs = f.replace("\\", "/")
        for rel in (name, name.split("::")[0]):
            if rel and fs.endswith("/" + rel):
                return f[:len(f) - len(rel) - 1]
    return None


# =============================================================================
#  複数のインデックスを 1 つに見せる
# =============================================================================
class MultiIndex(ms.MotionIndex):
    """複数の MotionIndex をまとめたもの（読むだけ）。検索の関数（search_similar など）にそのまま渡せる。
    parts: [(ラベル, MotionIndex, 使うクリップ名のリスト or None=すべて)]"""

    def __init__(self, parts):
        self.dir = None
        self.parts = []
        self.clips = {}
        self._where = {}
        self._cache = {}
        self._stats = None
        self._packed_cache = None
        self._loaded = True
        self._dirty = False
        self._legacy = False
        for label, idx, names in parts:
            self.parts.append((label, idx))
            for n in (idx.clips if names is None else names):
                cn = label + SEP + n
                self.clips[cn] = idx.clips[n]
                self._where[cn] = (label, idx, n)

    def source_of(self, name):
        """クリップ名 → (ラベル, 元の名前)"""
        w = self._where.get(name)
        return (w[0], w[2]) if w else (None, name)

    def get(self, name):
        if name not in self.clips:
            raise KeyError("クリップがありません: %s" % name)
        c = self._cache.get(name)
        if c is None:
            _, idx, n = self._where[name]
            src = idx.get(n)
            c = ms.Clip(name, src.meta, src.F, src.detail, src.contacts, src.src_frames)
            self._cache[name] = c
        return c

    def load(self):
        """各インデックスの特徴量を並べて読む（ネットワークドライブなど、読み込みの待ちが長いときに効く）。"""
        todo = [idx for _, idx in self.parts if not idx._loaded]
        if len(todo) > 1:
            with cf.ThreadPoolExecutor(max_workers=min(LOAD_THREADS, len(todo))) as ex:
                list(ex.map(lambda i: i._load_all(), todo))
        for idx in todo:
            idx._load_all()

    def all(self):
        self.load()
        out = []
        for n in self.names():
            try:
                out.append(self.get(n))
            except KeyError:   # 特徴量のファイルに無いクリップ（作成の途中で止まったときなど）
                pass
        return out

    def preview(self, name):
        w = self._where.get(name)
        return w[1].preview(w[2]) if w else None

    def save(self):
        raise ValueError("ワークスペースは読むだけです。インデックスを作る・更新するときは 1 つずつ行ってください")

    add = remove = save

    def collection_store(self):
        return MultiCollectionStore([(label, CollectionStore(idx.dir)) for label, idx in self.parts])

    def tag_store(self):
        return MultiTagStore([(label, ms.TagStore(idx.dir)) for label, idx in self.parts])

    def summary(self):
        lines = ["ワークスペース: インデックス %d 個 / クリップ %d 本" % (len(self.parts), len(self.clips))]
        for label, idx in self.parts:
            lines.append("  %s: %s（%d 本）" % (label, idx.dir, len(idx.clips)))
        return "\n".join(lines)


class MultiTagStore(ms.TagStore):
    """各インデックスの tags.json をまとめたもの。クリップ名は「ラベル/元の名前」。
    save() で、変わったインデックスの tags.json だけを書き直す。"""

    def __init__(self, parts):
        self.parts = parts
        self.path = None
        self.data = {"user": {}, "auto": {}, "suggested": {}}
        for label, st in parts:
            for src, d in st.data.items():
                if isinstance(d, dict):
                    tgt = self.data.setdefault(src, {})
                    for clip, lst in d.items():
                        tgt[label + SEP + clip] = lst

    def save(self):
        for label, st in self.parts:
            pre = label + SEP
            new = dict(st.data)
            for src, d in self.data.items():
                if isinstance(d, dict):
                    new[src] = {c[len(pre):]: lst for c, lst in d.items() if c.startswith(pre)}
            if json.dumps(new, sort_keys=True) != json.dumps(st.data, sort_keys=True):
                st.data = new
                st.save()


# =============================================================================
#  コレクション（見つけたクリップの区間を名前を付けた箱にまとめる）
# =============================================================================
FAVORITES = "お気に入り"


class CollectionStore(object):
    """インデックスのフォルダの collections.json。{"collections": {名前: [{"clip", "start", "end", "at"}]}}
    インデックスのフォルダごと共有すれば、コレクションも一緒に共有される。"""

    def __init__(self, index_dir):
        self.path = os.path.join(index_dir, "collections.json") if index_dir else None
        self.data = {"collections": {}}
        if self.path and os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                self.data.update(json.load(f))

    @property
    def collections(self):
        return self.data["collections"]

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def add(self, name, clip, start, end):
        lst = self.collections.setdefault(name, [])
        a, b = sorted((float(start), float(end)))
        if not any(x["clip"] == clip and abs(x["start"] - a) < 1e-6 and abs(x["end"] - b) < 1e-6 for x in lst):
            lst.append({"clip": clip, "start": a, "end": b, "at": time.time()})

    def remove(self, name, clip, start=None):
        self.collections[name] = [x for x in self.collections.get(name, []) if not (
            x["clip"] == clip and (start is None or abs(x["start"] - float(start)) < 1e-6))]

    def create(self, name):
        self.collections.setdefault(name, [])

    def delete(self, name):
        self.collections.pop(name, None)

    def rename(self, name, new):
        if new in self.collections:
            raise ValueError("同じ名前のコレクションがあります: %s" % new)
        self.collections[new] = self.collections.pop(name, [])


class MultiCollectionStore(CollectionStore):
    """各インデックスの collections.json をまとめたもの。クリップ名は「ラベル/元の名前」。
    コレクションの名前はすべてのインデックスに書き、中身はクリップのインデックスに書き分ける。"""

    def __init__(self, parts):
        self.parts = parts
        self.path = None
        self.data = {"collections": {}}
        for label, st in parts:
            for name, lst in st.collections.items():
                tgt = self.collections.setdefault(name, [])
                tgt += [dict(x, clip=label + SEP + x["clip"]) for x in lst]

    def save(self):
        for label, st in self.parts:
            pre = label + SEP
            new = {name: [dict(x, clip=x["clip"][len(pre):]) for x in lst if x["clip"].startswith(pre)]
                   for name, lst in self.collections.items()}
            if json.dumps(new, sort_keys=True) != json.dumps(st.collections, sort_keys=True):
                st.data["collections"] = new
                st.save()


def collection_store(index):
    f = getattr(index, "collection_store", None)
    return f() if callable(f) else CollectionStore(index.dir)


# =============================================================================
#  ワークスペース
# =============================================================================
class Workspace(object):
    """使うインデックスの一覧。entries: [{"path", "label", "enabled"}]。tag_names: 共有するタグ名。
    path が None なら、まだファイルに保存していない。"""

    def __init__(self, path=None):
        self.path = None
        self.entries = []
        self.tag_names = []
        self._opened = {}                  # パス → MotionIndex（開いたものを使い回す）
        if path:
            self.load(path)

    @property
    def name(self):
        if not self.path:
            return None
        b = os.path.basename(self.path)
        return b[:-len(SUFFIX)] if b.lower().endswith(SUFFIX) else os.path.splitext(b)[0]

    # ---- ファイル --------------------------------------------------------
    def load(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if data.get("tool") != TOOL:
            raise ValueError("Kinedex のワークスペースではありません: %s" % path)
        self.read(data, os.path.dirname(path))
        self.path = path
        return self

    def read(self, data, base=None):
        """to_dict() の形の dict から一覧を読む（相対パスは base から）。"""
        self.entries = []
        self._opened.clear()
        for e in data.get("indexes", []):
            p = e.get("path") or ""
            if not os.path.isabs(p) and base:
                p = os.path.join(base, p)
            self.add(p, e.get("label"), e.get("enabled", True))
        self.tag_names = list(data.get("tag_names", []))
        return self

    def to_dict(self, base=None):
        def rel(p):
            if not base:
                return p
            try:
                r = os.path.relpath(p, base)
            except ValueError:            # Windows でドライブが違うとき
                return p
            return p if r.startswith(".." + os.sep + ".." + os.sep + "..") else r.replace("\\", "/")
        return {"tool": TOOL, "version": VERSION,
                "indexes": [{"path": rel(e["path"]), "label": e["label"], "enabled": bool(e.get("enabled", True))}
                            for e in self.entries],
                "tag_names": sorted(set(self.tag_names))}

    def save(self, path=None):
        path = os.path.abspath(os.path.expanduser(path or self.path or ""))
        if not path or os.path.isdir(path):
            raise ValueError("ワークスペースの保存先がありません")
        if not path.lower().endswith(SUFFIX):
            path = os.path.splitext(path)[0] if path.lower().endswith(".json") else path
            path += SUFFIX
        data = self.to_dict(os.path.dirname(path))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        self.path = path
        return path

    # ---- 一覧の操作 ------------------------------------------------------
    def find(self, index_dir):
        p = os.path.normcase(os.path.normpath(os.path.abspath(os.path.expanduser(index_dir))))
        return next((e for e in self.entries if os.path.normcase(e["path"]) == p), None)

    def _unique_label(self, label, skip=None):
        used = {e["label"].casefold() for e in self.entries if e is not skip}
        base, i = clean_label(label), 2
        out = base
        while out.casefold() in used:
            out = "%s (%d)" % (base, i)
            i += 1
        return out

    def add(self, index_dir, label=None, enabled=True):
        e = self.find(index_dir)
        if e is not None:
            e["enabled"] = bool(enabled)
            return e
        p = os.path.normpath(os.path.abspath(os.path.expanduser(index_dir)))
        e = {"path": p, "label": None, "enabled": bool(enabled)}
        e["label"] = self._unique_label(label or default_label(p))
        self.entries.append(e)
        return e

    def remove(self, index_dir):
        e = self.find(index_dir)
        if e is not None:
            self.entries.remove(e)
            self._opened.pop(e["path"], None)

    def update(self, index_dir, enabled=None, label=None):
        e = self.find(index_dir)
        if e is None:
            raise ValueError("ワークスペースにないインデックスです: %s" % index_dir)
        if enabled is not None:
            e["enabled"] = bool(enabled)
        if label is not None:
            e["label"] = self._unique_label(label, skip=e)
        return e

    # ---- 開く ------------------------------------------------------------
    def forget(self, index_dir=None):
        """開いたインデックスを読み直すようにする（作り直したあとなど）。None ならすべて。"""
        if index_dir is None:
            self._opened.clear()
        else:
            e = self.find(index_dir)
            self._opened.pop(e["path"] if e else index_dir, None)

    def open(self, multi=None):
        """戻り値: (インデックス or None, 状態のリスト)。
        使うインデックスが 1 つで multi が真でなければ、その MotionIndex をそのまま返す（クリップ名に頭を付けない）。
        状態: {"path", "label", "enabled", "clips", "stale"（特徴量の版が古いクリップの数）, "error", "source"}"""
        status, parts = [], []
        need = [e["path"] for e in self.entries if e["path"] not in self._opened]

        def opener(p):
            try:
                return p, ms.MotionIndex(p), None
            except Exception as ex:
                return p, None, ex
        if len(need) > 1:
            with cf.ThreadPoolExecutor(max_workers=min(LOAD_THREADS, len(need))) as ex:
                got = list(ex.map(opener, need))
        else:
            got = [opener(p) for p in need]
        errors = {}
        for p, idx, err in got:
            if idx is not None:
                self._opened[p] = idx
            else:
                errors[p] = err
        for e in self.entries:
            st = {"path": e["path"], "label": e["label"], "enabled": bool(e.get("enabled", True)),
                  "clips": 0, "stale": 0, "error": None, "source": None}
            status.append(st)
            idx = self._opened.get(e["path"])
            if idx is None:
                st["error"] = str(errors.get(e["path"], "インデックスを開けません"))
                continue
            fresh = [n for n, m in idx.clips.items() if m.get("feature_version") == ms.FEATURE_VERSION]
            st["clips"] = len(idx.clips)
            st["stale"] = len(idx.clips) - len(fresh)
            st["source"] = source_folder(idx)
            if st["enabled"]:
                parts.append((e["label"], idx, fresh))
        if not parts:
            return None, status
        if len(parts) == 1 and not multi:
            return parts[0][1], status
        return MultiIndex(parts), status

    def known_tags(self, index=None):
        """共有するタグ名: ワークスペースに記録した名前＋開いているインデックスで使っている名前＋自動タグの名前"""
        names = set(self.tag_names) | set(ms.TAG_NAMES)
        if index is not None:
            names |= set(ms.tag_store(index).tag_names())
        return names
