# Kinedex

骨格の違うキャラクター（人型・四足・クリーチャー・メカ）をまたいで、アニメーション（FBX）を**検索・タグ付け・確認**するツールです。Maya は使わず、FBX を直接読みます。

![似た動きの検索の結果を、クエリと並べて再生しているところ](docs/images/compare.png)

## できること

- **インデックス作成**: フォルダ以下の FBX をまとめて読み、骨格に依存しない特徴量（22 次元）にします。2 回目からは変わったファイルだけを読みます。メッシュは要らず、骨だけの FBX で動きます。
- **似た動きの検索**: クリップの範囲を選んで、似た区間を全クリップから探します。速さの違いは DTW で吸収し、左右反転した動き・骨格の違うキャラクターの動きも見つけます。
- **複数ポーズの検索**: いくつかのポーズを順番と間隔の条件つきで満たす区間を探します。ポーズは、クリップのフレームか、**人形**を動かして作ります。人形はデータの実際の骨格（今のクリップの今のフレーム）か、人型・四足・鳥のテンプレートから作れます。
- **軌跡の検索**: 手先・足先・頭などの通り道を人形の前に描いて、同じ形に動く区間を探します（斬り上げ・回し蹴りなど）。
- **条件で絞る**: タグと数値（長さ・移動の速さ・移動距離・旋回・ジャンプの高さ・しゃがみの深さ・空中の時間・動きの大きさ）で絞ります。ほかの検索と組み合わせられます。
- **タグ**: ルールによる自動タグ（歩き・走り・ジャンプなど）、人が付けるタグ、人のタグを似た動きに広げる「提案」（採用・却下できます）。
- **ビューア**: 上のすべてを画面から操作し、骨の動きを 3D で再生して確認できます。

検索のしくみは [docs/motion_search.md](docs/motion_search.md)、タグの案は [docs/motion_tags.md](docs/motion_tags.md) にあります。

## 必要なもの

- Python 3.10 以降と numpy（3.8・3.9 でも動くはずですが、CI では確かめていません）（`pip install numpy`）
- 専用ウィンドウで開くときは PySide6（`pip install PySide6`）。無ければブラウザ（Chrome・Edge）で開きます。

## 使い方

### ビューア

```
python -m kinedex                       # ビューアを開く（前回のインデックスを開きます）
python -m kinedex viewer D:/motion_index
python -m kinedex viewer --browser      # PySide6 があってもブラウザで開く
python run_viewer.py                    # 上と同じ（ダブルクリック用）
```

1. 右上のアイコンからインデックスを作ります（すでにあれば、左上のパスかフォルダのアイコンから開きます）。
2. 左の一覧からクリップを選ぶと、中央で骨の動きを再生します。
3. 右の［検索］タブで、探し方を 4 つから選びます。

| 探し方 | 使い方 |
|---|---|
| 似た動き | タイムラインの下の段をドラッグして範囲を選び、［検索］ |
| ポーズ | 「クリップから」: フレームを選んで P。「人形で作る」: 人形の末端・関節をドラッグして姿勢を作り、Enter でポーズに足す（白い球＝ハブで全体を動かす。「足を固定」なら足は床に残る） |
| 軌跡 | 部位（右手・左足など）と描く面（正面・横・上）を選び、［描く］で人形の前をドラッグ（描いた順が時間の順） |
| 条件 | タグと数値の条件だけで一覧する |

   <img src="docs/images/doll_poses.png" width="49%" alt="人形のポーズで探した結果"> <img src="docs/images/trajectory.png" width="49%" alt="描いた軌跡で探した結果">

   「絞り込み」をオンにすると、どの探し方でもタグと数値の条件に合うクリップの中だけを探します。
4. ［結果］の行をクリックすると、クエリ（青）と結果（橙）を並べて同期再生します。人形のポーズでは、人形がポーズのあいだを補って動きます。軌跡では、描いた線（紫）と実際の通り道（橙）を結果に重ねます。
5. ［タグ］タブで、今の範囲にタグを付けたり、提案を採用・却下したりできます。タグはタイムラインに帯で出ます（人のタグ = 緑、自動 = 灰、提案 = 紫）。

