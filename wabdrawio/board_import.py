"""Création d'une carte de la bibliothèque depuis une source externe (jalon J8).

Deux sources, un même brouillon (`BoardDraft`) que l'utilisateur vérifie avant
l'enregistrement — l'import propose, l'utilisateur vérifie :

* l'export CSV des broches de Zuken (`from_zuken_csv`) : colonnes Component,
  Pin Name, Enet, Net (réglables) ; une ligne d'en-tête par composant, sans
  broche, ignorée ; nom retenu = Enet s'il est rempli, sinon Net, sauf un nom
  généré par Zuken (SIGN000123…), signalé « sans nom » ;
* un schéma PDF vectoriel (`wabdrawio.pdf_board`), pour les cartes anciennes.

`to_board` produit la carte (BoardType) ; `board_yaml` / `save_board` l'écrivent
dans la bibliothèque (corbeille et conflits comme pour les connecteurs).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .importers import read_table
from .model import BoardConnector, BoardType, Library, Pin, PinKind, natural_key

ZUKEN_COLUMNS = {"component": "Component", "pin": "Pin Name", "enet": "Enet", "net": "Net"}
CONNECTOR_PREFIXES = ("CN", "J", "P", "X")
AUTO_NET = re.compile(r"^(SIGN|N\$|NET|\$)\d+$", re.IGNORECASE)


@dataclass
class DraftPin:
    n: str
    name: str = ""
    flag: str = ""             # « sans nom », « nom automatique », « conflit : … », « à vérifier »
    source: str = ""           # ligne du CSV, « page 1 » …
    box: Optional[tuple] = None   # PDF : (page, x0, y0, x1, y1) du symbole, pour l'aperçu


@dataclass
class DraftConnector:
    ref: str
    pins: list[DraftPin] = field(default_factory=list)
    type_id: str = ""
    hint: str = ""             # description lue (légende du schéma, CSV)
    include: bool = True
    function: str = ""

    def sorted_pins(self) -> list[DraftPin]:
        return sorted(self.pins, key=lambda p: natural_key(p.n))

    @property
    def flagged(self) -> int:
        return sum(1 for p in self.pins if p.flag)


@dataclass
class BoardDraft:
    board_id: str = ""
    name: str = ""
    prefix: str = ""
    schematic: str = ""
    revision: str = ""
    source: str = ""
    connectors: list[DraftConnector] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def connector(self, ref: str) -> Optional[DraftConnector]:
        return next((c for c in self.connectors if c.ref == ref), None)


def is_connector_ref(ref: str, prefixes=CONNECTOR_PREFIXES) -> bool:
    return any(re.fullmatch(rf"{re.escape(p)}\d+[A-Z]?", ref, re.IGNORECASE) for p in prefixes)


def retained_name(enet: str, net: str) -> tuple[str, str]:
    """(nom, signalement) : Enet, sinon Net ; un nom généré automatiquement n'est pas retenu."""
    enet, net = (enet or "").strip(), (net or "").strip()
    if enet:
        return enet, ""
    if net and not AUTO_NET.match(net):
        return net, ""
    if net:
        return "", f"nom automatique ({net})"
    return "", "sans nom"


