# HTTP API（AI エージェント・スクリプトから使う）

Kinedex のビューアは、裏で小さな HTTP サーバーを動かしています。同じ PC で動く AI エージェント（Claude Code など、curl や Python を実行できるもの）やスクリプトから、この API を呼んで検索・タグ付けができます。MCP の登録は要りません。

このページは、エージェントが読んでそのまま使えるように書いています。

## 1. サーバーを起動する

ふだんどおりビューアを開けば、サーバーも動いています。画面なしで動かすときは次のとおりです。

```
python -m kinedex viewer D:/motion_index --no-browser      # exe なら Kinedex.exe --no-browser
```

- 待ち受けるのは `127.0.0.1` だけです。ほかの PC やクラウドからは届きません。
- ポートの既定は 8765 です。使用中なら次の番号に移ります。

## 2. サーバーの居場所を調べる

起動中のサーバーは、ホームフォルダの `.kinedex_server.json` に居場所を書き出します（終わるときに消します）。

```json
{"app": "kinedex", "version": "0.28.0", "url": "http://127.0.0.1:8765/", "api": "http://127.0.0.1:8765/api/",
 "port": 8765, "pid": 12345, "started_at": 1796944741.1}
```

- いくつも起動したときは、最後に起動したものが入っています。
- 強制終了したときはファイルが残ることがあります。`api` に `agent/info` を足して呼び、返らなければ止まっています。

```
# Windows（PowerShell）
$k = Get-Content "$HOME\.kinedex_server.json" | ConvertFrom-Json; curl.exe -s ($k.api + "agent/info")
# macOS・Linux
curl -s "$(python -c "import json,os;print(json.load(open(os.path.expanduser('~/.kinedex_server.json')))['api'])")agent/info"
```

## 3. 呼び方の決まり

- GET は引数をクエリ文字列で、POST は JSON の本文で渡します（`Content-Type: application/json`）。
- 成功すると 200 で JSON が返ります。失敗すると 400（引数の誤り・見つからない）か 500 で `{"error": "日本語の理由"}` が返ります。
- `Host` は `127.0.0.1` か `localhost` にしてください（それ以外は 403 で断ります）。curl や Python の標準の呼び方なら、そのままで通ります。
- クリップは**クリップ名**（インデックスのフォルダからの相対パス。例 `hero/walk_01.fbx`）で指します。ワークスペースでは頭にインデックスのラベルが付きます（例 `charA/walk_01.fbx`）。
- フレームは**元の FBX のフレーム番号**です（`start`・`end`・`frame`）。秒は `*_sec` です。
- 認証はありません。同じ PC のプログラムなら呼べるので、ほかの人と共有する PC では注意してください。

## 4. エージェント向けの API（`/api/agent/…`）

画面向けの API より応答を小さくしたものです。まずはこちらを使ってください。

### `GET agent/info` ― 今の状態

開いているインデックス、クリップの数、使われているタグ、引数に使える値の一覧を返します。最初に 1 回呼んでください。

```
curl -s http://127.0.0.1:8765/api/agent/info
```

```json
{"app": "kinedex", "version": "0.28.0", "pid": 12345, "index_dir": "D:/motion_index", "has_index": true,
 "workspace": null, "clip_count": 812, "tags_in_use": ["ループ", "歩き", "走り"],
 "body_types": {"humanlike": "人型（準人型を含む）", "human": "人型", "semi": "準人型", "other": "非人型"},
 "transition_parts": {"pose": "姿勢", "velocity": "速さ", "root": "移動", "contact": "接地"},
 "stat_keys": {"duration": "長さ（秒）", "speed_mean": "移動の速さ（平均）（体格/秒）", "...": "..."},
 "job": {"running": false, "kind": null, "progress": null, "error": null}}
```

ワークスペースを開いているときは `workspace` が `{"path", "name", "indexes": [ラベル…]}` になります。

### `GET agent/clips` ― クリップを探す

| 引数 | 意味 |
|---|---|
| `q` | 名前の一部（大文字・小文字は区別しません） |
| `tag` | このタグ（人か自動）を持つものだけ |
| `body_type` | `humanlike`・`human`・`semi`・`other` |
| `limit`・`offset` | 区切って返す（既定 50 件、最大 1000） |

```
curl -s "http://127.0.0.1:8765/api/agent/clips?q=walk&body_type=humanlike&limit=20"
```

```json
{"total": 34, "offset": 0, "clips": [
  {"name": "hero/walk_01.fbx", "file": "D:/anims/hero/walk_01.fbx", "take": "Take 001", "start": 0.0, "end": 64.0,
   "fps": 30.0, "duration": 2.133, "body_type": "human", "tags": ["ループ", "歩き"]}]}
```

`file` は元の FBX のパスです（Maya などで読み込むときに使えます）。ワークスペースでは `index`（インデックスのラベル）が付きます。

### `GET agent/clip?clip=名前` ― 1 本の詳細

タグの区間（`tag_spans`、`source` は `user`＝人・`auto`＝自動）、タグの提案（`suggested`）、クリップ全体の数値（`stats`。キーは `agent/info` の `stat_keys`）を足して返します。

### `POST agent/search/similar` ― 似た動き

| 引数 | 意味 |
|---|---|
| `clip`（必須） | 起点のクリップ |
| `start`・`end` | 起点の区間（フレーム）。省略すると全体 |
| `top` | 件数（既定 10） |
| `skeleton` | `same`（同じ骨格だけ）・`other`（違う骨格だけ）。省略するとすべて |
| `mirror` | 左右反転も探すか（既定 true） |
| `body_type`・`sources` | 骨格の区分・ワークスペースのインデックスのラベルのリストで絞る |
| `filter` | `{"conds": {"speed_mean": [最小, 最大]}, "tags": ["走り"]}`。数値の条件とタグで先に絞る（片側は null） |
| `stats` | true なら、結果の区間の数値も付ける |

