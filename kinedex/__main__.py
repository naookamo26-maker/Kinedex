# -*- coding: utf-8 -*-
"""python -m kinedex [viewer|search] ...

    python -m kinedex                       # ビューアを開く（PySide6 があれば専用ウィンドウ、なければブラウザ）
    python -m kinedex viewer D:/motion_index --browser
    python -m kinedex search build D:/anims D:/motion_index      # 検索ツールのコマンド（motion_search.py と同じ）
    python -m kinedex --version
"""
import sys


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-V", "--version"):
        from .version import __version__
        print("Kinedex %s" % __version__)
        return 0
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv and argv[0] == "search":
        from . import motion_search
        return motion_search.main(argv[1:])
    if argv and argv[0] == "viewer":
        argv = argv[1:]
    from .viewer import app
    return app.main(argv)


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()     # exe にしたときの子プロセス（インデックス作成の並列読み込み）のため
    sys.exit(main())
