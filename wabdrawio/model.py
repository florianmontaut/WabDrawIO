"""Modèle de données WABdrawio : bibliothèque de connecteurs et de cartes.

Une carte (BoardType) est décrite une seule fois ; ses vues draw.io
(simplifiée pour le synoptique, détaillée pour le câblage) en sont dérivées.
"""
from __future__ import annotations

import re
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class PinKind(str, Enum):
    SIGNAL = "signal"
    POWER = "power"
    GROUND = "ground"
    NC = "nc"            # non connecté
    REMOVED = "removed"  # contact retiré (détrompage)


class PinDir(str, Enum):
    IN = "IN"
    OUT = "OUT"
    BIDIR = "BIDIR"
    PWR = "PWR"


class LayoutStyle(str, Enum):
    SINGLE = "single"                  # 1 colonne : n | nom
    DUAL_ODD_EVEN = "dual_odd_even"    # 1 +15V  0V 2   (HE10, PC104)
    DUAL_INCREMENTAL = "dual_incremental"  # 1re moitié à gauche, 2e à droite
    AB_ROWS = "ab_rows"                # A1 nom | nom B1  (D3000 / D3100)


class PinLayout(BaseModel):
    style: LayoutStyle = LayoutStyle.SINGLE
    pin_side: str = "left"   # single : numéro à gauche ou à droite
    mirror: bool = False     # dual/ab : colonne de droite affichée à gauche

    @field_validator("pin_side")
    @classmethod
    def _side(cls, v: str) -> str:
        if v not in ("left", "right"):
            raise ValueError("pin_side doit valoir 'left' ou 'right'")
        return v


_NAT = re.compile(r"(\d+)")


def natural_key(pin: str) -> tuple:
    """Tri naturel : A2 < A10 < B1 ; 2 < 10."""
    parts = _NAT.split(pin.strip().upper())
    return tuple(int(p) if p.isdigit() else p for p in parts if p != "")


class ConnectorType(BaseModel):
    id: str
    family: str                       # HE10, D3000, CPC, M12...
    n_points: int
    numbering: str = "numeric"        # numeric | AB_rows
    gender: Optional[str] = None      # male / female
    orientation: Optional[str] = None # vertical / horizontal
    manufacturer: Optional[str] = None
    manufacturer_ref: Optional[str] = None
    article_code: Optional[str] = None  # code article interne
    caption: Optional[str] = None       # texte affiché sous le repère

    @property
    def label(self) -> str:
        return self.caption or f"{self.family} {self.n_points} pts"


class Pin(BaseModel):
    n: str                               # numéro : "12", "A10"
    name: str = ""                       # nom côté carte (schéma)
    kind: PinKind = PinKind.SIGNAL
    dir: Optional[PinDir] = None
    source: Optional[str] = None         # traçabilité : "586678 f1 B5"

    @field_validator("n", mode="before")
    @classmethod
    def _str(cls, v):
        return str(v).strip()

    @model_validator(mode="after")
    def _infer_kind(self) -> "Pin":
        upper = self.name.strip().upper()
        if self.kind == PinKind.SIGNAL and upper in ("NC", ""):
            self.kind = PinKind.NC
        elif self.kind == PinKind.SIGNAL and upper == "REMOVED":
            self.kind = PinKind.REMOVED
        return self


def parse_pins_text(text: str, source: Optional[str] = None) -> list[dict]:
    """Saisie compacte : une broche par ligne, « numéro nom », nom libre.

        1 +15V
        9 SENSE 15V
        A10 Presence_a

    Les lignes vides et celles qui commencent par # sont ignorées.
    """
    pins = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        n, _, name = line.partition(" ")
        pin = {"n": n, "name": name.strip()}
        if source:
            pin["source"] = source
        pins.append(pin)
    return pins


