"""Vues d'une carte : détaillée (plan de câblage) et simplifiée (synoptique)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..model import BoardType, Library
from .connector import Render, draw_connector
from .core import Cell, Geometry, make_id, style

PAD = 20
TITLE_H = 44
GAP_X = 30
GAP_Y = 24
MAX_COL_H = 700


@dataclass
class BoardDrawing:
    cells: list[Cell]
    width: float
    height: float
    root_id: str


def _board_data(board: BoardType, instance: str, view: str) -> dict[str, str]:
    return {"wab_type": "board", "wab_view": view, "wab_board": board.id,
            "wab_instance": instance, "schematic": board.schematic or "",
            "revision": board.revision or ""}


def _title(board: BoardType, lang: str, location: Optional[str] = None) -> str:
    where = f'<font color="#7F00FF">{location}</font> ' if location else ""
    return f"{where}<b>{board.title(lang)}</b><br>{board.id}"


def draw_board_detailed(lib: Library, board: BoardType, instance: Optional[str] = None,
                        x: float = 0, y: float = 0, parent: str = "1",
                        render: Render = "ports", lang: str = "en", k: float = 1.0,
                        aliases: Optional[dict[str, str]] = None,
                        location: Optional[str] = None) -> BoardDrawing:
    """Cadre bleu pointillé + une table par connecteur, rangées en colonnes.
    k : taille d'affichage des connecteurs (1 = 100 %)."""
    instance = instance or board.default_prefix
    root_id = make_id("board", instance)
    inner: list[Cell] = []
    pad, title_h = PAD * k, TITLE_H * k
    gap_x, gap_y, max_col_h = GAP_X * k, GAP_Y * k, MAX_COL_H * k

    col_x, col_y, col_w = pad, title_h, 0.0
    max_x, max_y = 0.0, 0.0
    for conn in board.connectors:
        ctype = lib.connector_types[conn.type]
        d = draw_connector(instance, conn, ctype, 0, 0, parent=root_id, render=render, k=k,
                           alias=(aliases or {}).get(f"{instance}-{conn.ref}", ""))
        if col_y > title_h and col_y + d.height > max_col_h:
            col_x += col_w + gap_x
            col_y, col_w = title_h, 0.0
        d.cells[0].geometry.x, d.cells[0].geometry.y = round(col_x, 1), round(col_y, 1)
        inner.extend(d.cells)
        col_y += d.height + gap_y
        col_w = max(col_w, d.width)
        max_x = max(max_x, col_x + d.width)
        max_y = max(max_y, col_y)

    w = round(max(max_x + pad, 260 * k), 1)
    h = round(max(max_y + pad - gap_y, title_h + 40 * k), 1)
    frame = Cell(
        id=root_id, parent=parent, value=_title(board, lang, location),
        style=style("rounded=0", html=1, whiteSpace="wrap", container=1, collapsible=0,
                    recursiveResize=0, connectable=0, dashed=1, dashPattern="8 4", fillColor="none",
                    strokeColor="#0000FF", fontColor="#0000FF", verticalAlign="top",
                    align="left", spacingLeft=8, spacingTop=4, fontSize=round(13 * max(k, 0.8), 1)),
        geometry=Geometry(x, y, w, h),
        data=dict(_board_data(board, instance, "detailed"), connector_scale=f"{k:g}",
                  **({"wab_location": location} if location else {})))
    return BoardDrawing([frame] + inner, w, h, root_id)


PORT_W = 150
PORT_H = 22


def draw_board_simplified(board: BoardType, instance: Optional[str] = None,
                          x: float = 0, y: float = 0, parent: str = "1",
                          lang: str = "en", location: Optional[str] = None) -> BoardDrawing:
    """Bloc de synoptique : cadre, titre, un port par connecteur sur le bord droit.

    Le bloc se place à la main ; il reste lié à sa carte par ses données
    (wab_board / wab_instance) et chaque port par wab_port.
    """
    instance = instance or board.default_prefix
    root_id = make_id("synbox", instance)
    n = max(len(board.connectors), 1)
    h = TITLE_H + n * (PORT_H + 8) + 10
    w = 300
    cells = [Cell(
        id=root_id, parent=parent, value=_title(board, lang, location),
        style=style("rounded=0", html=1, whiteSpace="wrap", container=1, collapsible=0,
                    recursiveResize=0, connectable=0, dashed=1, fillColor="none", strokeColor="#000000",
                    verticalAlign="top", align="left", spacingLeft=8, spacingTop=4),
        geometry=Geometry(x, y, w, h),
        data=_board_data(board, instance, "simplified"))]
    for i, conn in enumerate(board.connectors):
        label = f"<b>{instance}-{conn.ref}</b>"
        if conn.group or conn.function:
            label += f" {conn.group or conn.function}"
        cells.append(Cell(
            id=make_id("port", instance, conn.ref), parent=root_id, value=label,
            style=style("rounded=1", html=1, whiteSpace="wrap", fontSize=10, align="left",
                        spacingLeft=4, fillColor="#F5F5F5", strokeColor="#666666",
                        points="[[1,0.5],[0,0.5]]"),
            geometry=Geometry(w - PORT_W, TITLE_H + i * (PORT_H + 8), PORT_W, PORT_H),
            data={"wab_type": "port", "wab_port": f"{instance}-{conn.ref}",
                  "group": conn.group or ""}))
    return BoardDrawing(cells, w, h, root_id)
