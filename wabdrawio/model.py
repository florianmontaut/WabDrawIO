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
    # (0, n) avant (1, texte) : comparable quel que soit le mélange (1, 2, PE ; A2, B1)
    return tuple((0, int(p)) if p.isdigit() else (1, p) for p in parts if p != "")


DOMAINS = ("electric", "pneumatic", "hydraulic")
DOMAIN_LABEL = {"electric": "électrique", "pneumatic": "pneumatique", "hydraulic": "hydraulique"}


def _domain(v: str) -> str:
    if v not in DOMAINS:
        raise ValueError(f"domaine inconnu {v!r} ({', '.join(DOMAINS)})")
    return v


class ConnectorType(BaseModel):
    """Type de connecteur électrique, ou de raccord fluide (domaine pneumatique / hydraulique).

    Un raccord porte son filetage (G1/4, M5, NPT1/8…), son étanchéité (joint
    torique, joint plat, cône 24°, PTFE…) et le diamètre extérieur du tube
    raccordé (mm). Une broche (orifice) peut surcharger ces valeurs."""
    id: str
    family: str                       # HE10, D3000, CPC, M12, Instantané…
    n_points: int
    domain: str = "electric"          # electric | pneumatic | hydraulic
    thread: Optional[str] = None      # raccord : filetage
    sealing: Optional[str] = None     # raccord : étanchéité
    diameter: Optional[float] = None  # raccord : Ø extérieur du tube (mm)
    pressure_max: Optional[float] = None  # bar
    coding: Optional[str] = None      # codage (M12 A, B, D, X…)
    # brochage modèle : broches d'un connecteur posé seul depuis la bibliothèque (noms à renseigner)
    pins: list["Pin"] = Field(default_factory=list)
    numbering: str = "numeric"        # numeric | AB_rows
    gender: Optional[str] = None      # male / female
    orientation: Optional[str] = None # vertical / horizontal
    manufacturer: Optional[str] = None
    manufacturer_ref: Optional[str] = None
    article_code: Optional[str] = None  # code article interne
    caption: Optional[str] = None       # texte affiché sous le repère

    _check_domain = field_validator("domain")(classmethod(lambda cls, v: _domain(v)))

    @property
    def fluid(self) -> bool:
        return self.domain != "electric"

    @property
    def label(self) -> str:
        if self.caption:
            return self.caption
        if self.fluid:
            return " ".join(x for x in (self.family, self.thread, f"Ø{self.diameter:g}" if self.diameter else "") if x)
        return f"{self.family} {self.n_points} pts"


class Pin(BaseModel):
    n: str                               # numéro : "12", "A10"
    name: str = ""                       # nom côté carte (schéma)
    kind: PinKind = PinKind.SIGNAL
    dir: Optional[PinDir] = None
    source: Optional[str] = None         # traçabilité : "586678 f1 B5"
    # orifice d'un raccord fluide : surcharge du type de connecteur
    thread: Optional[str] = None
    sealing: Optional[str] = None
    diameter: Optional[float] = None

    @field_validator("n", mode="before")
    @classmethod
    def _str(cls, v):
        return str(v).strip()

    @model_validator(mode="after")
    def _infer_kind(self) -> "Pin":
        if "kind" in self.model_fields_set:   # nature donnée explicitement (ex. brochage modèle sans nom)
            return self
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
    location: Optional[str] = None        # emplacement (connecteur externe) : « +B1 »
    # pontets (bornes ou broches reliées) : « 1-3 » (plage dans l'ordre des broches) ou « 1,4,7 »
    bridges: list[str] = Field(default_factory=list)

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
        # ordre naturel quelle que soit la saisie (pins puis pins_text) : comparaisons fiables
        self.pins.sort(key=lambda p: natural_key(p.n))
        return self

    def sorted_pins(self) -> list[Pin]:
        return sorted(self.pins, key=lambda p: natural_key(p.n))

    def bridge_groups(self) -> list[list[str]]:
        """Pontets développés en groupes de numéros ; ValueError si une borne est inconnue."""
        order = [p.n for p in self.sorted_pins()]
        upper = [n.upper() for n in order]
        groups = []
        for spec in self.bridges:
            spec = str(spec).replace(" ", "")
            if "-" in spec and "," not in spec:
                a, _, b = spec.partition("-")
                if a.upper() not in upper or b.upper() not in upper:
                    raise ValueError(f"{self.ref} : pontet {spec} sur une borne inconnue")
                i, j = sorted((upper.index(a.upper()), upper.index(b.upper())))
                groups.append(order[i:j + 1])
            else:
                names = [s for s in spec.split(",") if s]
                bad = [s for s in names if s.upper() not in upper]
                if bad:
                    raise ValueError(f"{self.ref} : pontet {spec} sur une borne inconnue ({', '.join(bad)})")
                groups.append([order[upper.index(s.upper())] for s in names])
        return [g for g in groups if len(g) > 1]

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
    kind: str = "wire"                    # wire | ribbon_1to1 | busbar | tube
    stroke_color: str = "#000000"
    stroke_width: float = 1.5
    dashed: bool = False
    domain: str = "electric"              # tube : pneumatic | hydraulic
    diameter: Optional[float] = None      # tube : Ø extérieur (mm), contrôlé sur les raccords
    material: Optional[str] = None        # tube : PU, PA, acier…

    @field_validator("kind")
    @classmethod
    def _kind(cls, v: str) -> str:
        if v not in ("wire", "ribbon_1to1", "busbar", "tube"):
            raise ValueError("kind : wire, ribbon_1to1, busbar ou tube")
        return v

    _check_domain = field_validator("domain")(classmethod(lambda cls, v: _domain(v)))

    @model_validator(mode="after")
    def _tube(self) -> "WireCategory":
        if (self.kind == "tube") != (self.domain != "electric"):
            raise ValueError(f"catégorie {self.id} : un tube est pneumatique ou hydraulique, et réciproquement")
        return self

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
    location: Optional[str] = None            # emplacement (repérage d'armoire, IEC 81346) : « +A1 »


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
    location: Optional[str] = None


