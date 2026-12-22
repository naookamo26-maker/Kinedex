# -*- coding: utf-8 -*-
"""ビューア（kinedex/viewer/server.py）の API のテスト。合成モーションでインデックスを作って、HTTP で呼ぶ。
    python -m unittest tests.test_viewer"""
import base64
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
from kinedex import motion_search as ms  # noqa: E402
from kinedex import query as qy  # noqa: E402
from kinedex.viewer import server  # noqa: E402
import synth  # noqa: E402


def make_data(root):
    d = os.path.join(root, "anims")
    for sub in ("heroA", "heroB", "quad"):
        os.makedirs(os.path.join(d, sub), exist_ok=True)
    for k in ("idle", "walk", "run", "jump", "punch"):
        synth.write_ascii_fbx(os.path.join(d, "heroA", k + ".fbx"), synth.biped_motion(k, synth.BIPED_A))
    for k in ("walk", "punch"):
        synth.write_ascii_fbx(os.path.join(d, "heroB", k + ".fbx"),
                              synth.biped_motion(k, synth.BIPED_B, yaw0=0.7, offset=(300, 0, -200)))
    synth.write_ascii_fbx(os.path.join(d, "quad", "walk.fbx"), synth.quad_motion("walk"))
    return d


class ViewerApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="kinedex_viewer_")
        server.SETTINGS_PATH = os.path.join(cls.tmp, "settings.json")
        cls.anims = make_data(cls.tmp)
        cls.index = os.path.join(cls.tmp, "index")
        ms.build_index(cls.anims, cls.index)
        cls.httpd = server.make_server(cls.index, 0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, route, body=None, host="127.0.0.1"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        hdr = {"Host": "%s:%d" % (host, self.port)}
        if body is None:
            c.request("GET", route, headers=hdr)
        else:
            hdr["Content-Type"] = "application/json"
            c.request("POST", route, json.dumps(body), hdr)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def api(self, route, body=None, ok=True):
        st, data = self.call("/api/" + route, body)
        js = json.loads(data.decode("utf-8"))
        if ok:
            self.assertEqual(st, 200, js)
        return js

    def wait_job(self):
        for _ in range(600):
            j = self.api("job")
            if not j["running"]:
                return j
            time.sleep(0.1)
        self.fail("裏の処理が終わりません")

    def test_static(self):
        st, data = self.call("/")
        self.assertEqual(st, 200)
        self.assertIn(b"Kinedex", data)
        self.assertEqual(self.call("/app.js")[0], 200)
        self.assertEqual(self.call("/vendor/three.module.min.js")[0], 200)
        self.assertEqual(self.call("/../server.py")[0], 404)
        self.assertEqual(self.call("/%2e%2e/server.py")[0], 404)
        # 別のホスト名からの呼び出し（DNS リバインディング）は断る
        self.assertEqual(self.call("/api/state", host="evil.example")[0], 403)

    def test_state(self):
        s = self.api("state")
        self.assertEqual(len([c for c in s["clips"] if not c["external"]]), 8)
        self.assertEqual(s["index_dir"], os.path.abspath(self.index))
        self.assertEqual(len(s["feature_names"]), ms.NF)
        self.assertTrue(s["tag_presets"], "docs/motion_tags.md のタグリストが読めていない")
        tags = {t["tag"]: t for g in s["tag_presets"] for t in g["tags"]}
        self.assertEqual(tags["jab"]["parent"], "punch")
        self.assertEqual(tags["seiken"]["label"], "正拳突き・ストレート")
        self.assertEqual(s["loop_tag_names"], ["ループ", "単発"])
        self.assertTrue(set(s["loop_tag_names"]) <= set(s["auto_tag_names"]))

    def test_body_types(self):
        s = self.api("state")
        bts = s["body_types"]
        self.assertEqual(s["body_type_labels"]["semi"], "準人型")
        sigs = {c["signature"] for c in s["clips"] if not c["external"]}
        self.assertEqual(set(bts), sigs)
        human = [sg for sg, b in bts.items() if b["type"] == "human"]
        self.assertTrue(human, bts)
        sig = human[0]
        try:
            s = self.api("body_type", {"signature": sig, "type": "other"})
            self.assertEqual(s["body_types"][sig]["type"], "other")
            self.assertEqual(s["body_types"][sig]["auto"], "human")
            self.assertTrue(os.path.exists(os.path.join(self.index, "body_types.json")))
        finally:
            s = self.api("body_type", {"signature": sig, "type": None})
        self.assertEqual(s["body_types"][sig]["type"], "human")
        self.assertIn("error", self.api("body_type", {"signature": sig, "type": "robot"}, ok=False))
        self.assertIn("error", self.api("body_type", {"signature": "nope", "type": "human"}, ok=False))

    def test_body_type_search(self):
        """検索・条件の一覧を骨格の区分で絞る。humanlike は人型と準人型をまとめて選ぶ"""
        s = self.api("state")
        sig = {c["name"]: c["signature"] for c in s["clips"]}
        semi = sig["heroB/walk.fbx"]
        try:
            self.api("body_type", {"signature": semi, "type": "semi"})
            names = lambda r: {x["clip"] for x in r["results"]}
            heroA = {n for n in sig if n.startswith("heroA/")}
            heroB = {n for n in sig if n.startswith("heroB/")}
            self.assertEqual(names(self.api("search/filter", {"filter": {}, "body_type": "human"})), heroA)
            self.assertEqual(names(self.api("search/filter", {"filter": {}, "body_type": "semi"})), heroB)
            self.assertEqual(names(self.api("search/filter", {"filter": {}, "body_type": "humanlike"})), heroA | heroB)
            self.assertEqual(names(self.api("search/filter", {"filter": {}, "body_type": "other"})), {"quad/walk.fbx"})
            self.assertEqual(len(self.api("search/filter", {"filter": {}, "body_type": ""})["results"]), 8)
            q = {"clip": "heroA/punch.fbx", "start": 20, "end": 60, "top": 20}
            self.assertTrue(names(self.api("search/similar", dict(q, body_type="semi"))) <= heroB)
            self.assertTrue(names(self.api("search/similar", dict(q, body_type="humanlike"))) <= heroA | heroB)
            r = self.api("search/transition", {"clip": "heroA/walk.fbx", "body_type": "other"})
            self.assertTrue(r["results"] and names(r) <= {"quad/walk.fbx"})
        finally:
            self.api("body_type", {"signature": semi, "type": None})

    def test_motion(self):
        m = self.api("motion?clip=heroA/walk.fbx")
        J, T = len(m["joints"]), m["frames"]
        P = np.frombuffer(base64.b64decode(m["positions"]), np.float32).reshape(T, J, 3)
        self.assertEqual(len(m["parents"]), J)
        self.assertEqual(len(m["src_frames"]), T)
        self.assertEqual(m["role"][m["hub"]], 2)
        # 体格 L でそろえ、床（Y=0）に立っている
        self.assertGreater(P[..., 1].min(), -0.1)
        self.assertLess(P[..., 1].min(), 0.2)
        self.assertTrue(1.0 < P[..., 1].max() < 4.0)
        C = np.frombuffer(base64.b64decode(m["contacts"]), np.uint8).reshape(-1, len(m["effectors"]))
        self.assertEqual(len(C), T)
        lower = [i for i, e in enumerate(m["effectors"]) if e["lower"]]
        self.assertEqual(len(lower), 2)
        self.assertTrue(C[:, lower].any())
        # Z が上のファイル（四足）も Y が上に直す
        q = self.api("motion?clip=quad/walk.fbx")
        Q = np.frombuffer(base64.b64decode(q["positions"]), np.float32).reshape(q["frames"], -1, 3)
        self.assertGreater(Q[..., 1].max(), 0.5)
        self.assertGreater(Q[..., 1].min(), -0.1)

    def test_search_similar(self):
        r = self.api("search/similar", {"clip": "heroA/punch.fbx", "start": 20, "end": 60, "top": 10})
        names = [x["clip"] for x in r["results"]]
        self.assertIn("heroB/punch.fbx", names[:4])
        st = r["results"][0]["stats"]                  # 並び替えのため、区間の数値が付く
        self.assertEqual(set(st), set(qy.STAT_KEYS))
        self.assertLess(abs(st["duration"] - (r["results"][0]["end_sec"] - r["results"][0]["start_sec"])), 0.1)
        r2 = self.api("search/similar", {"clip": "heroA/punch.fbx", "start": 20, "end": 60, "skeleton": "other",
                                         "weights": {"移動": 2.0}})
        self.assertTrue(all(not x["same_skeleton"] for x in r2["results"]))

    def test_search_transition(self):
        s = self.api("state")
        self.assertEqual([p["key"] for p in s["transition_parts"]], ["pose", "velocity", "root", "contact"])
        r = self.api("search/transition", {"clip": "heroA/walk.fbx", "top": 5})
        self.assertEqual(len(r["results"]), 5)
        x = r["results"][0]
        self.assertEqual(set(x["parts"]), {"pose", "velocity", "root", "contact"})
        self.assertAlmostEqual(sum(x["weighted"].values()), x["cost"], places=6)
        self.assertEqual(x["score"], x["cost"])
        costs = [y["cost"] for y in r["results"]]
        self.assertEqual(costs, sorted(costs))
        # 前につなぐ・違う骨格だけ・重みの変更・絞り込み
        r = self.api("search/transition", {"clip": "heroA/walk.fbx", "direction": "prev", "skeleton": "other",
                                           "weights": {"pose": 0, "velocity": 0, "root": 1, "contact": 0}})
        self.assertTrue(r["results"])
        self.assertTrue(all(not y["same_skeleton"] for y in r["results"]))
        self.assertTrue(all(y["weighted"]["pose"] == 0 for y in r["results"]))
        r = self.api("search/transition", {"clip": "heroA/walk.fbx", "filter": {"conds": {"duration": [100, None]}}},
                     ok=False)
        self.assertIn("error", r)
        err = self.api("search/transition", {"clip": "heroA/walk.fbx", "direction": "up"}, ok=False)
        self.assertIn("error", err)
        # 途中のフレームからつなぐ・候補の途中に入る。対応した末端の組・入り口のフレームを返す
        r = self.api("search/transition", {"clip": "heroA/walk.fbx", "frame": 30, "anywhere": True, "top": 10})
        x = r["results"][0]
        self.assertEqual(x["query_src_frame"], 30.0)
        self.assertTrue(x["matched"] and x["pairs"])
        self.assertFalse(any(y["self"] for y in r["results"]))      # 同じアニメーションは出さない
        r = self.api("search/transition", {"clip": "heroA/walk.fbx", "frame": 30, "anywhere": True, "top": 10,
                                           "include_self": True})
        mine = [y for y in r["results"] if y["self"]]
        self.assertTrue(mine and all(abs(y["frame"] - 30) >= 30 for y in mine))
        mo = self.api("motion?clip=heroA/walk.fbx")
        self.assertIn("leg_chain", mo)
        # 違う骨格をつなぐブレンド用: 骨盤の骨と、骨盤から末端までの道のり
        self.assertTrue(0 <= mo["pelvis"] < len(mo["joints"]))
        self.assertEqual(len(mo["reach"]), len(mo["effectors"]))
        # タグで絞ると、入り口をタグの区間に限る（区間の頭、候補の途中も入るなら区間の中）
        self.api("tags/add", {"clip": "heroA/punch.fbx", "tag": "kougeki", "start": 20, "end": 40})
        try:
            r = self.api("search/transition", {"clip": "heroA/walk.fbx", "filter": {"tags": ["kougeki"]}})
            self.assertEqual([y["clip"] for y in r["results"]], ["heroA/punch.fbx"])
            self.assertEqual(r["results"][0]["src_frame"], 20.0)
            r = self.api("search/transition", {"clip": "heroA/walk.fbx", "filter": {"tags": ["kougeki"]},
                                               "anywhere": True, "direction": "prev"})
            self.assertTrue(20.0 <= r["results"][0]["src_frame"] <= 40.0)
        finally:
            self.api("tags/remove", {"clip": "heroA/punch.fbx", "tag": "kougeki", "start": 20.0})

    def test_agent_api(self):
        """AI エージェント・スクリプト向けの軽い API（docs/api.md）"""
        info = self.api("agent/info")
        self.assertEqual(info["app"], "kinedex")
        self.assertTrue(info["has_index"])
        self.assertGreaterEqual(info["clip_count"], 8)
        self.assertIn("humanlike", info["body_types"])
        self.assertIn("pose", info["transition_parts"])
        self.assertIn("duration", info["stat_keys"])
        # 一覧: 名前の一部・骨格の区分で絞り、limit・offset で区切る
        cl = self.api("agent/clips?q=WALK")
        self.assertEqual(sorted(c["name"] for c in cl["clips"]), ["heroA/walk.fbx", "heroB/walk.fbx", "quad/walk.fbx"])
        self.assertEqual(set(cl["clips"][0]), {"name", "file", "take", "start", "end", "fps", "duration", "body_type", "skeleton", "tags"})
        hum = self.api("agent/clips?body_type=humanlike")["clips"]
        self.assertNotIn("quad/walk.fbx", [c["name"] for c in hum])
        page = self.api("agent/clips?limit=3&offset=2")
        self.assertEqual(len(page["clips"]), 3)
        self.assertEqual(page["offset"], 2)
        self.assertIn("error", self.api("agent/clips?body_type=robot", ok=False))
        # 1 本の詳細: タグの区間と数値
        self.api("tags/add", {"clip": "heroA/punch.fbx", "tag": "agent_t", "start": 10, "end": 30})
        try:
            c = self.api("agent/clip?clip=heroA/punch.fbx")
            self.assertIn({"tag": "agent_t", "start": 10.0, "end": 30.0, "source": "user"}, c["tag_spans"])
            self.assertIn("agent_t", c["tags"])
            self.assertEqual(set(c["stats"]), set(qy.STAT_KEYS))
            self.assertEqual(self.api("agent/clips?tag=agent_t")["total"], 1)
            self.assertIn("agent_t", self.api("agent/info")["tags_in_use"])
        finally:
            self.api("tags/remove", {"clip": "heroA/punch.fbx", "tag": "agent_t", "start": 10.0})
        self.assertEqual(self.call("/api/agent/clip?clip=nothing.fbx")[0], 400)
        # 似た動き: 既定は 10 件、要る項目だけ（数値は stats: true のときだけ）
        r = self.api("agent/search/similar", {"clip": "heroA/punch.fbx", "start": 20, "end": 60})
        self.assertLessEqual(r["count"], 10)
        x = r["results"][0]
        self.assertEqual(x["rank"], 1)
        self.assertIn("heroB/punch.fbx", [y["clip"] for y in r["results"][:4]])
        self.assertTrue({"clip", "file", "start", "end", "score"} <= set(x))
        self.assertNotIn("stats", x)
        self.assertNotIn("prefilter", x)
        r = self.api("agent/search/similar", {"clip": "heroA/punch.fbx", "top": 3, "stats": True})
        self.assertEqual(r["count"], 3)
        self.assertIn("stats", r["results"][0])
        # 接続候補: コストと内訳、つなぐフレーム
        r = self.api("agent/search/transition", {"clip": "heroA/walk.fbx", "direction": "prev", "top": 4})
        self.assertEqual(r["direction"], "prev")
        self.assertEqual(r["count"], 4)
        x = r["results"][0]
        self.assertTrue({"clip", "cost", "parts", "src_frame", "query_src_frame", "start", "end"} <= set(x))
        self.assertNotIn("pairs", x)
        self.assertNotIn("score", x)
        self.assertIn("error", self.api("agent/search/transition", {"clip": "heroA/walk.fbx", "direction": "up"}, ok=False))
        # 数値の条件・タグで絞る
        r = self.api("agent/search/filter", {"filter": {"conds": {"duration": [1, None]}}, "top": 2})
        self.assertEqual(r["count"], 2)
        self.assertGreaterEqual(r["total"], 8)
        self.assertIn("stats", r["results"][0])
        self.assertEqual(self.call("/api/agent/search/unknown", {})[0], 400)

    def test_server_file(self):
        """起動中のサーバーの URL・ポートをファイルに書き、自分のものだけ消す"""
        path = os.path.join(self.tmp, "server.json")
        info = server.write_server_file(self.httpd, path)
        with open(path, encoding="utf-8") as f:
            js = json.load(f)
        self.assertEqual(js["port"], self.port)
        self.assertEqual(js["api"], "http://127.0.0.1:%d/api/" % self.port)
        self.assertEqual(js["pid"], os.getpid())
        self.assertEqual(info, js)
        with open(path, "w", encoding="utf-8") as f:      # ほかのサーバーが書いたものは消さない
            json.dump(dict(js, pid=-1), f)
        server.remove_server_file(path)
        self.assertTrue(os.path.exists(path))
        server.write_server_file(self.httpd, path)
        server.remove_server_file(path)
        self.assertFalse(os.path.exists(path))

    def test_agent_ui(self):
        """画面との連動: 画面が知らせた選択をエージェントが読み、エージェントの命令を画面が受け取る"""
        self.assertEqual(self.api("agent/ui"), {"connected": False, "pages": 0})
        self.assertIn("error", self.api("agent/ui/open", {"clip": "heroA/walk.fbx"}, ok=False))   # 画面が無い
        page = "testpage"
        seq = self.api("ui/poll?page=%s&after=-1" % page)["seq"]           # 開いた直後は今の番号だけ
        st = {"view": "clip", "clip": "heroA/walk.fbx", "frame": 40, "results": [], "selected": None}
        self.api("ui/report", {"page": page, "state": st})
        u = self.api("agent/ui")
        self.assertTrue(u["connected"])
        self.assertEqual((u["clip"], u["frame"], u["pages"]), ("heroA/walk.fbx", 40, 1))
        self.assertIn("error", self.api("ui/report", {"page": page}, ok=False))

        def poll(after, out):
            out.append(self.api("ui/poll?page=%s&after=%d&wait=10" % (page, after)))

        # 待っている画面に、開く命令が届く
        got = []
        th = threading.Thread(target=poll, args=(seq, got))
        th.start()
        time.sleep(0.2)
        r = self.api("agent/ui/open", {"clip": "heroA/walk.fbx", "frame": 40})
        self.assertTrue(r["sent"])
        th.join(10)
        self.assertEqual(got[0]["commands"], [{"type": "open", "clip": "heroA/walk.fbx", "frame": 40.0, "seq": r["seq"]}])
        seq = got[0]["seq"]
        self.assertEqual(self.call("/api/agent/ui/open", {"clip": "nothing.fbx"})[0], 400)
        self.assertIn("error", self.api("agent/ui/open", {"clip": "heroA/walk.fbx", "start": 3}, ok=False))
        # 検索: 要約を返し、同じ引数を画面に送る（stats は画面には送らない）
        r = self.api("agent/ui/search/transition", {"clip": "heroA/walk.fbx", "frame": 40, "top": 3, "stats": True,
                                                    "filter": {"conds": {"speed_mean": [0.1, None]}}})
        self.assertTrue(r["results"] and r["ui"]["sent"])
        self.assertIn("stats", r["results"][0])
        got = self.api("ui/poll?page=%s&after=%d" % (page, seq))
        c = got["commands"][-1]
        self.assertEqual((c["type"], c["kind"]), ("search", "transition"))
        self.assertEqual(c["params"], {"clip": "heroA/walk.fbx", "frame": 40, "top": 3,
                                       "filter": {"conds": {"speed_mean": [0.1, None]}}})
        seq = got["seq"]
        self.assertIn("error", self.api("agent/ui/search/transition", {"clip": "heroA/walk.fbx", "direction": "up"}, ok=False))
        self.assertEqual(self.api("ui/poll?page=%s&after=%d&wait=0" % (page, seq))["commands"], [])   # 誤りは送らない
        self.assertEqual(self.call("/api/agent/ui/search/unknown", {})[0], 400)
        # 結果を選ぶ
        r = self.api("agent/ui/select", {"rank": 2})
        self.assertEqual(self.api("ui/poll?page=%s&after=%d" % (page, seq))["commands"][-1]["rank"], 2)
        self.assertIn("error", self.api("agent/ui/select", {"rank": 0}, ok=False))
        # サーバーが起動し直したとき（画面の番号のほうが大きい）は、今の番号だけをすぐ返す
        self.assertEqual(self.api("ui/poll?page=%s&after=9999" % page)["commands"], [])
        # つなぎの列: 画面が知らせた結果・列をもとに、足せるか・列があるかを確かめてから送る
        self.assertIn("error", self.api("agent/ui/chain/add", {"rank": 1}, ok=False))      # 接続の結果が出ていない
        self.assertIn("error", self.api("agent/ui/chain/play", {}, ok=False))              # 列が無い
        self.assertEqual(self.call("/api/agent/ui/chain/foo", {})[0], 400)
        st = {"query": {"mode": "transition", "direction": "next", "clip": "heroA/walk.fbx"},
              "results": [{"rank": 1, "clip": "heroA/run.fbx", "matched": True}, {"rank": 2, "clip": "quad/walk.fbx", "matched": False}]}
        self.api("ui/report", {"page": page, "state": st})
        self.assertIn("error", self.api("agent/ui/chain/add", {"rank": 2}, ok=False))      # 並べるだけの候補
        self.assertIn("error", self.api("agent/ui/chain/add", {"rank": 9}, ok=False))
        seq = self.api("ui/poll?page=%s&after=-1" % page)["seq"]
        self.assertTrue(self.api("agent/ui/chain/add", {"rank": 1})["sent"])
        st["chain"] = [{"clip": "heroA/walk.fbx", "start": 0, "end": 120}, {"clip": "heroA/run.fbx", "start": 0, "end": None}]
        self.api("ui/report", {"page": page, "state": st})
        r = self.api("agent/ui/chain/next", {"top": 3, "frame": 60})               # 列の最後（run）の 60 f から続きを探す
        self.assertTrue(r["results"])
        self.assertTrue(all(x["query_src_frame"] == 60 for x in r["results"]))
        for op in ("play", "pop", "clear"):
            self.api("agent/ui/chain/" + op, {})
        cmds = self.api("ui/poll?page=%s&after=%d" % (page, seq))["commands"]
        self.assertEqual([c["type"] for c in cmds], ["chain_add", "chain_next", "chain_play", "chain_pop", "chain_clear"])
        self.assertEqual(cmds[1]["params"], {"top": 3, "frame": 60, "clip": "heroA/run.fbx", "direction": "next"})
        # 画面を閉じると、つながっていない状態に戻る
        self.api("ui/bye", {"page": page})
        self.assertFalse(self.api("agent/ui")["connected"])

    def test_agent_ui_controls(self):
        """画面の操作（再生・結果の見せ方・ライブラリ・分布マップなど）と、API で変えたときの画面への知らせ"""
        page = "ctlpage"
        seq = self.api("ui/poll?page=%s&after=-1" % page)["seq"]
        ok = [("play", {"speed": 2, "playing": True}), ("frame", {"step": -1}), ("frame", {"to": "end"}),
              ("range", {"start": 10, "end": 30}), ("range", {"clear": True}), ("preview", {"anchor": "hub", "blend": 0.4}),
              ("results", {"sort": "duration", "desc": False}), ("results", {"tiles": True}), ("history", {"step": -1}),
              ("saved", {"kind": "history", "n": 1}), ("library", {"kind": "body", "value": "humanlike"}),
              ("library", {"kind": "src", "value": ""}), ("map", {"select": ["heroA/walk.fbx"], "similar": True}),
              ("review", {}), ("reference", {"path": os.path.join(self.anims, "heroA", "walk.fbx")})]
        for op, body in ok:
            self.assertTrue(self.api("agent/ui/" + op, body)["sent"], op)
        cmds = self.api("ui/poll?page=%s&after=%d" % (page, seq))["commands"]
        self.assertEqual([(c["type"], c["op"]) for c in cmds], [("control", op) for op, _ in ok])
        self.assertEqual(cmds[0]["params"], {"speed": "2", "playing": True})          # 画面の選択肢の値にそろえる
        self.assertEqual(cmds[11]["params"], {"kind": None, "value": "", "index": ""})  # インデックスで絞るのは index
        bad = [("play", {}), ("play", {"speed": 3}), ("frame", {}), ("frame", {"frame": 1, "step": 1}), ("frame", {"to": "mid"}),
               ("range", {"start": 1}), ("preview", {"anchor": "nose"}), ("preview", {"blend": 0.3}), ("results", {}),
               ("results", {"sort": "name"}), ("history", {}), ("saved", {"n": 0}), ("library", {"kind": "folder"}),
               ("library", {"kind": "tag"}), ("library", {"kind": "body", "value": "robot"}), ("map", {"select": "a"}),
               ("reference", {"path": os.path.join(self.tmp, "none.fbx")})]
        for op, body in bad:
            self.assertIn("error", self.api("agent/ui/" + op, body, ok=False), (op, body))
        # 軌跡の検索: 要約を返し、画面にも送る
        r = self.api("agent/ui/search/trajectory", {"points": [[0.3, 1.2, -0.3], [0.5, 1.5, -0.3], [0.3, 1.8, -0.3]],
                                                    "part": "upper", "side": "R", "top": 3})
        self.assertTrue(r["results"] and r["ui"]["sent"])
        self.assertIn("effector", r["results"][0])
        # 重複の検出: 裏で始め、画面に結果を出させる
        r = self.api("agent/ui/dupes", {})
        self.assertEqual(r["job"]["kind"], "重複の検出")
        self.assertIsNone(self.wait_job()["error"])
        self.httpd.app.dupe_result = None            # test_dupes は「まだ探していない」から始めるので戻す
        # API で中身を変えると、画面に知らせる（変えたのが画面自身なら、その番号を付ける）
        seq = self.api("ui/poll?page=%s&after=-1" % page)["seq"]
        self.api("tags/add", {"clip": "heroA/run.fbx", "tag": "notify_t", "start": 0, "end": 10})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        c.request("POST", "/api/collections/add", json.dumps({"clip": "heroA/run.fbx", "start": 0, "end": 10}),
                  {"Host": "127.0.0.1:%d" % self.port, "Content-Type": "application/json", "X-Kinedex-Page": page})
        self.assertEqual(c.getresponse().status, 200)
        c.close()
        self.api("search/similar", {"clip": "heroA/run.fbx", "top": 2})                 # 検索は中身を変えないので知らせない
        cmds = self.api("ui/poll?page=%s&after=%d" % (page, seq))["commands"]
        self.assertEqual([(x["type"], x["what"], x["from"]) for x in cmds], [("refresh", "tags", None), ("refresh", "collections", page)])
        self.api("tags/remove", {"clip": "heroA/run.fbx", "tag": "notify_t"})
        self.api("collections/remove", {"clip": "heroA/run.fbx", "start": 0})
        self.api("ui/bye", {"page": page})

    def test_search_poses(self):
        r = self.api("search/poses", {"clip": "heroA/jump.fbx", "frames": [10, 30], "top": 5})
        self.assertTrue(r["results"])
        self.assertEqual(len(r["results"][0]["pose_frames"]), 2)
        err = self.api("search/poses", {"clip": "heroA/jump.fbx", "frames": []}, ok=False)
        self.assertIn("error", err)

    def test_tags(self):
        c = "heroA/punch.fbx"
        t = self.api("tags/add", {"clip": c, "tag": "punch", "start": 40, "end": 20})
        self.assertEqual(t["user"][0]["start"], 20.0)       # 逆向きの範囲はそろえる
        self.api("tags/auto", {})
        self.assertIsNone(self.wait_job()["error"])
        self.assertTrue(self.api("tags?clip=heroA/walk.fbx")["auto"])
        self.api("tags/suggest", {"min_confidence": 0.3})
        self.assertIsNone(self.wait_job()["error"])
        sug = self.api("tags?clip=heroB/punch.fbx")["suggested"]
        self.assertTrue(sug, "heroB/punch に punch の提案が出ていない")
        s0 = sug[0]
        t = self.api("tags/reject", {"clip": "heroB/punch.fbx", "tag": s0["tag"], "start": s0["start"]})
        self.assertFalse([x for x in t["suggested"] if x["start"] == s0["start"]])
        # 提案を作り直しても、却下したものは出ない
        self.api("tags/suggest", {"min_confidence": 0.3})
        self.wait_job()
        again = self.api("tags?clip=heroB/punch.fbx")["suggested"]
        self.assertFalse([x for x in again if x["tag"] == s0["tag"] and abs(x["start"] - s0["start"]) < 1e-6])
        found = self.api("find_tag?tag=punch")["results"]
        self.assertEqual(found[0]["source"], "user")
        t = self.api("tags/remove", {"clip": c, "tag": "punch", "start": 20.0})
        self.assertFalse(t["user"])
        a = self.api("tags?clip=heroA/walk.fbx")["auto"][0]
        t = self.api("tags/accept_auto", {"clip": "heroA/walk.fbx", "tag": a["tag"], "start": a["start"]})
        self.assertEqual(t["user"][0]["tag"], a["tag"])

    def test_dupes(self):
        self.assertIsNone(self.api("dupes")["results"])         # まだ探していない
        self.api("dupes", {})
        self.assertIsNone(self.wait_job()["error"])
        r = self.api("dupes")
        self.assertEqual(r["total"], 8)
        pairs = {frozenset((x["q"]["clip"], x["clip"])): x for x in r["results"]}
        w = pairs.get(frozenset(("heroA/walk.fbx", "heroB/walk.fbx")))
        self.assertTrue(w, "同じ歩きを別の骨格に移したものが重複の候補に出ていない")
        self.assertFalse(w["same_skeleton"])
        self.assertGreater(w["end_sec"], 1.0)                  # 行はクリップ全体
        # 絞り込んだクリップの中だけで探す
        self.api("dupes", {"names": ["heroA/walk.fbx", "heroA/run.fbx"]})
        self.wait_job()
        r = self.api("dupes")
        self.assertEqual(r["total"], 2)
        self.assertFalse(r["results"])

    def test_prefs(self):
        v = {"history": [{"route": "search/similar", "body": {"clip": "x"}, "label": "x"}], "saved": []}
        self.api("prefs", {"key": "searches", "value": v})
        self.assertEqual(self.api("prefs?key=searches")["value"], v)
        self.api("prefs", {"key": "other", "value": 1}, ok=False)
        lay = {"left": {"w": 300, "collapsed": True}, "right": {"w": 280, "collapsed": False}, "timeline": {"h": 120, "collapsed": True}, "folded": {"dollBox": True}}
        self.api("prefs", {"key": "layout", "value": lay})
        self.assertEqual(self.api("prefs?key=layout")["value"], lay)

    def test_collections(self):
        c = self.api("collections/add", {"clip": "heroA/punch.fbx", "start": 10, "end": 30})
        fav = c["collections"][0]
        self.assertEqual(fav["name"], "お気に入り")
        self.assertEqual([(x["clip"], x["start"]) for x in fav["items"]], [("heroA/punch.fbx", 10.0)])
        self.api("collections/create", {"name": "蹴り候補"})
        self.api("collections/add", {"name": "蹴り候補", "clip": "heroB/walk.fbx", "start": 0, "end": 20})
        c = self.api("collections/rename", {"name": "蹴り候補", "new": "歩き"})
        self.assertEqual(sorted(x["name"] for x in c["collections"]), ["お気に入り", "歩き"])
        c = self.api("collections/remove", {"clip": "heroA/punch.fbx", "start": 10})
        self.assertFalse(c["collections"][0]["items"])
        c = self.api("collections/delete", {"name": "歩き"})
        self.assertEqual([x["name"] for x in c["collections"]], ["お気に入り"])
        self.api("collections/add", {"clip": "ext:nothing", "start": 0, "end": 1}, ok=False)

    def test_map(self):
        m = self.api("map")
        self.assertEqual(len(m["names"]), 8)
        self.assertEqual(len(m["x"]), 8)
        self.assertEqual(len(m["explained"]), 2)
        self.assertEqual(len(m["loadings"]), 2)
        self.assertTrue(m["saved"])
        self.assertTrue(os.path.exists(os.path.join(self.index, "map.json")), "軸をインデックスのフォルダに保存する")
        again = self.api("map")
        self.assertEqual(again["x"], m["x"])
        self.assertFalse(again["refit"])
        r = self.api("map/refit", {})
        self.assertTrue(r["refit"])
        self.assertEqual(r["refit_reason"], "user")
        self.assertEqual(r["fit_clips"], 8)
        # 選んだ群の要約と、群に近いクリップ
        g = self.api("map/group", {"names": ["heroA/walk.fbx", "heroB/walk.fbx", "ext:nothing"]})
        self.assertEqual(g["n"], 2, "マップに無い名前は数えない")
        self.assertIn(g["representative"], ["heroA/walk.fbx", "heroB/walk.fbx"])
        self.assertNotIn("results", g)
        g = self.api("map/group", {"names": ["heroA/walk.fbx", "heroB/walk.fbx"], "search": True, "top": 3})
        self.assertEqual(len(g["results"]), 3)
        self.assertNotIn("heroA/walk.fbx", [x["clip"] for x in g["results"]], "選んだクリップは結果に入れない")
        sc = [x["score"] for x in g["results"]]
        self.assertEqual(sc, sorted(sc))
        sigs = {c["name"]: c["signature"] for c in self.api("state")["clips"]}
        self.assertNotEqual(sigs["heroA/walk.fbx"], sigs["heroB/walk.fbx"])
        self.assertTrue(all(x["same_skeleton"] is None for x in g["results"]), "骨格の混ざった群は、骨格の一致を出さない")
        g = self.api("map/group", {"names": ["heroA/walk.fbx", "heroA/run.fbx"], "search": True, "top": 8})
        self.assertEqual([x["same_skeleton"] for x in g["results"]],
                         [sigs[x["clip"]] == sigs["heroA/walk.fbx"] for x in g["results"]], "1 つの骨格の群は、その骨格と比べる")
        self.assertIn(False, [x["same_skeleton"] for x in g["results"]])
        self.api("map/group", {"names": []}, ok=False)
        # 外れ値の候補
        o = self.api("map/outliers?top=3")
        self.assertEqual(len(o["results"]), 3)
        self.assertEqual(len(o["isolation"]), 8)
        sc = [x["score"] for x in o["results"]]
        self.assertEqual(sc, sorted(sc, reverse=True))
        self.assertTrue(all(x["reasons"] for x in o["results"]))
        self.assertEqual(len(m["loadings"][0]), 6)

    def test_map_outdated(self):
        """特徴量の版が変わって保存した軸が使えないときは、作り直したことを返す"""
        self.api("map")
        path = os.path.join(self.index, "map.json")
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        d["feature_version"] = -1
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f)
        self.api("open", {"index_dir": self.index})
        m = self.api("map")
        self.assertEqual(m["refit_reason"], "outdated")
        self.assertIsNone(self.api("map")["refit_reason"])

    def test_suggestions_bulk(self):
        self.api("tags/add", {"clip": "heroA/nothing.fbx", "tag": "walk", "start": 0, "end": 120}, ok=False)
        self.api("tags/add", {"clip": "heroA/walk.fbx", "tag": "walk", "start": 0, "end": 120})
        self.api("tags/suggest", {"min_confidence": 0.3})
        self.assertIsNone(self.wait_job()["error"])
        s = self.api("suggestions")
        self.assertTrue(s["results"])
        self.assertEqual(sum(s["counts"].values()), len(s["results"]))
        a, rest = s["results"][0], s["results"][1:]
        self.api("tags/bulk", {"ops": [{"op": "accept", "clip": a["clip"], "tag": a["tag"], "start": a["start"]}] +
                               [{"op": "reject", "clip": t["clip"], "tag": t["tag"], "start": t["start"]} for t in rest]})
        self.assertFalse(self.api("suggestions")["results"])
        self.assertIn(a["tag"], [t["tag"] for t in self.api("tags?" + urllib.parse.urlencode({"clip": a["clip"]}))["user"]])
        for c in ("heroA/walk.fbx", a["clip"]):
            self.api("tags/remove", {"clip": c, "tag": "walk"})

    def test_external_fbx(self):
        r = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "run.fbx")})
        self.assertTrue(r["name"].startswith(server.EXTERNAL_PREFIX))
        self.assertIn(r["name"], [c["name"] for c in self.api("state")["clips"]])
        res = self.api("search/similar", {"clip": r["name"], "top": 5})
        self.assertEqual(res["results"][0]["clip"], "heroA/run.fbx")
        err = self.api("tags/add", {"clip": r["name"], "tag": "x", "start": 0, "end": 10}, ok=False)
        self.assertIn("error", err)
        # 読み込んだ FBX（インデックスの外）につながる候補も探せる。途中のフレームから・候補の途中へも
        res = self.api("search/transition", {"clip": r["name"], "top": 5})
        self.assertTrue(res["results"])
        res = self.api("search/transition", {"clip": r["name"], "frame": 40, "anywhere": True, "top": 5})
        self.assertEqual(res["results"][0]["query_src_frame"], 40.0)

    def test_upload_fbx(self):
        """0.7.0: 画面にドロップした FBX を受け取り、参考にして似た動きを探せる"""
        with open(os.path.join(self.anims, "heroB", "punch.fbx"), "rb") as f:
            data = f.read()

        def post(name, body, origin=None):
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            hdr = {"Host": "127.0.0.1:%d" % self.port, "Content-Type": "application/octet-stream"}
            if origin:
                hdr["Origin"] = origin
            c.request("POST", "/api/upload_fbx?name=" + urllib.parse.quote(name), body, hdr)
            r = c.getresponse()
            out = (r.status, json.loads(r.read().decode("utf-8") or "{}") if r.status != 403 else None)
            c.close()
            return out

        st, r = post("参考 punch.fbx", data, origin="http://127.0.0.1:%d" % self.port)
        self.assertEqual(st, 200, r)
        self.assertTrue(r["name"].startswith(server.EXTERNAL_PREFIX))
        res = self.api("search/similar", {"clip": r["name"], "top": 5})
        self.assertIn(res["results"][0]["clip"], ("heroA/punch.fbx", "heroB/punch.fbx"))
        self.assertEqual(post("x.txt", b"abc")[0], 400)                        # FBX でないもの
        self.assertEqual(post("../../evil.fbx", data)[0], 200)                  # 名前のフォルダは捨てる
        self.assertFalse(os.path.exists(os.path.join(tempfile.gettempdir(), "..", "evil.fbx")))
        self.assertEqual(post("a.fbx", data, origin="https://evil.example")[0], 403)   # ほかのサイトから
        self.assertEqual(post("a.fbx", data, origin="http://127.0.0.1:%d" % (self.port + 1))[0], 403)  # 同じ PC のほかのアプリから
        self.assertEqual(post("a.fbx", data, origin="http://localhost:%d" % self.port)[0], 200)
        self.assertEqual(post("a.fbx", data, origin="https://127.0.0.1:%d" % self.port)[0], 403)  # スキームが違う

    def test_reference_replaces(self):
        """0.19.0: 参考の FBX（ドロップ・Ctrl+O）は、次の参考の FBX を読むと一覧から外れる（探すたびに溜まらない）。
        ［FBX を開く］で開いたものは残る。external/clear で外せる"""
        self.api("external/clear", {})
        ext = lambda: sorted(c["name"] for c in self.api("state")["clips"] if c["external"])
        opened = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "idle.fbx")})["name"]
        a = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "run.fbx"), "reference": True})["name"]
        self.assertEqual(ext(), sorted([opened, a]))
        b = self.api("load_fbx", {"path": os.path.join(self.anims, "heroB", "punch.fbx"), "reference": True})["name"]
        self.assertEqual(ext(), sorted([opened, b]))
        self.assertIn("error", self.api("motion?clip=" + urllib.parse.quote(a), ok=False))
        self.assertEqual(self.api("external/clear", {"reference_only": True})["removed"], 1)
        self.assertEqual(ext(), [opened])
        self.api("external/clear", {})
        self.assertEqual(ext(), [])

    def test_job_progress(self):
        """0.19.0: 裏の処理は進み具合（済んだ数・全体の数）を返す（画面のプログレスバー）"""
        j = self.api("tags/auto", {})
        self.assertIn("progress", j)
        j = self.wait_job()
        self.assertIsNone(j["error"])
        n = len([c for c in self.api("state")["clips"] if not c["external"]])
        self.assertEqual(j["progress"], [n, n])

    def test_external_same_name(self):
        """0.9.0: 別のフォルダの同じ名前の FBX（A/x.fbx と B/x.fbx）を開いても、互いに上書きしない"""
        a = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "walk.fbx")})
        b = self.api("load_fbx", {"path": os.path.join(self.anims, "heroB", "walk.fbx")})
        self.assertNotEqual(a["name"], b["name"])
        names = [c["name"] for c in self.api("state")["clips"]]
        self.assertIn(a["name"], names)
        self.assertIn(b["name"], names)
        again = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "walk.fbx")})
        self.assertEqual(again["name"], a["name"])                  # 同じファイルは読み直すだけ
        # ドロップした同じ名前の別のファイルも、別の一時ファイルになる
        paths = []
        for sub in ("heroA", "heroB"):
            with open(os.path.join(self.anims, sub, "punch.fbx"), "rb") as f:
                body = f.read()
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            c.request("POST", "/api/upload_fbx?name=punch.fbx", body,
                      {"Host": "127.0.0.1:%d" % self.port, "Content-Type": "application/octet-stream"})
            r = c.getresponse()
            self.assertEqual(r.status, 200)
            name = json.loads(r.read().decode("utf-8"))["name"]
            c.close()
            paths.append(self.httpd.app.external[name].meta["file"])
        self.assertNotEqual(paths[0], paths[1])
        for sub, p in zip(("heroA", "heroB"), paths):
            with open(os.path.join(self.anims, sub, "punch.fbx"), "rb") as f, open(p, "rb") as g:
                self.assertEqual(f.read(), g.read())

    def test_post_from_other_site_without_origin(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request("POST", "/api/prefs", json.dumps({"key": "x", "value": 1}),
                  {"Host": "127.0.0.1:%d" % self.port, "Content-Type": "text/plain", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(c.getresponse().status, 403)
        c.close()

    def test_ls_and_errors(self):
        ls = self.api("ls?path=" + self.tmp.replace("\\", "/"))
        self.assertIn("index", ls["dirs"])
        self.assertTrue(self.api("ls?path=" + self.index.replace("\\", "/"))["is_index"])
        self.assertIn("error", self.api("motion?clip=nothing.fbx", ok=False))
        self.assertIn("error", self.api("open", {"index_dir": self.tmp}, ok=False))


    def test_preview(self):
        """0.7.0: 結果の一覧に出す、間引いた骨の位置（インデックスに入れる）"""
        self.assertTrue(os.path.exists(os.path.join(self.index, "preview.npz")))
        idle, run = self.api("preview?clip=heroA/idle.fbx"), self.api("preview?clip=heroA/run.fbx")
        for pv in (idle, run):
            K, J = len(pv["times"]), pv["joints"]
            P = np.frombuffer(base64.b64decode(pv["positions"]), np.float32).reshape(K, J, 3)
            self.assertEqual(len(pv["parents"]), J)
            self.assertEqual(pv["kind"].count(4), 1)                      # ハブは 1 つ
            self.assertTrue(np.all(np.diff(pv["times"]) > 0))
            self.assertAlmostEqual(pv["times"][-1], pv["duration"], places=3)
            self.assertGreater(P[..., 1].max(), 0.5)
        self.assertGreater(len(run["times"]), len(idle["times"]))        # 速い動きほどキーが多く残る
        # キーのあいだを線形に補っても、元の位置との差は許す誤差に収まる
        m = self.api("motion?clip=heroA/run.fbx")
        full = np.frombuffer(base64.b64decode(m["positions"]), np.float32).reshape(m["frames"], -1, 3)
        keep = [j for j, r in enumerate(m["role"]) if r != 3]
        K = len(run["times"])
        P = np.frombuffer(base64.b64decode(run["positions"]), np.float32).reshape(K, -1, 3)
        t = np.arange(m["frames"]) / m["fps"]
        for j in range(P.shape[1]):
            for a in range(3):
                err = np.abs(np.interp(t, run["times"], P[:, j, a]) - full[:, keep[j], a]).max()
                self.assertLess(err, ms.PREVIEW_TOL * 1.5)
        # 外部の FBX も（FBX から作って）出せる
        r = self.api("load_fbx", {"path": os.path.join(self.anims, "heroA", "walk.fbx")})
        self.assertTrue(self.api("preview?clip=" + urllib.parse.quote(r["name"]))["times"])

    # ---- 0.2.0: 数値の条件・人形・軌跡 -------------------------------------
    def test_filter(self):
        r = self.api("search/filter", {"filter": {"conds": {"speed_mean": [1.0, None]}}})
        names = {x["clip"] for x in r["results"]}
        self.assertIn("heroA/run.fbx", names)
        self.assertNotIn("heroA/idle.fbx", names)
        self.assertEqual(r["total"], 8)
        r = self.api("search/filter", {"filter": {"conds": {"air_time": [0.2, None]}}})
        self.assertEqual({x["clip"] for x in r["results"]}, {"heroA/jump.fbx"})
        self.assertIn("error", self.api("search/filter", {"filter": {"conds": {"nothing": [0, 1]}}}, ok=False))
        # 絞り込みは、ほかの検索の対象も狭める
        r = self.api("search/similar", {"clip": "heroA/punch.fbx", "start": 20, "end": 60,
                                        "filter": {"conds": {"speed_mean": [1.0, None]}}})
        self.assertTrue(r["results"])
        self.assertTrue(all(x["clip"] in names for x in r["results"]))
        err = self.api("search/similar", {"clip": "heroA/punch.fbx", "filter": {"conds": {"duration": [100, None]}}},
                       ok=False)
        self.assertIn("error", err)

    def test_motion_stats(self):
        m = self.api("motion?clip=heroA/run.fbx")
        self.assertGreater(m["stats"]["speed_mean"], 2.0)          # 体格（脚の長さ）/秒。歩きは 1 前後
        self.assertEqual(set(m["stats"]), set(qy.STAT_KEYS))

    def test_templates(self):
        s = self.api("state")
        self.assertEqual({t["key"] for t in s["templates"]}, {"biped", "quadruped", "bird"})
        expect = {"biped": (5, 2), "quadruped": (6, 4), "bird": (6, 2)}     # 末端の数・脚の数
        for key, (n_eff, n_leg) in expect.items():
            t = self.api("doll/template", {"key": key})
            self.assertEqual(len(t["effectors"]), n_eff, key)
            P = np.array(t["positions"])
            hub_y = P[t["hub"], 1]
            legs = [e for e in t["effectors"] if P[e["joint"], 1] < 0.35 * hub_y]
            self.assertEqual(len(legs), n_leg, key)
            self.assertEqual({e["side"] for e in legs}, {"L", "R"}, key)

    def _doll_from_clip(self, clip, frame):
        m = self.api("motion?clip=" + clip)
        T, J = m["frames"], len(m["joints"])
        P = np.frombuffer(base64.b64decode(m["positions"]), np.float32).reshape(T, J, 3)
        i = m["src_frames"].index(float(frame))
        d = self.api("doll/describe", {"joints": m["joints"], "parents": m["parents"], "positions": P[i].tolist()})
        return m, P, d

    def test_doll_from_clip(self):
        m, P, d = self._doll_from_clip("heroA/jump.fbx", 10)
        self.assertEqual(d["hub"], m["hub"])                      # データの骨格と同じ判定になる
        self.assertEqual(len(d["effectors"]), len(m["effectors"]))
        # クリップのフレームをそのまま人形のポーズにすれば、そのクリップのその区間が一番に見つかる
        i1, i2 = m["src_frames"].index(10.0), m["src_frames"].index(30.0)
        r = self.api("search/doll", {"doll": {"joints": m["joints"], "parents": m["parents"], "rest": P[0].tolist()},
                                     "poses": [P[i1].tolist(), P[i2].tolist()], "top": 5})
        best = r["results"][0]
        self.assertEqual(best["clip"], "heroA/jump.fbx")
        self.assertTrue(best["same_skeleton"])
        self.assertLess(abs(best["pose_frames"][0] - 10), 3)
        self.assertLess(abs(best["pose_frames"][1] - 30), 3)

    def test_doll_template_finds_other_skeletons(self):
        t = self.api("doll/template", {"key": "biped"})
        P = np.array(t["positions"])
        r = self.api("search/doll", {"doll": {"joints": t["joints"], "parents": t["parents"], "rest": P.tolist()},
                                     "poses": [P.tolist()], "top": 30, "max_gap": 1.0})
        self.assertTrue(r["results"])
        self.assertFalse(any(x["same_skeleton"] for x in r["results"]))   # テンプレートはデータと骨格が違う

    def test_trajectory(self):
        idx = ms.MotionIndex(self.index)
        c = idx.get("heroA/punch.fbx")
        e = next(n for n, s, lo in zip(c.meta["effectors"], c.meta["sides"], c.meta["lower"]) if s == "R" and not lo)
        tr = qy.trajectory_of(c, e, 20, 50)
        r = self.api("search/trajectory", {"points": tr.tolist(), "part": "upper", "side": "R", "view": "front",
                                           "duration": [0.5, 1.5], "top": 10})
        top = r["results"][:3]
        self.assertIn("heroA/punch.fbx", [x["clip"] for x in top])
        self.assertTrue(all(x["effector"] for x in r["results"]))
        # 左手を指定しても、右手の動きは左右反転で見つかる
        r2 = self.api("search/trajectory", {"points": (tr * [1, 1, -1]).tolist(), "part": "upper", "side": "L",
                                            "view": "front", "duration": [0.5, 1.5], "top": 10})
        hit = [x for x in r2["results"] if x["clip"] == "heroA/punch.fbx"]
        self.assertTrue(hit and hit[0]["mirrored"])
        self.assertIn("error", self.api("search/trajectory", {"points": [[0, 0, 0]]}, ok=False))


if __name__ == "__main__":
    unittest.main()


class WorkspaceApiTest(unittest.TestCase):
    """0.6.0: 複数のインデックスをまとめて検索する（ワークスペース）"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="kinedex_ws_")
        server.SETTINGS_PATH = os.path.join(cls.tmp, "settings.json")
        anims = make_data(cls.tmp)
        cls.idx = {}
        for k, sub in (("A", "heroA"), ("B", "heroB"), ("C", "quad")):
            cls.idx[k] = os.path.join(cls.tmp, "char" + k, "_motion_index")
            ms.build_index(os.path.join(anims, sub), cls.idx[k])
        # C は古い版の特徴量で作ったことにする
        p = os.path.join(cls.idx["C"], "index.json")
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
        for m in data["clips"].values():
            m["feature_version"] = ms.FEATURE_VERSION - 1
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f)
        cls.httpd = server.make_server(cls.idx["A"], 0)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    call = ViewerApiTest.call
    api = ViewerApiTest.api
    wait_job = ViewerApiTest.wait_job

    def test_workspace(self):
        s = self.api("open", {"index_dir": self.idx["A"]})
        self.assertFalse(s["workspace"]["multi"])
        self.assertIn("punch.fbx", [c["name"] for c in s["clips"]])
        # 足すと、クリップ名は「ラベル/元の名前」になる（ラベルは _motion_index の上のフォルダ名）
        s = self.api("workspace/add", {"index_dir": self.idx["B"]})
        self.assertTrue(s["workspace"]["multi"])
        self.assertIsNone(s["index_dir"])
        self.assertTrue(s["has_index"])
        names = {c["name"]: c for c in s["clips"]}
        self.assertIn("charA/punch.fbx", names)
        # 分布マップ: 保存していないワークスペースでは、軸はメモリにだけ持つ
        m = self.api("map")
        self.assertEqual(sorted(m["names"]), sorted(n for n in names if not names[n]["external"]))
        self.assertFalse(m["saved"])
        self.assertEqual(set(m["sources"]), {"charA", "charB"})
        self.assertEqual(names["charB/walk.fbx"]["source"], "charB")
        self.assertEqual(names["charB/walk.fbx"]["local"], "walk.fbx")

        # 横断して検索し、由来を返す。対象のインデックスで絞れる
        r = self.api("search/similar", {"clip": "charA/punch.fbx", "start": 20, "end": 60, "top": 10})
        top = [x["clip"] for x in r["results"]]
        self.assertIn("charB/punch.fbx", top[:3])
        hit = next(x for x in r["results"] if x["clip"] == "charB/punch.fbx")
        self.assertEqual((hit["source"], hit["local"]), ("charB", "punch.fbx"))
        r = self.api("search/similar", {"clip": "charA/punch.fbx", "start": 20, "end": 60, "sources": ["charB"]})
        self.assertTrue(r["results"])
        r = self.api("search/transition", {"clip": "charA/walk.fbx", "top": 50})
        self.assertEqual({x["source"] for x in r["results"]}, {"charA", "charB"})
        r = self.api("search/transition", {"clip": "charA/walk.fbx", "sources": ["charB"]})
        self.assertEqual({x["source"] for x in r["results"]}, {"charB"})
        self.assertTrue(all(x["source"] == "charB" for x in r["results"]))
        # エージェント向けの API でも、どのインデックスのものかを返す
        info = self.api("agent/info")
        self.assertEqual(info["workspace"]["indexes"], ["charA", "charB"])
        cl = self.api("agent/clips?q=charB/")["clips"]
        self.assertTrue(cl and all(c["index"] == "charB" for c in cl))
        r = self.api("agent/search/transition", {"clip": "charA/walk.fbx", "sources": ["charB"]})
        self.assertTrue(r["results"] and all(x["index"] == "charB" and x["local"] for x in r["results"]))
        r = self.api("search/poses", {"clip": "charA/jump.fbx", "frames": [10, 30], "top": 5, "sources": ["charA"]})
        self.assertTrue(all(x["source"] == "charA" for x in r["results"]))
        r = self.api("search/filter", {"filter": {"conds": {"speed_mean": [0.3, None]}}, "sources": ["charB"]})
        self.assertEqual(r["total"], 2)
        self.assertTrue(r["results"] and all(x["source"] == "charB" for x in r["results"]))
        r = self.api("search/trajectory", {"points": [[0.3, 1.2, -0.3], [0.5, 1.5, -0.3], [0.3, 1.8, -0.3]],
                                           "part": "upper", "side": "R", "top": 5})
        self.assertTrue(all("source" in x for x in r["results"]))

        # タグは元のインデックスの tags.json に書き、名前の揺れはそろえる
        t = self.api("tags/add", {"clip": "charB/punch.fbx", "tag": "PoseA", "start": 20, "end": 40})
        self.assertEqual(t["added"], "PoseA")
        t = self.api("tags/add", {"clip": "charA/punch.fbx", "tag": "ｐｏｓｅａ ", "start": 20, "end": 40})
        self.assertEqual(t["added"], "PoseA")
        with open(os.path.join(self.idx["A"], "tags.json"), "r", encoding="utf-8") as f:
            self.assertEqual(json.load(f)["user"]["punch.fbx"][0]["tag"], "PoseA")
        found = self.api("find_tag?tag=PoseA")["results"]
        self.assertEqual({x["index"] for x in found}, {"charA", "charB"})
        r = self.api("search/filter", {"filter": {"tags": ["PoseA"]}})
        self.assertEqual({x["clip"] for x in r["results"]}, {"charA/punch.fbx", "charB/punch.fbx"})
        self.api("tags/suggest", {"min_confidence": 0.3})
        self.assertIsNone(self.wait_job()["error"])

        # 特徴量の版が古いインデックスは混ぜず、作り直せる
        s = self.api("workspace/add", {"index_dir": self.idx["C"]})
        c = next(e for e in s["workspace"]["entries"] if e["label"] == "charC")
        self.assertEqual(c["stale"], c["clips"])
        self.assertFalse([x for x in s["clips"] if x["source"] == "charC"])
        self.assertEqual(os.path.normcase(c["source"]), os.path.normcase(os.path.join(self.tmp, "anims", "quad")))
        self.api("search/similar", {"clip": "charA/walk.fbx", "top": 5})
        self.api("workspace/rebuild", {"path": self.idx["C"]})
        self.assertIsNone(self.wait_job()["error"])
        s = self.api("state")
        c = next(e for e in s["workspace"]["entries"] if e["label"] == "charC")
        self.assertEqual(c["stale"], 0)
        self.assertIn("charC/walk.fbx", [x["name"] for x in s["clips"]])

        # ラベルを変える・外す
        s = self.api("workspace/update", {"path": self.idx["C"], "label": "四足/犬"})
        self.assertIn("四足_犬/walk.fbx", [x["name"] for x in s["clips"]])
        s = self.api("workspace/update", {"path": self.idx["C"], "enabled": False})
        self.assertFalse([x for x in s["clips"] if x["source"] == "四足_犬"])

        # 保存して開き直す（パスはファイルからの相対で、共有するタグ名も残る）
        path = self.api("workspace/save", {"path": os.path.join(self.tmp, "project")})["workspace"]["path"]
        self.assertTrue(path.endswith(".kinedex.json"))
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["indexes"][0]["path"], "charA/_motion_index")
        self.assertIn("PoseA", data["tag_names"])
        self.assertIn("project.kinedex.json", self.api("ls?path=" + self.tmp.replace("\\", "/"))["workspaces"])
        # 保存したワークスペースでは、分布マップの軸をその横に保存する（点の位置は保存の前と同じ）
        m2 = self.api("map")
        self.assertTrue(m2["saved"])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "project.kinedex.map.json")))
        self.assertNotIn("project.kinedex.map.json", self.api("ls?path=" + self.tmp.replace("\\", "/"))["workspaces"])
        self.api("open", {"index_dir": self.idx["B"]})
        s = self.api("open", {"index_dir": path})
        self.assertEqual(s["workspace"]["name"], "project")
        self.assertEqual(len(s["workspace"]["entries"]), 3)
        self.assertIn("PoseA", s["tag_names"])
        # 次に起動したときも、前回のワークスペースを開く
        app = server.App()
        self.assertEqual(app.ws.path, path)
        self.assertTrue(app.multi)
        # 1 つだけ使うときは、クリップ名に頭を付けない
        s = self.api("workspace/update", {"path": self.idx["B"], "enabled": False})
        self.assertFalse(s["workspace"]["multi"])
        self.assertIn("punch.fbx", [x["name"] for x in s["clips"]])
        s = self.api("workspace/remove", {"path": self.idx["B"]})
        self.assertEqual(len(s["workspace"]["entries"]), 2)
        self.assertIn("error", self.api("workspace/add", {"index_dir": self.tmp}, ok=False))


class PortTest(unittest.TestCase):
    """0.8.2: ほかのアプリ（ローカルサーバー）と同時に起動しても、ポートを取り合わない"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="kinedex_port_")
        server.SETTINGS_PATH = os.path.join(self.tmp, "settings.json")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_port_in_use(self):
        import socket
        other = socket.socket()                        # ほかのアプリ（SO_REUSEADDR で開く Python のサーバーと同じ）
        other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        other.bind(("127.0.0.1", 0))
        other.listen(1)
        busy = other.getsockname()[1]
        servers = []
        try:
            a = server.make_server(None, busy)
            servers.append(a)
            self.assertNotEqual(a.server_address[1], busy, "使用中のポートに割り込んだ")
            b = server.make_server(None, a.server_address[1])   # Kinedex を 2 つ起動しても別のポートになる
            servers.append(b)
            self.assertNotIn(b.server_address[1], (busy, a.server_address[1]))
            # 後から来た SO_REUSEADDR のソケットも、Kinedex のポートには割り込めない
            late = socket.socket()
            late.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with self.assertRaises(OSError):
                late.bind(("127.0.0.1", a.server_address[1]))
                late.listen(1)
            late.close()
        finally:
            other.close()
            for s in servers:
                s.server_close()


class TagRaceTest(unittest.TestCase):
    """0.9.0: 裏で提案を作っている間に画面でタグを付けても、提案の保存で消えない"""

    def test_edit_during_suggest(self):
        tmp = tempfile.mkdtemp(prefix="kinedex_tagrace_")
        httpd = None
        try:
            server.SETTINGS_PATH = os.path.join(tmp, "settings.json")
            anims = make_data(tmp)
            index = os.path.join(tmp, "index")
            ms.build_index(anims, index, workers=1)
            st = ms.TagStore(index)
            st.add("heroA/walk.fbx", 0, 60, "歩く")
            st.save()
            httpd = server.make_server(index, 0)
            app = httpd.app
            started, go = threading.Event(), threading.Event()
            orig = ms.search_similar

            def slow_search(*a, **k):          # 提案の計算の途中で止めて、その間に画面でタグを付ける
                started.set()
                go.wait(30)
                return orig(*a, **k)

            ms.search_similar = slow_search
            try:
                app.run_suggest(0.5)
                self.assertTrue(started.wait(30))
                app.tag_op("add", {"clip": "heroA/run.fbx", "tag": "走る", "start": 0, "end": 30})
                go.set()
                for _ in range(600):
                    if not app.job["running"]:
                        break
                    time.sleep(0.05)
            finally:
                ms.search_similar = orig
            self.assertIsNone(app.job["error"])
            st = ms.TagStore(index)
            self.assertIn("走る", [t["tag"] for t in st.data["user"].get("heroA/run.fbx", [])])
            self.assertIn("歩く", [t["tag"] for t in st.data["user"].get("heroA/walk.fbx", [])])
        finally:
            if httpd is not None:
                httpd.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


class ParallelBuildTest(unittest.TestCase):
    """0.7.0: インデックス作成で FBX を複数のプロセスで読む。1 つずつ読んだときと同じ結果になる"""

    def test_parallel_build(self):
        tmp = tempfile.mkdtemp(prefix="kinedex_par_")
        try:
            anims = make_data(tmp)
            a = ms.build_index(anims, os.path.join(tmp, "serial"), workers=1)
            b = ms.build_index(anims, os.path.join(tmp, "parallel"), workers=3)
            self.assertEqual(a.names(), b.names())
            for n in a.names():
                np.testing.assert_array_equal(a.get(n).F, b.get(n).F)
                np.testing.assert_array_equal(a.preview(n)["P"], b.preview(n)["P"])
            # 変更のないファイルは読み直さない
            log = ms._log_sink = []
            try:
                ms.build_index(anims, os.path.join(tmp, "parallel"), workers=3)
            finally:
                ms._log_sink = None
            self.assertIn("変更なし %d" % len(set(m["file"] for m in a.clips.values())), log[-1])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_build_ignore(self):
        """0.27.0: インデックスの作成で除外する骨を足し、インデックスに保存して次の作成の初期値にする"""
        tmp = tempfile.mkdtemp(prefix="kinedex_ignore_")
        httpd = None
        try:
            server.SETTINGS_PATH = os.path.join(tmp, "settings.json")
            anims = make_data(tmp)
            ix = os.path.join(tmp, "index")
            httpd = server.make_server(None, 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            port = httpd.server_address[1]

            def api(route, body=None):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
                hdr = {"Host": "127.0.0.1:%d" % port, "Content-Type": "application/json"}
                c.request("GET" if body is None else "POST", "/api/" + route, None if body is None else json.dumps(body), hdr)
                r = c.getresponse()
                js = json.loads(r.read().decode("utf-8"))
                c.close()
                self.assertEqual(r.status, 200, js)
                return js

            def build(**kw):
                api("build", dict(dict(folder=anims, index_dir=ix), **kw))
                for _ in range(1200):
                    if not httpd.app.job["running"]:
                        break
                    time.sleep(0.05)
                self.assertIsNone(httpd.app.job["error"], httpd.app.job["log"])

            def ends(motion):
                return sorted(e["name"] for e in motion["effectors"])

            q = "build/settings?index_dir=" + urllib.parse.quote(ix)
            st = api(q)
            self.assertFalse(st["is_index"])
            self.assertIn("*twist*", st["default_ignore"])
            build(ignore="*ToeBase; *HeadTop_End")
            st = api(q)
            self.assertTrue(st["is_index"])
            self.assertEqual(st["ignore"], ["*toebase", "*headtop_end"])
            self.assertEqual(os.path.normcase(st["source"]), os.path.normcase(os.path.abspath(anims)))
            # 画面の骨も、インデックスと同じ除外で計算する（末端・ハブ・体格が検索と食い違わない）
            build(ignore="*hand*; *head*; *fore*")
            for n, m in httpd.app.index.clips.items():
                mo = api("motion?clip=" + urllib.parse.quote(n))
                self.assertEqual(ends(mo), sorted(m["effectors"]))
                self.assertAlmostEqual(mo["L"], m["L"], places=3)
                self.assertEqual(mo["joints"][mo["hub"]], m["hub"])
            ext = api("load_fbx", {"path": os.path.join(anims, "heroA", "walk.fbx")})["name"]
            self.assertEqual(ends(api("motion?clip=" + urllib.parse.quote(ext))),
                             sorted(httpd.app.index.clips["heroA/walk.fbx"]["effectors"]))
            build(ignore="*ToeBase; *HeadTop_End")
            # 別のフォルダからは、置き換えると言わない限り作らない
            sub = os.path.join(anims, "heroB")
            self.assertIsNone(api(q + "&folder=" + urllib.parse.quote(anims))["other"])
            n = len(httpd.app.index.clips)
            o = api(q + "&folder=" + urllib.parse.quote(sub))["other"]
            self.assertEqual((os.path.normcase(o["source"]), o["clips"], o["exists"]), (os.path.normcase(anims), n, True))
            with self.assertRaises(ms.OtherFolderError):
                httpd.app.build(sub, ix)
            self.assertFalse(httpd.app.job["running"])
            self.assertEqual(len(httpd.app.index.clips), n)
            build(folder=sub, replace=True)
            self.assertEqual(sorted(httpd.app.index.clips), ["punch.fbx", "walk.fbx"])
            build(replace=True)
            joints = {n: m["joints"] for n, m in httpd.app.index.clips.items()}
            build()                                   # 指定しなければ保存したものを使う
            self.assertEqual(api(q)["ignore"], ["*toebase", "*headtop_end"])
            self.assertEqual({n: m["joints"] for n, m in httpd.app.index.clips.items()}, joints)
            build(include="Hips\nSpine*\n*Leg\n*UpLeg\n*Foot\n*Arm\n*ForeArm\n*Hand\nHead\nNeck\n*")   # * で、すべてを対象に
            self.assertEqual(api(q)["include"][-1], "*")
            self.assertEqual(api(q)["ignore"], ["*toebase", "*headtop_end"])
            build(ignore=[], include="")
            self.assertEqual(api(q)["ignore"], [])
            self.assertEqual(api(q)["include"], [])
            after = {n: m["joints"] for n, m in httpd.app.index.clips.items()}
            self.assertTrue(all(after[n] >= joints[n] for n in joints) and any(after[n] > joints[n] for n in joints))
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_parallel_build_from_viewer(self):
        """0.9.0: ビューア（スレッドのあるプロセス）の裏の処理から、複数のプロセス（spawn）で読む"""
        tmp = tempfile.mkdtemp(prefix="kinedex_par_viewer_")
        httpd = None
        orig = ms.default_workers
        try:
            server.SETTINGS_PATH = os.path.join(tmp, "settings.json")
            anims = make_data(tmp)
            httpd = server.make_server(None, 0)
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            app = httpd.app
            ms.default_workers = lambda: 3
            app.build(anims, os.path.join(tmp, "index"))
            for _ in range(1200):
                if not app.job["running"]:
                    break
                time.sleep(0.05)
            self.assertFalse(app.job["running"], "インデックス作成が終わりません")
            self.assertIsNone(app.job["error"], app.job["log"])
            self.assertTrue(any("プロセスで読みます" in x for x in app.job["log"]), app.job["log"])
            self.assertEqual(len(app.index.clips), 8)
        finally:
            ms.default_workers = orig
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            shutil.rmtree(tmp, ignore_errors=True)
