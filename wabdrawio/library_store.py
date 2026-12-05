"""Écriture dans la bibliothèque (dossier local ou partagé), sans bibliothécaire.

Comme la librairie de WABdigitizer : un fichier par objet, jamais de suppression
définitive (l'ancienne version part dans `_corbeille/<date>/`), conflits signalés
quand un identifiant existe déjà ailleurs.

    <bibliothèque>/connectors/<id>.yaml      un type de connecteur (clé connector_types)
    <bibliothèque>/boards/<id>.yaml          une carte ou un équipement (clé board_type)
    <bibliothèque>/_corbeille/<date>/...     versions remplacées ou supprimées
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
from pathlib import Path
from typing import Optional

import yaml

from .model import ConnectorType, Library

TRASH = "_corbeille"
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class LibraryConflict(Exception):
    """L'identifiant existe déjà dans un autre fichier de la bibliothèque."""


def safe_name(text: str) -> str:
    return _FORBIDDEN.sub("_", str(text)).strip().rstrip(". ")


def to_trash(folder: Path, path: Path, now: Optional[dt.datetime] = None) -> Path:
    """Déplace un fichier de la bibliothèque dans la corbeille datée (jamais de suppression)."""
    now = now or dt.datetime.now()
    dest = Path(folder) / TRASH / now.strftime("%Y-%m-%d_%H%M%S") / Path(path).relative_to(folder)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), dest)
    return dest


def connector_type_yaml(ctype: ConnectorType) -> str:
    data = ctype.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    data["id"], data["family"], data["n_points"] = ctype.id, ctype.family, ctype.n_points
    if ctype.pins:
        data["pins"] = [{"n": p.n, "name": p.name, "kind": p.kind.value} for p in ctype.pins]
    head = "# Type de connecteur WABdrawio (généré ; modifiable à la main)\n"
    return head + yaml.safe_dump({"connector_types": [data]}, allow_unicode=True, sort_keys=False)


def save_connector_type(folder: Path, ctype: ConnectorType, lib: Optional[Library] = None,
                        overwrite: bool = False) -> Path:
    """Écrit le type dans <bibliothèque>/connectors/<id>.yaml. Un identifiant déjà défini dans un
    autre fichier : LibraryConflict (sauf overwrite). Version précédente du même fichier : corbeille."""
    folder = Path(folder)
    path = folder / "connectors" / f"{safe_name(ctype.id)}.yaml"
    existing = (lib.sources.get(f"type:{ctype.id}") if lib else None)
    if existing and Path(existing).resolve() != path.resolve() and not overwrite:
        raise LibraryConflict(f"le type {ctype.id} existe déjà dans {existing}")
    if path.exists():
        if not overwrite:
            raise LibraryConflict(f"le type {ctype.id} existe déjà ({path})")
        to_trash(folder, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(connector_type_yaml(ctype), encoding="utf-8")
    return path


def writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / ".wab_ecriture"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False
