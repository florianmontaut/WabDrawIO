"""Relecture d'un plan draw.io : le dessin fait foi pour les fils (décision D2).

On retrouve chaque broche par ses données (`wab_pin`) plutôt que par son
identifiant, car draw.io renomme les cellules copiées ou insérées depuis une
bibliothèque.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .core import read_models


@dataclass
class CellInfo:
    id: str
    parent: Optional[str]
    style: str
    value: str
    edge: bool
    source: Optional[str]
    target: Optional[str]
    data: dict[str, str] = field(default_factory=dict)
    elem: Optional[ET.Element] = None  # élément racine (object ou mxCell)


def index_cells(model: ET.Element) -> dict[str, CellInfo]:
    root = model.find("root")
    out: dict[str, CellInfo] = {}
    for child in list(root):
        if child.tag == "mxCell":
            cell, data, value = child, {}, child.get("value", "")
        else:  # <object>, <UserObject>
            cell = child.find("mxCell")
            if cell is None:
                continue
            data = {k: v for k, v in child.attrib.items() if k not in ("id", "label")}
            value = child.get("label", "")
        cid = child.get("id")
        out[cid] = CellInfo(cid, cell.get("parent"), cell.get("style", ""), value,
                            cell.get("edge") == "1", cell.get("source"), cell.get("target"),
                            data, child)
    return out


def abs_rect(cells: dict[str, CellInfo], cid: str) -> tuple[float, float, float, float]:
    """Position absolue (x, y, largeur, hauteur) d'un sommet sur sa page."""
    x = y = w = h = 0.0
    cur = cells.get(cid)
    first = True
    while cur is not None and cur.parent not in (None, "0"):
        cell = cur.elem if cur.elem.tag == "mxCell" else cur.elem.find("mxCell")
        g = cell.find("mxGeometry") if cell is not None else None
        if g is not None and g.get("relative") != "1":
            x += float(g.get("x", 0))
            y += float(g.get("y", 0))
            if first:
                w, h = float(g.get("width", 0)), float(g.get("height", 0))
        first = False
        parent = cells.get(cur.parent)
        if parent is None or parent.parent == "0":  # calque atteint
            break
        cur = parent
    return x, y, w, h


def pin_of(cells: dict[str, CellInfo], cid: Optional[str]) -> Optional[str]:
    """Extrémité de fil portée par la cellule : broche `LV-P3/A6` ou borne externe `X1`.
    Le nom d'une broche renvoie à sa broche."""
    c = cells.get(cid) if cid else None
    if c is None:
        return None
    if "wab_pin" in c.data:
        return c.data["wab_pin"]
    if "wab_term" in c.data:
        return c.data["wab_term"]
    if c.id.startswith("wab:pinname:"):
        num = cells.get(c.id.replace("wab:pinname:", "wab:pin:", 1))
        return num.data.get("wab_pin") if num else None
    return None


@dataclass
class Wire:
    id: str
    a: Optional[str]
    b: Optional[str]
    label: str
    page: str

    @property
    def complete(self) -> bool:
        return bool(self.a and self.b)


def extract_wires(path_or_text: str | Path) -> list[Wire]:
    wires = []
    for page, model in read_models(path_or_text):
        cells = index_cells(model)
        labels: dict[str, list[str]] = {}
        for c in cells.values():  # étiquettes posées sur une arête (hors renvois :a / :b)
            parent = cells.get(c.parent or "")
            if parent and parent.edge and c.value and not c.id.endswith((":a", ":b")):
                labels.setdefault(parent.id, []).append(c.value)
        for c in cells.values():
            if not c.edge:
                continue
            label = c.data.get("wab_wire") or " ".join([c.value] + labels.get(c.id, [])).strip()
            wires.append(Wire(c.id, pin_of(cells, c.source), pin_of(cells, c.target), label, page))
    return wires
