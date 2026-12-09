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
