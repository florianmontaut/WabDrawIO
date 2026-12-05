"""Copie dans le plan des objets de bibliothèque qu'il utilise (jalon J7).

Comme les symboles d'un schéma KiCad : le plan garde les définitions des cartes
et des types de connecteurs posés (cellule invisible `wab:library`). Il s'ouvre
partout, même sans la bibliothèque, et une modification de la bibliothèque
partagée ne change jamais un plan en silence :

* `effective_library(lib, pages)` : bibliothèque vue par le plan (ses copies
  priment sur la bibliothèque, les objets nouveaux viennent de la bibliothèque) ;
* `store_used(pages, lib)` : met à jour les copies des objets utilisés ;
* `library_changes(lib, pages)` : différences entre les copies et la bibliothèque ;
* `update_from_library(pages, lib, keys)` : reprend la version de la bibliothèque
  pour les objets choisis (la régénération redessine ensuite les cartes).
"""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .model import BoardType, ConnectorType, Library, Project

LIBRARY_ID = "wab:library"
EXTERNAL = "__ext__"


def _cell(pages: list) -> Optional[ET.Element]:
    for _, model in pages:
        for e in model.find("root"):
            if e.get("id") == LIBRARY_ID:
                return e
    return None


def embedded(pages: list) -> Library:
    """Copies enregistrées dans le plan (bibliothèque vide si aucune)."""
    e = _cell(pages)
    if e is None:
        return Library()
    try:
        data = json.loads(e.get("wab_library") or "{}")
        return Library(connector_types={k: ConnectorType(**v) for k, v in data.get("connector_types", {}).items()},
                       boards={k: BoardType(**v) for k, v in data.get("boards", {}).items()})
    except (ValueError, TypeError):
        return Library()


def _write(pages: list, copies: Library) -> None:
    # valeurs complètes : la relecture redonne exactement les mêmes objets (nature des broches comprise)
    text = json.dumps({"connector_types": {k: v.model_dump(mode="json")
                                           for k, v in sorted(copies.connector_types.items())},
                       "boards": {k: v.model_dump(mode="json") for k, v in sorted(copies.boards.items())}},
                      ensure_ascii=False)
    e = _cell(pages)
    if e is not None:
        e.set("wab_library", text)
        return
    obj = ET.SubElement(pages[0][1].find("root"), "object", {"label": "", "wab_type": "library",
                                                             "id": LIBRARY_ID, "wab_library": text})
    c = ET.SubElement(obj, "mxCell", {"parent": "1", "vertex": "1",
                                      "style": "text;opacity=0;movable=0;resizable=0;deletable=0;editable=0;"
                                               "connectable=0;selectable=0;"})
    ET.SubElement(c, "mxGeometry", {"width": "1", "height": "1", "as": "geometry"})


def used_ids(pages: list, project: Optional[Project] = None) -> tuple[set[str], set[str]]:
    """(cartes posées, types de connecteurs utilisés par elles et par les connecteurs externes)."""
    boards = {e.get("wab_board") for _, m in pages for e in m.find("root")
              if e.get("wab_type") == "board" and e.get("wab_board") and e.get("wab_board") != EXTERNAL}
    types = {e.get("connector_type") for _, m in pages for e in m.find("root")
             if e.get("wab_type") == "connector" and e.get("connector_type")}
    if project is not None:
        types |= {c.type for c in project.connectors}
    return boards, {t for t in types if not t.startswith("__bornier__")}


def effective_library(lib: Library, pages: list) -> Library:
    """Bibliothèque vue par le plan : ses copies d'abord, la bibliothèque pour le reste."""
    copies = embedded(pages)
    if not copies.boards and not copies.connector_types:
        return lib
    return lib.model_copy(update={"connector_types": {**lib.connector_types, **copies.connector_types},
                                  "boards": {**lib.boards, **copies.boards}})


def store_used(pages: list, lib: Library, project: Optional[Project] = None) -> None:
    """Enregistre dans le plan les définitions (vues par le plan) des objets qu'il utilise."""
    if not pages:
        return
    view = effective_library(lib, pages)
    boards, types = used_ids(pages, project)
    for b in boards:
        board = view.boards.get(b)
        if board:
            types |= {c.type for c in board.connectors}
    copies = Library(boards={b: view.boards[b] for b in boards if b in view.boards},
                     connector_types={t: view.connector_types[t] for t in types if t in view.connector_types})
    _write(pages, copies)


