# -*- coding: utf-8 -*-
"""ダブルクリック・python run_viewer.py でビューアを開く（python -m kinedex と同じ）。"""
import multiprocessing
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kinedex.__main__ import main  # noqa: E402

if __name__ == "__main__":
    # exe にしたとき、インデックス作成の子プロセス（Windows は spawn）がビューアをもう一度開かないようにする
    multiprocessing.freeze_support()
    sys.exit(main(["viewer"] + sys.argv[1:]))
