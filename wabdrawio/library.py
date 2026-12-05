"""Chargement de la bibliothèque depuis des dossiers YAML.

Organisation attendue (plusieurs racines possibles, ex. `library/` versionnée
et `local_data/` confidentielle) :

    <racine>/connectors/*.yaml   -> liste de ConnectorType (clé `connector_types`)
    <racine>/boards/*.yaml       -> un BoardType par fichier (clé `board_type`)
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable

import yaml

from .model import BoardType, ConnectorType, Library


class LibraryError(Exception):
    pass


def _read_yaml(path: Path):
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise LibraryError(f"{path}: YAML invalide : {exc}") from exc


def load_library(roots: Iterable[str | Path]) -> Library:
    lib = Library()
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        for f in sorted((root / "connectors").glob("*.yaml")):
            for item in _read_yaml(f).get("connector_types", []):
                try:
                    ct = ConnectorType(**item)
                except Exception as exc:
                    raise LibraryError(f"{f}: {exc}") from exc
                lib.connector_types[ct.id] = ct
        for f in sorted((root / "boards").glob("*.yaml")):
            data = _read_yaml(f).get("board_type")
            if not data:
                raise LibraryError(f"{f}: clé 'board_type' absente")
            try:
                board = BoardType(**data)
            except Exception as exc:
                raise LibraryError(f"{f}: {exc}") from exc
            lib.boards[board.id] = board
    return lib
