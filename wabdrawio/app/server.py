"""Serveur local de l'application WABdrawio (127.0.0.1 uniquement, hors ligne).

Sert :
  /                 la page hôte (bibliothèque des cartes | draw.io | DRC)
  /drawio/...       l'application web draw.io extraite dans vendor/drawio
  /api/...          la bibliothèque, le plan courant, l'insertion de cartes

    python -m wabdrawio.app.server out/plan.drawio [--port 8765]
"""
from __future__ import annotations

import argparse
import gzip
import json
import xml.etree.ElementTree as ET
import mimetypes
import os
import secrets
import socket
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from ..drawio.board import draw_board_detailed, draw_board_simplified
from ..drawio.core import graph_model, mxfile, read_models, to_string
from ..drawio.layout import place
from ..pdf import export_pdf
from ..plan import build_plan, finish, plan_layout
from ..drawio.router import route_page, route_pages
from ..settings import clear_plan_setting, effective_display, save_plan_settings
from ..drawio.mxlibrary import build_library, drawio_config_libraries
from ..drawio.wires import category_of, number_wires, set_wire_signal
from ..drc import index_plan, run_drc, signal_name, write_derogation_box, write_drc_layer
from ..decisions import apply_signal_labels, set_waiver
from ..exports import export_wiring
from ..drawio.folio import apply_folios, folio_geometry_of
from ..revisions import (archive, diff_plans, export_diff, list_snapshots, new_revision,
                         previous_snapshot, resolve_version)
from ..wire_import import import_wires_file
from ..library import load_library, load_project, with_externals
from ..project_store import project_for, store_project
from ..plan_library import effective_library, library_changes, update_from_library
from ..connector_gen import layout_of
from ..drawio.connector import draw_connector
from ..model import BoardConnector, parse_pins_text, template_pins
import re as _re

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).resolve().parent / "static"
VENDOR = ROOT / "vendor" / "drawio"
PAGES = {"detailed": "Câblage", "simplified": "Synoptique"}


_GZ: dict[tuple[str, float], bytes] = {}
_GZ_LOCK = threading.Lock()


def _compressible(ctype: str) -> bool:
    return ctype.startswith("text/") or ctype in ("application/javascript", "application/json",
                                                  "application/xml", "image/svg+xml")


def _gzip_cached(path: Path) -> bytes:
    """Fichiers draw.io compressés une fois (app.min.js : 11 Mo -> ~3 Mo)."""
    key = (str(path), path.stat().st_mtime)
    with _GZ_LOCK:
        if key not in _GZ:
            _GZ[key] = gzip.compress(path.read_bytes(), compresslevel=6)
        return _GZ[key]


class _Locator:
    """Folio et cellules draw.io à sélectionner pour un fil ou des broches."""

    def __init__(self, pages: list, idx):
        self.edge_page: dict[str, str] = {}
        self.ref_cell: dict[str, tuple[str, str]] = {}
        for name, model in pages:
            for e in model.find("root"):
                cell = e if e.tag == "mxCell" else e.find("mxCell")
                if cell is not None and cell.get("edge") == "1":
                    self.edge_page[e.get("id")] = name
                ref = e.get("wab_pin") or e.get("wab_term")
                if ref and e.get("wab_type") in ("pin", "terminal"):
                    self.ref_cell.setdefault(ref, (name, e.get("id")))

    def wire(self, wire_id: str | None) -> dict | None:
        if not wire_id:
            return None
        parts = [p for p in wire_id.split("+") if p in self.edge_page]
        if not parts:
            return None
        page = self.edge_page[parts[0]]  # moitié du premier folio ; l'autre est sur un autre folio
        return {"page": page, "ids": [p for p in parts if self.edge_page[p] == page]}

    def pins(self, refs: list[str]) -> dict | None:
        found = [self.ref_cell[r] for r in refs if r in self.ref_cell]
        if not found:
            return None
        page = found[0][0]
        return {"page": page, "ids": [cid for pg, cid in found if pg == page]}