class BoardConnector(BaseModel):
    ref: str                              # P3
    type: str                             # id de ConnectorType
    function: Optional[str] = None        # "LO connector"
    group: Optional[str] = None           # groupe de signaux (synoptique)
    layout: PinLayout = Field(default_factory=PinLayout)
    pins: list[Pin] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _pins_text(cls, data):
        if isinstance(data, dict) and "pins_text" in data:
            data = dict(data)
            text = data.pop("pins_text")
            data["pins"] = list(data.get("pins") or []) + parse_pins_text(text, data.pop("source", None))
        return data

    @model_validator(mode="after")
    def _unique_pins(self) -> "BoardConnector":
        seen = set()
        for p in self.pins:
            key = p.n.upper()
            if key in seen:
                raise ValueError(f"{self.ref} : broche {p.n} en double")
            seen.add(key)
        return self

    def sorted_pins(self) -> list[Pin]:
        return sorted(self.pins, key=lambda p: natural_key(p.n))

    def pin(self, n: str) -> Optional[Pin]:
        n = n.strip().upper()
        return next((p for p in self.pins if p.n.upper() == n), None)


class BoardType(BaseModel):
    id: str                               # référence d'assemblage : 586675
    schematic: Optional[str] = None       # référence du schéma : 586678
    revision: Optional[str] = None
    name: dict[str, str]                  # {"fr": ..., "en": ...}
    default_prefix: str
    connectors: list[BoardConnector] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_connectors(self) -> "BoardType":
        refs = [c.ref.upper() for c in self.connectors]
        dup = {r for r in refs if refs.count(r) > 1}
        if dup:
            raise ValueError(f"carte {self.id} : connecteurs en double {sorted(dup)}")
        return self

    def title(self, lang: str = "en") -> str:
        return self.name.get(lang) or next(iter(self.name.values()))

    def connector(self, ref: str) -> Optional[BoardConnector]:
        ref = ref.strip().upper()
        return next((c for c in self.connectors if c.ref.upper() == ref), None)


class WireCategory(BaseModel):
    """Catégorie de liaison : section de fil, nappe, barre de bus…

    `numbers` est la plage de numérotation (norme maison, voir décision D5).
    Une nappe `ribbon_1to1` se trace d'une broche 1 à une broche 1 et relie
    toutes les broches de même numéro.
    """
    id: str
    label: str
    numbers: tuple[int, int]
    kind: str = "wire"                    # wire | ribbon_1to1 | busbar
    stroke_color: str = "#000000"
    stroke_width: float = 1.5
    dashed: bool = False

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in ("wire", "ribbon_1to1", "busbar"):
            raise ValueError("kind : wire, ribbon_1to1 ou busbar")
        return v

    def edge_style(self) -> str:
        parts = ["edgeStyle=orthogonalEdgeStyle", "rounded=0", "orthogonalLoop=1", "html=1",
                 "endArrow=none", "startArrow=none", f"strokeColor={self.stroke_color}",
                 f"strokeWidth={self.stroke_width}"]
        if self.dashed:
            parts.append("dashed=1")
        return ";".join(parts) + ";"


FORMATS_MM = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420), "A1": (841, 594), "A0": (1189, 841)}


class DisplaySettings(BaseModel):
    """Réglages d'affichage du plan.

    Objectif par défaut : tout l'équipement sur un seul folio (synoptique-câblage
    imprimable et lisible en laboratoire), dans le plus petit format qui respecte
    la police minimale ; à défaut, plusieurs folios au plus grand format.
    """
    format: Optional[str] = None          # None = choisi automatiquement parmi `formats`
    formats: list[str] = Field(default_factory=lambda: ["A3", "A2", "A1", "A0"])
    min_font_pt: float = 7.0              # taille minimale des caractères à l'impression
    connector_scale: float = 1.0          # taille d'affichage des connecteurs (1 = 100 %)
    route_clearance: float = 12.0         # zone d'exclusion des fils autour des connecteurs (px)

    @field_validator("format")
    @classmethod
    def _fmt(cls, v):
        if v is not None and v not in FORMATS_MM:
            raise ValueError(f"format inconnu {v} ({', '.join(FORMATS_MM)})")
        return v

    @field_validator("formats")
    @classmethod
    def _fmts(cls, v):
        bad = [f for f in v if f not in FORMATS_MM]
        if bad or not v:
            raise ValueError(f"formats inconnus {bad} ({', '.join(FORMATS_MM)})")
        return v

    @field_validator("connector_scale")
    @classmethod
    def _cs(cls, v):
        if not 0.3 <= v <= 3:
            raise ValueError("connector_scale entre 0,3 et 3")
        return v