# --------------------------------------------------------------------------
# CSV Zuken
# --------------------------------------------------------------------------
def from_zuken_csv(path: str | Path, columns: Optional[dict[str, str]] = None,
                   prefixes=CONNECTOR_PREFIXES, components: Optional[list[str]] = None) -> BoardDraft:
    """Brouillon de carte depuis l'export des broches de Zuken.
    components : repères à importer (par défaut, ceux qui ressemblent à des connecteurs)."""
    cols = {**ZUKEN_COLUMNS, **(columns or {})}
    rows = read_table(path)
    if not rows:
        raise ValueError(f"{path} : tableau vide")
    missing = [cols[k] for k in ("component", "pin") if cols[k] not in rows[0]]
    if missing or (cols["enet"] not in rows[0] and cols["net"] not in rows[0]):
        raise ValueError(f"colonnes absentes : {missing or [cols['enet'], cols['net']]} "
                         f"(colonnes du fichier : {list(rows[0])})")
    draft = BoardDraft(source=str(path), board_id=Path(path).stem)
    by_ref: dict[str, DraftConnector] = {}
    others: set[str] = set()
    for line, row in enumerate(rows, start=2):
        ref = (row.get(cols["component"]) or "").strip()
        n = (row.get(cols["pin"]) or "").strip()
        if not ref or not n:
            continue                                   # en-tête de composant, ligne vide
        wanted = ref in components if components is not None else is_connector_ref(ref, prefixes)
        if not wanted:
            others.add(ref)
            continue
        name, flag = retained_name(row.get(cols["enet"], ""), row.get(cols["net"], ""))
        conn = by_ref.setdefault(ref, DraftConnector(ref))
        twin = next((p for p in conn.pins if p.n.upper() == n.upper()), None)
        if twin is not None:
            if twin.name != name:
                twin.flag = f"conflit : « {twin.name} » / « {name} »"
            continue
        conn.pins.append(DraftPin(n, name, flag, f"ligne {line}"))
    draft.connectors = sorted(by_ref.values(), key=lambda c: natural_key(c.ref))
    if others:
        draft.warnings.append(f"{len(others)} composant(s) non retenu(s) (pas des connecteurs) : "
                              + ", ".join(sorted(others, key=natural_key)[:12]) + ("…" if len(others) > 12 else ""))
    if not draft.connectors:
        draft.warnings.append("aucun connecteur trouvé : vérifier les préfixes de repère et les colonnes")
    return draft


def components_of(path: str | Path, columns: Optional[dict[str, str]] = None) -> list[str]:
    """Repères présents dans un export (pour choisir les composants à importer)."""
    cols = {**ZUKEN_COLUMNS, **(columns or {})}
    return sorted({(r.get(cols["component"]) or "").strip() for r in read_table(path)} - {""}, key=natural_key)


# --------------------------------------------------------------------------
# Type de connecteur, carte, enregistrement
# --------------------------------------------------------------------------
_HINT = re.compile(r"(HE10|D3100|D3000|CPC|M12|M8|SUB-?D|D-?SUB|MOLEX|PC104|USB|HAN)\D*(\d+)?", re.IGNORECASE)


def guess_type(lib: Library, n_pins: int, hint: str = "") -> str:
    """Type de la bibliothèque le plus plausible : famille lue dans la description (« HEADER HE10
    10-PTS »), sinon nombre de points ; « » si rien ne convient."""
    candidates = [ct for ct in lib.connector_types.values() if not ct.fluid and ct.n_points >= n_pins]
    m = _HINT.search(hint or "")
    if m:
        fam = m.group(1).upper().replace("-", "").replace("DSUB", "SUBD").replace("SUBD", "D-SUB")
        pts = int(m.group(2)) if m.group(2) else None
        same = [ct for ct in candidates
                if fam.replace("-", "") in (ct.family.upper().replace("-", "") + ct.id.upper())]
        exact = [ct for ct in same if pts is None or ct.n_points == pts]
        if exact or same:
            return sorted(exact or same, key=lambda ct: (ct.n_points, ct.id))[0].id
    exact = [ct for ct in candidates if ct.n_points == n_pins]
    return exact[0].id if len(exact) == 1 else ""      # plusieurs possibles : choix de l'utilisateur


def assign_types(draft: BoardDraft, lib: Library) -> None:
    """Type de chaque connecteur : celui de la carte déjà en bibliothèque, sinon deviné."""
    base = lib.boards.get(draft.board_id) if draft.board_id else None
    for c in draft.connectors:
        known = base.connector(c.ref) if base else None
        if known is not None and known.type in lib.connector_types:
            c.type_id = known.type
        elif not c.type_id:
            c.type_id = guess_type(lib, len(c.pins), c.hint)