# --------------------------------------------------------------------------
# Différences et mise à jour
# --------------------------------------------------------------------------
@dataclass
class LibraryChange:
    key: str                  # « board:586675 » | « type:M12_A5_F »
    label: str                # libellé lisible
    status: str               # modifié | absent de la bibliothèque
    details: list[str] = field(default_factory=list)

    @property
    def updatable(self) -> bool:
        return self.status == "modifié"


def _board_details(old: BoardType, new: BoardType) -> list[str]:
    out = []
    oc, nc = {c.ref: c for c in old.connectors}, {c.ref: c for c in new.connectors}
    for ref in sorted(set(nc) - set(oc)):
        out.append(f"connecteur {ref} ajouté")
    for ref in sorted(set(oc) - set(nc)):
        out.append(f"connecteur {ref} supprimé")
    for ref in sorted(set(oc) & set(nc)):
        a, b = oc[ref], nc[ref]
        if a.type != b.type:
            out.append(f"{ref} : type {a.type} → {b.type}")
        pa, pb = {p.n: p.name for p in a.pins}, {p.n: p.name for p in b.pins}
        for n in sorted(set(pb) - set(pa)):
            out.append(f"{ref}/{n} ajoutée « {pb[n]} »")
        for n in sorted(set(pa) - set(pb)):
            out.append(f"{ref}/{n} supprimée")
        for n in sorted(set(pa) & set(pb)):
            if pa[n] != pb[n]:
                out.append(f"{ref}/{n} : « {pa[n]} » → « {pb[n]} »")
        if a.model_dump(exclude={"pins"}) != b.model_dump(exclude={"pins"}) and a.type == b.type:
            out.append(f"{ref} : disposition ou fonction modifiée")
    if old.name != new.name or old.revision != new.revision:
        out.append("désignation ou révision modifiée")
    return out or ["modifications mineures"]


def _type_details(old: ConnectorType, new: ConnectorType) -> list[str]:
    a, b = old.model_dump(), new.model_dump()
    out = [f"{k} : {a[k]!r} → {b[k]!r}" for k in a if k != "pins" and a[k] != b[k]]
    if a["pins"] != b["pins"]:
        out.append("brochage modèle modifié")
    return out


def library_changes(lib: Library, pages: list) -> list[LibraryChange]:
    """Copies du plan qui diffèrent de la bibliothèque (ou n'y sont plus)."""
    copies = embedded(pages)
    out = []
    for bid, old in sorted(copies.boards.items()):
        new = lib.boards.get(bid)
        label = f"Carte {bid} – {old.title('fr')}"
        if new is None:
            out.append(LibraryChange(f"board:{bid}", label, "absent de la bibliothèque",
                                     ["la copie du plan est conservée"]))
        elif new.model_dump() != old.model_dump():
            out.append(LibraryChange(f"board:{bid}", label, "modifié", _board_details(old, new)))
    for tid, old in sorted(copies.connector_types.items()):
        new = lib.connector_types.get(tid)
        label = f"Connecteur {tid} – {old.label}"
        if new is None:
            out.append(LibraryChange(f"type:{tid}", label, "absent de la bibliothèque",
                                     ["la copie du plan est conservée"]))
        elif new.model_dump() != old.model_dump():
            out.append(LibraryChange(f"type:{tid}", label, "modifié", _type_details(old, new)))
    return out


def update_from_library(pages: list, lib: Library, keys: Iterable[str]) -> list[str]:
    """Remplace les copies choisies par la version de la bibliothèque ; renvoie les clés reprises."""
    copies = embedded(pages)
    done = []
    for key in keys:
        kind, _, oid = key.partition(":")
        if kind == "board" and oid in lib.boards:
            copies.boards[oid] = lib.boards[oid]
            for c in lib.boards[oid].connectors:       # types de ses connecteurs avec elle
                if c.type in lib.connector_types:
                    copies.connector_types[c.type] = lib.connector_types[c.type]
            done.append(key)
        elif kind == "type" and oid in lib.connector_types:
            copies.connector_types[oid] = lib.connector_types[oid]
            done.append(key)
    _write(pages, copies)
    return done