class AppState:
    def __init__(self, plan: Path, roots: list[str], project: Path | None = None):
        self.plan = plan
        self.roots = roots
        self.project_path = project
        self.token: str | None = None      # jeton de session (fenêtre), None : pas de contrôle
        self.lock = threading.Lock()
        if not plan.exists():
            plan.parent.mkdir(parents=True, exist_ok=True)
            plan.write_text(to_string(mxfile([("Câblage 1", graph_model([])),
                                               ("Synoptique 1", graph_model([]))])),
                            encoding="utf-8")

    def raw_library(self):
        """Bibliothèque telle qu'elle est sur disque (sans les copies du plan)."""
        extra = self.project().libraries
        return load_library([ROOT / r for r in self.roots] + [Path(x) for x in extra])

    def library(self):
        """Bibliothèque vue par le plan : ses copies des objets posés d'abord."""
        try:
            pages = read_models(self.plan)
        except (OSError, ET.ParseError, ValueError):
            pages = []
        return effective_library(self.raw_library(), pages)

    def project(self):
        """YAML donné au lancement, sinon projet enregistré dans le plan, sinon projet par défaut."""
        return project_for(self.plan, self.project_path)

    def open(self, plan: Path, project: Path | None = None) -> None:
        """Change de plan (fenêtre : Ouvrir, Nouveau, Récents)."""
        with self.lock:
            self.plan, self.project_path = Path(plan), project

    def save(self, xml: str) -> None:
        pages = read_models(xml)  # valide et normalise (décompresse si besoin)
        self.write(pages)

    def write(self, pages) -> None:
        self.plan.write_text(to_string(mxfile(pages)), encoding="utf-8")

    def drc(self, pages=None) -> dict:
        """Résultat du DRC + liste des fils relus, pour le panneau du bas.
        Chaque erreur et chaque fil portent `locate` : folio et cellules à sélectionner."""
        pages = pages or read_models(self.plan)
        project = self.project()
        lib = with_externals(self.library(), project)
        issues = run_drc(pages, lib, project)
        idx = index_plan(pages)
        loc = _Locator(pages, idx)
        wires = []
        for w in sorted(idx.wires, key=lambda w: (w.number is None, w.number or 0)):
            wires.append({"id": w.id, "number": w.number, "category": category_of(w, project).label,
                          "a": w.a, "b": w.b, "page": w.page, "signal": w.signal,
                          "sa": signal_name(lib, project, idx, w.a) if w.a else None,
                          "sb": signal_name(lib, project, idx, w.b) if w.b else None,
                          "locate": loc.wire(w.id)})
        out_issues = []
        for i in issues:
            d = i.to_dict()
            d["locate"] = loc.wire(i.wire) if i.wire else loc.pins(i.pins)
            out_issues.append(d)
        return {"issues": out_issues, "wires": wires,
                "errors": [i.message for i in issues if i.counts]}

    def with_layer(self, pages) -> dict:
        """Écrit le calque DRC, enregistre, renvoie le plan à recharger + le DRC."""
        project = self.project()
        apply_signal_labels(pages, project.signals)    # noms retenus affichés sur les broches
        issues = run_drc(pages, self.library(), project)
        marks = write_drc_layer(pages, issues)
        write_derogation_box(pages, issues)            # dérogations imprimées sur le folio
        self.write(pages)
        out = self.drc(pages)
        out.update({"xml": self.plan.read_text(encoding="utf-8"), "marks": marks})
        return out


