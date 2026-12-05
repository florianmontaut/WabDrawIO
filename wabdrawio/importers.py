"""Import de brochages de cartes depuis un tableau (CSV ou Excel).

Format générique, adapté aux exports de CAO (Zuken CR5000, Altium : liste de
broches ou netlist par composant) : une ligne par broche, avec au minimum les
colonnes « repère du connecteur », « numéro de broche », « nom / net ».
Les noms de colonnes se choisissent à l'appel ; un filtre sur le repère
(ex. ``^(P|J)\\d+$``) écarte les composants qui ne sont pas des connecteurs.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .model import BoardType, natural_key
from .xlsx import read_xlsx


def read_table(path: str | Path, sheet: Optional[str] = None) -> list[dict[str, str]]:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        rows = read_xlsx(path, sheet)
    else:
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp1252"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
        rows = list(csv.reader(io.StringIO(text), dialect))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    return [{h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(header)} for r in rows[1:]]


@dataclass
class ImportResult:
    pins: dict[str, list[tuple[str, str]]]            # connecteur -> [(broche, nom)]
    skipped: list[str] = field(default_factory=list)  # lignes écartées (raison)


def extract_pins(rows: list[dict[str, str]], col_connector: str, col_pin: str, col_name: str,
                 connector_filter: Optional[str] = None) -> ImportResult:
    for col in (col_connector, col_pin, col_name):
        if rows and col not in rows[0]:
            raise ValueError(f"colonne absente : '{col}' (colonnes : {list(rows[0])})")
    flt = re.compile(connector_filter) if connector_filter else None
    pins: dict[str, list[tuple[str, str]]] = {}
    res = ImportResult(pins)
    seen: set[tuple[str, str]] = set()
    for i, row in enumerate(rows, start=2):
        ref, n, name = row[col_connector], row[col_pin], row[col_name]
        if not ref or not n:
            res.skipped.append(f"ligne {i} : repère ou broche vide")
            continue
        if flt and not flt.search(ref):
            continue
        if (ref.upper(), n.upper()) in seen:
            res.skipped.append(f"ligne {i} : {ref}/{n} en double")
            continue
        seen.add((ref.upper(), n.upper()))
        pins.setdefault(ref, []).append((n, name))
    for ref in pins:
        pins[ref].sort(key=lambda p: natural_key(p[0]))
    return res


@dataclass
class PinDiff:
    connector: str
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    renamed: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not (self.added or self.removed or self.renamed)


def diff_board(board: Optional[BoardType], imported: dict[str, list[tuple[str, str]]]) -> list[PinDiff]:
    diffs = []
    for ref, pins in sorted(imported.items(), key=lambda kv: natural_key(kv[0])):
        d = PinDiff(ref)
        conn = board.connector(ref) if board else None
        old = {p.n.upper(): p.name for p in conn.pins} if conn else {}
        new = {n.upper(): name for n, name in pins}
        d.added = [f"{n} {new[n]}" for n in new if n not in old]
        d.removed = [f"{n} {old[n]}" for n in old if n not in new]
        d.renamed = [f"{n} : {old[n]} -> {new[n]}" for n in new if n in old and old[n] != new[n]]
        diffs.append(d)
    return diffs


def _pins_text(pins: list[tuple[str, str]]) -> str:
    return "\n".join(f"{n} {name}".rstrip() for n, name in pins) + "\n"


class _Literal(str):
    pass


yaml.SafeDumper.add_representer(
    _Literal, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|"))


def merge_into_board_yaml(path: Path, imported: dict[str, list[tuple[str, str]]], source: str,
                          board_id: str, name: str = "", prefix: str = "",
                          default_type: str = "TBD") -> Path:
    """Crée ou met à jour le YAML d'une carte : les broches importées remplacent
    celles des connecteurs concernés ; type, mise en page et fonction sont conservés."""
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    else:
        data = {"board_type": {"id": board_id, "name": {"fr": name or board_id, "en": name or board_id},
                               "default_prefix": prefix or "B", "connectors": []}}
    board = data["board_type"]
    by_ref = {c["ref"].upper(): c for c in board.setdefault("connectors", [])}
    for ref, pins in imported.items():
        conn = by_ref.get(ref.upper())
        if conn is None:
            conn = {"ref": ref, "type": default_type, "layout": {"style": "single", "pin_side": "left"}}
            board["connectors"].append(conn)
        conn.pop("pins", None)
        conn["source"] = source
        conn["pins_text"] = _Literal(_pins_text(pins))
    board["connectors"].sort(key=lambda c: natural_key(c["ref"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    return path
