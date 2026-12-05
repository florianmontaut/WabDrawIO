"""Application WABdrawio : fenêtre Qt (socle qtsocle) autour de draw.io intégré.

    python -m wabdrawio.app [plan.drawio] [--project projet.yaml]

Sans argument, le dernier plan ouvert est rouvert ; à défaut, l'accueil propose
de créer un plan (gabarit), d'en ouvrir un, ou d'ouvrir un plan d'essai.
`--browser` ouvre la même interface dans le navigateur par défaut.

Bac à sable Chromium : sous le Python du Microsoft Store, le processus de rendu
de QtWebEngine ne démarre pas avec son bac à sable (page blanche). Il est alors
désactivé, et en compensation la fenêtre refuse toute navigation hors de
l'application locale (127.0.0.1). `--chromium-sandbox` force le bac à sable.
L'exécutable n'est pas concerné.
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
    ap.add_argument("plan", nargs="?", help="plan .drawio (défaut : le dernier ouvert)")
    ap.add_argument("--project", help="projet YAML (sinon : projet enregistré dans le plan)")
    ap.add_argument("--browser", action="store_true", help="ouvrir dans le navigateur par défaut")
    ap.add_argument("--chromium-sandbox", action="store_true", help="ne jamais désactiver le bac à sable Chromium")
    ap.add_argument("--snapshot", help="capture la fenêtre dans ce PNG après chargement, puis quitte (contrôle)")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # console Windows en cp1252 (absente dans l'exécutable)
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass

    if _store_python() and not args.chromium_sandbox:
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")

    plan = Path(args.plan) if args.plan else None
    project = Path(args.project) if args.project else None

    if args.browser:
        import webbrowser
        httpd, url = serve(plan, port=0, project=project, token=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        print(f"Ouverture de {url.split('?')[0]} dans le navigateur. Ctrl+C pour quitter.")
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        return 0

    from qtsocle import app as qapp
    from PyQt6.QtCore import QTimer
    from .. import __version__
    from .server import ROOT
    from .window import (APP_NAME, Controller, MainWindow, Settings, data_dir, initial_plan, resolve_start,
                         scratch_plan)

    settings = Settings()
    held: dict = {}
    debug = bool(os.environ.get("WAB_DEBUG")) or bool(args.snapshot)

    def make_window():
        interactive = not os.environ.get(qapp.ENV_SMOKE_TEST) and not args.snapshot
        roots = [ROOT / "library", settings.library_dir]
        chosen = plan
        if chosen is None and project is None:
            chosen, choice = initial_plan(settings, interactive)
            if chosen is None:
                chosen = resolve_start(choice, settings, roots)
        httpd, url = serve(chosen, port=0, roots=[str(r) for r in roots], project=project, token=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        held["httpd"] = httpd
        return MainWindow(url, debug)

    def make_controller(window):
        state = held["httpd"].state
        if state.plan.resolve() != scratch_plan().resolve():
            settings.add_recent(state.plan)
        controller = Controller(window, state, settings)
        window.load()
        if args.snapshot:
            _snapshot(window, args.snapshot)
        return controller

    code = qapp.run(make_window, make_controller, name=APP_NAME, version=__version__,
                    log_file=data_dir() / "erreurs.log")
    if "httpd" in held:
        held["httpd"].shutdown()
    return code


def _snapshot(window, path: str) -> None:
    """Contrôle sans intervention : capture de la fenêtre, état de la page, puis fermeture."""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    probe = ("[document.getElementById('status').innerText,"
             " document.getElementById('drc').innerText,"
             " !!document.getElementById('drawio').contentDocument.querySelector('.geDiagramContainer')]")

    def report(result):
        print("Contrôle page :", result, flush=True)
        # aussi dans un fichier : l'exécutable n'a pas de console
        Path(path).with_suffix(".txt").write_text(repr(result), encoding="utf-8")
        QApplication.quit()

    def shot():
        # capture de la seule fenêtre (jamais de l'écran : d'autres applications pourraient y figurer) ;
        # le rendu GPU de draw.io peut y manquer, l'état de la page est contrôlé ci-dessous
        ok = window.grab().save(path)
        print("Capture :", path, ok, flush=True)
        window.page.runJavaScript(probe, report)
        QTimer.singleShot(5000, QApplication.quit)
    QTimer.singleShot(12000, shot)  # draw.io met quelques secondes à démarrer


if __name__ == "__main__":
    sys.exit(main())
