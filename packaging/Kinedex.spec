# -*- mode: python ; coding: utf-8 -*-
# PyInstaller の設定（フォルダ配布の exe）。ふつうは python build.py から使う。
#   pyinstaller packaging/Kinedex.spec
#
# 1 ファイルの exe にしないのは、QtWebEngine が大きく、起動のたびの一時展開で数秒待たされるため。
# 画面（kinedex/viewer/web 一式）は Python のコードではないので datas で同梱する。実行時は
# _internal/kinedex/viewer/web に置かれ、server.py が __file__ からたどって見つける。
# アイコン（kinedex/viewer/icon/kinedex.ico）は exe のアイコンにし、ウィンドウのアイコン用に同梱もする。
import os
import re

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
VIEWER = os.path.join(ROOT, "kinedex", "viewer")
ICON = os.path.join(VIEWER, "icon", "kinedex.ico")      # packaging/make_icon.py で SVG から作る

# 同梱するライブラリのライセンス文（各パッケージの dist-info）も入れる（THIRD_PARTY_LICENSES.md）
from PyInstaller.utils.hooks import copy_metadata
METADATA = []
for _name in ("numpy", "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6"):
    try:
        METADATA += copy_metadata(_name)
    except Exception:  # noqa: BLE001  入っていない分（PySide6 の分け方は版で違う）は飛ばす
        pass


def tree(src, dest):
    """src 以下のファイルを dest 以下に同じ並びで入れる datas を返す"""
    out = []
    for d, _, files in os.walk(src):
        for f in files:
            out.append((os.path.join(d, f), os.path.join(dest, os.path.relpath(d, src))))
    return out


a = Analysis(
    [os.path.join(ROOT, "run_viewer.py")],
    pathex=[ROOT],
    binaries=[],
    datas=tree(os.path.join(VIEWER, "web"), os.path.join("kinedex", "viewer", "web"))
          + [(ICON, os.path.join("kinedex", "viewer", "icon"))]
          + METADATA,
    hiddenimports=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebChannel"],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)


def keep(dest):
    """Qt の翻訳（QtWebEngine の言語ファイル含む）は日本語と英語だけ残す（数十 MB 減る）"""
    d = dest.replace("\\", "/")
    name = d.rsplit("/", 1)[-1]
    if "/qtwebengine_locales/" in d:
        return name in ("en-US.pak", "ja.pak")
    if "/translations/" in d and name.endswith(".qm"):
        return name.endswith(("_ja.qm", "_en.qm"))
    return True


# PySide6 のフックは Qt の部品を広く集めるので、画面（QtWebEngine + QtWidgets）に要らないものを外す。
# 外すのは QtWebEngine・QtWidgets・プラットフォームのプラグインのどれからも読まれない部品だけ
# （QtQuick・QtQml は QtWebEngine が読むので残す）。QML のファイルは使わないので全部外す。
# 外した部品を読む部品・プラグイン（PDF・仮想キーボード・GPS など）も一緒に外す。
UNUSED_QT = re.compile(
    r"Qt6(3D|Quick3D|QuickControls2|QuickDialogs2|QuickTemplates2|QuickParticles|QuickTimeline|QuickEffects|"
    r"QuickVectorImage|QuickLayouts|QuickShapes|Charts|Graphs|DataVisualization|Location|Multimedia|SpatialAudio|"
    r"RemoteObjects|Pdf|Labs|ShaderTools|Sensors|Serial|Scxml|StateMachine|TextToSpeech|VirtualKeyboard|"
    r"Bluetooth|Nfc|Test|Designer|Help|Sql|Core5Compat|WaylandCompositor|HttpServer|WebSockets|WebView|"
    r"Protobuf|Grpc|OpenGLWidgets|UiTools|NetworkAuth|QuickTest|QmlLocalStorage|QmlXmlListModel|QmlDesignSupport|"
    r"WebEngineQuick|WebChannelQuick|PositioningQuick)"
    r"|qtvirtualkeyboard|qpdf|qtposition_", re.I)


def unused(dest):
    d = dest.replace("\\", "/")
    name = d.rsplit("/", 1)[-1]
    return "/qml/" in "/" + d or "/plugins/qmltooling/" in d or bool(UNUSED_QT.search(name))


a.datas = [x for x in a.datas if keep(x[0]) and not unused(x[0])]
a.binaries = [x for x in a.binaries if not unused(x[0])]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Kinedex",
    debug=False,
    strip=False,
    upx=False,              # UPX は QtWebEngine の DLL を壊すことがあるので使わない
    console=False,          # ウィンドウアプリ（黒い画面を出さない）
    disable_windowed_traceback=False,
    icon=ICON,              # exe のアイコン
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Kinedex",
)
