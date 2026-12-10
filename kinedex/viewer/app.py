# -*- coding: utf-8 -*-
"""
app.py ― Kinedex のビューアを専用ウィンドウ（PySide6 + QtWebEngine）で開く。

裏で server.py の HTTP サーバー（127.0.0.1 だけ）を動かし、そのページを QWebEngineView で表示する。
PySide6 が無いとき・--browser のときは、ふつうのブラウザで開く（画面は同じ）。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import webbrowser

from . import server

HERE = os.path.dirname(os.path.abspath(__file__))


def _qt():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets  # noqa: F401
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        return True
    except Exception:
        return False


def run_window(url, title):
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, msg, line, src):  # 画面のエラーを端末に出す
            # PySide6 の版によって列挙型どうしを >= で比べられないので、数値にして比べる
            warn = QWebEnginePage.JavaScriptConsoleMessageLevel.WarningMessageLevel
            if getattr(level, "value", level) >= getattr(warn, "value", warn):
                print("[web] %s (%s:%s)" % (msg, src, line))

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    icon = os.path.join(HERE, "icon", "kinedex.ico")
    if os.path.isfile(icon):
        app.setWindowIcon(QtGui.QIcon(icon))
    if sys.platform == "win32":  # python から開いたときも、タスクバーに Python ではなくこのアイコンを出す
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Kinedex.Viewer")
        except Exception:  # noqa: BLE001
            pass
    win = QtWidgets.QMainWindow()
    win.setWindowTitle(title)
    view = QWebEngineView()
    view.setPage(Page(view))
    view.setUrl(QtCore.QUrl(url))
    win.setCentralWidget(view)
    win.resize(1500, 900)
    QtGui.QShortcut(QtGui.QKeySequence("F5"), win, view.reload)
    QtGui.QShortcut(QtGui.QKeySequence("F12"), win, lambda: view.page().triggerAction(QWebEnginePage.WebAction.InspectElement))
    win.show()
    return app.exec()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="kinedex viewer", description="Kinedex のビューア")
    ap.add_argument("index", nargs="?", help="開くインデックスのフォルダ（省略時は前回のもの）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--browser", action="store_true", help="専用ウィンドウではなくブラウザで開く")
    ap.add_argument("--no-browser", action="store_true", help="サーバーだけ動かす（自分でブラウザから開く）")
    a = ap.parse_args(argv)
    httpd = server.make_server(a.index, a.port)
    url = "http://127.0.0.1:%d/" % httpd.server_address[1]
    title = "Kinedex %s" % server.VIEWER_VERSION
    server.write_server_file(httpd)          # エージェントやスクリプトがポートを探すため（docs/api.md）
    try:
        return _serve(httpd, a, url, title)
    finally:
        server.remove_server_file()


def _serve(httpd, a, url, title):
    if not a.browser and not a.no_browser and _qt():
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        print("%s: %s" % (title, url))
        code = run_window(url, title)
        httpd.shutdown()
        return code
    if not a.browser and not a.no_browser:
        print("PySide6（QtWebEngine）が無いので、ブラウザで開きます。")
    print("%s: %s （Ctrl+C で終了）" % (title, url))
    if not a.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
