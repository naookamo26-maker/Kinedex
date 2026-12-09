# Kinedex

骨格の違うキャラクター（人型・四足・クリーチャー・メカ）をまたいで、アニメーション（FBX）を**検索・タグ付け・確認**するツールです。Maya は使わず、FBX を直接読みます。

![複数ポーズの検索の結果を、クエリと並べて再生しているところ](docs/images/compare_poses.png)

## できること

- **インデックス作成**: フォルダ以下の FBX をまとめて読み、骨格に依存しない特徴量（20 次元）にします。2 回目からは変わったファイルだけを読みます。
- **似た動きの検索**: クリップの範囲を選んで、似た区間を全クリップから探します。速さの違いは DTW で吸収し、左右反転した動き・骨格の違うキャラクターの動きも見つけます。
- **複数ポーズの検索**: いくつかのフレーム（ポーズ）を順番と間隔の条件つきで満たす区間を探します。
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

1. ［作成・更新…］で FBX のフォルダとインデックスの保存先を選んで、インデックスを作ります（すでにあれば［インデックスを開く…］）。
2. 左の一覧からクリップを選ぶと、中央で骨の動きを再生します。
3. タイムラインの下の段をドラッグ（または Shift+ドラッグ）して範囲を選び、右の［検索］タブで［検索］を押します。複数ポーズの検索は、フレームを選んで P キー（📌 ポーズ）でポーズを足します。
4. ［結果］タブの行をクリックすると、クエリ（青）と結果（橙）を並べて同期再生します。結果の区間の長さに合わせて、クエリの再生を伸び縮みさせます。複数ポーズの検索では、ポーズどうしが同じ時刻に来るように合わせます。
5. ［タグ］タブで、今の範囲にタグを付けたり、提案を採用・却下したりできます。タグはタイムラインに帯で出ます（人のタグ = 緑、自動 = 灰、提案 = 紫）。帯をクリックするとその区間を範囲にします。

インデックスに入れずに FBX を見たり、検索のクエリにしたりするときは［FBX を開く…］を使います。

**表示**: メッシュは読まず、骨を線と球で表示します。末端（手首・足首・頭・尾の先など、自動で判定）は左 = 青・右 = 赤・中央 = 黄、ハブ（体の中心）は白、計算から外した骨（twist・helper など）は暗い灰色です。接地している末端の下に緑の輪を出します。大きさは体格 L でそろえているので、体の大きさの違うキャラクターも同じくらいの大きさで並びます。

**操作**: 左ドラッグ = 回転、中ドラッグ = 移動、右ドラッグ・ホイール = ズーム（Alt を押しながらでも同じ）、F = 体に合わせる、Space = 再生・停止、← → = 1 コマ、I・O = 範囲の開始・終了、Esc = 範囲を消す、Ctrl+Enter = 検索、F1 = 操作方法。

ビューアは 127.0.0.1 だけで待ち受ける小さなサーバー（`kinedex/viewer/server.py`）を裏で動かし、画面（`kinedex/viewer/web/`）はそこから読み込みます。ほかの PC からはつながりません。

### コマンドライン

```
python -m kinedex search build   D:/anims D:/motion_index
python -m kinedex search similar D:/motion_index D:/query/kick.fbx --start 10 --end 40 --top 20
python -m kinedex search poses   D:/motion_index D:/query/combo.fbx --at 12 30 55 --max-gap 2.0
python -m kinedex search tag auto D:/motion_index
```

`kinedex/motion_search.py` と `kinedex/fbx_reader.py` は、2 つを同じフォルダに写せば単独のスクリプトとしても使えます（`python motion_search.py build …`）。

## データの置き場所

- インデックスのフォルダ: `index.json`（クリップの一覧）、`clips/*.npz`（特徴量）、`tags.json`（タグ。user = 人、auto = 自動、suggested = 提案、rejected = 却下した提案）
- ビューアの設定（最近使ったフォルダ）: ホームフォルダの `.kinedex_viewer.json`

## バージョン

いまのバージョンは 0.1.0 です。確認は `python -m kinedex --version` か、ビューアのウィンドウのタイトルです。

## 開発

```
python tests/test_motion_search.py
python -m unittest tests.test_viewer
```

作業のルール（バージョンの上げ方・PR の出し方）は [CLAUDE.md](CLAUDE.md) にあります。

## ライセンス

同梱している three.js のライセンスは [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) を見てください。
