# 作業のルール

## 進め方

- main に直接プッシュしない。ブランチを切って PR を出す。
- 説明・コメント・UI の文字は日本語で書く（README・docs と画面の案内は「です・ます」、コードのコメントは「〜する」の言い切り）。
- コミットのメッセージは、何をしたかを日本語で 1 行に書く。バージョンを上げるコミットは「0.9.0: 〜」のように頭に版を付けるか、「〜し、0.9.0 に上げる」と書く。

## ファイルの分け方

| 場所 | 役割 |
|---|---|
| `kinedex/fbx_reader.py` | FBX を読む（Maya も FBX SDK も使わない） |
| `kinedex/motion_search.py` | 特徴量・インデックス・似た動きと複数ポーズの検索・タグ。コマンドライン（`python -m kinedex search …`） |
| `kinedex/query.py` | 数値の条件・人形のポーズ・軌跡の検索・重複の検出 |
| `kinedex/transition.py` | 接続候補の検索（クリップの末尾と冒頭の時間窓を比べる） |
| `kinedex/workspace.py` | 複数のインデックスをまとめて検索する（ワークスペース） |
| `kinedex/body_type.py` | 骨格の区分（人型・準人型・非人型。骨の構造とファイル名から判定し、手で直した区分を `body_types.json` に保存） |
| `kinedex/motion_map.py` | 分布マップ（クリップの要約のベクトルを PCA で 2 次元に。軸の保存と当てはめ） |
| `kinedex/viewer/server.py` | ビューアの裏側（127.0.0.1 だけで待ち受ける HTTP サーバー。JSON の API） |
| `kinedex/viewer/app.py` | 専用ウィンドウ（PySide6 があるとき）かブラウザで開く |
| `kinedex/viewer/web/` | 画面（`index.html`・`app.js`・`style.css`、three.js は `vendor/` に同梱） |
| `docs/` | 検索のしくみと実験の記録（`motion_search.md`）、エージェント・スクリプト向けの HTTP API（`api.md`。API を変えたら合わせて直す）、タグの案（`motion_tags.md`）、README の画像（`images/`） |
| `kinedex/viewer/icon/` | アイコン（元の絵は SVG。`kinedex.ico` は `packaging/make_icon.py` で作る） |
| `build.py`・`packaging/` | Windows の exe を作る（PyInstaller。設定は `packaging/Kinedex.spec`、説明は `docs/packaging.md`） |
| `tests/` | テスト（`synth.py` が合成のモーションと FBX を作る） |

- `fbx_reader.py`・`motion_search.py`・`query.py`・`transition.py`・`workspace.py`・`motion_map.py`・`body_type.py` は、パッケージの外でも同じフォルダに写せば使えるようにしておく（Maya やほかの環境に写して使うため）。標準ライブラリと numpy 以外に依存しない。ほかのファイルを読むときは `try: from . import motion_search as ms` / `except ImportError: import motion_search as ms` の形にする。
- PySide6 を使うのは `viewer/app.py` だけにする。無ければブラウザで開けるようにしておく。
- 画面の文字は少なく。説明はボタンのツールチップ（title）と操作方法（F1、`index.html` の `#help`）に置き、画面には常に出さない。色・余白は `style.css` の CSS 変数を使う。
- キー操作やボタンを足したら、操作方法（F1）と README の「操作」も合わせて直す。
- AI エージェント向けの API（`server.py` の `/api/agent/…`・`/api/agent/ui…`、画面側は `app.js` の `uiSnapshot`・`uiCommand`・`uiControl`・`uiRefresh`・`applyAgentParams`）も保守する。画面の機能（検索の種類・条件・結果の項目・選択の状態など）を変えたら、エージェントからも同じことができるように `/api/agent/…` と画面との連動を直し、`docs/api.md` と `tests/test_viewer.py` の `test_agent_api`・`test_agent_ui`・`test_agent_ui_controls` も合わせて直す。API で中身を変える新しいルートを足したら、`server.py` の `UI_CHANGES` にも足す（開いている画面が追いつくように）。

