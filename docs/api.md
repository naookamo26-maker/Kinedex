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
{"app": "kinedex", "version": "0.30.0", "url": "http://127.0.0.1:8765/", "api": "http://127.0.0.1:8765/api/",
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
{"app": "kinedex", "version": "0.30.0", "pid": 12345, "index_dir": "D:/motion_index", "has_index": true,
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
   "fps": 30.0, "duration": 2.133, "body_type": "human", "skeleton": "a71c1b32a1bf", "tags": ["ループ", "歩き"]}]}
```

`file` は元の FBX のパスです（Maya などで読み込むときに使えます）。`skeleton` は骨格の識別子です（同じ骨格のクリップは同じ値。画面のライブラリで骨格を選ぶときに使います）。ワークスペースでは `index`（インデックスのラベル）が付きます。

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

### `POST agent/search/trajectory` ― 軌跡（手先・足先などの通り道）

| 引数 | 意味 |
|---|---|
| `points`（必須） | 通り道の点のリスト。1 点は `[前, 上, 左]`（体格単位。ハブ = 腰のあたりが原点、体の向きが前）。時間の順に 3 点以上 |
| `part`・`side` | `upper`（手・頭）か `lower`（足）、`R`・`L`・`C`（頭・尾）・`any`。画面で選べる組は `upper:R`・`upper:L`・`lower:R`・`lower:L`・`upper:C`・`upper:any`・`lower:any`・`any:any` |
| `view` | 描く面（`front`・`side`・`top`。画面に出すときの面） |
| `duration` | 区間の長さの範囲（秒、既定 `[0.2, 2.0]`） |
| `position` | false なら、体のどこを通るかは問わず形だけを比べる（既定 true） |
| `top`・`mirror`・`filter` など | 似た動きと同じ |

結果には、どの末端（骨の名前）が通ったかを `effector` で付けます。

### `POST agent/search/filter` ― 数値とタグで絞る

```
curl -s -X POST http://127.0.0.1:8765/api/agent/search/filter -H "Content-Type: application/json" \
     -d '{"filter": {"conds": {"speed_mean": [2.0, null], "air_time": [0.2, null]}, "tags": ["走り"]}, "top": 20}'
```

```json
{"total": 7, "count": 7, "results": [{"clip": "hero/run_jump.fbx", "tags": ["走り"], "stats": {"duration": 2.1, "...": 0}}]}
```

## 5. 画面と連動する（`/api/agent/ui…`）

ビューアの画面が開いていれば、エージェントは「画面で今見ているもの」を読み、画面にクリップを開かせたり、検索させて結果を出させたりできます。画面を開いていないときは、`agent/ui` は `{"connected": false}` を返し、画面への命令は 400（`画面が開いていません`）になります。

### `GET agent/ui` ― 画面で今選んでいるもの

```json
{"connected": true, "pages": 1, "age_sec": 0.4,
 "view": "clip", "clip": "hero/walk_01.fbx", "frame": 40, "range": [20, 60], "playing": false,
 "origin": {"clip": "hero/walk_01.fbx", "range": [20, 60], "frame": 40},
 "mode": "transition",
 "query": {"mode": "transition", "clip": "hero/walk_01.fbx", "direction": "next", "frame": 40, "start": null, "end": null, "label": null, "total": null},
 "results": [{"rank": 1, "clip": "hero/dash_start.fbx", "start": 0, "end": 45, "cost": 0.42, "src_frame": 0}],
 "result_count": 12, "selected": 1,
 "chain": [{"clip": "hero/walk_01.fbx", "start": 0, "end": 40}, {"clip": "hero/dash_start.fbx", "start": 0, "end": null}],
 "command": {"seq": 7, "type": "chain_add", "ok": true, "error": null}}
