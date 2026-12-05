"""Construction d'un plan de projet : cartes, bornes, folios et cartouche.

Utilisé par la ligne de commande (`wabdrawio plan`) et par l'application.
Régénérer un plan existant conserve tout ce que le dessinateur a fait :
positions des cartes (y compris sur un autre folio), fils, textes ajoutés.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .drawio.board import BoardDrawing, draw_board_detailed, draw_board_simplified
from .drawio.folio import apply_folios, folio_scale_of, needed_scale
from .drawio.layout import Placement, pages_of_kind, place
from .drawio.terminals import draw_terminal
from .model import Library, Project


@dataclass
class PlanReport:
    scale: float
    placed: list[tuple[str, Placement]] = field(default_factory=list)   # (libellé, placement)
    warnings: list[str] = field(default_factory=list)


def plan_scale(pages: list, lib: Library, project: Project, render: str = "ports") -> float:
    """Échelle des folios : celle du projet, sinon celle du plan existant, sinon calculée."""
    if project.folio_scale:
        return project.folio_scale
    if pages and any(n.startswith(("Câblage", "Synoptique")) for n, _ in pages):
        return folio_scale_of(pages[0][1])
    sizes = []
    for inst in project.instances:
        board = lib.boards.get(inst.board)
        if board and board.connectors:
            d = draw_board_detailed(lib, board, inst.instance, render=render)
            sizes.append((d.width, d.height))
    return needed_scale(sizes)


def _add(report: PlanReport, pages: list, label: str, drawing: BoardDrawing, kind: str, scale: float) -> None:
    pl = place(pages, drawing, kind, scale)
    report.placed.append((label, pl))
    if pl.oversize:
        report.warnings.append(f"{label} dépasse la zone de dessin d'un folio à l'échelle {scale:g} "
                               f"({drawing.width:.0f} x {drawing.height:.0f} px) : posée seule sur {pl.page}")


def build_plan(pages: list, lib: Library, project: Project, render: str = "ports", lang: str = "en",
               scale: Optional[float] = None) -> PlanReport:
    scale = scale or plan_scale(pages, lib, project, render)
    report = PlanReport(scale)
    for inst in project.instances:
        board = lib.boards.get(inst.board)
        if board is None:
            report.warnings.append(f"{inst.instance} : carte {inst.board} absente de la bibliothèque")
            continue
        if board.connectors:
            _add(report, pages, f"{inst.instance} ({inst.board})",
                 draw_board_detailed(lib, board, inst.instance, render=render, lang=lang), "wiring", scale)
        _add(report, pages, f"{inst.instance} ({inst.board}) synoptique",
             draw_board_simplified(board, inst.instance, lang=lang), "synoptic", scale)
    for term in project.terminals:
        if term.page in ("wiring", "both"):
            _add(report, pages, f"borne {term.id}", draw_terminal(term), "wiring", scale)
        if term.page in ("synoptic", "both"):
            _add(report, pages, f"borne {term.id} synoptique", draw_terminal(term, id_prefix="syn"), "synoptic", scale)
    finish(pages, project, scale)
    return report


def finish(pages: list, project: Project, scale: float) -> None:
    """Ordre des folios (câblage puis synoptique) et cartouches à jour."""
    wiring = [pages[i] for i in pages_of_kind(pages, "wiring")]
    synoptic = [pages[i] for i in pages_of_kind(pages, "synoptic")]
    others = [p for p in pages if p not in wiring and p not in synoptic]
    pages[:] = wiring + synoptic + others
    apply_folios(pages, project, scale)
