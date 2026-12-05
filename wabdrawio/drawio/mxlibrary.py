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

from ..model import Library
from .board import draw_board_detailed, draw_board_simplified
from .connector import Render, draw_connector
from .core import compress, graph_model


def _entry(title: str, cells, w: float, h: float) -> dict:
    model = graph_model(cells)
    xml = ET.tostring(model, encoding="unicode")
    return {"xml": compress(xml), "w": round(w, 2), "h": round(h, 2), "title": title,
            "aspect": "fixed"}


def build_library(lib: Library, board_ids: Optional[list[str]] = None,
                  render: Render = "table", lang: str = "en") -> str:
    entries = []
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
