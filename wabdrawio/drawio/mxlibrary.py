"""Bibliothèque draw.io (« Fichier > Ouvrir une bibliothèque ») générée.

Une entrée par carte (vue détaillée, vue simplifiée) et par connecteur.
Attention : draw.io régénère les identifiants à l'insertion depuis une
bibliothèque ; l'identité d'une broche est donc portée par ses données
(`wab_pin`), que le relecteur utilise en priorité.
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from ..model import Library, Project
from .board import draw_board_detailed, draw_board_simplified
from .connector import Render, draw_connector
from .core import compress, graph_model
from .terminals import offpage_template_cells


def _entry(title: str, cells, w: float, h: float) -> dict:
    model = graph_model(cells)
    xml = ET.tostring(model, encoding="unicode")
    return {"xml": compress(xml), "w": round(w, 2), "h": round(h, 2), "title": title,
            "aspect": "fixed"}


def wire_template_entries(project: Project) -> list[dict]:
    """Un modèle de fil par catégorie : à glisser puis accrocher aux deux broches."""
    entries = []
    for cat in project.categories:
        model = graph_model([])
        root = model.find("root")
        obj = ET.SubElement(root, "object", {"label": "", "wab_category": cat.id, "id": "2"})
        cell = ET.SubElement(obj, "mxCell", {"style": cat.edge_style(), "parent": "1", "edge": "1"})
        g = ET.SubElement(cell, "mxGeometry", {"width": "120", "relative": "1", "as": "geometry"})
        ET.SubElement(g, "mxPoint", {"y": "10", "as": "sourcePoint"})
        ET.SubElement(g, "mxPoint", {"x": "120", "y": "10", "as": "targetPoint"})
        entries.append({"xml": compress(ET.tostring(model, encoding="unicode")), "w": 120, "h": 20,
                        "title": f"{cat.label} ({cat.numbers[0]}-{cat.numbers[1]})"})
    entries.append(_entry("Renvoi de folio (même libellé sur les deux folios)", offpage_template_cells(), 30, 30))
    return entries


def board_entries(lib: Library, board_ids: Optional[list[str]] = None,
                  render: Render = "ports", lang: str = "en") -> list[dict]:
    entries = []
    for bid in board_ids or sorted(lib.boards):
        board = lib.boards[bid]
        if not board.connectors:
            continue
        d = draw_board_detailed(lib, board, render=render, lang=lang)
        entries.append(_entry(f"{board.title(lang)} {bid} - câblage", d.cells, d.width, d.height))
        s = draw_board_simplified(board, lang=lang)
        entries.append(_entry(f"{board.title(lang)} {bid} - synoptique", s.cells, s.width, s.height))
    return entries


def drawio_config_libraries(lib: Library, project: Project, lang: str = "en") -> dict:
    """Bloc de configuration draw.io (action « configure ») : sections WABdrawio de la barre de formes."""
    return {
        "libraries": [{
            "title": {"main": "WABdrawio"},
            "entries": [
                {"id": "wabfils", "title": {"main": "Fils (catégories)"},
                 "libs": [{"title": {"main": "Fils"}, "data": wire_template_entries(project)}]},
                {"id": "wabcartes", "title": {"main": "Cartes"},
                 "libs": [{"title": {"main": "Cartes"}, "data": board_entries(lib, lang=lang)}]},
            ]}],
        "defaultLibraries": "wabfils;wabcartes;general",
    }


def build_library(lib: Library, board_ids: Optional[list[str]] = None,
                  render: Render = "ports", lang: str = "en",
                  project: Optional[Project] = None) -> str:
    entries = wire_template_entries(project) if project else []
    for bid in board_ids or sorted(lib.boards):
        board = lib.boards[bid]
        d = draw_board_detailed(lib, board, render=render, lang=lang)
        entries.append(_entry(f"{board.title(lang)} {bid} - détaillée", d.cells, d.width, d.height))
        s = draw_board_simplified(board, lang=lang)
        entries.append(_entry(f"{board.title(lang)} {bid} - synoptique", s.cells, s.width, s.height))
        for conn in board.connectors:
            c = draw_connector(board.default_prefix, conn, lib.connector_types[conn.type], render=render)
            entries.append(_entry(f"{board.default_prefix}-{conn.ref} ({bid})", c.cells, c.width, c.height))
    return "<mxlibrary>" + json.dumps(entries, ensure_ascii=False) + "</mxlibrary>"


def write_library(path: str | Path, lib: Library, **kw) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_library(lib, **kw), encoding="utf-8")
    return path
