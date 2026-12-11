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
import os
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


def free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def check_exe(folder):
    """できた exe を確かめる。足りないものがあれば止める。

    1. 画面のファイル（kinedex/viewer/web 以下）がすべて同梱されているか
    2. exe をサーバーだけで起こし（--no-browser）、画面・画面が読むファイル・API が返るか
    （Python のモジュールの不足は、ここで exe が起きない・API がエラーになることでわかる）
    3. exe で合成の FBX からインデックスを作り、複数のプロセスで読めるか（exe の子プロセスは exe 自身を
       起動するので、freeze_support が無いと子プロセスが落ちて 1 つずつ読みに切り替わる）
    """
    import json
    import re
    import urllib.request

    step("できた exe を確かめる")
    web = ROOT / "kinedex" / "viewer" / "web"
    bundled = folder / "_internal" / "kinedex" / "viewer" / "web"
    missing = [p.relative_to(web).as_posix() for p in web.rglob("*") if p.is_file() and not (bundled / p.relative_to(web)).is_file()]
    if missing:
        sys.exit("画面のファイルが exe に入っていません: " + ", ".join(missing) + "（packaging/Kinedex.spec の datas を直してください）")
    print(f"   画面のファイル: {sum(1 for p in web.rglob('*') if p.is_file())} 個すべて同梱")

    import tempfile
    work = Path(tempfile.mkdtemp(prefix="kinedex_check_"))
    home = work / "home"                              # 使う人の設定（~/.kinedex_viewer.json）を汚さない
    home.mkdir()
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    port = free_port()
    proc = subprocess.Popen([str(folder / exe_name()), "--no-browser", "--port", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    base = f"http://127.0.0.1:{port}/"
    try:
        html = None
        for _ in range(60):                         # 起動を最大 30 秒待つ
            if proc.poll() is not None:
                err = proc.stderr.read().decode("utf-8", "replace")[-2000:]
                sys.exit(f"exe が起動直後に終わりました（終了コード {proc.returncode}）:\n{err}")
            try:
                html = urllib.request.urlopen(base, timeout=2).read().decode("utf-8")
                break
            except OSError:
                time.sleep(0.5)
        if html is None:
            sys.exit("exe のサーバーに 30 秒つながりませんでした")
        paths = sorted(set(re.findall(r'(?:src|href)="(?!https?:|#|data:)([^"]+)"', html)) | {"api/state"})
        bad = []
        for p in paths:
            try:
                urllib.request.urlopen(base + p.lstrip("./"), timeout=10).read()
            except OSError as e:
                bad.append(f"{p}（{e}）")
        if bad:
            sys.exit("exe で読めないものがあります: " + ", ".join(bad))
        print(f"   起動して画面と API が返ることを確認（{', '.join(paths)}）")
        sf = home / ".kinedex_server.json"             # 起動中のサーバーの居場所（エージェントが探す）
        if not sf.is_file() or json.loads(sf.read_text(encoding="utf-8")).get("port") != port:
            sys.exit("exe が起動中のサーバーの居場所（~/.kinedex_server.json）を書き出していません")
        print("   サーバーの居場所（~/.kinedex_server.json）を書き出すことを確認")
        check_exe_build(base, work)
    finally:
        proc.kill()
        proc.wait()
        shutil.rmtree(work, ignore_errors=True)


def check_exe_build(base, work):
    """exe の API でインデックスを作り、複数のプロセスで読めたかを見る"""
    import json
    import urllib.parse
    import urllib.request
    sys.path.insert(0, str(ROOT / "tests"))
    import synth
    anims = work / "anims"
    anims.mkdir()
    for k in ("idle", "walk", "run", "jump"):
        synth.write_ascii_fbx(str(anims / f"{k}.fbx"), synth.biped_motion(k, synth.BIPED_A))

    def api(route, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(base + "api/" + route, data=data, headers={"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))

    api("build", {"folder": str(anims), "index_dir": str(work / "index"), "ignore": "*HeadTop_End"})
    for _ in range(240):                            # 最大 2 分待つ
        job = api("job")
        if not job["running"]:
            break
        time.sleep(0.5)
    else:
        sys.exit("exe でのインデックス作成が 2 分で終わりませんでした")
    log = "\n".join(job["log"])
    if job["error"] or "失敗 0" not in log:
        sys.exit("exe でインデックスを作れませんでした:\n" + log)
    if "1 つずつ" in log:
        sys.exit("exe でインデックス作成を複数のプロセスで読めませんでした（freeze_support を確かめてください）:\n" + log)
    line = next((x for x in job["log"] if "プロセスで読みます" in x), "1 プロセスで作成（CPU が 1 つ）")
    print(f"   exe でインデックスを作成: {line}")
    # 作ったインデックスを開いた状態で、インデックスが要る API を叩く（重複の検出は裏の処理）
    clip = api("state")["clips"][0]["name"]
    q = urllib.parse.quote(clip)
    gets = ["api/collections", "api/suggestions", "api/prefs?key=searches", f"api/preview?clip={q}", f"api/motion?clip={q}",
            "api/map"]
    st = api("state")                                             # 骨格の区分（body_type.py が exe に入っているか）
    if not st.get("body_types"):
        sys.exit("exe で骨格の区分を判定できませんでした")
    for p in gets:
        api(p[4:])
    # 画面にドロップした FBX を受け取る（一時フォルダに書いて開く）
    req = urllib.request.Request(base + "api/upload_fbx?name=walk.fbx", data=(anims / "walk.fbx").read_bytes(),
                                 headers={"Content-Type": "application/octet-stream"})
    up = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
    if "name" not in up:
        sys.exit("exe でドロップした FBX を開けませんでした: %s" % up)
    gets.append("api/upload_fbx")
    if api("external/clear", {"reference_only": True}).get("removed") != 1:   # ドロップした参考の FBX を一覧から外す
        sys.exit("exe でドロップした FBX を一覧から外せませんでした")
    gets.append("api/external/clear")
    tr = api("search/transition", {"clip": clip, "top": 3})       # 接続候補（transition.py が exe に入っているか）
    if not tr.get("results"):
        sys.exit("exe で接続候補を検索できませんでした: %s" % tr)
    gets.append("api/search/transition")
    ag = api("agent/search/transition", {"clip": clip, "top": 2})  # AI エージェント向けの軽い API（docs/api.md）
    if not ag.get("results") or not api("agent/clips").get("clips") or not api("agent/info").get("has_index"):
        sys.exit("exe でエージェント向けの API が返りませんでした: %s" % ag)
    gets += ["api/agent/info", "api/agent/clips", "api/agent/search/transition"]
    if api("ui/poll?page=check&after=-1").get("seq") is None or "connected" not in api("agent/ui"):   # 画面との連動
        sys.exit("exe で画面との連動の API が返りませんでした")
    gets += ["api/ui/poll", "api/agent/ui"]
    tj = api("agent/search/trajectory", {"points": [[0.3, 1.2, -0.3], [0.5, 1.5, -0.3], [0.3, 1.8, -0.3]], "top": 2})
    if "results" not in tj:
        sys.exit("exe で軌跡の要約の検索ができませんでした: %s" % tj)
    gets.append("api/agent/search/trajectory")
    mg = api("map/group", {"names": [clip], "search": True, "top": 2})   # 分布マップで選んだ群に近いクリップ
    if not mg.get("results"):
        sys.exit("exe で分布マップの群の検索ができませんでした: %s" % mg)
    gets.append("api/map/group")
    if not api("map/outliers?top=2").get("results"):              # 外れ値の候補
        sys.exit("exe で分布マップの外れ値の候補を出せませんでした")
    gets.append("api/map/outliers")
    bs = api("build/settings?index_dir=" + urllib.parse.quote(str(work / "index")))   # 作成の画面の初期値（足した除外の骨）
    if bs.get("ignore") != ["*headtop_end"]:
        sys.exit("exe で作成の設定（除外する骨）を読めませんでした: %s" % bs)
    gets.append("api/build/settings")
    api("dupes", {})
    for _ in range(120):
        job = api("job")
        if not job["running"]:
            break
        time.sleep(0.5)
    if job["error"] or api("dupes").get("results") is None or not job.get("progress"):   # 進み具合（プログレスバー）も返る
        sys.exit("exe で重複の検出ができませんでした:\n" + "\n".join(job["log"]))
    print(f"   インデックスを使う API も返ることを確認（{', '.join(p.split('?')[0] for p in gets)}, api/dupes）")


def report_largest(folder, n=12):
    """大きいものを並べる。画面に要らない部品が増えていないか見る（減らし方は docs/packaging.md）"""
    step(f"大きいもの（上位 {n}）")
    internal = folder / "_internal"
    items = []
    for p in internal.rglob("*"):
        if p.is_file():
            items.append((p.stat().st_size, p.relative_to(internal).as_posix()))
    for size, name in sorted(items, reverse=True)[:n]:
        print(f"   {size / 1024 / 1024:7.1f} MB  {name}")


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
    app_folder = build_exe(clean=not args.no_clean)
    check_exe(app_folder)
    report_largest(app_folder)
    outputs = package(app_folder, make_zip=not args.no_zip)

    step(f"できあがり（{time.monotonic() - started:.0f}秒）")
    target = outputs[0]
    for f in sorted(target.iterdir()):
        print(f"   {f.relative_to(ROOT)}{'/' if f.is_dir() else ''}  ({size_text(f)})")
    for out in outputs[1:]:
        print(f"   {out.relative_to(ROOT)}  ({size_text(out)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