def make_handler(state: AppState):
    class Handler(BaseHTTPRequestHandler):
        # connexions persistantes : draw.io charge des dizaines de fichiers d'un coup
        protocol_version = "HTTP/1.1"
        def log_message(self, fmt, *args):  # silencieux
            pass

        # -------------------------------------------------- utilitaires
        def _send(self, body: bytes, ctype: str, status=HTTPStatus.OK, cache: bool = False,
                  gzipped: bool = False, headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            if gzipped:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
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
            vendor = base == VENDOR
            if vendor and path.name == "index.html" and path.parent == VENDOR.resolve():
                # pont WABdrawio injecté dans la page de draw.io (sélection, zoom, routage)
                html = path.read_text(encoding="utf-8").replace(
                    "</body>", '<script src="/static/wab-bridge.js"></script>\n</body>', 1)
                return self._send(html.encode("utf-8"), "text/html; charset=utf-8")
            if vendor and "gzip" in self.headers.get("Accept-Encoding", "") and _compressible(ctype):
                return self._send(_gzip_cached(path), ctype, cache=True, gzipped=True)
            self._send(path.read_bytes(), ctype, cache=vendor)

        def _authorized(self) -> bool:
            """Jeton de session (fenêtre de l'application) : les autres processus du poste
            n'accèdent pas au plan par l'API. Sans jeton (serveur seul, tests) : ouvert."""
            if not state.token:
                return True
            cookies = dict(part.strip().split("=", 1) for part in self.headers.get("Cookie", "").split(";")
                           if "=" in part)
            return secrets.compare_digest(cookies.get("wab_token", ""), state.token)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(n) or b"{}")

        # -------------------------------------------------- routes
        def do_GET(self):
            url = urlparse(self.path)
            p = unquote(url.path)
            if p in ("/", "/index.html"):
                given = dict(x.split("=", 1) for x in url.query.split("&") if "=" in x).get("t", "")
                if state.token and secrets.compare_digest(given, state.token):
                    html = (STATIC / "index.html").read_bytes()
                    return self._send(html, "text/html; charset=utf-8", headers={
                        "Set-Cookie": f"wab_token={state.token}; Path=/; HttpOnly; SameSite=Strict"})
                return self._file(STATIC, "index.html")
            if p.startswith("/api/") and not self._authorized():
                return self._send(b"forbidden", "text/plain", HTTPStatus.FORBIDDEN)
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
            if p == "/api/project":
                pr = state.project()
                return self._json({"id": pr.id, "title": pr.title,
                                   "categories": [c.model_dump() for c in pr.categories]})
            if p == "/api/mxlibrary.xml":  # bibliothèque à ouvrir dans draw.io desktop
                lib, pr = state.library(), state.project()
                return self._send(build_library(lib, project=pr).encode("utf-8"), "text/xml; charset=utf-8")
            if p == "/api/library-changes":   # copies du plan qui diffèrent de la bibliothèque
                ch = library_changes(state.raw_library(), read_models(state.plan))
                return self._json({"changes": [dict(c.__dict__, updatable=c.updatable) for c in ch]})
            if p == "/api/revisions":
                return self._json({"snapshots": list_snapshots(state.plan)})
            if p == "/api/display":
                return self._json(effective_display(state.project(), state.plan).model_dump())
            if p == "/api/drawio-config":  # sections de formes WABdrawio de draw.io intégré
                return self._json(drawio_config_libraries(state.library(), state.project()))
            return self._send(b"not found", "text/plain", HTTPStatus.NOT_FOUND)

        def do_POST(self):
            p = urlparse(self.path).path
            if not self._authorized():
                return self._send(b"forbidden", "text/plain", HTTPStatus.FORBIDDEN)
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
                            k = effective_display(state.project(), state.plan).connector_scale
                            d = draw_board_detailed(lib, board, instance,
                                                    render=data.get("render", "ports"), k=k)
                        else:
                            d = draw_board_simplified(board, instance)
                        pages = read_models(state.plan)
                        project = state.project()
                        fmt, scale = plan_layout(pages, lib, project)
                        pl = place(pages, d, "wiring" if view == "detailed" else "synoptic", scale, fmt)
                        finish(pages, project, scale, fmt, lib)
                        state.write(pages)
                        out = state.drc()
                        report = dict(pl.report.__dict__, page=pl.page, oversize=pl.oversize)
                        out.update({"xml": state.plan.read_text(encoding="utf-8"), "report": report})
                        return self._json(out)
                    if p == "/api/insert-connector":   # connecteur seul, depuis la bibliothèque (J7)
                        if data.get("xml"):
                            state.save(data["xml"])
                        if state.project_path:
                            raise ValueError("projet YAML : déclarer le connecteur dans le fichier du projet")
                        lib = state.library()
                        ct = lib.connector_types.get(data.get("type", ""))
                        if ct is None:
                            raise ValueError(f"type de connecteur inconnu : {data.get('type')}")
                        ref = (data.get("ref") or "").strip()
                        if not _re.fullmatch(r"[A-Za-z0-9_.+]+", ref):
                            raise ValueError("repère : lettres, chiffres, « _ », « . » ou « + » (ni « - » ni « / »)")
                        project = state.project()
                        taken = {c.ref for c in project.external_connectors()} | {t.id for t in project.terminals}
                        if ref in taken:
                            raise ValueError(f"le repère {ref} est déjà utilisé dans ce plan")
                        text = data.get("pins_text") or ""
                        # broche sans nom : nature « signal » (le nom vient de l'autre extrémité des fils)
                        pins = ([dict(p_, kind="signal") if not p_["name"] else p_ for p_ in parse_pins_text(text)]
                                if text.strip() else [p_.model_dump() for p_ in template_pins(ct)])
                        conn = BoardConnector(ref=ref, type=ct.id, function=data.get("function") or None,
                                              location=data.get("location") or None, layout=layout_of(ct), pins=pins)
                        project = project.model_copy(update={"connectors": list(project.connectors) + [conn]})
                        pages = read_models(state.plan)
                        disp = effective_display(project, state.plan)
                        d = draw_connector("", conn, ct, render=data.get("render", "ports"), k=disp.connector_scale,
                                           external=True)
                        fmt, scale = plan_layout(pages, lib, project)
                        pl = place(pages, d, "wiring", scale, fmt)
                        finish(pages, project, scale, fmt, lib)
                        state.write(pages)
                        out = state.drc()
                        out.update({"xml": state.plan.read_text(encoding="utf-8"), "page": pl.page, "ref": ref})
                        return self._json(out)
                    if p == "/api/library-update":   # reprend la version de la bibliothèque (J7)
                        if data.get("xml"):
                            state.save(data["xml"])
                        pages = read_models(state.plan)
                        done = update_from_library(pages, state.raw_library(), data.get("keys") or [])
                        state.write(pages)
                        project = state.project()
                        pages = read_models(state.plan)
                        rep_ = build_plan(pages, state.library(), project,
                                          display=effective_display(project, state.plan))
                        state.write(pages)
                        out = state.drc()
                        out.update({"xml": state.plan.read_text(encoding="utf-8"), "updated": done,
                                    "warnings": rep_.warnings})
                        return self._json(out)
                    # ---- J3 : plan complet, PDF, ouverture des fichiers produits
                    if p == "/api/build":
                        if data.get("xml"):
                            state.save(data["xml"])
                        pages = read_models(state.plan)
                        project = state.project()
                        rep = build_plan(pages, state.library(), project,
                                         display=effective_display(project, state.plan))
                        state.write(pages)
                        out = state.drc()
                        out.update({"xml": state.plan.read_text(encoding="utf-8"), "scale": rep.scale, "fmt": rep.fmt,
                                    "folios": len(pages), "warnings": rep.warnings,
                                    "placed": sum(not pl.report.replaced for _, pl in rep.placed)})
                        return self._json(out)
                    if p == "/api/pdf":
                        if data.get("xml"):
                            state.save(data["xml"])
                        doc = data.get("document")  # wiring | synoptic | None
                        suffix = {"wiring": "_cablage", "synoptic": "_synoptique"}.get(doc or "", "")
                        target = state.plan.with_name(state.plan.stem + suffix + ".pdf")
                        state.with_layer(read_models(state.plan))   # encadré des dérogations à jour
                        export_pdf(state.plan, target, document=doc)
                        return self._json({"path": str(target)})
                    if p == "/api/route-page":  # routage d'un folio, appliqué par le pont sans rechargement
                        model = ET.fromstring(data["xml"])
                        if model.tag != "mxGraphModel":
                            model = read_models(data["xml"])[0][1]
                        disp = effective_display(state.project(), state.plan)
                        res = route_page(model, disp.route_clearance, moved=set(data.get("moved") or []) or None)
                        return self._json({"routes": res.routes, "failed": res.failed})
                    if p == "/api/route":
                        if data.get("xml"):
                            state.save(data["xml"])
                        pages = read_models(state.plan)
                        disp = effective_display(state.project(), state.plan)
                        res = route_pages(pages, disp.route_clearance)
                        out = state.with_layer(pages)
                        out["routed"] = sum(len(r.routes) for r in res.values())
                        out["failed"] = [f for r in res.values() for f in r.failed]
                        return self._json(out)
                    if p == "/api/display":  # format / taille : positions gardées (relayout : réorganise)
                        if data.get("xml"):
                            state.save(data["xml"])
                        save_plan_settings(state.plan, format=data.get("format") or None,
                                           connector_scale=data.get("connector_scale"),
                                           route_clearance=data.get("route_clearance"))
                        if not data.get("format"):  # « automatique » : retire un format imposé auparavant
                            clear_plan_setting(state.plan, "format")
                        project = state.project()
                        disp = effective_display(project, state.plan)
                        pages = read_models(state.plan)
                        relayout = bool(data.get("relayout"))
                        current = folio_geometry_of(pages[0][1]).fmt if pages else None
                        new_fmt = disp.format if (disp.format and disp.format != current and not relayout) else None
                        rep = build_plan(pages, state.library(), project, display=disp, relayout=relayout, fmt=new_fmt)
                        number_wires(pages, project)
                        route_pages(pages, disp.route_clearance)
                        out = state.with_layer(pages)
                        out.update({"fmt": rep.fmt, "scale": rep.scale, "single": rep.single_folio,
                                    "folios": len(pages), "warnings": rep.warnings, "display": disp.model_dump()})
                        return self._json(out)
                    if p == "/api/open":  # ouvre un fichier produit (PDF, Excel) avec l'application du poste
                        target = Path(data["path"]).resolve()
                        allowed = {state.plan.resolve().parent, (state.plan.resolve().parent / "revisions")}
                        if target.parent not in allowed or target.suffix.lower() not in (".pdf", ".xlsx", ".drawio"):
                            raise PermissionError("seuls les PDF / Excel produits à côté du plan peuvent être ouverts")
                        os.startfile(str(target))  # noqa: S606 - action locale déclenchée par l'utilisateur
                        return self._json({"opened": str(target)})
                    # ---- J2 : fils
                    if p in ("/api/number", "/api/check", "/api/signal", "/api/export") and data.get("xml"):
                        state.save(data["xml"])
                    if p == "/api/number":
                        pages = read_models(state.plan)
                        rep = number_wires(pages, state.project())
                        out = state.with_layer(pages)
                        out["numbered"] = rep.numbered
                        out["exhausted"] = rep.exhausted
                        return self._json(out)
                    if p == "/api/check":
                        return self._json(state.with_layer(read_models(state.plan)))
                    # ---- J4 : révisions, différentiel, import de fils
                    if p == "/api/revision":
                        if data.get("xml"):
                            state.save(data["xml"])
                        project = state.project()
                        pages, res = new_revision(state.plan, project, data.get("rev") or None,
                                                  data.get("description", ""), data.get("author", ""))
                        g = folio_geometry_of(pages[0][1])
                        apply_folios(pages, project, g.s, g.fmt)
                        out = state.with_layer(pages)
                        archive(state.plan, res)
                        out.update({"revision": res.revision.model_dump(), "snapshot": str(res.snapshot),
                                    "diff_file": str(res.diff_file) if res.diff_file else None,
                                    "summary": res.diff.summary() if res.diff else None})
                        return self._json(out)
                    if p == "/api/diff":  # différentiel entre deux versions choisies (« current » = plan actuel)
                        if data.get("xml"):
                            state.save(data["xml"])
                        a, la = resolve_version(state.plan, data.get("from") or "")
                        b, lb = resolve_version(state.plan, data.get("to") or "current")
                        d = diff_plans(read_models(a), read_models(b), state.project())
                        tag = lambda v: v if v and v != "current" else "actuel"
                        target = state.plan.with_name(f"{state.plan.stem}_diff_{tag(data.get('from'))}_{tag(data.get('to'))}.xlsx")
                        export_diff(target, d, f"{la} -> {lb}")
                        return self._json({"summary": d.summary(), "path": str(target), "from_label": la, "to_label": lb,
                                           "changes": [c.__dict__ for c in d.changes[:200]]})
                    if p == "/api/diff-prev":
                        if data.get("xml"):
                            state.save(data["xml"])
                        prev = previous_snapshot(state.plan)
                        if prev is None:
                            raise FileNotFoundError("aucune révision archivée : créer d'abord une révision")
                        d = diff_plans(read_models(prev), read_models(state.plan), state.project())
                        target = state.plan.with_name(state.plan.stem + "_diff.xlsx")
                        export_diff(target, d, f"{prev.stem} -> plan actuel")
                        return self._json({"summary": d.summary(), "path": str(target), "against": prev.name,
                                           "changes": [c.__dict__ for c in d.changes[:200]]})
                    if p == "/api/import-wires":
                        if data.get("xml"):
                            state.save(data["xml"])
                        suffix = Path(data.get("filename", "fils.xlsx")).suffix.lower()
                        if suffix not in (".xlsx", ".csv", ".txt"):
                            raise ValueError("fichier attendu : .xlsx ou .csv")
                        import base64, tempfile
                        with tempfile.TemporaryDirectory() as tmp:
                            src = Path(tmp) / ("fils" + suffix)
                            src.write_bytes(base64.b64decode(data["content"]))
                            pages = read_models(state.plan)
                            project = state.project()
                            rep = import_wires_file(pages, str(src), project)
                        if rep.added:
                            number_wires(pages, project)
                            route_pages(pages, effective_display(project, state.plan).route_clearance)
                        out = state.with_layer(pages)
                        out.update({"added": rep.added, "skipped": rep.skipped, "import_errors": rep.errors})
                        return self._json(out)
                    if p == "/api/waive":  # dérogation / ignorer / rétablir une erreur du DRC
                        if data.get("xml"):
                            state.save(data["xml"])
                        pages = read_models(state.plan)
                        set_waiver(pages, data["fp"], data.get("mode") or None, data.get("note", ""))
                        return self._json(state.with_layer(pages))
                    if p == "/api/signal":
                        pages = read_models(state.plan)
                        if not set_wire_signal(pages, data["wire"], data.get("signal", "")):
                            raise KeyError(f"fil introuvable : {data['wire']}")
                        return self._json(state.with_layer(pages))
                    if p == "/api/export":
                        target = state.plan.with_name(state.plan.stem + "_fils.xlsx")
                        export_wiring(target, read_models(state.plan), state.library(), state.project())
                        return self._json({"path": str(target)})
            except Exception as exc:  # erreur renvoyée à l'interface
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.BAD_REQUEST)
            return self._send(b"not found", "text/plain", HTTPStatus.NOT_FOUND)

    return Handler


