"""Import d'une liste de fils (Excel / CSV) dans un plan existant (EF-08).

Le dessin reste la référence (D2) : l'import sert à reprendre une liste
existante (plan AutoSketch, tableur) ou à saisir en masse. Colonnes par défaut
= celles de l'export WABdrawio, ce qui permet l'aller-retour :

    N° | De | Vers | Catégorie | Signal retenu

* « De » / « Vers » : broche (`LV-P3/A6`, `J3/1`) ou borne (`X1`) déjà posées dans le plan.
* N° « 201.1 », « 201.2 »… : conducteurs d'une nappe 1:1 ; seule la ligne « .1 »
  crée le fil (de broche 1 à broche 1).
* Fil entre deux folios : deux moitiés terminées par des renvois « R<n> ».
* Un numéro déjà présent dans le plan est ignoré (signalé).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

from .drawio.reader import abs_rect, index_cells
from .drawio.terminals import OFFPAGE_STYLE
from .drawio.wires import all_logical_wires, is_wiring_page
from .importers import read_table
from .model import Project

COLUMNS = {"number": "N°", "a": "De", "b": "Vers", "category": "Catégorie", "signal": "Signal retenu"}


@dataclass
class WireImportReport:
    added: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _endpoints(pages: list) -> dict[str, tuple[int, str]]:
    out = {}
    for k, (name, model) in enumerate(pages):
        if not is_wiring_page(name):
            continue
        for c in index_cells(model).values():
            ref = c.data.get("wab_pin") or c.data.get("wab_term")
            if ref and c.data.get("wab_type") in ("pin", "terminal"):
                out.setdefault(ref, (k, c.id))
    return out


def _category_id(project: Project, value: str) -> Optional[str]:
    v = (value or "").strip()
    if not v:
        return None
    for c in project.categories:
        if v in (c.id, c.label):
            return c.id
    return None


def _edge(root, eid: str, src: str, tgt: str, attrs: dict) -> None:
    obj = ET.SubElement(root, "object", {"label": "", **attrs, "id": eid})
    c = ET.SubElement(obj, "mxCell", {"style": "edgeStyle=orthogonalEdgeStyle;endArrow=none;", "parent": "1",
                                      "edge": "1", "source": src, "target": tgt})
    ET.SubElement(c, "mxGeometry", {"relative": "1", "as": "geometry"})


def _offpage(root, oid: str, key: str, x: float, y: float) -> None:
    obj = ET.SubElement(root, "object", {"label": key, "wab_type": "offpage", "id": oid})
    c = ET.SubElement(obj, "mxCell", {"style": OFFPAGE_STYLE, "parent": "1", "vertex": "1"})
    ET.SubElement(c, "mxGeometry", {"x": f"{x:.0f}", "y": f"{y:.0f}", "width": "30", "height": "30", "as": "geometry"})


def import_wires(pages: list, rows: list[dict[str, str]], project: Project,
                 columns: Optional[dict[str, str]] = None) -> WireImportReport:
    cols = {**COLUMNS, **(columns or {})}
    if rows:
        missing = [cols[k] for k in ("number", "a", "b") if cols[k] not in rows[0]]
        if missing:
            raise ValueError(f"colonnes absentes : {missing} (colonnes : {list(rows[0])})")
    rep = WireImportReport()
    ends = _endpoints(pages)
    existing, _ = all_logical_wires(pages)
    used = {w.number for w in existing if w.number is not None}
    for line, row in enumerate(rows, start=2):
        raw = (row.get(cols["number"]) or "").strip()
        a, b = (row.get(cols["a"]) or "").strip(), (row.get(cols["b"]) or "").strip()
        if not raw or not a or not b:
            continue
        base, _, conductor = raw.partition(".")
        if conductor and conductor != "1":
            continue                                   # conducteurs 2..n d'une nappe : implicites
        if not base.isdigit():
            rep.errors.append(f"ligne {line} : numéro « {raw} » invalide")
            continue
        n = int(base)
        if n in used:
            rep.skipped.append(f"{n} : déjà dans le plan")
            continue
        missing = [e for e in (a, b) if e not in ends]
        if missing:
            rep.errors.append(f"ligne {line} (fil {n}) : {', '.join(missing)} absent(s) du plan")
            continue
        attrs = {"wab_wire": str(n)}
        cat = _category_id(project, row.get(cols["category"], ""))
        if cat:
            attrs["wab_category"] = cat
        signal = (row.get(cols["signal"]) or "").strip()
        if signal and signal not in ("dérogation", "écart accepté"):
            attrs["wab_signal"] = signal
        (ka, ida), (kb, idb) = ends[a], ends[b]
        if ka == kb:
            _edge(pages[ka][1].find("root"), f"imp_{n}", ida, idb, attrs)
        else:
            key = f"R{n}"
            for k, cid, side in ((ka, ida, "a"), (kb, idb, "b")):
                model = pages[k][1]
                cells = index_cells(model)
                x, y, w, h = abs_rect(cells, cid)
                root = model.find("root")
                _offpage(root, f"imp_{n}_{side}_off", key, x - 90, y - 5)
                src, tgt = (cid, f"imp_{n}_{side}_off")
                _edge(root, f"imp_{n}_{side}", src, tgt, attrs)
        used.add(n)
        rep.added.append(f"{n} : {a} - {b}")
    return rep


def import_wires_file(pages: list, path: str, project: Project, sheet: Optional[str] = None,
                      columns: Optional[dict[str, str]] = None) -> WireImportReport:
    return import_wires(pages, read_table(path, sheet or None), project, columns)
