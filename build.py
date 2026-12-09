# -*- coding: utf-8 -*-
"""配布物を手元で作る: ビューアの exe を作り、1 つのフォルダと zip にまとめる。

    python build.py                 # exe を作って dist/ にまとめる
    python build.py --install       # 先に requirements-build.txt のパッケージを入れる
    python build.py --test          # 先にテストを回し、通ったときだけ作る
    python build.py --icon-only     # アイコン（.ico）だけ SVG から作り直す

できあがるもの（バージョンは kinedex/version.py の __version__）。フォルダごと配る（exe だけでは動かない）:

    dist/Kinedex-<バージョン>/Kinedex.exe
    dist/Kinedex-<バージョン>/_internal/                 # Python・numpy・PySide6・画面など
    dist/Kinedex-<バージョン>/THIRD_PARTY_LICENSES.md   # 同梱しているソフトウェアのライセンス
    dist/Kinedex-<バージョン>-windows.zip               # 上のフォルダを zip にしたもの

PyInstaller はクロスコンパイルできないので、Windows 用の exe は Windows で実行して作る（Linux・macOS で
実行すると、その OS 用の実行ファイルができる）。詳しくは docs/packaging.md。
"""
import argparse
import importlib.util
import platform
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "packaging"))

from kinedex.version import __version__  # noqa: E402

APP_NAME = "Kinedex"
SPEC = ROOT / "packaging" / f"{APP_NAME}.spec"
DIST = ROOT / "dist"
WORK = ROOT / "build" / "pyinstaller"

# 要るパッケージ（import 名 → pip の名前）
MODULES = {"numpy": "numpy", "PySide6": "PySide6", "PyInstaller": "pyinstaller"}
# 配布フォルダの一番上にも置くファイル
EXTRA_FILES = ["THIRD_PARTY_LICENSES.md"]


def step(title):
    print(f"\n== {title}", flush=True)


def run(cmd):
    print("   $ " + " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=ROOT, check=True)


def check_requirements(modules):
    """足りないパッケージがあれば、入れ方を示して止める。"""
    missing = [pip_name for name, pip_name in modules.items() if importlib.util.find_spec(name) is None]
    if missing:
        sys.exit("次のパッケージが入っていません: " + ", ".join(missing)
                 + "\n   python build.py --install で入れてから、もう一度実行してください"
                 + "\n   （または pip install -r requirements-build.txt）")
    if importlib.util.find_spec("PySide6.QtWebEngineWidgets") is None:
        sys.exit("PySide6 に QtWebEngine がありません（ビューアの画面に使います）。pip install PySide6 で入れ直してください")


def install():
    step("パッケージを入れる（requirements-build.txt）")
    run([sys.executable, "-m", "pip", "install", "-r", ROOT / "requirements-build.txt"])


def run_tests():
    step("テスト")
    run([sys.executable, ROOT / "tests" / "test_motion_search.py"])
    run([sys.executable, "-m", "unittest", "tests.test_viewer"])


def make_icon(force):
    import make_icon as mi  # packaging/make_icon.py

    if not force and not mi.needs_update():
        print(f"   アイコンは最新です: {Path(mi.OUT).relative_to(ROOT)}")
        return
    step("アイコンを作る（SVG → .ico）")
    err = mi.make_icon()
    if err:
        sys.exit(err)


def exe_name():
    return f"{APP_NAME}.exe" if platform.system() == "Windows" else APP_NAME


def build_exe(clean):
    """PyInstaller でフォルダ配布の exe を作り、そのフォルダ（exe と _internal/）を返す。"""
    step("exe を作る（PyInstaller、フォルダ配布）")
    if platform.system() != "Windows":
        print(f"   注意: {platform.system()} で実行しているので、できるのは {platform.system()} 用の実行ファイルです"
              "（Windows 用の exe は Windows で作ってください）")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--distpath", WORK / "dist", "--workpath", WORK / "work"]
    if clean:
        cmd.append("--clean")
    run(cmd + [SPEC])
    folder = WORK / "dist" / APP_NAME
    if not (folder / exe_name()).exists():
        sys.exit(f"exe ができていません: {folder / exe_name()}")
    return folder


def package(app_folder, make_zip):
    """dist/Kinedex-<版>/ に集めて（exe のフォルダの中身＋EXTRA_FILES）、zip にする。"""
    step("配布用にまとめる")
    target = DIST / f"{APP_NAME}-{__version__}"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(app_folder, target)
    for name in EXTRA_FILES:
        shutil.copy2(ROOT / name, target / name)
    outputs = [target]
    if make_zip:
        suffix = "windows" if platform.system() == "Windows" else platform.system().lower()
        archive = DIST / f"{target.name}-{suffix}.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(target.rglob("*")):
                z.write(f, f"{target.name}/{f.relative_to(target).as_posix()}")
        outputs.append(archive)
    return outputs


def size_text(path):
    path = Path(path)
    size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else path.stat().st_size
    return f"{size / 1024 / 1024:.1f} MB"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Kinedex の配布物（ビューアの exe）を作る")
    parser.add_argument("--install", action="store_true", help="先に requirements-build.txt のパッケージを入れる")
    parser.add_argument("--test", action="store_true", help="先にテストを回す")
    parser.add_argument("--icon-only", action="store_true", help="アイコン（.ico）だけ SVG から作り直す")
    parser.add_argument("--no-zip", action="store_true", help="zip にしない（フォルダだけ）")
    parser.add_argument("--no-clean", action="store_true", help="PyInstaller の前回の作業結果を使い回す（速いが、まれに古いものが残る）")
    args = parser.parse_args(argv)

    started = time.monotonic()
    print(f"Kinedex {__version__} を作ります（Python {platform.python_version()} / {platform.system()}）")
    if args.install:
        install()
    if args.icon_only:
        check_requirements({"PySide6": "PySide6"})
        make_icon(force=True)
        return 0
    check_requirements(MODULES)
    if args.test:
        run_tests()
    make_icon(force=False)
    outputs = package(build_exe(clean=not args.no_clean), make_zip=not args.no_zip)

    step(f"できあがり（{time.monotonic() - started:.0f}秒）")
    target = outputs[0]
    for f in sorted(target.iterdir()):
        print(f"   {f.relative_to(ROOT)}{'/' if f.is_dir() else ''}  ({size_text(f)})")
    for out in outputs[1:]:
        print(f"   {out.relative_to(ROOT)}  ({size_text(out)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
