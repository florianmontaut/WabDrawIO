"""Application WABdrawio : fenêtre Qt autour de la page locale (draw.io intégré).

    python -m wabdrawio.app [plan.drawio]

Nécessite PyQt6-WebEngine. Sans lui, la même interface s'ouvre dans le
navigateur par défaut (le serveur n'écoute que sur 127.0.0.1).

Bac à sable Chromium : sous le Python du Microsoft Store, le processus de rendu
de QtWebEngine ne démarre pas avec son bac à sable (page blanche). Il est alors
désactivé, et en compensation la fenêtre refuse toute navigation hors de
l'application locale (127.0.0.1) : seuls la page hôte et draw.io embarqué
sont affichés. `--chromium-sandbox` force le bac à sable.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from .server import serve


def _store_python() -> bool:
    exe = sys.executable.replace("\\", "/")
    return "/WindowsApps/" in exe or "/Packages/PythonSoftwareFoundation" in exe


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="wabdrawio-app")
    ap.add_argument("plan", nargs="?", help="plan .drawio (défaut : celui du projet, sinon out/plan.drawio)")
    ap.add_argument("--project", help="projet YAML (catégories de fils, instances, plan)")
    ap.add_argument("--browser", action="store_true", help="forcer le navigateur par défaut")
    ap.add_argument("--chromium-sandbox", action="store_true", help="ne jamais désactiver le bac à sable Chromium")
    ap.add_argument("--snapshot", help="capture la fenêtre dans ce PNG après chargement, puis quitte (contrôle)")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # console Windows en cp1252
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass

    if _store_python() and not args.chromium_sandbox:
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

    httpd, url = serve(Path(args.plan) if args.plan else None, port=0,  # port libre choisi par le système
                       project=Path(args.project) if args.project else None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    try:
        if args.browser:
            raise ImportError
        from PyQt6.QtCore import QTimer, QUrl
        from PyQt6.QtGui import QDesktopServices
        from PyQt6.QtWebEngineCore import QWebEnginePage
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtWidgets import QApplication, QMainWindow
    except ImportError:
        import webbrowser
        print(f"Ouverture de {url} dans le navigateur. Ctrl+C pour quitter.")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return 0

    origin = url.rstrip("/")
    debug = bool(os.environ.get("WAB_DEBUG")) or bool(args.snapshot)

    class LocalOnlyPage(QWebEnginePage):
        """N'affiche que l'application locale ; tout autre lien part dans le navigateur."""

        def acceptNavigationRequest(self, target, nav_type, is_main_frame):
            u = target.toString()
            if u.startswith(origin) or u.startswith(("about:", "data:", "blob:")):
                return True
            if debug:
                print(f"[navigation refusée] {u}", flush=True)
            if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                QDesktopServices.openUrl(target)
            return False

        def javaScriptConsoleMessage(self, level, message, line, source):
            if debug:
                print(f"[console {level.name}] {message} ({source}:{line})", flush=True)

        def createWindow(self, _type):  # pas de fenêtres popup
            return None

    app = QApplication(sys.argv)
    win = QMainWindow()
    win.setWindowTitle(f"WABdrawio - {args.plan or args.project or 'out/plan.drawio'}")
    view = QWebEngineView()
    page = LocalOnlyPage(view)
    view.setPage(page)
    view.setUrl(QUrl(url))
    win.setCentralWidget(view)
    win.resize(1600, 950)
    win.show()

    if args.snapshot:
        probe = ("[document.getElementById('status').innerText,"
                 " document.getElementById('drc').innerText,"
                 " !!document.getElementById('drawio').contentDocument.querySelector('.geDiagramContainer')]")

        def _report(result):
            print("Contrôle page :", result, flush=True)
            app.quit()

        def _shot():
            # capture écran réelle (grab() ne voit pas le rendu GPU de WebEngine)
            ok = win.screen().grabWindow(0, win.x(), win.y(), win.width(), win.height()).save(args.snapshot)
            print("Capture :", args.snapshot, ok, flush=True)
            page.runJavaScript(probe, _report)
            QTimer.singleShot(5000, app.quit)
        QTimer.singleShot(12000, _shot)  # draw.io met quelques secondes à démarrer

    code = app.exec()
    # ordre de destruction : la page avant la vue, la vue avant l'application
    view.setPage(None)
    page.deleteLater()
    del page, view, win
    httpd.shutdown()
    return code


if __name__ == "__main__":
    sys.exit(main())
