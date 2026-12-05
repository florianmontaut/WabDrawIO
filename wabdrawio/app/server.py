"""Serveur local de l'application WABdrawio (127.0.0.1 uniquement, hors ligne).

Sert :
  /                 la page hôte (bibliothèque des cartes | draw.io | DRC)
  /drawio/...       l'application web draw.io extraite dans vendor/drawio
  /api/...          la bibliothèque, le plan courant, l'insertion de cartes

    python -m wabdrawio.app.server out/plan.drawio [--port 8765]
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from ..drawio.board import draw_board_detailed, draw_board_simplified
from ..drawio.core import graph_model, mxfile, read_models, to_string
from ..drawio.merge import merge_board_into_pages
from ..drawio.reader import extract_wires
from ..library import load_library

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
VENDOR = ROOT / "vendor" / "drawio"
PAGES = {"detailed": "Câblage", "simplified": "Synoptique"}


class AppState:
    def __init__(self, plan: Path, roots: list[str]):
        self.plan = plan
        self.roots = roots
        self.lock = threading.Lock()
        if not plan.exists():
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text(to_string(mxfile([(PAGES["detailed"], graph_model([])),
                                               (PAGES["simplified"], graph_model([]))])),
                            encoding="utf-8")

    def library(self):
        return load_library([ROOT / r for r in self.roots])

    def save(self, xml: str) -> None:
        pages = read_models(xml)  # valide et normalise (décompresse si besoin)
        self.plan.write_text(to_string(mxfile(pages)), encoding="utf-8")

    def drc(self) -> dict:
        """Contrôles J1 : fils non accrochés + écarts de la bibliothèque."""
        wires = extract_wires(self.plan)
        lib = self.library()
        errors = [f"Bibliothèque : {e}" for e in lib.check()]
        for w in wires:
            if not w.complete:
                errors.append(f"Fil {w.label or w.id} ({w.page}) : extrémité non accrochée à une broche")
        return {"wires": [w.__dict__ for w in wires], "errors": errors}


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # silencieux
            pass

        # -------------------------------------------------- utilitaires
        def _send(self, body: bytes, ctype: str, status=HTTPStatus.OK):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            # envoi par blocs : sous Windows, un seul write de ~11 Mo (app.min.js)
            # se terminait par une réinitialisation de connexion.
            view = memoryview(body)
            for i in range(0, len(view), 256 * 1024):
                self.wfile.write(view[i:i + 256 * 1024])
            self.wfile.flush()

        def _json(self, data, status=HTTPStatus.OK):
            self._send(json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", status)

        def _file(self, base: Path, rel: str):
            path = (base / rel).resolve()
            if base.resolve() not in path.parents and path != base.resolve() or not path.is_file():
                return self._send(b"not found", "text/plain", HTTPStatus.NOT_FOUND)
            ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self._send(path.read_bytes(), ctype)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(n) or b"{}")

        # -------------------------------------------------- routes
        def do_GET(self):
            url = urlparse(self.path)
            p = unquote(url.path)
            if p in ("/", "/index.html"):
                return self._file(STATIC, "index.html")
            if p.startswith("/static/"):
                return self._file(STATIC, p[len("/static/"):])
            if p.startswith("/drawio/"):
                if not VENDOR.exists():
                    return self._send("draw.io absent : lancer tools/extract_drawio_webapp.py".encode(),
                                      "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)
                return self._file(VENDOR, p[len("/drawio/"):] or "index.html")
            if p == "/api/boards":
                lib = state.library()
                return self._json([{"id": b.id, "title": b.title("en"), "title_fr": b.title("fr"),
                                    "prefix": b.default_prefix, "connectors": len(b.connectors)}
                                   for b in lib.boards.values()])
            if p == "/api/plan":
                return self._json({"path": str(state.plan),
                                   "xml": state.plan.read_text(encoding="utf-8")})
            if p == "/api/drc":
                return self._json(state.drc())
            return self._send(b"not found", "text/plain", HTTPStatus.NOT_FOUND)

        def do_POST(self):
            p = urlparse(self.path).path
            try:
                data = self._body()
                with state.lock:
                    if p == "/api/plan":
                        state.save(data["xml"])
                        return self._json(state.drc())
                    if p == "/api/insert":
                        if data.get("xml"):
                            state.save(data["xml"])
                        lib = state.library()
                        board = lib.boards[data["board"]]
                        view = data.get("view", "detailed")
                        instance = data.get("instance") or None
                        if view == "detailed":
                            d = draw_board_detailed(lib, board, instance,
                                                    render=data.get("render", "table"))
                        else:
                            d = draw_board_simplified(board, instance)
                        pages = read_models(state.plan)
                        rep = merge_board_into_pages(pages, d, PAGES[view])
                        state.plan.write_text(to_string(mxfile(pages)), encoding="utf-8")
                        out = state.drc()
                        out.update({"xml": state.plan.read_text(encoding="utf-8"),
                                    "report": rep.__dict__})
                        return self._json(out)
            except Exception as exc:  # erreur renvoyée à l'interface
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.BAD_REQUEST)
            return self._send(b"not found", "text/plain", HTTPStatus.NOT_FOUND)

    return Handler


def serve(plan: Path, port: int = 8765, roots=None, open_browser: bool = False):
    state = AppState(plan, roots or ["library", "local_data"])
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    if open_browser:
        webbrowser.open(url)
    return httpd, url


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="wabdrawio-app")
    ap.add_argument("plan", nargs="?", default="out/plan.drawio")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="ouvre le navigateur par défaut")
    args = ap.parse_args(argv)
    httpd, url = serve(Path(args.plan), args.port, open_browser=args.open)
    print(f"WABdrawio : {url}  (plan : {args.plan}) - Ctrl+C pour arrêter")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
