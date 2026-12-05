"""Régénération / insertion d'une carte dans un plan existant, sans perdre le dessin.

* La carte (cadre + connecteurs) est remplacée par sa nouvelle version.
* Le cadre garde sa position ; les connecteurs gardent leur position dans le
  cadre quand ils existaient déjà.
* Tout le reste (fils, textes, autres cartes) est conservé tel quel. Les fils
  restent accrochés grâce aux identifiants déterministes des broches ; ceux
  dont la broche a disparu sont signalés.
* Une carte absente du plan est ajoutée à droite du dessin existant.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .board import BoardDrawing
from .core import Geometry, graph_model, mxfile, read_models, to_string
from .reader import index_cells


@dataclass
class MergeReport:
    replaced: bool
    page: str = ""
    kept_positions: list[str] = field(default_factory=list)
    orphan_wires: list[str] = field(default_factory=list)


def _descendants(cells, root_id: str) -> set[str]:
    children: dict[str, list[str]] = {}
    for c in cells.values():
        children.setdefault(c.parent or "", []).append(c.id)
    out, frontier = {root_id}, [root_id]
    while frontier:
        for cid in children.get(frontier.pop(), []):
            if cid not in out:
                out.add(cid)
                frontier.append(cid)
    return out


def _geom(info) -> Optional[ET.Element]:
    cell = info.elem if info.elem.tag == "mxCell" else info.elem.find("mxCell")
    return cell.find("mxGeometry") if cell is not None else None


def _free_x(cells) -> float:
    right = 0.0
    for c in cells.values():
        if c.parent == "1" and not c.edge:
            g = _geom(c)
            if g is not None:
                right = max(right, float(g.get("x", 0)) + float(g.get("width", 0)))
    return right + 40 if right else 40


def merge_board_into_pages(pages: list, drawing: BoardDrawing,
                           page: int | str = 0,
                           position: Optional[tuple[float, float]] = None,
                           keep_connectors: bool = True) -> MergeReport:
    """Fusionne dans une liste [(nom, mxGraphModel)] (modifiée en place).
    keep_connectors=False : les connecteurs reprennent la disposition calculée
    (utile après un changement de taille d'affichage) ; le cadre garde sa place."""
    if isinstance(page, str):
        idx = next((i for i, (n, _) in enumerate(pages) if n == page), None)
        if idx is None:
            pages.append((page, graph_model([])))
            idx = len(pages) - 1
    else:
        idx = page
    name, model = pages[idx]
    root = model.find("root")
    cells = index_cells(model)
    report = MergeReport(replaced=drawing.root_id in cells, page=name)

    new_cells = list(drawing.cells)
    if report.replaced:
        old = _descendants(cells, drawing.root_id)
        ratio = _scale_ratio(cells[drawing.root_id].data, new_cells[0].data)
        for nc in new_cells:
            is_root = nc.id == drawing.root_id
            keep = is_root or (keep_connectors and nc.id.startswith("wab:conn:"))
            if keep and nc.id in old:
                g = _geom(cells[nc.id])
                if g is not None and nc.geometry is not None:
                    x, y = float(g.get("x", 0)), float(g.get("y", 0))
                    if not is_root:     # taille modifiée : homothétie autour du coin haut-gauche de la carte
                        x, y = round(x * ratio, 1), round(y * ratio, 1)
                    nc.geometry = Geometry(x, y, nc.geometry.width, nc.geometry.height)
                    report.kept_positions.append(nc.id)
        for cid in old:
            if cid in cells and not cells[cid].edge:
                root.remove(cells[cid].elem)
        _fit_frame(new_cells, drawing.root_id)
    else:
        frame = new_cells[0]
        x, y = position if position else (_free_x(cells), 40)
        frame.geometry = Geometry(x, y, frame.geometry.width, frame.geometry.height)

    # cellules périmées de même identifiant (ex. table sortie de son connecteur dans draw.io)
    new_ids = {nc.id for nc in new_cells}
    for child in list(root):
        if child.get("id") in new_ids:
            cell = child if child.tag == "mxCell" else child.find("mxCell")
            if cell is None or cell.get("edge") != "1":
                root.remove(child)
    for nc in new_cells:
        root.append(nc.to_xml())

    remaining = index_cells(model)
    for c in remaining.values():
        if c.edge and any(end and end not in remaining for end in (c.source, c.target)):
            report.orphan_wires.append(c.id)
    return report


def _scale_ratio(old: dict, new: dict) -> float:
    """Rapport des tailles d'affichage des connecteurs (nouvelle / ancienne), 1 si inconnu."""
    try:
        k_old, k_new = float(old.get("connector_scale", "")), float((new or {}).get("connector_scale", ""))
    except ValueError:
        return 1.0
    return k_new / k_old if k_old > 0 and k_new > 0 else 1.0


def _fit_frame(cells: list, root_id: str, pad: float = 20) -> None:
    """Agrandit le cadre de la carte si un connecteur (déplacé à la main) en dépasse."""
    frame = next((c for c in cells if c.id == root_id), None)
    if frame is None or frame.geometry is None:
        return
    kids = [c for c in cells if c.parent == root_id and c.geometry is not None]
    if not kids:
        return
    def extent(k):
        r, b = k.geometry.x + k.geometry.width, k.geometry.y + k.geometry.height
        for g in cells:  # enfants débordants (libellé sous un connecteur)
            if g.parent == k.id and g.geometry is not None and not g.geometry.relative:
                r = max(r, k.geometry.x + g.geometry.x + g.geometry.width)
                b = max(b, k.geometry.y + g.geometry.y + g.geometry.height)
        return r, b
    right = max(extent(k)[0] for k in kids) + pad
    bottom = max(extent(k)[1] for k in kids) + pad
    g = frame.geometry
    frame.geometry = Geometry(g.x, g.y, max(g.width, right), max(g.height, bottom))


def merge_board(path: str | Path, drawing: BoardDrawing, page: int | str = 0) -> MergeReport:
    path = Path(path)
    pages = read_models(path)
    report = merge_board_into_pages(pages, drawing, page)
    path.write_text(to_string(mxfile(pages)), encoding="utf-8")
    return report
