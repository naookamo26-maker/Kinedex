# 同梱しているもののライセンス

| もの | 場所 | ライセンス |
|---|---|---|
| three.js 0.187.0（esbuild で 1 ファイルにまとめて縮めたもの） | `kinedex/viewer/web/vendor/three.module.min.js` | MIT（`kinedex/viewer/web/vendor/three.LICENSE.txt`） |

## exe（`python build.py` で作る配布物）に入るもの

exe のフォルダ（`_internal/`）には、上のほかに次のものが入ります。ライセンス文は `_internal/` の中の各パッケージの `*.dist-info` にあります。

| もの | ライセンス |
|---|---|
| Python | PSF License |
| numpy（同梱の OpenBLAS などを含む） | BSD 3-Clause ほか（`numpy-*.dist-info`） |
| PySide6・Shiboken6・Qt（QtWebEngine は Chromium を含む） | LGPLv3（`PySide6*.dist-info`・`shiboken6-*.dist-info`） |
| PyInstaller のブートローダー | GPLv2（ブートローダーの例外つき。作った exe には適用されません） |

Qt のライブラリは exe に埋め込まず、`_internal/` に別のファイルのまま置いています（LGPL に従い、差し替えられるようにするため）。