```
curl -s -X POST http://127.0.0.1:8765/api/agent/search/similar -H "Content-Type: application/json" \
     -d '{"clip": "hero/punch_02.fbx", "start": 20, "end": 60, "top": 5}'
```

```json
{"count": 5, "seconds": 0.21, "results": [
  {"rank": 1, "clip": "heroB/punch.fbx", "file": "D:/anims/heroB/punch.fbx", "take": "Take 001",
   "start": 12.0, "end": 58.0, "start_sec": 0.4, "end_sec": 1.933, "score": 0.1014, "mirrored": false, "same_skeleton": false}]}
```

`score` は小さいほど似ています。`start`・`end` が見つかった区間（元のフレーム番号）です。

### `POST agent/search/transition` ― 接続候補

起点の末尾の後（`direction: "next"`）か冒頭の前（`"prev"`）に自然につながるクリップを探します。

| 引数 | 意味 |
|---|---|
| `clip`（必須） | 起点のクリップ |
| `direction` | `next`（既定）か `prev` |
| `frame` | つなぐ点（起点のフレーム）。省略すると端 |
| `anywhere` | true なら、候補の途中からも入る |
| `weights` | `{"pose": 1, "velocity": 0.5, "root": 0.5, "contact": 0.25}` のように、比べる要素の重み |
| `include_self` | true なら、起点と同じアニメーションも出す |
| `top`・`skeleton`・`body_type`・`sources`・`filter`・`stats` | 似た動きと同じ。`filter` のタグで絞ると、入り口をタグの区間に限ります |

```json
{"count": 3, "seconds": 0.05, "direction": "next", "results": [
  {"rank": 1, "clip": "hero/run_start.fbx", "file": "...", "take": "Take 001", "start": 0.0, "end": 45.0,
   "start_sec": 0.0, "end_sec": 1.5, "same_skeleton": true, "cost": 0.42,
   "parts": {"pose": 0.21, "velocity": 0.3, "root": 0.12, "contact": 0.0},
   "src_frame": 0.0, "query_src_frame": 64.0}]}
```

`cost` は小さいほど自然につながります（`parts` はその内訳。キーの意味は `agent/info` の `transition_parts`）。起点の `query_src_frame` と、候補の `src_frame` をつなぎます。

### `POST agent/search/poses` ― 複数のポーズの並び

`clip` の `frames`（フレームのリスト）のポーズが、この順に出てくる区間を探します。`min_gap`・`max_gap`（秒）と、似た動きと同じ絞り込みが使えます。

### `POST agent/search/filter` ― 数値とタグで絞る

```
curl -s -X POST http://127.0.0.1:8765/api/agent/search/filter -H "Content-Type: application/json" \
     -d '{"filter": {"conds": {"speed_mean": [2.0, null], "air_time": [0.2, null]}, "tags": ["走り"]}, "top": 20}'
```

```json
{"total": 7, "count": 7, "results": [{"clip": "hero/run_jump.fbx", "tags": ["走り"], "stats": {"duration": 2.1, "...": 0}}]}
```

## 5. そのほかの API（画面が使っているもの）

画面が使っている API も、そのまま呼べます。応答が大きいものがあるので、必要なときだけ使ってください。

| API | 用途 |
|---|---|
| `POST open` `{"index_dir"}` | インデックスのフォルダかワークスペース（`*.kinedex.json`）を開く |
| `POST build` `{"folder", "index_dir"}` | インデックスを作る・更新する（裏で動きます。`GET job` の `running` が false になるまで待つ） |
| `GET job` | 裏の処理の状態とログ |
| `POST tags/add` `{"clip", "tag", "start", "end"}` | タグを付ける（区間はフレーム） |
| `POST tags/remove` `{"clip", "tag", "start"}` | タグを外す（`start` を省くと、そのタグをすべて） |
| `GET find_tag?tag=名前` | タグの付いた区間の一覧 |
| `POST collections/add` `{"name", "clip", "start", "end"}` | お気に入りに入れる（`name` を省くと既定のお気に入り） |
| `POST load_fbx` `{"path"}` | インデックスに入れずに FBX を開く（検索の起点にできる。クリップ名は「外部:」で始まる） |
| `POST search/trajectory`・`search/doll` | 軌跡・人形のポーズで探す（引数は `server.py` を参照） |
| `GET state` | 画面の初期化用。全クリップと各種の定義（大きい） |
| `GET motion?clip=`・`GET preview?clip=` | 骨の動きの数値（とても大きい。エージェントには向きません） |

## 6. Python から使う

標準ライブラリだけで呼べます。

```python
import json, os, urllib.request

info = json.load(open(os.path.expanduser("~/.kinedex_server.json"), encoding="utf-8"))
API = info["api"]

def call(route, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(API + route, data=data, headers={"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        raise RuntimeError(json.load(e)["error"])

walks = call("agent/clips?q=walk&limit=5")["clips"]
for r in call("agent/search/transition", {"clip": walks[0]["name"], "top": 5})["results"]:
    print(r["rank"], r["clip"], r["cost"], r["src_frame"])
```

## 7. 今はできないこと

- **画面の操作**: API で検索しても、開いている画面の表示は変わりません（画面は自分の操作のときだけサーバーに問い合わせます）。
- **Maya への読み込み**: Kinedex は FBX を読むだけです。結果の `file`・`take`・`start`・`end` を、Maya 側のスクリプトに渡して読み込んでください。
