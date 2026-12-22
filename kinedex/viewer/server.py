# -*- coding: utf-8 -*-
"""
server.py ― Kinedex（モーション検索ビューア）の裏側（ローカルの小さな HTTP サーバー）

画面（web/）を配り、motion_search.py / fbx_reader.py を JSON の API で呼ぶ。標準ライブラリ＋numpy だけで動く。
外からはつながらないように 127.0.0.1 だけで待ち受ける。

    python -m kinedex viewer [インデックスのフォルダ] [--port 8765] [--no-browser] [--browser]

app.py（PySide6 があるとき）は、このサーバーを裏で動かして専用ウィンドウで開く。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
try:
    from .. import body_type as bt, fbx_reader, motion_map as mm, motion_search as ms, query as qy, transition as tr, workspace as wsp
except ImportError:  # server.py をスクリプトとして直接動かすとき
    sys.path.insert(0, os.path.dirname(HERE))
    import body_type as bt  # noqa: E402
    import fbx_reader  # noqa: E402
    import motion_map as mm  # noqa: E402
    import motion_search as ms  # noqa: E402
    import query as qy  # noqa: E402
    import transition as tr  # noqa: E402
    import workspace as wsp  # noqa: E402

try:
    from ..version import __version__ as VIEWER_VERSION
except ImportError:
    VIEWER_VERSION = "dev"
EXTERNAL_PREFIX = "外部:"            # インデックスに入れずに開いた FBX のクリップ名の頭
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".kinedex_viewer.json")
# 起動中のサーバーの URL・ポート（AI エージェントやスクリプトが探すため。docs/api.md）
SERVER_FILE = os.path.join(os.path.expanduser("~"), ".kinedex_server.json")


def _find_tags_md():
    """motion_tags.md（タグ案）を探す。リポジトリの docs/ か、隣の notes/ に置いてある想定。"""
    cands = [os.path.join(HERE, "motion_tags.md")]
    d = HERE
    for _ in range(4):
        d = os.path.dirname(d)
        cands += [os.path.join(d, "docs", "motion_tags.md"), os.path.join(d, "notes", "motion_tags.md")]
    return next((p for p in cands if os.path.exists(p)), None)


def parse_tag_md(path):
    """motion_tags.md → [{"group": "1. 構造", "tags": [{"tag", "label", "parent"}]}]
    「- jab（ジャブ）: …」「- loop（ループ）/ oneshot（単発） … R: …」のような行から英字のタグ名を取り出す。"""
    if not path or not os.path.exists(path):
        return []
    groups, cur, parent = [], None, None
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            m = re.match(r"^##\s+(.*)", line)
            if m:
                cur = {"group": m.group(1).strip(), "tags": []}
                groups.append(cur)
                continue
            m = re.match(r"^(\s*)-\s+(.*)", line)
            if not m or cur is None:
                continue
            indent, body = len(m.group(1)), m.group(2)
            head = re.split(r"\s…|:\s|：", body)[0]
            line_label = (re.findall(r"（([^）]*)）", head) or [""])[0]
            for part in head.split("/"):
                mm = re.match(r"\s*([A-Za-z][A-Za-z0-9_]*)\s*(?:（([^）]*)）)?", part)
                if not mm:
                    continue
                tag, label = mm.group(1), (mm.group(2) or (line_label if "（" not in part else ""))
                cur["tags"].append({"tag": tag, "label": label, "parent": parent if indent else None})
                if not indent:
                    parent = tag
    return [g for g in groups if g["tags"]]


def _b64(a, dtype=np.float32):
    return base64.b64encode(np.ascontiguousarray(a, dtype=dtype).tobytes()).decode("ascii")


_rot_to_yup = ms.rot_to_yup


class App(object):
    """ビューアの状態（開いているインデックス・タグ・読み込んだ動きのキャッシュ・裏の処理）。"""

    def __init__(self, index_dir=None):
        self.lock = threading.RLock()
        self.index = None
        self.index_dir = None
        self.external = {}                 # 名前 → Clip（インデックスの外の FBX）
        self.motion_cache = {}             # 名前 → API の返り値
        self.preview_cache = {}            # 名前 → プレビュー（make_preview の形）
        self.stats_cache = {}              # 名前 → クリップの数値（数値の条件で絞るとき）
        self.job = {"running": False, "kind": None, "log": [], "error": None, "done_at": None}
        self.dupe_result = None            # 重複の検出の結果（最後の 1 回ぶん）
        self.map_axes = None               # 分布マップの軸（保存先の無いワークスペースのときはここだけに持つ）
        self.map_cache = None              # (インデックス, 軸, 点)
        self.tags_md = _find_tags_md()
        self.settings = self._load_settings()
        self.ws = wsp.Workspace()           # 開いているインデックスの一覧（1 つだけのときも）
        self.ws_status = []
        # 画面とエージェントの連動: 画面が知らせた今の選択（ページごと）と、エージェントから画面への命令
        self.ui_cond = threading.Condition()
        self.ui_reports = {}               # ページの番号 → {"at", "state"}
        self.ui_pages = {}                 # ページの番号 → 最後に命令を待ちに来た時刻
        self.ui_seq = 0
        self.ui_cmds = []                  # [{"seq", "type", ...}]（新しい 50 個だけ）
        if index_dir:
            if os.path.isfile(index_dir):
                self.open_workspace(index_dir)
            else:
                self.open_index(index_dir, create=False)
        else:
            self._restore()

    def _restore(self):
        """前回の状態（ワークスペースか、インデックス 1 つ）を開く。"""
        w = self.settings.get("workspace") or {}
        try:
            if w.get("path") and os.path.exists(w["path"]):
                return self.open_workspace(w["path"])
            if w.get("indexes"):
                self.ws = wsp.Workspace().read(w)
                return self._reopen()
        except Exception:
            pass
        last = self.settings.get("last_index")
        if last and os.path.exists(os.path.join(last, "index.json")):
            try:
                self.open_index(last)
            except Exception:
                pass

    # ---- 設定（最近使ったフォルダ）---------------------------------------
    def _load_settings(self):
        try:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self):
        try:
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    PREF_KEYS = ("searches", "layout")    # 画面が保存する設定（検索の履歴・保存した検索、パネルの幅と畳んだ状態）

    def get_pref(self, key):
        if key not in self.PREF_KEYS:
            raise ValueError("不明な設定: %s" % key)
        return {"key": key, "value": self.settings.get("prefs", {}).get(key)}

    def set_pref(self, key, value):
        if key not in self.PREF_KEYS:
            raise ValueError("不明な設定: %s" % key)
        if len(json.dumps(value)) > 4 << 20:
            raise ValueError("設定が大きすぎます")
        with self.lock:
            self.settings.setdefault("prefs", {})[key] = value
            self._save_settings()
        return {"ok": True}

    def _remember(self, key, path):
        lst = [p for p in self.settings.get(key, []) if p != path]
        self.settings[key] = [path] + lst[:9]

    # ---- インデックス ----------------------------------------------------
    def open_index(self, index_dir, create=False):
        """インデックスを 1 つだけ開く（ワークスペースは閉じる）。"""
        index_dir = os.path.abspath(os.path.expanduser(index_dir))
        ms.MotionIndex(index_dir, create=create)          # 開けないときはここでエラーにする
        with self.lock:
            self.ws = wsp.Workspace()
            self.ws.add(index_dir)
            self._remember("recent_indexes", index_dir)
            self._reopen()

    @property
    def multi(self):
        return isinstance(self.index, wsp.MultiIndex)

    def _reopen(self, reload=None):
        """ワークスペースの一覧からインデックスを開き直す。reload: 読み直すインデックスのフォルダ"""
        with self.lock:
            if reload:
                self.ws.forget(reload)
            self.index, self.ws_status = self.ws.open()
            self.index_dir = self.index.dir if self.index is not None and not self.multi else None
            self.motion_cache = {k: v for k, v in self.motion_cache.items() if k.startswith(EXTERNAL_PREFIX)}
            self.preview_cache = {k: v for k, v in self.preview_cache.items() if k.startswith(EXTERNAL_PREFIX)}
            self.stats_cache = {}
            self.map_axes = None
            self.map_cache = None
            if self.index_dir:
                self.settings["last_index"] = self.index_dir
            self.settings["workspace"] = dict(self.ws.to_dict(), path=self.ws.path)
            self._save_settings()
            if self.multi:                 # 特徴量を裏で並べて読んでおく（最初の検索を待たせない）
                idx = self.index
                threading.Thread(target=self._preload, args=(idx,), daemon=True).start()

    def _preload(self, idx):
        with self.lock:
            if idx is self.index:
                try:
                    idx.load()
                except Exception:
                    traceback.print_exc()

    def _ws_changed(self, reload=None):
        """一覧を変えたあと: 開き直し、保存済みのワークスペースならファイルにも書く。"""
        self._reopen(reload)
        if self.ws.path:
            self.ws.save()
        return self.state()

    # ---- ワークスペース（複数のインデックス）------------------------------
    def open_workspace(self, path):
        path = os.path.abspath(os.path.expanduser(path))
        ws = wsp.Workspace(path)
        with self.lock:
            self.ws = ws
            self._remember("recent_workspaces", path)
            self._reopen()
        return self.state()

    def ws_add(self, index_dir):
        index_dir = os.path.abspath(os.path.expanduser(index_dir))
        ms.MotionIndex(index_dir)
        with self.lock:
            self.ws.add(index_dir)
            self._remember("recent_indexes", index_dir)
            return self._ws_changed()

    def ws_remove(self, index_dir):
        with self.lock:
            self.ws.remove(index_dir)
            return self._ws_changed()

    def ws_update(self, p):
        with self.lock:
            self.ws.update(p["path"], enabled=p.get("enabled"), label=p.get("label"))
            return self._ws_changed()

    def ws_save(self, path):
        with self.lock:
            if self.index is not None:     # 今使っているタグ名を、共有するタグ名に入れておく
                used = set(ms.tag_store(self.index).tag_names()) - set(ms.TAG_NAMES)
                self.ws.tag_names = sorted(set(self.ws.tag_names) | used)
            path = self.ws.save(path)
            self._remember("recent_workspaces", path)
            self.settings["workspace"] = dict(self.ws.to_dict(), path=self.ws.path)
            self._save_settings()
        return self.state()

    def ws_rebuild(self, index_dir):
        """特徴量の版が古いインデックスを、元の FBX のフォルダから作り直す。"""
        st = next((s for s in self.ws_status if os.path.normcase(s["path"]) ==
                   os.path.normcase(os.path.abspath(index_dir))), None)
        if st is None:
            raise ValueError("ワークスペースにないインデックスです: %s" % index_dir)
        if not st["source"] or not os.path.isdir(st["source"]):
            raise ValueError("元の FBX のフォルダが見つかりません。［インデックスを作る］から作り直してください")
        return self.build(st["source"], st["path"])

    def _need_index(self):
        if self.index is None:
            raise ValueError("インデックスを開いてください")
        return self.index

    def get_clip(self, name):
        if name in self.external:
            return self.external[name]
        return self._need_index().get(name)

    def store(self):
        return ms.tag_store(self._need_index())

    def _source(self, name):
        """クリップ名 → (インデックスのラベル, 元の名前)。インデックスが 1 つなら (None, 名前)。"""
        return self.index.source_of(name) if self.multi else (None, name)

    def _with_stats(self, res):
        """結果の区間の数値（長さ・移動距離・移動の向きなど）を付ける。結果を並び替えるため"""
        for r in res:
            try:
                c = self.get_clip(r["clip"])
                fps = float(c.meta["fps"])
                a = int(round(r["start_sec"] * fps))
                b = max(int(round(r["end_sec"] * fps)) + 1, a + 2)
                r["stats"] = qy.clip_stats(c.slice(a, b) if len(c) >= 2 else c)
            except Exception:       # 短すぎる区間など。並び替えでは後ろに回す
                r["stats"] = None
        return res

    def _with_source(self, res):
        if self.multi:
            for r in res:
                r["source"], r["local"] = self.index.source_of(r["clip"])
        return res

    def state(self):
        clips = []
        counts = {}
        tag_names = set(self.ws.tag_names)
        if self.index is not None:
            st = self.store()
            for src in ("user", "auto", "suggested"):
                for cn, lst in st.data.get(src, {}).items():
                    lst = self._visible(st, cn, lst) if src == "suggested" else lst
                    for t in lst:
                        counts.setdefault(cn, {"user": [], "auto": [], "suggested": 0})
                        if src == "suggested":
                            counts[cn]["suggested"] += 1
                        else:
                            counts[cn][src].append(t["tag"])
                        tag_names.add(t["tag"])
            for name, m in self.index.clips.items():
                c = counts.get(name, {"user": [], "auto": [], "suggested": 0})
                clips.append(self._clip_info(name, m, c, source=self._source(name)))
        for name, clip in self.external.items():
            clips.append(self._clip_info(name, clip.meta, {"user": [], "auto": [], "suggested": 0}, external=True))
        clips.sort(key=lambda c: (c["external"] is False, c["name"].lower()))
        return {
            "version": VIEWER_VERSION,
            "index_dir": self.index_dir,
            "has_index": self.index is not None,
            "workspace": {"path": self.ws.path, "name": self.ws.name, "multi": self.multi,
                          "entries": self.ws_status, "feature_version": ms.FEATURE_VERSION},
            "recent_workspaces": self.settings.get("recent_workspaces", []),
            "clips": clips,
            "body_types": self.body_types(),
            "body_type_labels": bt.LABELS,
            "tag_names": sorted(tag_names | set(ms.TAG_NAMES)),
            "auto_tag_names": list(ms.TAG_NAMES),
            "loop_tag_names": list(ms.LOOP_TAGS),
            "tag_presets": parse_tag_md(self.tags_md),
            "tags_md": self.tags_md,
            "feature_names": ms.FEATURE_NAMES,
            "feature_groups": list(ms.FEATURE_GROUPS),
            "transition_parts": [{"key": k, "label": tr.PART_NAMES[k], "weight": tr.DEFAULT_WEIGHTS[k]} for k in tr.PARTS],
            "stat_defs": [{"key": k, "label": l, "unit": u, "help": h} for k, l, u, h in qy.STAT_DEFS],
            "templates": [{"key": k, "label": v[0]} for k, v in qy.TEMPLATES.items()],
            "trajectory_views": qy.AXIS_NAMES,
            "recent_indexes": self.settings.get("recent_indexes", []),
            "recent_folders": self.settings.get("recent_folders", []),
            "job": self.job_state(),
        }

    # ---- 骨格の区分（人型・準人型・非人型）---------------------------------
    def body_types(self):
        """{signature: {"type", "auto", "reason", ...}}。判定はインデックスの読み直しまで使い回す"""
        if self.index is None:
            return {}
        cache = self.index.__dict__.setdefault("_body_type_cache", {})
        return bt.body_types(self.index, cache)

    def set_body_type(self, p):
        """骨格の区分を手で直す。type が空なら自動の判定に戻す"""
        with self.lock:
            idx = self._need_index()
            sig = str(p.get("signature") or "")
            if not any(m.get("signature") == sig for m in idx.clips.values()):
                raise ValueError("骨格がありません: %s" % sig)
            bt.OverrideStore(idx).set(sig, p.get("type") or None)
        return self.state()

    @staticmethod
    def _clip_info(name, m, tags, external=False, source=(None, None)):
        return {
            "source": source[0], "local": source[1] or name,
            "name": name, "file": m.get("file"), "take": m.get("take"), "frames": m.get("frames"),
            "fps": m.get("fps"), "src_fps": m.get("src_fps"), "start": m.get("start"), "end": m.get("end"),
            "duration": (m.get("frames", 1) - 1) / max(m.get("fps", 30.0), 1e-9),
            "signature": m.get("signature"), "joints": m.get("joints"),
            "effectors": len(m.get("effectors", [])), "n_lower": m.get("n_lower", 0),
            "user_tags": sorted(set(tags["user"])), "auto_tags": sorted(set(tags["auto"])),
            "suggested": tags["suggested"], "external": external,
        }

    # ---- 裏の処理（インデックス作成・提案）--------------------------------
    def job_state(self):
        j = dict(self.job)
        j["log"] = list(j["log"][-400:])
        return j

    def start_job(self, kind, fn):
        with self.lock:
            if self.job["running"]:
                raise ValueError("ほかの処理の途中です（%s）" % self.job["kind"])
            self.job = {"running": True, "kind": kind, "log": [], "error": None, "done_at": None,
                        "started_at": time.time(), "progress": None}
        job = self.job
        log = job["log"]

        def progress(i, n):
            job["progress"] = [i, n] if n > 0 else None

        def run():
            ms._log_sink = log
            ms._progress_sink = progress
            try:
                fn()
            except Exception as e:
                self.job["error"] = str(e)
                log.append("エラー: %s" % e)
                traceback.print_exc()
            finally:
                ms._log_sink = None
                ms._progress_sink = None
                self.job["running"] = False
                self.job["done_at"] = time.time()

        threading.Thread(target=run, daemon=True).start()
        return self.job_state()

    def build(self, folder, index_dir, force=False, prefix=None, ignore=None, include=None, replace=False):
        """ignore: 足す除外の骨の名前のパターン、include: 使う骨の名前のパターン（文字列かリスト。空ならすべて）。
        None なら、そのインデックスに保存したものを使う。
        replace: 別のフォルダから作ったインデックスを置き換える（無ければ断る。混ざらないように）"""
        folder = os.path.abspath(os.path.expanduser(folder))
        index_dir = os.path.abspath(os.path.expanduser(index_dir))
        if not os.path.isdir(folder):
            raise ValueError("FBX のフォルダがありません: %s" % folder)
        if not replace:
            ms.check_source(index_dir, folder)
        self._remember("recent_folders", folder)

        def fn():
            ms.build_index(folder, index_dir, prefix=prefix or None, force=force, extra_ignore=ignore, include=include,
                           replace=replace)
            self._after_build(index_dir)

        return self.start_job("インデックス作成", fn)

    def _after_build(self, index_dir):
        """作ったインデックスを開く。ワークスペースにあれば読み直し、複数を開いていれば足す。"""
        with self.lock:
            if self.ws.find(index_dir) is not None:
                self._ws_changed(reload=index_dir)
            elif len(self.ws.entries) > 1:
                self.ws.add(index_dir)
                self._ws_changed()
            else:
                self.open_index(index_dir)

    def run_auto_tags(self):
        idx = self._need_index()
        return self.start_job("自動タグ", lambda: (ms.tag_index_auto(idx), ms._log("自動タグを付け直しました")))

    def run_suggest(self, min_confidence=0.7):
        idx = self._need_index()
        return self.start_job("タグの提案", lambda: ms.suggest_tags(idx, min_confidence=min_confidence))

    def run_dupes(self, p):
        """重複・ほぼ同じ動きのクリップの組を探す（裏の処理）。結果は dupes() で受け取る"""
        idx = self._need_index()
        names = [n for n in (p.get("names") or idx.names()) if n in idx.clips]
        max_score = float(p.get("max_score", 0.12))

        def fn():
            self.dupe_result = None
            ms._log("%d 本のクリップを比べています…" % len(names))
            res = qy.find_duplicates(idx, max_score=max_score, names=names, mirror=bool(p.get("mirror", True)),
                                     progress=lambda i, n: (ms._log("候補を集めています %d / %d" % (i, n)), ms._progress(i, n)))
            self.dupe_result = {"index": id(idx), "results": res, "total": len(names), "max_score": max_score}
            ms._log("%d 組見つかりました" % len(res))

        return self.start_job("重複の検出", fn)

    def dupes(self):
        """重複の組を、結果の一覧の形で返す。行は b のクリップ全体、クエリ（q）は a のクリップ全体"""
        idx = self._need_index()
        d = self.dupe_result
        if not d or d["index"] != id(idx):
            return {"results": None}
        out = []
        for x in d["results"]:
            if x["a"] not in idx.clips or x["b"] not in idx.clips:
                continue
            ma, mb = idx.clips[x["a"]], idx.clips[x["b"]]
            r = {"clip": x["b"], "file": mb.get("file"), "start": mb.get("start"), "end": mb.get("end"),
                 "start_sec": 0.0, "end_sec": (mb.get("frames", 1) - 1) / max(mb.get("fps", 30.0), 1e-9),
                 "score": x["score"], "mirrored": x["mirrored"], "identical": x["identical"],
                 "same_skeleton": x["same_skeleton"],
                 "q": {"clip": x["a"], "start": ma.get("start"), "end": ma.get("end"), "file": ma.get("file")}}
            r["source"], r["local"] = self._source(x["b"])
            r["q"]["source"], r["q"]["local"] = self._source(x["a"])
            out.append(r)
        return {"results": out, "total": d["total"], "max_score": d["max_score"]}

    # ---- 分布マップ ------------------------------------------------------
    def _map_path(self):
        """分布マップの軸の保存先。インデックス 1 つならそのフォルダ、保存したワークスペースならその横。
        保存していないワークスペースでは None（軸はビューアを閉じるまでだけ持つ）"""
        if self.index_dir:
            return os.path.join(self.index_dir, mm.MAP_NAME)
        if self.ws.path:
            return os.path.splitext(self.ws.path)[0] + ".map.json"
        return None

    def _map_res(self, refit=False):
        """分布マップの軸と点（キャッシュ）。軸は保存したものを使い、無いとき・refit のときだけ作り直す。
        戻り値: (軸, build_map の結果, 作り直した理由: None・"new"（初めて）・"outdated"（保存した軸が古い版）・"user")"""
        idx = self._need_index()
        with self.lock:
            path = self._map_path()
            c = self.map_cache
            why = None
            if c is None or c[0] is not idx or refit:
                axes = None if refit else (self.map_axes or (mm.MapAxes.load(path) if path else None))
                existed = bool(path and os.path.exists(path))
                res = mm.build_map(idx, axes=axes, refit=refit or axes is None, path=path)
                if res["refit"]:
                    why = "user" if refit else ("outdated" if existed else "new")
                self.map_axes = res["axes"]
                self.map_cache = c = (idx, res["axes"], res)
            axes, res = c[1], c[2]
            if path and not os.path.exists(path):     # ワークスペースを保存したあとなど: 今の軸をそのまま保存する
                axes.save(path)
        return axes, res, why

    def motion_map(self, refit=False):
        """全クリップの分布マップの点"""
        t0 = time.time()
        axes, res, why = self._map_res(refit)
        path = self._map_path()
        xy = np.round(res["xy"], 4)
        names = res["names"]
        out = {"names": names, "x": xy[:, 0].tolist(), "y": xy[:, 1].tolist(),
               "explained": [float(v) for v in axes.explained], "loadings": axes.loadings(6), "method": "PCA",
               "fit_clips": axes.n_clips, "clips": len(names), "saved": path is not None,
               "refit": bool(why), "refit_reason": why, "seconds": time.time() - t0}
        if self.multi:
            out["sources"] = [self.index.source_of(n)[0] for n in names]
        return out

    def map_outliers(self, top=30):
        """ほかから離れたクリップ（外れ値の候補）。離れ具合（近い数本までの距離 ÷ 全体の中央値）の大きい順に、
        近いクリップと特に違う特徴を添える。離れ具合は軸と一緒にキャッシュする"""
        axes, res, _ = self._map_res()
        with self.lock:
            iso = res.get("isolation")
        if iso is None:
            iso = mm.isolation(res["X"])
            with self.lock:
                res["isolation"] = iso
        names = res["names"]
        order = np.argsort(-iso, kind="stable")[:max(0, int(top))]
        return {"results": [{"clip": names[i], "score": float(iso[i]), "reasons": mm.outlier_reasons(res["X"], i)}
                            for i in order],
                "isolation": np.round(iso, 3).tolist(), "k": mm.OUTLIER_K}

    def map_group(self, p):
        """分布マップで選んだクリップ群の要約（代表・特徴）と、群に近いクリップ（search が真のとき）。
        比べるのは 2 次元の点ではなく、平面に落とす前のそろえた要約"""
        res = self._map_res()[1]
        names, X = res["names"], res["X"]
        pos = {n: i for i, n in enumerate(names)}
        mem = sorted(set(pos[n] for n in p.get("names") or [] if n in pos))
        prof = mm.group_profile(X, mem)
        out = {"n": len(mem), "representative": names[prof["representative"]], "spread": prof["spread"],
               "traits": prof["traits"]}
        if p.get("search"):
            s = mm.group_scores(X, mem)
            s[mem] = np.inf
            allow = self._include_names(p)
            if allow is not None:
                keep = np.zeros(len(names), bool)
                keep[[pos[n] for n in allow if n in pos]] = True
                s[~keep] = np.inf
            order = [i for i in np.argsort(s, kind="stable")[:int(p.get("top", 30))] if np.isfinite(s[i])]
            # 骨格が同じか: 選んだ群が 1 つの骨格だけのときはそれと比べる。混ざっているときは比べる先が無いので None
            meta = self.index.clips
            sig = lambda n: (meta.get(n) or {}).get("signature")
            sigs = set(sig(names[i]) for i in mem)
            ref = next(iter(sigs)) if len(sigs) == 1 else None
            out["results"] = [{"clip": names[i], "score": float(s[i]),
                               "same_skeleton": (sig(names[i]) == ref) if ref else None} for i in order]
        return out

    @staticmethod
    def build_settings(index_dir, folder=None):
        """インデックスを作る画面の初期値: そのフォルダのインデックスの、元の FBX のフォルダ・使う骨・足した除外の骨。
        folder を渡すと、別のフォルダから作ったインデックスかどうかを other に入れる（{"source", "clips", "exists"} か None）"""
        index_dir = os.path.abspath(os.path.expanduser(index_dir or ""))
        out = {"index_dir": index_dir, "is_index": False, "source": None, "ignore": [], "include": [],
               "default_ignore": list(ms.DEFAULT_IGNORE), "other": None}
        if os.path.exists(os.path.join(index_dir, "index.json")):
            try:
                idx = ms.MotionIndex(index_dir)
            except (ValueError, OSError):
                return out
            out.update(is_index=True, source=wsp.source_folder(idx),
                       ignore=ms.parse_ignore(idx.build_settings.get("ignore")),
                       include=ms.parse_ignore(idx.build_settings.get("include")))
            other = ms.other_source(index_dir, os.path.abspath(os.path.expanduser(folder))) if folder else None
            if other:
                out["other"] = {"source": other[0], "clips": other[1], "exists": os.path.isdir(other[0])}
        return out

    def _bone_filter(self):
        """開いているインデックスの (使う骨, 足した除外の骨)（参考の FBX などを同じ骨で読むため。複数なら合わせたもの。
        使う骨を指定していないインデックスがあれば、使う骨はすべて）"""
        inc, ign, all_bones = [], [], False
        for e in self.ws.entries:
            if not e.get("enabled", True):
                continue
            i, g = ms.index_bones(e["path"])
            all_bones = all_bones or not i
            inc += [x for x in i if x not in inc]
            ign += [x for x in g if x not in ign]
        return ([] if all_bones else inc), ign

    # ---- 外部の FBX ------------------------------------------------------
    def load_external(self, path, take=0, reference=False):
        """インデックスの外の FBX を読む。reference: 参考の FBX（ドロップ・Ctrl+O）。前の参考の FBX は一覧から外す
        （探すたびに一覧に溜まらないように）"""
        path = os.path.abspath(os.path.expanduser(path))
        inc, ign = self._bone_filter()
        clip = ms.clip_from_fbx(path, take=take, ignore=ms.DEFAULT_IGNORE + tuple(ign), include=inc)
        base = EXTERNAL_PREFIX + os.path.basename(path) + ("" if not take else "::%s" % clip.meta.get("take"))
        clip.meta["take_index"] = take
        clip.meta["reference"] = bool(reference)
        with self.lock:
            if reference:
                self.clear_external(reference_only=True)
            # 同じ名前の別のファイル（A/attack.fbx と B/attack.fbx など）は「(2)」を付けて分ける。同じファイルは読み直す
            name, k = base, 1
            while name in self.external and (os.path.normcase(self.external[name].meta.get("file") or "")
                                             != os.path.normcase(path)
                                             or self.external[name].meta.get("take_index") != take):
                k += 1
                name = "%s (%d)" % (base, k)
            clip.name = name
            self.external[name] = clip
            self.motion_cache.pop(name, None)
            self.preview_cache.pop(name, None)
        return {"name": name}

    def clear_external(self, reference_only=False):
        """インデックスの外の FBX を一覧から外す（reference_only なら参考の FBX だけ）。戻り値: 外した数"""
        with self.lock:
            names = [n for n, c in self.external.items() if not reference_only or c.meta.get("reference")]
            for n in names:
                del self.external[n]
                self.motion_cache.pop(n, None)
                self.preview_cache.pop(n, None)
        return {"removed": len(names)}

    UPLOAD_LIMIT = 2 << 30                 # ドロップで受け取る FBX の大きさの上限（2GB）

    UPLOAD_KEEP_SEC = 24 * 3600            # ドロップした FBX の一時ファイルを残す時間

    @classmethod
    def save_upload(cls, name, stream, size):
        """ドロップした FBX を一時フォルダに書く。戻り値: 書いたパス
        中身ごとに別のフォルダ（kinedex_drop/<中身のハッシュ>/<名前>）に置き、同じ名前の別のファイルを上書きしない。
        古い一時ファイル（UPLOAD_KEEP_SEC より前のもの）は、ここで消す。"""
        base = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", os.path.basename(str(name))).strip(" .") or "drop.fbx"
        if not base.lower().endswith(".fbx"):
            raise ValueError("FBX ではありません: %s" % base)
        if size <= 0 or size > cls.UPLOAD_LIMIT:
            raise ValueError("ファイルの大きさが正しくありません")
        root = os.path.join(tempfile.gettempdir(), "kinedex_drop")
        os.makedirs(root, exist_ok=True)
        cls._clean_uploads(root)
        fd, tmp = tempfile.mkstemp(prefix=".recv_", dir=root)
        h = hashlib.sha1()
        try:
            left = size
            with os.fdopen(fd, "wb") as f:
                while left > 0:
                    chunk = stream.read(min(left, 1 << 20))
                    if not chunk:
                        raise ValueError("ファイルを最後まで受け取れませんでした")
                    f.write(chunk)
                    h.update(chunk)
                    left -= len(chunk)
            d = os.path.join(root, h.hexdigest()[:16])
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, base)
            os.replace(tmp, path)
            os.utime(d)                    # 使ったフォルダは消すまでの時間を延ばす
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return path

    @classmethod
    def _clean_uploads(cls, root):
        limit = time.time() - cls.UPLOAD_KEEP_SEC
        for n in os.listdir(root):
            p = os.path.join(root, n)
            try:
                if os.path.getmtime(p) < limit:
                    if os.path.isdir(p):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.remove(p)
            except OSError:
                pass

    # ---- 動き（再生用の骨の位置）------------------------------------------
    def _sample(self, clip):
        """クリップの元の FBX を読み、骨の位置をサンプリングする。戻り値: (sample_skeleton の結果, extract_clip の結果)"""
        m = clip.meta
        path = m.get("file")
        if not path or not os.path.exists(path):
            raise ValueError("元の FBX が見つかりません: %s" % path)
        scene = fbx_reader.load_fbx(path)
        take = m.get("take_index", m.get("take") or 0)
        sk = fbx_reader.sample_skeleton(scene, take, m.get("fps", ms.SAMPLE_FPS), prefix=m.get("prefix"))
        # 検索に使ったクリップと同じ骨で計算する（除外・使う骨が違うと、末端・ハブ・体格が検索と食い違う）
        ignore = ms.DEFAULT_IGNORE + tuple(ms.parse_ignore(m.get("ignore_extra")))
        return sk, ms.extract_clip(sk, clip.name, ignore, include=ms.parse_ignore(m.get("include")))

    def preview(self, name):
        """結果の一覧に出す小さなプレビュー（間引いた骨の位置）。インデックスに無ければ FBX から作る。"""
        pv = self.preview_cache.get(name)
        if pv is None and self.index is not None and name in self.index.clips:
            pv = self.index.preview(name)
        if pv is None:
            clip = self.get_clip(name)
            sk, sub = self._sample(clip)
            pv = ms.make_preview(ms.viewer_pose(sk, sub))
        with self.lock:
            self.preview_cache[name] = pv
            while len(self.preview_cache) > 2000:
                self.preview_cache.pop(next(iter(self.preview_cache)))
        clip = self.get_clip(name)
        fps = float(clip.meta.get("fps", ms.SAMPLE_FPS))
        return {"name": name, "times": [float(k) / fps for k in pv["keys"]], "joints": int(len(pv["parents"])),
                "parents": [int(x) for x in pv["parents"]], "kind": [int(x) for x in pv["kind"]],
                "tips": [int(x) for x in pv["tips"]], "positions": _b64(np.asarray(pv["P"]).reshape(len(pv["keys"]), -1)),
                "forward": _b64(pv["fwd"]), "duration": (clip.meta.get("frames", 1) - 1) / fps}

    def motion(self, name):
        if name in self.motion_cache:
            return self.motion_cache[name]
        clip = self.get_clip(name)
        m = clip.meta
        path = m.get("file")
        if not path or not os.path.exists(path):
            raise ValueError("元の FBX が見つかりません: %s" % path)
        sk, sub = self._sample(clip)
        pose = ms.viewer_pose(sk, sub)
        body = sub.body
        P, names, L = pose["P"], pose["names"], pose["L"]
        fwd = np.zeros((len(P), 3))
        fwd[:, [0, 2]] = pose["fwd"]
        parents, role, eff_of = pose["parents"], pose["role"], pose["effector_of"]
        jidx = {n: i for i, n in enumerate(names)}
        with self.lock:
            self.preview_cache[name] = ms.make_preview(pose)
        T = len(P)
        n = min(T, len(clip.F))
        out = {
            "name": clip.name, "file": path, "take": sk["take"], "fps": sk["fps"], "src_fps": sk["src_fps"],
            "frames": int(T), "src_frames": [float(x) for x in sk["src_frames"]],
            "joints": names, "parents": parents, "role": role.tolist(), "effector_of": eff_of.tolist(),
            "effectors": [{"name": e, "side": body.side[e], "lower": bool(sub.meta["lower"][i]),
                           "joint": jidx[e]} for i, e in enumerate(body.effectors)],
            "hub": jidx[body.hub], "L": L, "leg_chain": float(sub.meta.get("leg_chain") or L), "unit_scale": sk.get("unit_scale"),
            # 骨盤（脚の分かれる骨）と、骨盤から末端までの骨の道のり（×L）。違う骨格をつなぐときのブレンドに使う
            "pelvis": jidx[ms.pelvis_bone(body, sub.meta["lower"])], "reach": [float(x) for x in (sub.meta.get("reach") or [])],
            "positions": _b64(P.reshape(T, -1)),
            "forward": _b64(fwd[:, [0, 2]]),
            "contacts": _b64(sub.contacts[:n], np.uint8),
            "features": _b64(sub.F[:n]),
            "feature_names": ms.FEATURE_NAMES,
            "describe": body.describe(),
            "stats": qy.clip_stats(clip),
        }
        with self.lock:
            self.motion_cache[name] = out
            while len(self.motion_cache) > 64:
                self.motion_cache.pop(next(iter(self.motion_cache)))
        return out

    # ---- 検索 ------------------------------------------------------------
    @staticmethod
    def _same(v):
        return {"same": True, "other": False}.get(v)

    @staticmethod
    def _weights(groups):
        groups = {k: float(v) for k, v in (groups or {}).items() if float(v) != 1.0}
        return ms.default_weights(groups) if groups else None

    # ---- 数値の条件・タグで絞る --------------------------------------------
    def filter(self, p):
        idx = self._need_index()
        f = p.get("filter") or p
        t0 = time.time()
        names = self._body_names(p, self._source_names(p))
        res = qy.filter_clips(idx, f.get("conds") or {}, f.get("tags") or None, names=names, cache=self.stats_cache)
        return {"results": self._with_source(res), "seconds": time.time() - t0,
                "total": len(idx.clips) if names is None else len(names)}

    def _source_names(self, p):
        """検索する対象のインデックス（p["sources"]: ラベルのリスト）のクリップ名。指定が無ければ None = すべて"""
        src = set(s for s in (p.get("sources") or []) if s)
        if not src or not self.multi:
            return None
        names = [n for n in self.index.names() if self.index.source_of(n)[0] in src]
        if not names:
            raise ValueError("対象のインデックスにクリップがありません")
        return names

    def _body_names(self, p, names):
        """骨格の区分（p["body_type"]: humanlike・human・semi・other）で names を絞る。指定が無ければ names のまま"""
        want = bt.GROUPS.get(p.get("body_type") or "")
        if not want:
            return names
        types = self.body_types()
        clips = self.index.clips
        out = [n for n in (names if names is not None else self.index.names())
               if (types.get(clips[n].get("signature")) or {}).get("type", bt.SEMI) in want]
        if not out:
            raise ValueError("%sの骨格のクリップがありません" % bt.GROUP_LABELS[p["body_type"]])
        return out

    def _include_names(self, p):
        """検索の前に、対象のインデックス・骨格の区分と、数値の条件・タグでクリップを絞る（条件が無ければ None = すべて）"""
        f = p.get("filter") or {}
        names = self._body_names(p, self._source_names(p))
        if not (f.get("conds") or f.get("tags")):
            return names
        names = [r["clip"] for r in qy.filter_clips(self._need_index(), f.get("conds") or {}, f.get("tags") or None,
                                                     names=names, cache=self.stats_cache)]
        if not names:
            raise ValueError("絞り込みの条件に合うクリップがありません")
        return names

    @staticmethod
    def _patterns(names):
        """クリップ名 → fnmatch のパターン（[ ] * ? をそのままの文字として扱う）"""
        if names is None:
            return None
        return [re.sub(r"([\[\]*?])", r"[\1]", n) for n in names]

    def search_similar(self, p):
        idx = self._need_index()
        clip = self.get_clip(p["clip"])
        q = clip.slice_frames(p.get("start"), p.get("end"))
        t0 = time.time()
        with self.lock:
            res = ms.search_similar(idx, q, top=int(p.get("top", 20)), weights=self._weights(p.get("weights")),
                                    mirror=bool(p.get("mirror", True)), same_skeleton=self._same(p.get("skeleton")),
                                    exclude=p.get("exclude") or None,
                                    include=self._patterns(self._include_names(p)) or p.get("include") or None,
                                    per_clip=int(p.get("per_clip", 2)))
        return {"results": self._with_source(self._with_stats(res)), "seconds": time.time() - t0, "query_frames": len(q)}

    def search_poses(self, p):
        idx = self._need_index()
        clip = self.get_clip(p["clip"])
        frames = [float(f) for f in p["frames"]]
        if not frames:
            raise ValueError("ポーズのフレームを 1 つ以上ピン留めしてください")
        t0 = time.time()
        with self.lock:
            res = ms.search_poses(idx, ms.poses_from_clip(clip, frames), min_gap=float(p.get("min_gap", 0.0)),
                                  max_gap=float(p.get("max_gap", 2.0)), top=int(p.get("top", 20)),
                                  weights=self._weights(p.get("weights")), mirror=bool(p.get("mirror", True)),
                                  same_skeleton=self._same(p.get("skeleton")),
                                  velocity_weight=float(p.get("velocity_weight", 0.3)),
                                  include=self._patterns(self._include_names(p)))
        return {"results": self._with_source(self._with_stats(res)), "seconds": time.time() - t0}

    # ---- 人形 ------------------------------------------------------------
    @staticmethod
    def doll_template(key):
        if key not in qy.TEMPLATES:
            raise ValueError("不明なテンプレート: %s" % key)
        t = qy.template(key)
        t.update(qy.describe_skeleton(t["joints"], t["parents"], t["positions"]))
        return t

    @staticmethod
    def doll_describe(p):
        return qy.describe_skeleton(p["joints"], [int(x) for x in p["parents"]], p["positions"])

    def search_doll(self, p):
        idx = self._need_index()
        d = p["doll"]
        t0 = time.time()
        with self.lock:
            res = qy.search_doll_poses(idx, d["joints"], [int(x) for x in d["parents"]], d["rest"], p["poses"],
                                       min_gap=float(p.get("min_gap", 0.0)), max_gap=float(p.get("max_gap", 2.0)),
                                       top=int(p.get("top", 20)), weights=self._weights(p.get("weights")),
                                       mirror=bool(p.get("mirror", True)), same_skeleton=self._same(p.get("skeleton")),
                                       include=self._patterns(self._include_names(p)))
        return {"results": self._with_source(self._with_stats(res)), "seconds": time.time() - t0}

    def search_trajectory(self, p):
        idx = self._need_index()
        dur = p.get("duration") or [0.2, 2.0]
        if float(dur[0]) <= 0 or float(dur[1]) < float(dur[0]):
            raise ValueError("長さの範囲が正しくありません")
        t0 = time.time()
        with self.lock:
            res = qy.search_trajectory(idx, p["points"], part=p.get("part", "upper"), side=p.get("side", "any"),
                                       view=p.get("view", "front"), duration=(float(dur[0]), float(dur[1])),
                                       position=bool(p.get("position", True)), top=int(p.get("top", 20)),
                                       mirror=bool(p.get("mirror", True)), include=self._include_names(p))
        return {"results": self._with_source(self._with_stats(res)), "seconds": time.time() - t0}

    def search_transition(self, p):
        """接続候補: p["clip"] の後（direction=next）か前（prev）につながるクリップ。外部のクリップもクエリにできる。"""
        idx = self._need_index()
        qc = self.get_clip(p["clip"])
        clip = p["clip"] if p["clip"] in idx.clips else qc
        frame = p.get("frame")              # つなぐ点（元ファイルのフレーム番号）。無ければ端
        frame = None if frame is None else qc.frame_to_index(float(frame))
        w = {k: float(v) for k, v in (p.get("weights") or {}).items() if k in tr.PARTS}
        t0 = time.time()
        with self.lock:
            names = self._include_names(p)
            tags = (p.get("filter") or {}).get("tags") or []
            spans = self._tag_spans(idx, names, tags) if tags else None     # タグで絞ったら、入り口をタグの区間に限る
            res = tr.search_transitions(idx, clip, direction=p.get("direction", "next"), top=int(p.get("top", 20)),
                                        weights=w or None, same_skeleton=self._same(p.get("skeleton")),
                                        names=names, frame=frame, anywhere=bool(p.get("anywhere")),
                                        per_clip=int(p.get("per_clip", 1)), spans=spans,
                                        exclude_self=not p.get("include_self"))   # 同じアニメーションは出さない
        for r in res:          # ほかの検索の結果と同じ形（区間・スコア）も付ける（コレクション・似た動きへ渡すため）
            c = idx.get(r["clip"])
            fr, fps = c.src_frames, float(c.meta["fps"])
            a, b = (r["frame"], len(fr) - 1) if p.get("direction", "next") == "next" else (0, r["frame"])
            r.update(start=float(fr[a]), end=float(fr[b]), start_sec=a / fps, end_sec=b / fps, score=r["cost"])
        return {"results": self._with_source(self._with_stats(res)), "seconds": time.time() - t0,
                "parts": [{"key": k, "label": tr.PART_NAMES[k], "weight": tr.DEFAULT_WEIGHTS[k]} for k in tr.PARTS]}

    @staticmethod
    def _tag_spans(idx, names, tags, sources=("user", "auto")):
        """クリップごとに、tags のすべてが付いている区間 [(最初, 最後), ...]（元ファイルのフレーム。区間どうしの重なり）"""
        store = ms.tag_store(idx)
        out = {}
        for n in (names if names is not None else idx.names()):
            cur = None
            for tag in tags:
                sp = sorted((float(t["start"]), float(t["end"])) for src in sources
                            for t in store.data.get(src, {}).get(n, []) if t["tag"] == tag)
                if cur is None:
                    cur = sp
                else:
                    cur = [(max(a, c), min(b, d)) for a, b in cur for c, d in sp if max(a, c) <= min(b, d)]
            out[n] = cur or []
        return out

    # ---- タグ ------------------------------------------------------------
    @staticmethod
    def _visible(st, clip, lst):
        """却下した提案を隠す（suggest_tags を作り直しても、却下した区間と重なる同じタグは出さない）。"""
        rej = st.data.get("rejected", {}).get(clip, [])
        out = []
        for t in lst:
            if any(r["tag"] == t["tag"] and ms._overlap(r["start"], r["end"], t["start"], t["end"]) >
                   0.5 * max(t["end"] - t["start"], 1e-9) for r in rej):
                continue
            out.append(t)
        return out

    def known_tags(self):
        """共有するタグ名（ワークスペースの一覧・使っている名前・自動タグ・タグ案）"""
        names = self.ws.known_tags(self.index)
        for g in parse_tag_md(self.tags_md):
            names |= {t["tag"] for t in g["tags"]}
        return names

    def tags(self, clip):
        if clip.startswith(EXTERNAL_PREFIX):
            return {"user": [], "auto": [], "suggested": []}
        st = self.store()
        return {"user": st.data["user"].get(clip, []), "auto": st.data["auto"].get(clip, []),
                "suggested": self._visible(st, clip, st.data["suggested"].get(clip, []))}

    def tag_op(self, op, p):
        clip = p["clip"]
        if clip.startswith(EXTERNAL_PREFIX):
            raise ValueError("インデックスの外のクリップにはタグを付けられません")
        with self.lock, ms.TAG_LOCK:       # 裏の自動タグ・提案の保存と重ならないように
            st = self.store()
            added = None
            if op == "add":
                if clip not in self._need_index().clips:
                    raise ValueError("クリップがありません: %s" % clip)
                tag = str(p["tag"]).strip()
                if not tag:
                    raise ValueError("タグの名前が空です")
                # 全角・半角や大文字・小文字だけが違う名前は、すでにある名前にそろえる（インデックスごとに揺れないように）
                tag = added = wsp.canonical_tag(tag, self.known_tags())
                a, b = sorted((float(p["start"]), float(p["end"])))
                st.add(clip, a, b, tag)
                if tag not in self.ws.tag_names and tag not in ms.TAG_NAMES:
                    self.ws.tag_names.append(tag)
                    if self.ws.path:
                        self.ws.save()
            elif op == "remove":
                st.remove(clip, p["tag"], float(p["start"]) if p.get("start") is not None else None)
                st.data["user"] = {k: v for k, v in st.data["user"].items() if v}
            elif op == "accept":
                st.accept(clip, p["tag"], p.get("start"))
            elif op == "reject":
                sug = st.data["suggested"].get(clip, [])
                hit = [t for t in sug if t["tag"] == p["tag"] and abs(t["start"] - float(p["start"])) < 1e-6]
                st.data["suggested"][clip] = [t for t in sug if t not in hit]
                rej = st.data.setdefault("rejected", {}).setdefault(clip, [])
                for t in hit:
                    rej.append({"tag": t["tag"], "start": t["start"], "end": t["end"], "at": time.time()})
            elif op == "accept_auto":
                # 自動タグを人のタグとして写す（auto のほうは残る。付け直しても人のタグは消えない）
                a = next((t for t in st.data["auto"].get(clip, []) if t["tag"] == p["tag"]
                          and abs(t["start"] - float(p["start"])) < 1e-6), None)
                if a is None:
                    raise ValueError("自動タグが見つかりません")
                st.add(clip, a["start"], a["end"], a["tag"])
            else:
                raise ValueError("不明な操作: %s" % op)
            st.save()
        r = self.tags(clip)
        if added is not None:
            r["added"] = added
        return r

    def suggestions(self, tag=None):
        """まだ採用・却下していない提案の一覧（一致度の高い順）。一括の確認画面用"""
        idx = self._need_index()
        st = self.store()
        out = []
        for cn, lst in st.data.get("suggested", {}).items():
            if cn not in idx.clips:
                continue
            c = None
            for t in self._visible(st, cn, lst):
                if tag and t["tag"] != tag:
                    continue
                c = c or idx.get(cn)
                fps = float(c.meta.get("fps", ms.SAMPLE_FPS))
                r = dict(t, clip=cn, file=c.meta.get("file"), start_sec=c.frame_to_index(t["start"]) / fps,
                         end_sec=c.frame_to_index(t["end"]) / fps, same_skeleton=True)
                r["source"], r["local"] = self._source(cn)
                out.append(r)
        out.sort(key=lambda r: (-r.get("confidence", 0), r["clip"], r["start"]))
        counts = {}
        for cn, lst in st.data.get("suggested", {}).items():
            if cn in idx.clips:
                for t in self._visible(st, cn, lst):
                    counts[t["tag"]] = counts.get(t["tag"], 0) + 1
        return {"results": out, "counts": counts}

    def tags_bulk(self, ops):
        """提案をまとめて採用・却下する。ops: [{"op": "accept"|"reject", "clip", "tag", "start"}]"""
        with self.lock, ms.TAG_LOCK:
            st = self.store()
            n = 0
            for o in ops:
                clip, tag, start = o["clip"], o["tag"], float(o["start"])
                sug = st.data["suggested"].get(clip, [])
                hit = [t for t in sug if t["tag"] == tag and abs(t["start"] - start) < 1e-6]
                if not hit:
                    continue
                if o["op"] == "accept":
                    st.accept(clip, tag, start)
                elif o["op"] == "reject":
                    st.data["suggested"][clip] = [t for t in sug if t not in hit]
                    rej = st.data.setdefault("rejected", {}).setdefault(clip, [])
                    rej += [{"tag": t["tag"], "start": t["start"], "end": t["end"], "at": time.time()} for t in hit]
                else:
                    raise ValueError("不明な操作: %s" % o["op"])
                n += 1
            st.save()
        return {"done": n}

    def find_tag(self, tag):
        st = self.store()
        res = st.find(tag)
        res = [t for t in res if t.get("source") != "suggested" or self._visible(st, t["clip"], [t])]
        res = [t for t in res if t["clip"] in self.index.clips]
        if self.multi:
            for t in res:
                t["index"] = self.index.source_of(t["clip"])[0]
        return {"results": res}

    # ---- コレクション ----------------------------------------------------
    def collections(self):
        idx = self._need_index()
        st = wsp.collection_store(idx)
        cols = dict(st.collections)
        cols.setdefault(wsp.FAVORITES, [])
        out = []
        for name in [wsp.FAVORITES] + sorted(n for n in cols if n != wsp.FAVORITES):
            items = []
            for x in cols[name]:
                if x["clip"] not in idx.clips:
                    continue
                c = idx.get(x["clip"])
                fps = float(c.meta.get("fps", ms.SAMPLE_FPS))
                it = dict(x, file=c.meta.get("file"), start_sec=c.frame_to_index(x["start"]) / fps,
                          end_sec=c.frame_to_index(x["end"]) / fps, same_skeleton=True)
                it["source"], it["local"] = self._source(x["clip"])
                items.append(it)
            out.append({"name": name, "items": items})
        return {"collections": out}

    def collection_op(self, op, p):
        with self.lock, ms.TAG_LOCK:       # 裏のインデックス作成が、改名したクリップを付け替えるのと重ならないように
            st = wsp.collection_store(self._need_index())
            name = str(p.get("name") or wsp.FAVORITES).strip()
            if not name:
                raise ValueError("コレクションの名前が空です")
            if op in ("add", "remove") and str(p.get("clip", "")).startswith(EXTERNAL_PREFIX):
                raise ValueError("インデックスの外のクリップはコレクションに入れられません")
            if op == "add":
                if p["clip"] not in self.index.clips:
                    raise ValueError("クリップがありません: %s" % p["clip"])
                st.add(name, p["clip"], p["start"], p["end"])
            elif op == "remove":
                st.remove(name, p["clip"], p.get("start"))
            elif op == "create":
                st.create(name)
            elif op == "delete":
                st.delete(name)
            elif op == "rename":
                new = str(p.get("new") or "").strip()
                if not new:
                    raise ValueError("新しい名前が空です")
                st.rename(name, new)
            else:
                raise ValueError("不明な操作: %s" % op)
            st.save()
        return self.collections()

    # ---- フォルダの中を見る（パスの入力の手助け）---------------------------
    # ---- AI エージェント・スクリプト向けの軽い API（/api/agent/…。説明は docs/api.md）------------
    AGENT_TOP = 10

    @staticmethod
    def _round(v, n=4):
        return round(float(v), n) if isinstance(v, (float, np.floating)) else v

    def _agent_clip(self, c, types):
        """state() の 1 本 → エージェント向けの要約（骨格の細かい数は省き、区分とタグの名前だけ）"""
        bt_type = (types.get(c["signature"]) or {}).get("type", bt.SEMI) if c["signature"] else None
        out = {"name": c["name"], "file": c["file"], "take": c["take"], "start": c["start"], "end": c["end"],
               "fps": c["fps"], "duration": self._round(c["duration"], 3),
               "body_type": bt_type, "skeleton": c["signature"], "tags": sorted(set(c["user_tags"]) | set(c["auto_tags"]))}
        if c["external"]:
            out["external"] = True
        if c["source"]:
            out["index"] = c["source"]
        return out

    def agent_info(self):
        st = self.state()
        j = st["job"]
        used = sorted({t for c in st["clips"] for t in c["user_tags"] + c["auto_tags"]})
        return {"app": "kinedex", "version": VIEWER_VERSION, "pid": os.getpid(),
                "index_dir": st["index_dir"], "has_index": st["has_index"],
                "workspace": {"path": st["workspace"]["path"], "name": st["workspace"]["name"],
                              "indexes": [e.get("label") or e.get("path") for e in st["workspace"]["entries"] or []]}
                if st["workspace"]["multi"] else None,
                "clip_count": len(st["clips"]), "tags_in_use": used,
                "body_types": dict(bt.GROUP_LABELS),
                "transition_parts": {p["key"]: p["label"] for p in st["transition_parts"]},
                "stat_keys": {d["key"]: "%s（%s）" % (d["label"], d["unit"]) if d["unit"] else d["label"]
                              for d in st["stat_defs"]},
                "job": {k: j.get(k) for k in ("running", "kind", "progress", "error")}}

    def agent_clips(self, p):
        """クリップの一覧（名前の一部・タグ・骨格の区分で絞り、limit・offset で区切る）"""
        q = str(p.get("q") or "").lower()
        tag = str(p.get("tag") or "")
        want = bt.GROUPS.get(p.get("body_type") or "")
        if p.get("body_type") and not want:
            raise ValueError("body_type は %s のどれかです" % "・".join(bt.GROUPS))
        limit = max(1, min(int(p.get("limit", 50)), 1000))
        offset = max(0, int(p.get("offset", 0)))
        types = self.body_types()
        out = []
        for c in self.state()["clips"]:
            a = self._agent_clip(c, types)
            if q and q not in a["name"].lower():
                continue
            if tag and tag not in a["tags"]:
                continue
            if want and a["body_type"] not in want:
                continue
            out.append(a)
        return {"total": len(out), "offset": offset, "clips": out[offset:offset + limit]}

    def agent_clip(self, name):
        """1 本の詳細（タグの区間と、クリップ全体の数値）"""
        c = next((c for c in self.state()["clips"] if c["name"] == name), None)
        if c is None:
            raise KeyError(name)
        out = self._agent_clip(c, self.body_types())
        out["joints"] = c["joints"]
        tg = self.tags(name)
        out["tag_spans"] = [{"tag": t["tag"], "start": t["start"], "end": t["end"], "source": src}
                            for src in ("user", "auto") for t in tg[src]]
        out["suggested"] = [{"tag": t["tag"], "start": t["start"], "end": t["end"],
                             "confidence": self._round(t.get("confidence", 0), 3)} for t in tg["suggested"]]
        out["stats"] = {k: self._round(v, 3) for k, v in qy.clip_stats(self.get_clip(name)).items()}
        return out

    AGENT_KEEP = ("clip", "file", "take", "start", "end", "start_sec", "end_sec", "score", "mirrored", "same_skeleton",
                  "source", "local")
    AGENT_KEEP_TRANSITION = ("cost", "parts", "src_frame", "query_src_frame")

    def _agent_results(self, res, extra=(), stats=False):
        out = []
        for i, r in enumerate(res["results"]):
            a = {"rank": i + 1}
            for k in self.AGENT_KEEP + tuple(extra):
                if k in r and r[k] is not None:
                    v = r[k]
                    a[k] = {kk: self._round(vv) for kk, vv in v.items()} if isinstance(v, dict) else self._round(v)
            if "source" in a:                  # ワークスペースでは、どのインデックスの結果か
                a["index"] = a.pop("source")
            if stats and r.get("stats"):
                a["stats"] = {k: self._round(v, 3) for k, v in r["stats"].items()}
            out.append(a)
        return {"count": len(out), "seconds": round(res.get("seconds", 0.0), 3), "results": out}

    def agent_search(self, kind, p):
        p = dict(p)
        p.setdefault("top", self.AGENT_TOP)
        stats = bool(p.pop("stats", False))
        if kind == "similar":
            return self._agent_results(self.search_similar(p), stats=stats)
        if kind == "transition":
            if p.get("direction", "next") not in ("next", "prev"):
                raise ValueError("direction は next か prev です")
            r = self._agent_results(self.search_transition(p), self.AGENT_KEEP_TRANSITION, stats)
            for x in r["results"]:          # score は cost と同じなので重ねない
                x.pop("score", None)
            r["direction"] = p.get("direction", "next")
            return r
        if kind == "poses":
            return self._agent_results(self.search_poses(p), stats=stats)
        if kind == "trajectory":
            return self._agent_results(self.search_trajectory(p), ("effector",), stats)
        if kind == "filter":
            res = self.filter(p)
            top = int(p["top"])
            out = []
            for r in res["results"][:top]:
                a = {"clip": r["clip"], "tags": r.get("tags") or []}
                if r.get("source"):
                    a["index"] = r["source"]
                if r.get("stats"):
                    a["stats"] = {k: self._round(v, 3) for k, v in r["stats"].items()}
                out.append(a)
            return {"total": len(res["results"]), "count": len(out), "results": out}
        raise KeyError("agent/search/" + kind)

    # ---- 画面との連動（エージェントが画面の選択を読み、画面に開かせる・検索させる）-------------------
    UI_PAGE_ALIVE = 40.0       # この秒数のうちに命令を待ちに来たページを、開いているものとみなす
    UI_KEEP = 50

    def ui_report(self, p):
        """画面が今の選択（クリップ・フレーム・結果など）を知らせる"""
        page = str(p.get("page") or "")[:40]
        st = p.get("state")
        if not page or not isinstance(st, dict):
            raise ValueError("page と state が要ります")
        with self.ui_cond:
            self.ui_reports[page] = {"at": time.time(), "state": st}
            self.ui_pages[page] = time.time()
        return {"ok": True}

    # API で中身を変えたら、開いている画面に知らせて表示を合わせる（変えたのがその画面自身なら、画面は無視する）
    UI_CHANGES = {"open": "index", "workspace/add": "index", "workspace/remove": "index", "workspace/update": "index",
                  "workspace/save": "state", "body_type": "state", "load_fbx": "state", "external/clear": "state",
                  "build": "job", "tags/auto": "job", "tags/suggest": "job", "dupes": "job", "workspace/rebuild": "job",
                  "map/refit": "map"}

    @classmethod
    def ui_change_of(cls, route):
        if route in cls.UI_CHANGES:
            return cls.UI_CHANGES[route]
        if route.startswith("tags/"):
            return "tags"
        if route.startswith("collections/"):
            return "collections"
        return None

    def ui_notify(self, what, source=None):
        """画面に「what が変わった」と知らせる（画面が開いていなくても、命令の列に積むだけで失敗しない）"""
        with self.ui_cond:
            self.ui_seq += 1
            self.ui_cmds = (self.ui_cmds + [{"type": "refresh", "what": what, "from": source, "seq": self.ui_seq}])[-self.UI_KEEP:]
            self.ui_cond.notify_all()

    def ui_bye(self, p):
        """画面を閉じた（ページを離れた）"""
        page = str(p.get("page") or "")[:40]
        with self.ui_cond:
            self.ui_pages.pop(page, None)
            self.ui_reports.pop(page, None)
        return {"ok": True}

    def _live_pages(self):
        now = time.time()
        return [k for k, t in self.ui_pages.items() if now - t < self.UI_PAGE_ALIVE]

    def ui_poll(self, p):
        """画面が命令を待つ（ロングポーリング）。after より新しい命令が来るか、wait 秒たったら返す。
        待ちに来た時刻でページが開いているとみなす（閉じたページの待ちが残っても、生きているとは数えない）。
        after が負（開いた直後）か、サーバーの番号より大きい（サーバーが起動し直した）ときは、今の番号だけをすぐ返す"""
        page = str(p.get("page") or "")[:40]
        after = int(p.get("after", -1))
        wait = max(0.0, min(float(p.get("wait", 25)), 30.0))
        end = time.time() + wait
        with self.ui_cond:
            if page:
                self.ui_pages[page] = time.time()
            if after < 0 or after > self.ui_seq:
                return {"seq": self.ui_seq, "commands": []}
            while self.ui_seq <= after:
                left = end - time.time()
                if left <= 0:
                    break
                self.ui_cond.wait(left)
            return {"seq": self.ui_seq, "commands": [c for c in self.ui_cmds if c["seq"] > after]}

    def ui_send(self, cmd):
        with self.ui_cond:
            pages = len(self._live_pages())
            if not pages:
                raise ValueError("ビューアの画面が開いていません（画面を開いてから呼んでください）")
            self.ui_seq += 1
            cmd = dict(cmd, seq=self.ui_seq)
            self.ui_cmds = (self.ui_cmds + [cmd])[-self.UI_KEEP:]
            self.ui_cond.notify_all()
        return {"sent": True, "seq": cmd["seq"], "pages": pages}

    def agent_ui(self):
        """画面で今選んでいるもの（いちばん新しく知らせてきたページのもの）"""
        with self.ui_cond:
            live = self._live_pages()
            reps = [(r["at"], k, r["state"]) for k, r in self.ui_reports.items() if k in live]
        if not reps:
            return {"connected": False, "pages": 0}
        at, _, st = max(reps, key=lambda x: x[0])
        return dict(st, connected=True, pages=len(live), age_sec=round(time.time() - at, 1))

    def agent_ui_open(self, p):
        name = p["clip"]
        self.get_clip(name)                      # 無ければ KeyError（400）
        cmd = {"type": "open", "clip": name}
        for k in ("frame", "start", "end"):
            if p.get(k) is not None:
                cmd[k] = float(p[k])
        if ("start" in cmd) != ("end" in cmd):
            raise ValueError("start と end は両方指定してください")
        return self.ui_send(cmd)

    def agent_ui_search(self, kind, p):
        """検索して要約を返し、同じ検索を画面でも行って結果の一覧に出す"""
        if kind not in ("similar", "transition", "poses", "filter", "trajectory"):
            raise KeyError("agent/ui/search/" + kind)
        if not self._live_pages():
            raise ValueError("ビューアの画面が開いていません（画面を開いてから呼んでください）")
        p = dict(p)
        p.setdefault("top", self.AGENT_TOP)
        res = self.agent_search(kind, p)         # 引数の誤りは、画面に送る前にここで返す
        body = {k: v for k, v in p.items() if k != "stats"}
        res["ui"] = self.ui_send({"type": "search", "kind": kind, "params": body})
        return res

    def _ui_latest(self):
        """いちばん新しく知らせてきた画面の状態（無ければ {}）"""
        with self.ui_cond:
            live = self._live_pages()
            reps = [(r["at"], r["state"]) for k, r in self.ui_reports.items() if k in live]
        return max(reps, key=lambda x: x[0])[1] if reps else {}

    def agent_ui_chain(self, op, p):
        """つなぎの列: add（接続の結果を順位で足す）・next（列の続きを探す）・play（通して再生）・pop（最後を外す）・clear（消す）"""
        if op not in ("add", "next", "play", "pop", "clear"):
            raise KeyError("agent/ui/chain/" + op)
        if not self._live_pages():
            raise ValueError("ビューアの画面が開いていません（画面を開いてから呼んでください）")
        st = self._ui_latest()
        chain = st.get("chain") or []
        if op == "add":
            rank = int(p["rank"])
            q = st.get("query") or {}
            if q.get("mode") != "transition" or q.get("direction") != "next":
                raise ValueError("列に足せるのは、画面に出ている［後につなぐ］接続の結果だけです")
            row = next((r for r in st.get("results") or [] if r.get("rank") == rank), None)
            if row is None:
                raise ValueError("結果 %d がありません" % rank)
            if row.get("matched") is False:
                raise ValueError("結果 %d は末端が対応しない候補（並べるだけ）なので、列に足せません" % rank)
            return self.ui_send({"type": "chain_add", "rank": rank})
        if op != "clear" and not chain:
            raise ValueError("つなぎの列がありません（先に agent/ui/chain/add で足してください）")
        if op == "next":
            q = dict(p, clip=chain[-1]["clip"], direction="next")
            q.setdefault("top", self.AGENT_TOP)
            res = self.agent_search("transition", q)
            res["ui"] = self.ui_send({"type": "chain_next", "params": {k: v for k, v in q.items() if k != "stats"}})
            return res
        return self.ui_send({"type": "chain_" + op})

    # 画面の操作（op ごとに引数を確かめてから送る。画面側は app.js の uiControl）
    SPEEDS = (0.25, 0.5, 1.0, 2.0)
    BLENDS = (0.0, 0.1, 0.2, 0.4, 0.8)
    ANCHORS = ("planted", "feet", "hub")
    SORTS = ("", "skel", "duration", "distance", "direction", "speed_mean", "turn_abs")
    LIBRARY = ("all", "src", "skel", "body", "tag", "col")

    def agent_ui_control(self, op, p):
        p = dict(p)

        def need(cond, msg):
            if not cond:
                raise ValueError(msg)
        if op == "play":
            need(any(k in p for k in ("playing", "speed", "loop")), "playing・speed・loop のどれかを指定してください")
            if "speed" in p:
                need(float(p["speed"]) in self.SPEEDS, "speed は %s のどれかです" % "・".join("%g" % x for x in self.SPEEDS))
                p["speed"] = "%g" % float(p["speed"])
        elif op == "frame":
            need(sum(k in p for k in ("frame", "step", "to")) == 1, "frame・step・to のどれか 1 つを指定してください")
            need(p.get("to", "start") in ("start", "end"), "to は start か end です")
        elif op == "range":
            need(bool(p.get("clear")) or ("start" in p and "end" in p), "start と end か、clear: true を指定してください")
        elif op == "preview":
            need(p.get("anchor", "planted") in self.ANCHORS, "anchor は %s のどれかです" % "・".join(self.ANCHORS))
            if "blend" in p:
                need(float(p["blend"]) in self.BLENDS, "blend は %s のどれかです" % "・".join("%g" % x for x in self.BLENDS))
                p["blend"] = "%g" % float(p["blend"])
        elif op == "results":
            need("sort" in p or "tiles" in p, "sort か tiles を指定してください")
            need(p.get("sort") in self.SORTS + (None,), "sort は %s のどれかです（空 = 元の順）" % "・".join(self.SORTS[1:]))
        elif op == "history":
            need("step" in p or "pos" in p, "step か pos を指定してください")
        elif op == "saved":
            need(p.get("kind", "saved") in ("saved", "history"), "kind は saved か history です")
            need(int(p.get("n", 0)) >= 1, "n は 1 から数えます")
            p.setdefault("kind", "saved")
        elif op == "library":
            kind = p.get("kind")
            need(kind in self.LIBRARY + (None,), "kind は %s のどれかです" % "・".join(self.LIBRARY))
            if kind == "src":
                p["index"], p["kind"] = p.get("value") or "", None
            if kind == "body":
                need(p.get("value") in bt.GROUPS, "body の value は %s のどれかです" % "・".join(bt.GROUPS))
            if kind in ("skel", "tag", "col"):
                need(bool(p.get("value")), "value を指定してください")
        elif op == "map":
            need(p.get("select") is None or isinstance(p["select"], list), "select はクリップ名のリストです")
        elif op == "review":
            pass
        elif op == "reference":
            path = str(p.get("path") or "")
            need(os.path.isfile(path) and path.lower().endswith(".fbx"), "FBX が見つかりません: %s" % path)
        else:
            raise KeyError("agent/ui/" + op)
        return self.ui_send({"type": "control", "op": op, "params": p})

    def agent_ui_dupes(self, p):
        """重複の検出を裏で始め、終わったら画面に結果を出させる"""
        if not self._live_pages():
            raise ValueError("ビューアの画面が開いていません（画面を開いてから呼んでください）")
        job = self.run_dupes(p)
        r = self.ui_send({"type": "control", "op": "dupes", "params": {}})
        r["job"] = {k: job.get(k) for k in ("running", "kind")}
        return r

    def agent_ui_select(self, p):
        rank = int(p["rank"])
        if rank < 1:
            raise ValueError("rank は 1 から数えます")
        return self.ui_send({"type": "select", "rank": rank})

    @staticmethod
    def list_dir(path):
        path = os.path.abspath(os.path.expanduser(path or os.path.expanduser("~")))
        if not os.path.isdir(path):
            path = os.path.dirname(path)
        dirs, files, wss = [], [], []
        try:
            for e in sorted(os.scandir(path), key=lambda e: e.name.lower()):
                if e.name.startswith("."):
                    continue
                if e.is_dir():
                    dirs.append(e.name)
                elif e.name.lower().endswith(".fbx"):
                    files.append(e.name)
                elif e.name.lower().endswith(wsp.SUFFIX):
                    wss.append(e.name)
        except PermissionError:
            pass
        parent = os.path.dirname(path)
        drives = []
        if os.name == "nt":
            drives = ["%s:\\" % c for c in "CDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists("%s:\\" % c)]
        return {"path": path, "parent": parent if parent != path else None, "dirs": dirs, "files": files, "workspaces": wss,
                "is_index": os.path.exists(os.path.join(path, "index.json")), "drives": drives}


# =============================================================================
#  HTTP
# =============================================================================
class Handler(BaseHTTPRequestHandler):
    app = None
    server_version = "Kinedex/" + VIEWER_VERSION

    def log_message(self, fmt, *args):  # 1 リクエストごとのログは出さない
        pass

    def _send(self, code, body, ctype):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, "forbidden", "text/plain")
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path.startswith("/api/"):
            return self._api("GET", u.path[5:], q)
        rel = urllib.parse.unquote(u.path.lstrip("/")) or "index.html"
        full = os.path.realpath(os.path.join(WEB, rel))
        if not full.startswith(os.path.realpath(WEB) + os.sep) or not os.path.isfile(full):
            return self._send(404, "not found", "text/plain")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if full.endswith(".js"):
            ctype = "text/javascript"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            self._send(200, f.read(), ctype)

    def _origin_ok(self):
        """ほかのサイトのページから送られた POST は断る（Origin が付いていれば、このサーバーのものだけ）。
        同じ PC のほかのアプリ（別のポートのページ）からも受け付けない。スキーム・ホスト・ポートがすべて合うものだけ通す。
        Origin の無い POST は、ブラウザ以外（スクリプトやテスト）からのものとして通す。ブラウザはページからの POST に
        Origin を付けるので、ほかのページからは届かない（念のため Sec-Fetch-Site が別のサイトを示すものは断る）。
        同じ PC で動くプログラムはヘッダーを自由に作れるので、それを防ぐことはここでは目指さない。"""
        o = self.headers.get("Origin")
        if not o:
            return (self.headers.get("Sec-Fetch-Site") or "same-origin") in ("same-origin", "none")
        u = urllib.parse.urlparse(o)
        try:
            port = u.port or (443 if u.scheme == "https" else 80)
        except ValueError:
            return False
        return (u.scheme == "http" and (u.hostname or "") in ("127.0.0.1", "localhost")
                and port == self.server.server_address[1])

    def _discard(self, n, limit=64 << 20):
        """断る POST の本文を読み捨てる。読まずに閉じると、Windows では送っている側の接続が切られ、403 が届かない。
        大きすぎるものは読まずに接続を閉じる。"""
        if 0 < n <= limit:
            while n > 0:
                chunk = self.rfile.read(min(n, 1 << 20))
                if not chunk:
                    break
                n -= len(chunk)
        elif n > limit:
            self.close_connection = True

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not self._host_ok() or not self._origin_ok():
            self._discard(n)
            return self._send(403, "forbidden", "text/plain")
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/upload_fbx":       # 画面にドロップした FBX（中身をそのまま送ってくる）
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                path = self.app.save_upload(q.get("name") or "drop.fbx", self.rfile, n)
                return self._api("POST", "load_fbx", {"path": path, "reference": True})
            except (ValueError, OSError) as e:
                return self._json({"error": str(e)}, 400)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except ValueError:
            return self._json({"error": "JSON が読めません"}, 400)
        return self._api("POST", u.path[5:], body)

    def _api(self, method, route, p):
        a = self.app
        try:
            if route == "state":
                r = a.state()
            elif route == "job":
                r = a.job_state()
            elif route == "motion":
                r = a.motion(p["clip"])
            elif route == "preview":
                r = a.preview(p["clip"])
            elif route == "tags":
                r = a.tags(p["clip"])
            elif route == "find_tag":
                r = a.find_tag(p["tag"])
            elif route == "build/settings" and method == "GET":
                r = a.build_settings(p.get("index_dir"), p.get("folder"))
            elif route == "ls":
                r = a.list_dir(p.get("path"))
            elif route == "suggestions":
                r = a.suggestions(p.get("tag") or None)
            elif route == "dupes" and method == "GET":
                r = a.dupes()
            elif route == "map/outliers" and method == "GET":
                r = a.map_outliers(int(p.get("top", 30)))
            elif route == "map" and method == "GET":
                r = a.motion_map()
            elif route == "collections" and method == "GET":
                r = a.collections()
            elif route == "prefs" and method == "GET":
                r = a.get_pref(p.get("key"))
            elif route == "agent/info":
                r = a.agent_info()
            elif route == "agent/clips":
                r = a.agent_clips(p)
            elif route == "agent/clip":
                r = a.agent_clip(p["clip"])
            elif route == "agent/ui" and method == "GET":
                r = a.agent_ui()
            elif route == "ui/poll" and method == "GET":
                r = a.ui_poll(p)
            elif method != "POST":
                return self._json({"error": "不明な API: %s" % route}, 404)
            elif route == "open":
                if os.path.isfile(p["index_dir"]):
                    r = a.open_workspace(p["index_dir"])
                else:
                    a.open_index(p["index_dir"])
                    r = a.state()
            elif route == "prefs":
                r = a.set_pref(p["key"], p.get("value"))
            elif route == "body_type":
                r = a.set_body_type(p)
            elif route.startswith("collections/"):
                r = a.collection_op(route[12:], p)
            elif route == "workspace/add":
                r = a.ws_add(p["index_dir"])
            elif route == "workspace/remove":
                r = a.ws_remove(p["path"])
            elif route == "workspace/update":
                r = a.ws_update(p)
            elif route == "workspace/save":
                r = a.ws_save(p["path"])
            elif route == "workspace/rebuild":
                r = a.ws_rebuild(p["path"])
            elif route == "build":
                r = a.build(p["folder"], p["index_dir"], bool(p.get("force")), p.get("prefix"), p.get("ignore"), p.get("include"),
                            replace=p.get("replace") is True)
            elif route == "load_fbx":
                r = a.load_external(p["path"], int(p.get("take", 0)), bool(p.get("reference")))
            elif route == "external/clear":
                r = a.clear_external(bool(p.get("reference_only")))
            elif route == "ui/report":
                r = a.ui_report(p)
            elif route == "ui/bye":
                r = a.ui_bye(p)
            elif route == "agent/ui/open":
                r = a.agent_ui_open(p)
            elif route == "agent/ui/select":
                r = a.agent_ui_select(p)
            elif route == "agent/ui/dupes":
                r = a.agent_ui_dupes(p)
            elif route in ("agent/ui/play", "agent/ui/frame", "agent/ui/range", "agent/ui/preview", "agent/ui/results",
                           "agent/ui/history", "agent/ui/saved", "agent/ui/library", "agent/ui/map", "agent/ui/review",
                           "agent/ui/reference"):
                r = a.agent_ui_control(route[9:], p)
            elif route.startswith("agent/ui/chain/"):
                r = a.agent_ui_chain(route[15:], p)
            elif route.startswith("agent/ui/search/"):
                r = a.agent_ui_search(route[16:], p)
            elif route.startswith("agent/search/"):
                r = a.agent_search(route[13:], p)
            elif route == "search/similar":
                r = a.search_similar(p)
            elif route == "search/poses":
                r = a.search_poses(p)
            elif route == "search/doll":
                r = a.search_doll(p)
            elif route == "search/trajectory":
                r = a.search_trajectory(p)
            elif route == "search/transition":
                r = a.search_transition(p)
            elif route == "search/filter":
                r = a.filter(p)
            elif route == "doll/template":
                r = a.doll_template(p["key"])
            elif route == "doll/describe":
                r = a.doll_describe(p)
            elif route == "tags/auto":
                r = a.run_auto_tags()
            elif route == "tags/suggest":
                r = a.run_suggest(float(p.get("min_confidence", 0.7)))
            elif route == "dupes":
                r = a.run_dupes(p)
            elif route == "map/refit":
                r = a.motion_map(refit=True)
            elif route == "map/group":
                r = a.map_group(p)
            elif route == "tags/bulk":
                r = a.tags_bulk(p.get("ops") or [])
            elif route.startswith("tags/"):
                r = a.tag_op(route[5:], p)
            else:
                return self._json({"error": "不明な API: %s" % route}, 404)
            what = a.ui_change_of(route) if method == "POST" else None
            if what:
                a.ui_notify(what, (self.headers.get("X-Kinedex-Page") or "")[:40] or None)
            return self._json(r)
        except KeyError as e:
            return self._json({"error": "見つかりません: %s" % e}, 400)
        except (ValueError, fbx_reader.FbxError, RuntimeError, OSError) as e:
            return self._json({"error": str(e)}, 400)
        except Exception as e:  # 想定外は 500 で返し、ログに残す
            traceback.print_exc()
            return self._json({"error": "%s: %s" % (type(e).__name__, e)}, 500)


class LocalServer(ThreadingHTTPServer):
    """127.0.0.1 だけで待ち受けるサーバー。ポートはほかのアプリと共有しない。
    Windows では SO_REUSEADDR を付けると、ほかのアプリが使用中のポートにも割り込めてしまう
    （どちらにつながるかが不定になる）。代わりに SO_EXCLUSIVEADDRUSE で開き、使用中なら次のポートに進む。
    相手が SO_REUSEADDR で割り込んでくることも、これで防ぐ。"""
    daemon_threads = True
    if os.name == "nt":
        allow_reuse_address = False

        def server_bind(self):
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()


def make_server(index_dir=None, port=8765):
    app = App(index_dir)
    handler = type("BoundHandler", (Handler,), {"app": app})
    for p in [port] + list(range(port + 1, port + 20)) + [0]:
        try:
            httpd = LocalServer(("127.0.0.1", p), handler)
            break
        except OSError:
            continue
    httpd.app = app
    return httpd


def write_server_file(httpd, path=None):
    """起動中のサーバーの URL・ポート・pid を書き出す（ポートは使用中なら次の番号に移るため、外から探せるように）。
    終わるときに remove_server_file で消す。いくつも起動したときは、最後に起動したものが残る。"""
    path = path or SERVER_FILE
    port = httpd.server_address[1]
    info = {"app": "kinedex", "version": VIEWER_VERSION, "url": "http://127.0.0.1:%d/" % port,
            "api": "http://127.0.0.1:%d/api/" % port, "port": port, "pid": os.getpid(), "started_at": time.time()}
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(info, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    return info


def remove_server_file(path=None):
    """自分が書いたものだけ消す（あとから起動したほかのサーバーのものは残す）"""
    path = path or SERVER_FILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            if json.load(f).get("pid") != os.getpid():
                return
        os.remove(path)
    except (OSError, ValueError):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kinedex viewer", description="Kinedex のビューア（ブラウザで開く）")
    ap.add_argument("index", nargs="?", help="開くインデックスのフォルダかワークスペース（*.kinedex.json）。省略時は前回のもの")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを開かない")
    a = ap.parse_args(argv)
    httpd = make_server(a.index, a.port)
    url = "http://127.0.0.1:%d/" % httpd.server_address[1]
    print("Kinedex ビューア %s: %s （Ctrl+C で終了）" % (VIEWER_VERSION, url))
    if not a.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    write_server_file(httpd)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        remove_server_file()


if __name__ == "__main__":
    main()
