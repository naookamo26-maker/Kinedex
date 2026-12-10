# exe を作る（Windows）

Python を入れていない人にもビューアを配れるように、PyInstaller で exe にします。PyInstaller はクロスコンパイルできないので、Windows 用の exe は Windows で作ります。

## 手順

```
python build.py --install       # 1 回目だけ: ビルドに要るパッケージ（numpy・PySide6・PyInstaller）を入れる
python build.py                 # exe を作る
python build.py --test          # テストを回して、通ったときだけ作る
```

できるもの（`0.5.0` の所は `kinedex/version.py` のバージョン）:

| 場所 | 中身 |
|---|---|
| `dist/Kinedex-0.5.0/Kinedex.exe` | ビューア。ダブルクリックで開きます |
| `dist/Kinedex-0.5.0/_internal/` | Python・numpy・PySide6（QtWebEngine）・画面のファイル |
| `dist/Kinedex-0.5.0/THIRD_PARTY_LICENSES.md` | 同梱しているもののライセンス |
| `dist/Kinedex-0.5.0-windows.zip` | 上のフォルダを zip にしたもの。配るときはこれを渡します |

exe は `_internal/` と一緒でないと動きません。フォルダごと（zip のまま）配ってください。1 ファイルの exe にしないのは、QtWebEngine が大きく、起動のたびに展開を数秒待つことになるためです。

その他のオプション: `--no-zip`（フォルダだけ作る）、`--no-clean`（前回の作業結果を使い回して速く作る）、`--icon-only`（アイコンだけ作り直す）。

## exe でできること・できないこと

- ビューアのすべての機能（インデックスの作成・検索・タグ）が使えます。設定（最近使ったフォルダ）は Python で開いたときと同じ `~/.kinedex_viewer.json` を使います。
- コマンドライン（`python -m kinedex search …`）は exe には入れていません（ウィンドウのアプリなので、文字を出す画面がありません）。コマンドラインは Python から使ってください。

## アイコン

元の絵は `kinedex/viewer/icon/kinedex.svg`（24px 以下は `kinedex_small.svg`）です。`packaging/make_icon.py` が各サイズ（16〜256px）の PNG を描いて `kinedex.ico` にまとめます。SVG を直したら `python build.py --icon-only` で作り直してください（`python build.py` も、SVG が新しければ自動で作り直します）。

`kinedex.ico` は exe のアイコンになるほか、Python から開いたときもウィンドウ・タスクバーのアイコンに使います。

## ビルドのあとの確認

`python build.py` は exe を作ったあと、次を自動で確かめます。

1. 画面のファイル（`kinedex/viewer/web` 以下）がすべて exe に入っているか
2. exe をサーバーだけで起こし（`--no-browser`）、画面・画面が読むファイル・API（`api/state`）が返るか
3. exe の API で、合成の FBX 4 本からインデックスを作り、複数のプロセスで読めるか（exe の子プロセスは exe 自身を起動するので、入口で `multiprocessing.freeze_support()` を呼んでいないと 1 つずつ読みに切り替わる）。作ったインデックスで、骨格の区分・お気に入り・提案・設定・プレビュー・モーション・参考の FBX・接続候補の検索・分布マップ（選んだ群・離れた点）・作成の設定・重複の検出の API が返るか。確かめるあいだは一時フォルダをホームフォルダにするので、使う人の設定は変わりません
4. 大きいもの上位 12 個の一覧を出す（要らない部品が増えていないかを見るため）

1〜3 が通らなければ、zip を作らずに止まります。

## 要らない部品を外す

PySide6 のフックは Qt の部品を広く集めるので、`packaging/Kinedex.spec` の `UNUSED_QT` で、画面（QtWebEngine + QtWidgets）が読まない部品（QML・Quick3D・Charts・Multimedia・PDF・仮想キーボードなど）を外しています。QtQuick・QtQml は QtWebEngine が読むので外せません。

部品を外したら、残した部品が外した部品を読まないことを確かめます（Linux なら `readelf -d` の NEEDED、Windows なら `dumpbin /dependents`）。

## ファイル

| ファイル | 役割 |
|---|---|
| `build.py` | 上の手順をまとめたスクリプト |
| `packaging/Kinedex.spec` | PyInstaller の設定（同梱するファイル・アイコン・ウィンドウアプリにすること） |
| `packaging/make_icon.py` | SVG から .ico を作る |
| `requirements-build.txt` | ビルドに要るパッケージ |

## うまくいかないとき

- **「次のパッケージが入っていません」**: `python build.py --install` を実行してください。
- **exe を開いても何も出ない**: ウイルス対策ソフトが止めていることがあります。`_internal/` が exe の横にあるかも確かめてください。
- **画面が真っ白**: `Kinedex.exe` を開いたまま F12 で開発者ツールを開くと、エラーが見られます。
