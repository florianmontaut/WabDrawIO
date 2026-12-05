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

from .model import BoardType, ConnectorType, Library, Project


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
                lib.sources[f"type:{ct.id}"] = str(f)
        for f in sorted((root / "boards").glob("*.yaml")):
            data = _read_yaml(f).get("board_type")
            if not data:
                raise LibraryError(f"{f}: clé 'board_type' absente")
            try:
                board = BoardType(**data)
            except Exception as exc:
                raise LibraryError(f"{f}: {exc}") from exc
            lib.boards[board.id] = board
            lib.sources[f"board:{board.id}"] = str(f)
    return lib


DEFAULT_PROJECT = Path(__file__).resolve().parents[1] / "library" / "projects" / "default.yaml"


def load_project(path: str | Path | None = None) -> Project:
    """Charge un projet ; sans chemin, le projet par défaut (catégories de fils seules).

    Un projet peut hériter des catégories d'un autre fichier : `categories_from: default.yaml`.
    """
    path = Path(path) if path else DEFAULT_PROJECT
    data = _read_yaml(path).get("project")
    if not data:
        raise LibraryError(f"{path}: clé 'project' absente")
    extra = data.pop("categories_extra", None) or []   # catégories propres, ajoutées aux héritées
    base = data.pop("categories_from", None)
    if base and not data.get("categories"):
        base_path = (path.parent / base) if not Path(base).is_absolute() else Path(base)
        if not base_path.exists():
            base_path = DEFAULT_PROJECT.parent / base
        base_data = _read_yaml(base_path)["project"]
        data["categories"] = base_data.get("categories", [])
        data.setdefault("default_category", base_data.get("default_category", "signal"))
    data["categories"] = list(data.get("categories") or []) + list(extra)
    data["libraries"] = [str(lib if Path(lib).is_absolute() else (path.parent / lib).resolve())
                         for lib in data.get("libraries") or []]
    try:
        return Project(**data)
    except Exception as exc:
        raise LibraryError(f"{path}: {exc}") from exc


EXTERNAL_BOARD = "__ext__"


def with_externals(lib: Library, project: Project) -> Library:
    """Bibliothèque complétée des connecteurs externes et des borniers du projet (carte
    virtuelle « __ext__ », instance vide : broches « J3/1 », bornes « X10/1 »)."""
    conns = project.external_connectors()
    if not conns or EXTERNAL_BOARD in lib.boards:
        return lib
    ext = BoardType(id=EXTERNAL_BOARD, name={"fr": "Connecteurs externes", "en": "External connectors"},
                    default_prefix="", connectors=conns)
    types = {**lib.connector_types, **{tb.type_id: tb.connector_type() for tb in project.terminal_blocks}}
    return lib.model_copy(update={"boards": {**lib.boards, EXTERNAL_BOARD: ext}, "connector_types": types})