## バージョンを上げる

ユーザーが使う機能・動作を変える実装は、PR に入れる前にバージョンを上げる（1 つの PR につき 1 回）。形式はセマンティック バージョニング。

| 変更 | 上げる桁 |
|---|---|
| 前の版と互換のない変更（前の版で作ったインデックス・tags.json・collections.json・ワークスペースのファイルが読めなくなるなど） | メジャー（x.0.0） |
| 互換を保った機能の追加・目に見える動作の変更 | マイナー（0.x.0） |
| 互換を保った不具合の修正だけ | パッチ（0.0.x） |

- 上げないもの: テスト・ドキュメントだけの変更、動作の変わらない内部の整理。
- 上げる場所: `kinedex/version.py` の `__version__` と、README の「バージョン」（版の表に、その版で変わったことを 1 行で足す）。ビューアのタイトルと `--version` は `version.py` から読むので、ほかは直さない。
- 保存の形式を変えたら、その版の数も上げる。古いファイルをどう扱うか（そのまま読む・次の保存で移す・作り直す）を README の「バージョン」に書く。
  - インデックスの形式（`index.json`・`features.npz`・`preview.npz`）: `motion_search.INDEX_VERSION`
  - 特徴量の計算: `motion_search.FEATURE_VERSION`（古いクリップは検索に入らず、作り直しになる）
  - ワークスペースのファイル（`*.kinedex.json`）: `workspace.VERSION`
  - 手で直した骨格の区分（`body_types.json`）: `body_type.VERSION`
  - 分布マップの軸（`map.json`）・要約のベクトルの作り方: `motion_map.MAP_VERSION`（古い軸は作り直す）
- 前の版で作ったインデックスは、できるだけそのまま読めるようにする。

## テスト

```
python tests/test_motion_search.py        # 検索・FBX の読み込み（合成モーション）
python -m unittest tests.test_viewer      # ビューアの API
node --check kinedex/viewer/web/app.js    # 画面の JS の構文
```

- PR では GitHub Actions（`.github/workflows/test.yml`）が、Ubuntu と Windows・Python 3.10 と 3.13 で上の 3 つを回す。通ってからマージする。
- 機能を足したら、検索は `tests/test_motion_search.py`、API は `tests/test_viewer.py` にテストを足す。実際の FBX はリポジトリに入れず、`tests/synth.py` で作る。
- 画面を変えたときは、ブラウザで実際に開いて確かめる（`python -m kinedex viewer --browser`）。

## exe のビルド

機能を足した・変えた PR では、exe（`python build.py`、設定は `packaging/Kinedex.spec`）に足りないものと要らないものが無いかを確かめる。

- 足りないもの: 新しい画面のファイル・データファイル・後から import するモジュール・新しく使う Qt の部品が exe に入るか。`python build.py` の「できた exe を確かめる」が通ること（画面のファイルがすべて同梱され、exe が起きて画面と API が返る）。新しい API を足したら、`check_exe` か `check_exe_build`（インデックスが要るもの）で叩くパスにも足す。
- 要らないもの: 「大きいもの」の一覧に、画面に使わない部品が増えていないか。増えていたら spec の `UNUSED_QT` などで外し、残した部品が外した部品を読まないことを確かめる（docs/packaging.md）。
- 同梱するライブラリを足したら、`THIRD_PARTY_LICENSES.md` にライセンスを書く。

## ドキュメント

- 使い方が変わったら README を直す。README は「できること」と使い方を短く書き、細かい説明はツールチップと操作方法（F1）に任せる。
- 検索のしくみを変えたり、実験で決めたりしたことは `docs/motion_search.md` に、理由と結果（数値）と一緒に書き足す。
- 画面の見た目が大きく変わったら、README の画像（`docs/images/`）を撮り直す。
