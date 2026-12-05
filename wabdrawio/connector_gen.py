"""Générateur de types de connecteurs par famille (jalon J7).

Un connecteur se décrit par des règles de famille : nombre de points, numérotation,
genre, codage, contact de terre. Le générateur produit le type (identifiant,
libellé, disposition) et son brochage modèle, sans saisie broche par broche :

    generate("M12", 5, gender="F", coding="A")   ->  M12_A5_F  « M12 A 5 pts femelle »
    generate("Han D", 8, gender="M")             ->  HAN8D_M   (1..8 + PE)
    derive(ct, gender="M")                       ->  la version mâle d'un type existant

Les noms de broches restent vides : ils viennent de l'autre extrémité des fils, ou
sont saisis à la pose du connecteur.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from .model import ConnectorType, LayoutStyle, Pin, PinKind

GENDERS = {"F": "femelle", "M": "mâle"}


@dataclass(frozen=True)
class Family:
    name: str
    points: tuple[int, ...]               # tailles courantes (proposées)
    codings: tuple[str, ...] = ()         # codages possibles
    pe: bool = False                      # contact de terre « PE » en plus des n points
    numbering: str = "numeric"            # numeric | AB_rows
    layout: str = "single"                # disposition de la table
    id_format: str = "{base}{n}"          # identifiant, sans le genre
    base: str = ""
    note: str = ""
    any_size: bool = False                # nombre de points libre


FAMILIES: dict[str, Family] = {f.name: f for f in (
    Family("M12", (3, 4, 5, 8, 12), codings=("A", "B", "D", "X"), id_format="M12_{coding}{n}",
           note="Capteurs, bus de terrain, Ethernet (D, X)"),
    Family("M8", (3, 4, 6, 8), codings=("A",), id_format="M8_{coding}{n}", note="Petits capteurs"),
    Family("SUB-D", (9, 15, 25, 37, 50), id_format="SUBD{n}", note="D-SUB"),
    Family("HE10", (6, 8, 10, 14, 16, 20, 26, 34, 40, 50, 60, 64), layout="dual_odd_even",
           id_format="HE10_{n}", note="Nappes, pas de 2,54"),
    Family("Han D", (7, 8, 15, 25), pe=True, id_format="HAN{n}D", note="Harting, contacts D + PE"),
    Family("Han E", (6, 10, 16, 24), pe=True, id_format="HAN{n}E", note="Harting, contacts E + PE"),
    Family("Han A", (3, 4), pe=True, id_format="HAN{n}A", note="Harting, contacts A + PE"),
    Family("D3000", (6, 10, 16, 20), numbering="AB_rows", layout="ab_rows", id_format="D3000_{n}"),
    Family("Bornier enfichable", (2, 3, 4, 5, 6, 8, 10, 12), id_format="BE_{n}", any_size=True),
    Family("Générique", (2,), id_format="GEN_{n}", any_size=True, note="Nombre de points libre"),
)}


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_").upper()


def type_id(family: Family, n: int, gender: Optional[str], coding: Optional[str]) -> str:
    base = family.id_format.format(n=n, coding=coding or "", base=_slug(family.name))
    return _slug(base) + (f"_{gender}" if gender else "")


def caption(family: Family, n: int, gender: Optional[str], coding: Optional[str]) -> str:
    parts = [family.name]
    if coding:
        parts.append(f"{coding}")
    parts.append(f"{n} pts" + (" + PE" if family.pe else ""))
    if gender:
        parts.append(GENDERS.get(gender, gender))
    return " ".join(parts)


def pins_for(family: Family, n: int) -> list[Pin]:
    if family.numbering == "AB_rows":
        half = (n + 1) // 2
        numbers = [f"A{i}" for i in range(1, half + 1)] + [f"B{i}" for i in range(1, n - half + 1)]
    else:
        numbers = [str(i) for i in range(1, n + 1)]
    pins = [Pin(n=k, name="", kind=PinKind.SIGNAL) for k in numbers]
    if family.pe:
        pins.append(Pin(n="PE", name="PE", kind=PinKind.GROUND))
    return pins


def generate(family: str, n: int, gender: Optional[str] = "F", coding: Optional[str] = None,
             manufacturer: str = "", manufacturer_ref: str = "", article_code: str = "",
             type_id_override: str = "", caption_override: str = "") -> ConnectorType:
    """Type de connecteur et son brochage modèle ; ValueError si la combinaison est invalide."""
    fam = FAMILIES.get(family)
    if fam is None:
        raise ValueError(f"famille inconnue {family!r} ({', '.join(FAMILIES)})")
    if n < 1 or n > 200:
        raise ValueError("nombre de points entre 1 et 200")
    if not fam.any_size and n not in fam.points:
        raise ValueError(f"{family} : {n} points non prévu ({', '.join(map(str, fam.points))})")
    if fam.codings and coding not in fam.codings:
        raise ValueError(f"{family} : codage {coding!r} inconnu ({', '.join(fam.codings)})")
    if not fam.codings:
        coding = None
    if gender not in (None, "", "F", "M"):
        raise ValueError("genre : F (femelle) ou M (mâle)")
    gender = gender or None
    pins = pins_for(fam, n)
    return ConnectorType(
        id=type_id_override or type_id(fam, n, gender, coding), family=family, n_points=len(pins),
        numbering=fam.numbering, gender=GENDERS.get(gender) if gender else None, coding=coding,
        manufacturer=manufacturer or None, manufacturer_ref=manufacturer_ref or None,
        article_code=article_code or None, caption=caption_override or caption(fam, n, gender, coding),
        pins=pins)


def layout_of(ctype: ConnectorType) -> dict:
    """Disposition par défaut d'un connecteur posé seul (table)."""
    fam = FAMILIES.get(ctype.family)
    style = fam.layout if fam else ("ab_rows" if ctype.numbering == "AB_rows" else "single")
    return {"style": LayoutStyle(style).value, "pin_side": "left"}


def derive(ctype: ConnectorType, gender: Optional[str] = None, **changes) -> ConnectorType:
    """Variante d'un type existant (ex. version mâle) : identifiant et libellé recalculés quand
    le type vient du générateur, brochage conservé."""
    g = {"femelle": "F", "mâle": "M", "male": "M", "female": "F"}.get((ctype.gender or "").lower())
    new_g = gender or ("M" if g == "F" else "F")
    fam = FAMILIES.get(ctype.family)
    n = len([p for p in ctype.pins if p.n != "PE"]) if ctype.pins else ctype.n_points
    if fam and ctype.id == type_id(fam, n, g, ctype.coding):
        new_id, new_caption = type_id(fam, n, new_g, ctype.coding), caption(fam, n, new_g, ctype.coding)
    else:
        suffix = f"_{new_g}"
        base = re.sub(r"_(F|M)$", "", ctype.id)
        new_id, new_caption = base + suffix, re.sub(r"\b(femelle|mâle)\b", GENDERS[new_g], ctype.caption or "") \
            or None
    return ctype.model_copy(update={"id": changes.pop("id", new_id), "gender": GENDERS[new_g],
                                    "caption": changes.pop("caption", new_caption), **changes}, deep=True)
