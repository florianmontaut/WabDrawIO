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


class BoardConnector(BaseModel):
    ref: str                              # P3
    type: str                             # id de ConnectorType
    function: Optional[str] = None        # "LO connector"
    group: Optional[str] = None           # groupe de signaux (synoptique)
    layout: PinLayout = Field(default_factory=PinLayout)
    pins: list[Pin] = Field(default_factory=list)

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
