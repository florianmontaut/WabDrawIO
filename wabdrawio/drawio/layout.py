"""Placement des cartes et des bornes sur les folios, et régénération en place.

* Un dessin déjà présent dans le plan (même identifiant racine, sur n'importe
  quel folio) est régénéré à sa place : le dessinateur peut déplacer une carte
  d'un folio à l'autre, elle y reste.
* Un dessin nouveau est posé au premier emplacement libre de la zone de dessin
  des folios du bon type ; s'il n'y en a pas, un folio est ajouté.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .board import BoardDrawing
from .core import graph_model
from .folio import FOLIO_LAYER, FolioGeometry, Rect
from .merge import MergeReport, merge_board_into_pages
from .reader import index_cells

KIND_PREFIX = {"wiring": "Câblage", "synoptic": "Synoptique"}
GAP = 30


def pages_of_kind(pages: list, kind: str) -> list[int]:
    prefix = KIND_PREFIX[kind]
    return [i for i, (name, _) in enumerate(pages) if name.startswith(prefix)]


def locate(pages: list, root_id: str) -> Optional[int]:
    for i, (_, model) in enumerate(pages):
        if any(c.get("id") == root_id for c in model.find("root")):
            return i
    return None


def occupied(model) -> list[Rect]:
    """Rectangles des sommets de premier niveau du dessin (hors cartouche et DRC)."""
    out = []
    cells = index_cells(model)
    for c in cells.values():
        if c.edge or c.parent in (None, "0") or c.parent == FOLIO_LAYER or c.parent.startswith("wab:layer"):
            continue
        parent = cells.get(c.parent)
        if parent is None or parent.parent != "0":  # seulement les enfants directs d'un calque
            continue
        cell = c.elem if c.elem.tag == "mxCell" else c.elem.find("mxCell")
        g = cell.find("mxGeometry") if cell is not None else None
        if g is not None:
            out.append(Rect(float(g.get("x", 0)), float(g.get("y", 0)),
                            float(g.get("width", 0)), float(g.get("height", 0))))
    return out


def find_spot(taken: list[Rect], w: float, h: float, area: Rect, step: float) -> Optional[tuple[float, float]]:
    """Premier emplacement libre (balayage ligne par ligne, de gauche à droite)."""
    if w > area.w or h > area.h:
        return None
    y = area.y
    while y + h <= area.bottom:
        x = area.x
        while x + w <= area.right:
            cand = Rect(x, y, w, h)
            hit = next((t for t in taken if cand.overlaps(t, GAP)), None)
            if hit is None:
                return x, y
            x = max(x + step, hit.right + GAP)
        y += step
    return None


@dataclass
class Placement:
    page: str
    report: MergeReport
    oversize: bool = False


def new_page(pages: list, kind: str, scale: float, fmt: str = "A3") -> int:
    n = len(pages_of_kind(pages, kind)) + 1
    pw, ph = FolioGeometry(scale, fmt).page
    model = graph_model([], page_w=round(pw), page_h=round(ph))
    # les folios de câblage avant ceux de synoptique
    if kind == "wiring":
        idx = max(pages_of_kind(pages, "wiring"), default=-1) + 1
    else:
        idx = len(pages)
    pages.insert(idx, (f"{KIND_PREFIX[kind]} {n}", model))
    return idx


def place(pages: list, drawing: BoardDrawing, kind: str, scale: float, fmt: str = "A3",
          relayout: bool = False) -> Placement:
    """Régénère en place, ou pose au premier emplacement libre (nouveau folio si besoin).
    relayout : les connecteurs reprennent leur disposition calculée (après un changement de taille)."""
    where = locate(pages, drawing.root_id)
    if where is not None:
        rep = merge_board_into_pages(pages, drawing, where, keep_connectors=not relayout)
        return Placement(pages[where][0], rep)
    g = FolioGeometry(scale, fmt)
    area = g.work
    oversize = drawing.width > area.w or drawing.height > area.h
    if not oversize:
        for i in pages_of_kind(pages, kind):
            spot = find_spot(occupied(pages[i][1]), drawing.width, drawing.height, area, 20 * scale)
            if spot:
                rep = merge_board_into_pages(pages, drawing, i, spot)
                return Placement(pages[i][0], rep)
    i = new_page(pages, kind, scale, fmt)
    rep = merge_board_into_pages(pages, drawing, i, (area.x, area.y))
    return Placement(pages[i][0], rep, oversize)