インデックスに入れずに FBX を見たり、検索のクエリにしたりするときは、右上の FBX のアイコンを使います。

数値の物差し: 長さ・高さ・速さは「体格」（ハブから脚の先までの骨の道のりの中央値。脚の無い骨格は末端まで）で割った値です。人も四足も同じ物差しで比べられます。今のクリップの値は［情報］タブで見られます。

**表示**: メッシュは読まず、骨を線と球で表示します。末端（手首・足首・頭・尾の先など、自動で判定）は左 = 青・右 = 赤・中央 = 黄、ハブ（体の中心）は白、計算から外した骨（twist・helper・IK・コントロール用など）は暗い灰色です。接地している末端の下に緑の輪を出します。大きさは体格 L でそろえているので、体の大きさの違うキャラクターも同じくらいの大きさで並びます。

**操作**: 左ドラッグ = 回転、中ドラッグ = 移動、右ドラッグ・ホイール = ズーム（Alt を押しながらでも同じ）、F = 体に合わせる、Space = 再生・停止、← → = 1 コマ、I・O = 範囲の開始・終了、Esc = 範囲を消す、P = ポーズ、Ctrl+Enter = 検索、F1 = 操作方法。ボタンの説明は、マウスを乗せると出ます。

ビューアは 127.0.0.1 だけで待ち受ける小さなサーバー（`kinedex/viewer/server.py`）を裏で動かし、画面（`kinedex/viewer/web/`）はそこから読み込みます。ほかの PC からはつながりません。

### コマンドライン

```
python -m kinedex search build   D:/anims D:/motion_index
python -m kinedex search similar D:/motion_index D:/query/kick.fbx --start 10 --end 40 --top 20
python -m kinedex search poses   D:/motion_index D:/query/combo.fbx --at 12 30 55 --max-gap 2.0
python -m kinedex search tag auto D:/motion_index
```

`kinedex/motion_search.py` と `kinedex/fbx_reader.py` は、2 つを同じフォルダに写せば単独のスクリプトとしても使えます（`python motion_search.py build …`）。数値の条件・人形のポーズ・軌跡の検索は `kinedex/query.py` にあり、Python から呼べます。

```python
from kinedex import motion_search as ms, query as qy
idx = ms.MotionIndex("D:/motion_index")
qy.filter_clips(idx, {"speed_mean": [2.0, None], "air_time": [0.2, None]}, tags=["走り"])
qy.search_trajectory(idx, points, part="upper", side="R", view="front")   # points: [前, 上, 左]（体格単位）
```

## データの置き場所

- インデックスのフォルダ: `index.json`（クリップの一覧）、`features.npz`（全クリップの特徴量を 1 つにまとめたもの）、`tags.json`（タグ。user = 人、auto = 自動、suggested = 提案、rejected = 却下した提案）
- ビューアの設定（最近使ったフォルダ）: ホームフォルダの `.kinedex_viewer.json`

## バージョン

いまのバージョンは 0.5.0 です。0.5.0 で特徴量の保存を 1 ファイル（`features.npz`）にまとめ、読み込みと検索を速くしました。0.4.0 で作ったインデックスもそのまま読め、次に保存するとき（インデックスの作成・更新）に新しい形式に移ります。0.4.0 で特徴量に「羽ばたき」の 2 次元を足したので、0.3.0 までに作ったインデックスは次の作成のときに作り直されます。確認は `python -m kinedex --version` か、ビューアのウィンドウのタイトルです。

## 開発

```
python tests/test_motion_search.py
python -m unittest tests.test_viewer
```

作業のルール（バージョンの上げ方・PR の出し方）は [CLAUDE.md](CLAUDE.md) にあります。

### exe を作る（Windows）

```
python build.py --install       # 1 回目だけ（numpy・PySide6・PyInstaller を入れる）
python build.py                 # dist/Kinedex-<バージョン>-windows.zip ができます
```

zip（中の `Kinedex.exe` と `_internal/`）をフォルダごと配れば、Python の無い PC でもビューアが開けます。詳しくは [docs/packaging.md](docs/packaging.md) にあります。

## ライセンス

同梱している three.js のライセンスは [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) を見てください。