class LocalServer(ThreadingHTTPServer):
    # File d'attente de 5 connexions par défaut : sous Windows, les connexions en
    # surnombre sont réinitialisées (ERR_CONNECTION_RESET) quand draw.io charge
    # ses nombreux fichiers en parallèle.
    request_queue_size = 128
    daemon_threads = True

    def shutdown_request(self, request):
        """Fermeture « en douceur » (lingering close, comme Apache).

        Sur ce poste, fermer la socket juste après l'envoi provoque des
        réinitialisations de connexion (constaté aussi avec http.server de la
        bibliothèque standard). On signale la fin d'envoi, on attend que le
        client ferme de son côté (2 s au plus), puis on ferme.
        """
        try:
            request.shutdown(socket.SHUT_WR)
            request.settimeout(2.0)
            while request.recv(65536):
                pass
        except OSError:
            pass
        self.close_request(request)


def serve(plan: Path | None, port: int = 8765, roots=None, open_browser: bool = False,
          project: Path | None = None, token: bool = False):
    """token=True : l'API exige le jeton de session, transmis par l'URL renvoyée (« ?t=… »)
    puis gardé en cookie. httpd.state donne accès à l'état (changement de plan)."""
    if plan is None:
        pr = load_project(project)
        plan = Path(pr.plan) if pr.plan else Path("out/plan.drawio")
    state = AppState(plan, roots or ["library", "local_data"], project)
    if token:
        state.token = secrets.token_urlsafe(24)
    httpd = LocalServer(("127.0.0.1", port), make_handler(state))
    httpd.state = state
    url = f"http://127.0.0.1:{httpd.server_address[1]}/" + (f"?t={state.token}" if token else "")
    if open_browser:
        webbrowser.open(url)
    return httpd, url


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="wabdrawio-app")
    ap.add_argument("plan", nargs="?", help="plan .drawio (défaut : celui du projet, sinon out/plan.drawio)")
    ap.add_argument("--project", help="projet YAML (catégories de fils, instances, plan)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="ouvre le navigateur par défaut")
    args = ap.parse_args(argv)
    httpd, url = serve(Path(args.plan) if args.plan else None, args.port, open_browser=args.open,
                       project=Path(args.project) if args.project else None)
    print(f"WABdrawio : {url} - Ctrl+C pour arrêter")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
