"""Application WABdrawio : fenêtre Qt autour de la page locale (draw.io intégré).

    python -m wabdrawio.app [plan.drawio]

Nécessite PyQt6-WebEngine. Sans lui, la même interface s'ouvre dans le
navigateur par défaut (le serveur n'écoute que sur 127.0.0.1).
"""
from __future__ import annotations

import argparse
import sys
import threading
from pathlib import Path

from .server import serve


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="wabdrawio-app")
    ap.add_argument("plan", nargs="?", default="out/plan.drawio")
    ap.add_argument("--browser", action="store_true", help="forcer le navigateur par défaut")
    args = ap.parse_args(argv)

    httpd, url = serve(Path(args.plan), port=0)  # port libre choisi par le système
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    try:
        if args.browser:
            raise ImportError
        from PyQt6.QtCore import QUrl
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtWidgets import QApplication, QMainWindow
    except ImportError:
        import webbrowser
        print(f"PyQt6-WebEngine indisponible : ouverture de {url} dans le navigateur. Ctrl+C pour quitter.")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return 0

    app = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle(f"WABdrawio - {args.plan}")
    view = QWebEngineView()
    view.setUrl(QUrl(url))
    win.setCentralWidget(view)
    win.resize(1600, 950)
    win.show()
    code = app.exec()
    httpd.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