BORNIER_FAMILY = "Bornier"


class TerminalBlock(BaseModel):
    """Bornier (rail de bornes) d'une armoire ou d'un coffret : bornes « X10/1 », pontets.

        terminal_blocks:
          - id: X10
            label: Alimentation 24 V
            location: "+A1"
            pins_text: |
              1 +24V
              2 +24V
              3 0V
              PE PE
            bridges: ["1-2"]
    """
    id: str
    label: str = ""
    location: Optional[str] = None
    pins: list[Pin] = Field(default_factory=list)
    bridges: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _pins_text(cls, data):
        if isinstance(data, dict) and "pins_text" in data:
            data = dict(data)
            data["pins"] = list(data.get("pins") or []) + parse_pins_text(data.pop("pins_text"))
        return data

    @property
    def type_id(self) -> str:
        return f"__bornier__{self.id}"

    def connector_type(self) -> ConnectorType:
        return ConnectorType(id=self.type_id, family=BORNIER_FAMILY, n_points=len(self.pins),
                             caption=f"Bornier · {len(self.pins)} bornes")

    def to_connector(self) -> BoardConnector:
        return BoardConnector(ref=self.id, type=self.type_id, function=self.label or None,
                              pins=[p.model_copy() for p in self.pins], location=self.location,
                              bridges=list(self.bridges))


class Project(BaseModel):
    id: str
    title: str = ""
    plan: Optional[str] = None            # chemin du .drawio du projet
    # bibliothèques propres au projet (ex. domaine HVAC), chemins relatifs au fichier du projet
    libraries: list[str] = Field(default_factory=list)
    default_category: str = "signal"
    categories: list[WireCategory] = Field(default_factory=list)
    instances: list[BoardInstance] = Field(default_factory=list)
    terminals: list[Terminal] = Field(default_factory=list)
    # connecteurs hors carte, à brochage (ex. J3 : D-SUB9 sur nappe) ; broches « J3/1 »
    connectors: list[BoardConnector] = Field(default_factory=list)
    terminal_blocks: list[TerminalBlock] = Field(default_factory=list)
    # emplacements (repérage d'armoire, IEC 81346) : {"+A1": "Armoire de commande"}
    locations: dict[str, str] = Field(default_factory=dict)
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

    def external_connectors(self) -> list[BoardConnector]:
        """Connecteurs hors carte (broches « J3/1 ») puis borniers (bornes « X10/1 »)."""
        return list(self.connectors) + [tb.to_connector() for tb in self.terminal_blocks]

    def location_of(self, ref: str, instances: Optional[dict[str, str]] = None) -> Optional[str]:
        """Emplacement d'une broche « LV-P3/A6 », « J3/1 », « X10/1 » ou d'une borne « X1 »."""
        conn = ref.split("/")[0]
        if "/" not in ref:
            t = next((t for t in self.terminals if t.id == conn), None)
            return t.location if t else None
        ext = next((c for c in self.external_connectors() if c.ref == conn), None)
        if ext is not None:
            return ext.location
        inst = conn.rpartition("-")[0]
        bi = next((b for b in self.instances if b.instance == inst), None)
        return bi.location if bi else None

    def category(self, cid: Optional[str]) -> Optional[WireCategory]:
        return next((c for c in self.categories if c.id == cid), None)

    def category_for_number(self, n: int) -> Optional[WireCategory]:
        return next((c for c in self.categories if c.numbers[0] <= n <= c.numbers[1]), None)


class Library(BaseModel):
    connector_types: dict[str, ConnectorType] = Field(default_factory=dict)
    boards: dict[str, BoardType] = Field(default_factory=dict)
    # fichier d'origine de chaque objet : {"type:M12_A5_F": "...yaml", "board:586675": "...yaml"}
    sources: dict[str, str] = Field(default_factory=dict)

    def check(self) -> list[str]:
        """Contrôles de cohérence de la bibliothèque (liste d'erreurs lisibles)."""
        errors: list[str] = []
        for b in self.boards.values():
            for c in b.connectors:
                try:
                    for g in c.bridge_groups():
                        names = {c.pin(n).name for n in g}
                        if len(names) > 1:
                            errors.append(f"{b.id}/{c.ref} : pontet {'-'.join(g)} entre des bornes de noms "
                                          f"différents ({', '.join(sorted(names))})")
                except ValueError as exc:
                    errors.append(f"{b.id}/{exc}")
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


ConnectorType.model_rebuild()


def template_pins(ctype: ConnectorType) -> list[Pin]:
    """Brochage d'un connecteur posé seul : le modèle du type, sinon 1..n (A1..Bn en rangées A/B),
    broches sans nom, de nature « signal » (le nom vient de l'autre extrémité des fils)."""
    if ctype.pins:
        return [p.model_copy() for p in ctype.pins]
    if ctype.numbering == "AB_rows":
        half = (ctype.n_points + 1) // 2
        numbers = [f"A{i}" for i in range(1, half + 1)] + [f"B{i}" for i in range(1, ctype.n_points - half + 1)]
    else:
        numbers = [str(i) for i in range(1, ctype.n_points + 1)]
    return [Pin(n=n, name="", kind=PinKind.SIGNAL) for n in numbers]