def to_board(draft: BoardDraft, base: Optional[BoardType] = None) -> BoardType:
    """Carte de la bibliothèque. Une broche sans nom reste un signal (le nom viendra des fils).
    base : carte de même référence déjà en bibliothèque ; seul le brochage est remplacé
    (disposition, fonction, groupe des connecteurs et identité de la carte conservés)."""
    if not draft.board_id.strip():
        raise ValueError("référence de la carte (assemblage) manquante")
    missing = [c.ref for c in draft.connectors if c.include and not c.type_id]
    if missing:
        raise ValueError(f"type de connecteur à choisir : {', '.join(missing)}")
    conns = []
    for c in draft.connectors:
        if not c.include:
            continue
        pins = [Pin(n=p.n, name=p.name, kind=PinKind.SIGNAL) if not p.name.strip()
                else Pin(n=p.n, name=p.name.strip()) for p in c.sorted_pins()]
        known = base.connector(c.ref) if base else None
        if known is not None:
            # broche inchangée (même numéro, même nom) : sa nature, son sens et son origine sont gardés
            pins = [known.pin(p.n) if known.pin(p.n) is not None and known.pin(p.n).name == p.name else p
                    for p in pins]
            conns.append(known.model_copy(update={"type": c.type_id, "pins": pins,
                                                  "function": c.function or known.function}))
        else:
            conns.append(BoardConnector(ref=c.ref, type=c.type_id, function=c.function or None, pins=pins))
    if base is not None:
        kept = {c.ref for c in conns}
        name = {"fr": draft.name.strip(), "en": draft.name.strip()} if draft.name.strip() else base.name
        return base.model_copy(update={
            "schematic": draft.schematic or base.schematic, "revision": draft.revision or base.revision,
            "name": name, "default_prefix": draft.prefix.strip() or base.default_prefix,
            # connecteurs absents de l'import (non cochés, autre folio…) : conservés tels quels
            "connectors": conns + [c for c in base.connectors if c.ref not in kept]})
    name = draft.name.strip() or draft.board_id
    return BoardType(id=draft.board_id.strip(), schematic=draft.schematic or None, revision=draft.revision or None,
                     name={"fr": name, "en": name}, default_prefix=draft.prefix.strip() or "B", connectors=conns)


class _Literal(str):
    pass


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(_Literal, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|"))


def board_yaml(board: BoardType, source: str = "") -> str:
    """YAML lisible : broches nommées en `pins_text` (« numéro nom »), broches sans nom à part."""
    conns = []
    for c in board.connectors:
        item = {"ref": c.ref, "type": c.type}
        if c.function:
            item["function"] = c.function
        item["layout"] = c.layout.model_dump(mode="json")
        named = [p for p in c.pins if p.name]
        unnamed = [p for p in c.pins if not p.name]
        if named:
            item["pins_text"] = _Literal("\n".join(f"{p.n} {p.name}" for p in named) + "\n")
        if unnamed:
            item["pins"] = [{"n": p.n, "name": "", "kind": p.kind.value} for p in unnamed]
        conns.append(item)
    data = {"board_type": {"id": board.id, **({"schematic": board.schematic} if board.schematic else {}),
                           **({"revision": board.revision} if board.revision else {}),
                           "name": board.name, "default_prefix": board.default_prefix, "connectors": conns}}
    head = "# Carte WABdrawio importée" + (f" depuis {Path(source).name}" if source else "") + " (vérifiée à l'import)\n"
    return head + yaml.dump(data, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=120)


def save_board(folder: Path, board: BoardType, lib: Optional[Library] = None, overwrite: bool = False,
               source: str = "") -> Path:
    """<bibliothèque>/boards/<id>.yaml ; conflit si la carte existe ailleurs ; corbeille si remplacée."""
    from .library_store import LibraryConflict, safe_name, to_trash
    folder = Path(folder)
    path = folder / "boards" / f"{safe_name(board.id)}.yaml"
    existing = lib.sources.get(f"board:{board.id}") if lib else None
    if existing and Path(existing).resolve() != path.resolve() and not overwrite:
        raise LibraryConflict(f"la carte {board.id} existe déjà dans {existing}")
    if path.exists():
        if not overwrite:
            raise LibraryConflict(f"la carte {board.id} existe déjà ({path})")
        to_trash(folder, path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(board_yaml(board, source), encoding="utf-8")
    return path


def differences(lib: Library, board: BoardType) -> list[str]:
    """Écarts avec la carte de même référence déjà en bibliothèque (vide si nouvelle)."""
    from .plan_library import _board_details
    old = lib.boards.get(board.id)
    if old is None:
        return []
    if old.model_dump() == board.model_dump():
        return ["identique à la carte en bibliothèque"]
    return _board_details(old, board)