class BoardInstance(BaseModel):
    board: str                            # id de BoardType
    instance: str                         # préfixe de repère : OF1, INV2
    connector_scale: Optional[float] = None   # taille propre à cette carte (sinon celle du plan)


class Revision(BaseModel):
    rev: str
    date: str = ""
    description: str = ""
    author: str = ""


class TitleBlock(BaseModel):
    """Contenu du cartouche (identique sur tous les folios, sauf le n° de folio)."""
    drawing_number: str = ""              # « U A586654 »
    title: str = ""                       # « AMI Wiring Diagram »
    subtitle: str = ""                    # « Autonomous Modular Inverter »
    company: list[str] = Field(default_factory=list)   # lignes : raison sociale, adresse…
    logo: Optional[str] = None            # image PNG/SVG locale, facultative
    drawn: str = ""
    checked: str = ""
    approved: str = ""
    date: str = ""
    revisions: list[Revision] = Field(default_factory=list)


class Terminal(BaseModel):
    """Organe externe à un seul point : borne X1, goujon PE…"""
    id: str                               # X1
    label: str = ""                       # « +HV »
    page: str = "wiring"                  # wiring | synoptic | both


class Project(BaseModel):
    id: str
    title: str = ""
    plan: Optional[str] = None            # chemin du .drawio du projet
    default_category: str = "signal"
    categories: list[WireCategory] = Field(default_factory=list)
    instances: list[BoardInstance] = Field(default_factory=list)
    terminals: list[Terminal] = Field(default_factory=list)
    # connecteurs hors carte, à brochage (ex. J3 : D-SUB9 sur nappe) ; broches « J3/1 »
    connectors: list[BoardConnector] = Field(default_factory=list)
    # repère client d'un connecteur de carte : {"LV-P1": "J1"}
    aliases: dict[str, str] = Field(default_factory=dict)
    signals: dict[str, str] = Field(default_factory=dict)  # nom projet : {"LV-P1/7": "BTMU_OK"}
    title_block: TitleBlock = Field(default_factory=TitleBlock)
    # le synoptique est un document distinct (ex. 586652) : son cartouche, à défaut celui du câblage
    synoptic_title_block: Optional[TitleBlock] = None
    folio_scale: Optional[float] = None   # None = calculée (voir DisplaySettings)
    display: DisplaySettings = Field(default_factory=DisplaySettings)

    @model_validator(mode="after")
    def _check(self) -> "Project":
        ids = [c.id for c in self.categories]
        if self.categories and self.default_category not in ids:
            raise ValueError(f"catégorie par défaut inconnue : {self.default_category}")
        ranges = sorted((c.numbers, c.id) for c in self.categories)
        for (a, ida), (b, idb) in zip(ranges, ranges[1:]):
            if b[0] <= a[1]:
                raise ValueError(f"plages de numéros qui se chevauchent : {ida} {a} et {idb} {b}")
        return self

    def category(self, cid: Optional[str]) -> Optional[WireCategory]:
        return next((c for c in self.categories if c.id == cid), None)

    def category_for_number(self, n: int) -> Optional[WireCategory]:
        return next((c for c in self.categories if c.numbers[0] <= n <= c.numbers[1]), None)


class Library(BaseModel):
    connector_types: dict[str, ConnectorType] = Field(default_factory=dict)
    boards: dict[str, BoardType] = Field(default_factory=dict)

    def check(self) -> list[str]:
        """Contrôles de cohérence de la bibliothèque (liste d'erreurs lisibles)."""
        errors: list[str] = []
        for b in self.boards.values():
            for c in b.connectors:
                ct = self.connector_types.get(c.type)
                if ct is None:
                    errors.append(f"{b.id}/{c.ref} : type de connecteur inconnu '{c.type}'")
                    continue
                if len(c.pins) > ct.n_points:
                    errors.append(
                        f"{b.id}/{c.ref} : {len(c.pins)} broches pour un {ct.label} ({ct.n_points} pts)")
                if ct.numbering == "AB_rows":
                    bad = [p.n for p in c.pins if not re.fullmatch(r"[A-Za-z]\d+", p.n)]
                    if bad:
                        errors.append(f"{b.id}/{c.ref} : numéros non A/B {bad}")
        return errors