```

| 項目 | 意味 |
|---|---|
| `view` | `clip`（1 本）・`compare`（結果と比較）・`joined`（つないだプレビュー）・`doll`（人形）・`empty` |
| `clip`・`frame` | タイムラインの今のクリップと、元の FBX のフレーム番号。つないだプレビューでは、今のフレームが入っているクリップ |
| `range` | タイムラインで選んでいる区間（無ければ null） |
| `origin` | 検索の起点（検索バーに出ているクリップ・区間・つなぐフレーム） |
| `mode` | 検索バーのモード（`similar`・`poses`・`trajectory`・`transition`・`filter`） |
| `query`・`results`・`result_count`・`selected` | 結果の一覧の条件と、上から 50 件の要約、全体の件数、選んでいる結果の順位（1 から） |
| `chain` | つなぎの列（2 本以上のとき）。各クリップの使う区間（元のフレーム番号。最後の `end` は null = 終わりまで） |
| `command` | 画面が最後に済ませた命令（`seq` は命令を送ったときの返り値の `seq`。`ok` が false なら `error` に理由） |
| `playback` | 再生の速さ（`speed`）とループ（`loop`） |
| `preview` | つないだプレビューの基準（`anchor`）・ブレンドの秒数（`blend`）・位置と向きをそろえるか（`align`） |
| `sort`・`tiles` | 結果の並べ替え（無ければ元の順）と、タイルで出しているか |
| `history` | 操作の履歴（‹ ›）の今の位置と長さ（1 から） |
| `library` | 左のライブラリで選んでいるもの（`kind`・`value`）と、名前の絞り込み（`name`）・インデックスの絞り込み（`index`） |
| `map` | 分布マップを開いているかと、選んでいるクリップ |
| `searches` | 保存した検索（`saved`）と検索の履歴（`history`、新しい順に 30 件）。`n` で `agent/ui/saved` に渡します。`ok` が false のものは別のインデックスの検索です |
| `age_sec` | 画面がこの状態を知らせてからの秒数（画面は変わったときに知らせます。再生中は 1 秒ごと） |

画面がいくつも開いているときは、いちばん新しく知らせてきた画面のものを返します。

### `POST agent/ui/open` ― 画面にクリップを開かせる

`{"clip", "frame"?, "start"?, "end"?}`。`frame` に合わせ、`start`・`end` を選んだ区間にします（両方指定）。開いたクリップは検索の起点になります。

### `POST agent/ui/search/{similar|transition|poses|filter|trajectory}` ― 検索して画面に出す

引数は `agent/search/…` と同じです。軌跡は、渡した点を画面の人形の前に描いた線にして検索します。サーバーで検索して要約を返し（`agent/search/…` と同じ形に `ui` を足したもの）、画面でも同じ条件で検索して結果の一覧に出します（画面の検索バー・［詳細］も、その条件に合わせます。指定の無い条件は既定に戻します）。画面は 1 位の結果を開きます。

### 画面の操作

どれも POST です。命令が済んだかは、上の「命令が済んだかを確かめる」のとおり `agent/ui` の `command` で確かめます。

| API | 引数 | 動き |
|---|---|---|
| `agent/ui/play` | `playing`（true・false）・`speed`（0.25・0.5・1・2）・`loop`（true・false）のどれか | 再生・停止、速さ、ループ |
| `agent/ui/frame` | `frame`（元のフレーム番号）・`step`（コマ数。負なら戻る）・`to`（`start`・`end`）のどれか 1 つ | フレームを動かす（止めてから）。つないだプレビューでは `step`・`to` だけ |
| `agent/ui/range` | `start`・`end`、または `clear: true` | タイムラインの区間を選ぶ・消す |
| `agent/ui/preview` | `anchor`（`planted` 接地している足・`feet` 両足の中心・`hub` 腰）・`blend`（0・0.1・0.2・0.4・0.8 秒）・`align`、`close: true` | つないだプレビューの基準を変えて作り直す。`close` で比較・つないだプレビューをやめる |
| `agent/ui/results` | `sort`（`skel`・`duration`・`distance`・`direction`・`speed_mean`・`turn_abs`、空で元の順）・`desc`・`tiles` | 結果の並べ替えと、タイル表示 |
| `agent/ui/history` | `step`（-1 で戻る、1 で進む）か `pos`（1 から） | 操作の履歴（‹ ›）を行き来する（検索し直さない） |
| `agent/ui/saved` | `kind`（`saved`・`history`）・`n`（`agent/ui` の `searches` の番号） | 保存した検索・検索の履歴をもう一度実行する |
| `agent/ui/library` | `kind`（`all`・`src`・`skel`・`body`・`tag`・`col`）と `value`、`name`（名前の絞り込み）、`index`（インデックスで絞る。ワークスペース） | 左のライブラリで選び、その中のクリップを結果に並べる。`skel` の値は `agent/clips` の `skeleton`、`body` は `humanlike`・`human`・`semi`・`other`、`tag` はタグの名前（`__none` = 人のタグなし）、`col` はお気に入りのリストの名前 |
| `agent/ui/map` | `open`（false で閉じる）・`select`（クリップ名のリスト）・`clear`・`similar`・`outliers` | 分布マップを開いて点を選び、［似たもの］（選んだ群に近いクリップ）や［離れた点］を結果に出す |
| `agent/ui/dupes` | `max_score`・`mirror`・`names`（省略可） | 重複・ほぼ同じ動きの検出を裏で始め、終わったら結果に出す |
| `agent/ui/review` | `open`（false で閉じる） | 提案タグのまとめての確認を開く（採用・却下は `tags/accept`・`tags/reject`） |
| `agent/ui/reference` | `path`（FBX のパス）・`transition`（true なら、つながる候補を探す） | 参考の FBX として開き、その動きに似たもの（またはつながる候補）を探す。ドロップしたときと同じ |

### API で中身を変えたときの画面

`open`・`build`・`workspace/…`・`tags/…`・`collections/…`・`body_type`・`load_fbx` などで中身を変えると、開いている画面に自動で知らせ、画面は表示を合わせます（インデックスを開き直したときは、画面の結果や選択も消えます。インデックスの作成などの裏の処理は、画面に進み具合が出ます）。エージェント側で何かする必要はありません。

### `POST agent/ui/select` ― 画面で結果を選ぶ

`{"rank": 2}` のように、画面の結果の一覧の順位（1 から）で選んで開きます。

### 命令が済んだかを確かめる

画面への命令は、送った時点では「画面に届けた」だけです（返り値の `seq`）。画面が実際に開く・検索する・選ぶのを待つときは、`agent/ui` の `command.seq` が送った `seq` 以上になるまで、0.2 秒ほどおきに読んでください。`command.ok` が false なら、画面でできなかった理由が `command.error` に入ります。

### `POST agent/ui/chain/{add|next|play|pop|clear}` ― つなぎの列

画面の「つなぎの列」（接続の候補を何本も続けてつなぎ、通して再生するもの）を操作します。

| API | 動き |
|---|---|
| `chain/add` `{"rank"}` | 画面に出ている接続の結果（［後につなぐ］で、末端が対応する候補 = `results` の `matched` が true）を列に足します。列が無ければ、起点のクリップから新しく始めます。足すと画面は列を通して見せ、列の最後の続きを、画面の今の条件で探します |
| `chain/next` | 列の最後のクリップの続きを探して、画面に出します。引数は `agent/ui/search/transition` と同じ（`clip`・`direction` は列から決まるので要りません）。`frame` を渡すと、列の最後のクリップのそのフレームからつなぎます。サーバーで探した要約も返します |
| `chain/play` | 列を通して再生します |
| `chain/pop` | 列の最後を外します（1 本になったら列を消します） |
| `chain/clear` | 列を消します |

```python
u = call("agent/ui")
r = call("agent/ui/search/transition", {"clip": u["clip"], "top": 10})       # 1 本目の続き
wait(call("agent/ui/chain/add", {"rank": 1})["seq"])                          # 1 位を列に足す
r = call("agent/ui/chain/next", {"top": 10, "filter": {"conds": {"speed_mean": [1.5, None]}}})   # その続き（速いもの）
wait(r["ui"]["seq"])
wait(call("agent/ui/chain/add", {"rank": 1})["seq"])                          # さらに足す（何本でも）
call("agent/ui/chain/play")
```

`wait` は「命令が済んだかを確かめる」の待ち方です（例: `while (call("agent/ui").get("command") or {}).get("seq", 0) < seq: time.sleep(0.2)`）。

### 例: 「今のフレームから、突進する動きをつないで」

`call` は「7. Python から使う」の関数です。

```python
u = call("agent/ui")                                   # 画面で今開いているクリップとフレーム
r = call("agent/ui/search/transition", {
    "clip": u["clip"], "frame": u["frame"], "direction": "next", "top": 10,
    # 突進: 前へ速く移動するクリップに絞る（移動の向き -45〜45 度 = 前、速さは体格/秒）
    "filter": {"conds": {"speed_mean": [1.5, None], "direction": [-45, 45]}},
})
print([(x["rank"], x["clip"], x["cost"]) for x in r["results"]])
call("agent/ui/select", {"rank": 2})                   # 2 番目の候補をつないで見せる
```

「攻撃っぽいもの」のように名前や数値で決めにくいものは、`agent/clips?q=attack` やタグ（`agent/clips?tag=…`）で候補を探すか、見本のクリップを 1 本決めて `agent/ui/search/similar` で似た動きを集めてください。

## 6. そのほかの API（画面が使っているもの）

画面が使っている API も、そのまま呼べます。応答が大きいものがあるので、必要なときだけ使ってください。

| API | 用途 |
|---|---|
| `POST open` `{"index_dir"}` | インデックスのフォルダかワークスペース（`*.kinedex.json`）を開く |
| `POST build` `{"folder", "index_dir", "replace"}` | インデックスを作る・更新する（裏で動きます。`GET job` の `running` が false になるまで待つ）。`index_dir` が別のフォルダから作ったインデックスなら断ります。`replace: true` で `folder` のクリップだけに置き換えます（元のフォルダのクリップは外れるので、先に人に確かめてください）。改名・移動でタグを付け替えられなかったクリップがあれば、`job` の `log` に「注意: 」で始まる行が出ます |
| `GET build/settings?index_dir=&folder=` | そのインデックスの作成の設定。`folder` とは別のフォルダから作ったものなら `other` に元のフォルダと本数が入ります |
| `GET job` | 裏の処理の状態とログ |
| `POST tags/add` `{"clip", "tag", "start", "end"}` | タグを付ける（区間はフレーム） |
| `POST tags/remove` `{"clip", "tag", "start"}` | タグを外す（`start` を省くと、そのタグをすべて） |
| `GET find_tag?tag=名前` | タグの付いた区間の一覧 |
| `POST collections/add` `{"name", "clip", "start", "end"}` | お気に入りに入れる（`name` を省くと既定のお気に入り） |
| `POST load_fbx` `{"path"}` | インデックスに入れずに FBX を開く（検索の起点にできる。クリップ名は「外部:」で始まる） |
| `POST search/trajectory`・`search/doll` | 軌跡・人形のポーズで探す（引数は `server.py` を参照） |
| `GET state` | 画面の初期化用。全クリップと各種の定義（大きい） |
| `GET ui/poll`・`POST ui/report`・`POST ui/bye` | 画面が命令を待つ・今の選択を知らせる・閉じたことを知らせる（画面だけが使います） |
| `GET motion?clip=`・`GET preview?clip=` | 骨の動きの数値（とても大きい。エージェントには向きません） |

## 7. Python から使う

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

## 8. 今はできないこと

- **Maya への読み込み**: Kinedex は FBX を読むだけです。結果の `file`・`take`・`start`・`end` を、Maya 側のスクリプトに渡して読み込んでください。
- **人形のポーズでの検索を画面に出すこと**: 人形を動かす操作はありません（`search/doll` に骨格とポーズの数値を渡せば検索はできます）。クリップのフレームをポーズにする検索（`agent/ui/search/poses`）で代わりになることが多いです。
- **見た目だけの操作**: カメラ、パネルの幅・畳み、操作方法（F1）の表示などは API にしていません。
