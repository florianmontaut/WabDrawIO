"""Bornes externes (X1, PE…) et renvois de folio.

* Borne : point de raccordement hors carte. Le cercle porte `wab_term` (« X1 »)
  et accepte les fils ; le repère s'affiche en rouge comme sur les plans AMI.
* Renvoi de folio : symbole « page suivante » portant un libellé libre (ex.
  « A »). Un fil qui change de folio est tracé en deux moitiés, chacune
  terminée sur un renvoi de même libellé : l'outil les apparie en un seul fil.
"""
from __future__ import annotations

from ..model import Terminal
from .board import BoardDrawing
from .core import Cell, Geometry, make_id, style

TERM_W, TERM_H = 110, 44
OFFPAGE_STYLE = ("shape=offPageConnector;whiteSpace=wrap;html=1;fontSize=10;fontStyle=1;"
                 "fillColor=#FFF2CC;strokeColor=#D6B656;rotation=0;")


def draw_terminal(term: Terminal, x: float = 0, y: float = 0, parent: str = "1",
                  id_prefix: str = "") -> BoardDrawing:
    """id_prefix distingue la copie de synoptique (« syn ») de celle du câblage."""
    make = lambda kind, *rest: make_id(id_prefix + kind, *rest)
    root_id = make("term", term.id)
    cells = [
        Cell(root_id, parent, "", style("group", container=1, collapsible=0, recursiveResize=0, connectable=0),
             Geometry(x, y, TERM_W, TERM_H), data={"wab_type": "terminal_group", "wab_term_group": term.id}),
        Cell(make("termtxt", term.id), root_id,
             (f'<font color="#7F00FF" style="font-size:11px">{term.location}</font> ' if term.location else "")
             + f"<b>{term.id}</b>",
             style("text", html=1, fontSize=16, fontColor="#FF0000", align="right", verticalAlign="middle", connectable=0),
             Geometry(0, 0, TERM_W - 24, 24)),
        Cell(make("termpt", term.id), root_id, "",
             style("ellipse", html=1, fillColor="#FFFFFF", strokeColor="#000000", strokeWidth=1.5,
                   perimeter="ellipsePerimeter", points="[[0,0.5],[1,0.5],[0.5,0],[0.5,1]]"),
             Geometry(TERM_W - 18, 5, 14, 14),
             data={"wab_type": "terminal", "wab_term": term.id, "signal_board": term.label or term.id}),
    ]
    if term.label:
        cells.append(Cell(make("termlbl", term.id), root_id, term.label,
                          style("text", html=1, fontSize=10, align="right", verticalAlign="top", connectable=0),
                          Geometry(0, 24, TERM_W - 4, 18)))
    return BoardDrawing(cells, TERM_W, TERM_H, root_id)


def offpage_template_cells(key: str = "A") -> list[Cell]:
    return [Cell("2", "1", key, OFFPAGE_STYLE, Geometry(0, 0, 30, 30), data={"wab_type": "offpage"})]
