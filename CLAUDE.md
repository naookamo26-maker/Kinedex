# 作業のルール

## 進め方

- 最初の取り込み（0.1.0）のあとは、main に直接プッシュしない。ブランチを切って PR を出す。
- 説明・コメント・UI の文字は日本語で書く（README と画面の案内は「です・ます」、コードのコメントは「〜する」の言い切り）。
- `motion_search.py` と `fbx_reader.py`（と、その上に乗る `query.py`・`workspace.py`）は、パッケージの外でも同じフォルダに写せば使えるようにしておく（Maya やほかの環境に写して使うため）。標準ライブラリと numpy 以外に依存しない。
- 画面の文字は少なく。説明はボタンのツールチップ（title）と操作方法（F1）に置き、画面には常に出さない。色・余白は `style.css` の CSS 変数を使う。

## バージョンを上げる

ユーザーが使う機能・動作を変える実装は、PR に入れる前にバージョンを上げる（1 つの PR につき 1 回）。形式はセマンティック バージョニング。

| 変更 | 上げる桁 |
|---|---|
| 前の版と互換のない変更（前の版で作ったインデックス・tags.json が読めなくなるなど） | メジャー（x.0.0） |
| 互換を保った機能の追加・目に見える動作の変更 | マイナー（0.x.0） |
| 互換を保った不具合の修正だけ | パッチ（0.0.x） |

- 上げないもの: テスト・ドキュメントだけの変更、動作の変わらない内部の整理。
- 上げる場所: `kinedex/version.py` の `__version__` と、README の「バージョン」。
- インデックスの形式を変えたら `motion_search.INDEX_VERSION`、特徴量の計算を変えたら `FEATURE_VERSION` も上げる（古いインデックスは作り直しになる）。

## テスト

```
python tests/test_motion_search.py        # 検索・FBX の読み込み（合成モーション）
python -m unittest tests.test_viewer      # ビューアの API
node --check kinedex/viewer/web/app.js    # 画面の JS の構文
```

画面を変えたときは、ブラウザで実際に開いて確かめる（`python -m kinedex viewer --browser`）。

## exe のビルド

機能を足した・変えた PR では、exe（`python build.py`、設定は `packaging/Kinedex.spec`）に足りないものと要らないものが無いかを確かめる。

- 足りないもの: 新しい画面のファイル・データファイル・後から import するモジュール・新しく使う Qt の部品が exe に入るか。`python build.py` の「できた exe を確かめる」が通ること（画面のファイルがすべて同梱され、exe が起きて画面と API が返る）。新しい API を足したら、`check_exe` か `check_exe_build`（インデックスが要るもの）で叩くパスにも足す。
- 要らないもの: 「大きいもの」の一覧に、画面に使わない部品が増えていないか。増えていたら spec の `UNUSED_QT` などで外し、残した部品が外した部品を読まないことを確かめる（docs/packaging.md）。
- 同梱するライブラリを足したら、`THIRD_PARTY_LICENSES.md` にライセンスを書く。
