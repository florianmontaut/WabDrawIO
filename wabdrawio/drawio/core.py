"""Briques XML draw.io : cellules, styles, fichiers, (dé)compression.

draw.io peut stocker une page « compressée » : XML encodé en URL, puis
déflaté (deflate brut), puis base64. Ce n'est pas un chiffrement ; on sait
lire les deux formes et on écrit toujours en clair (diffable sous git).
"""
from __future__ import annotations

import base64
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

WAB = "wab"  # préfixe des identifiants et attributs WABdrawio

_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:-]")


def make_id(*parts: str) -> str:
    """Identifiant déterministe : make_id('pin','LV','P3','A6') -> 'wab:pin:LV:P3:A6'."""
    return ":".join([WAB] + [_ID_SAFE.sub("_", str(p)) for p in parts])


def style(base: str = "", **kw) -> str:
    """Construit une chaîne de style draw.io : 'base;k=v;...;'."""
    items = [base.rstrip(";")] if base else []
    for k, v in kw.items():
        if v is None:
            continue
        if isinstance(v, bool):
            v = int(v)
        items.append(f"{k}={v}")
    return ";".join(items) + ";"


# --------------------------------------------------------------------------
# Cellules
# --------------------------------------------------------------------------
@dataclass
class Geometry:
    x: float = 0
    y: float = 0
    width: float = 0
    height: float = 0
    relative: bool = False

    def to_xml(self, parent: ET.Element) -> ET.Element:
        g = ET.SubElement(parent, "mxGeometry")
        for k in ("x", "y", "width", "height"):
            v = getattr(self, k)
            if v:
                g.set(k, _num(v))
        if self.relative:
            g.set("relative", "1")
        g.set("as", "geometry")  # et non `as_` : sinon draw.io ignore la géométrie
        return g


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.2f}"


@dataclass
class Cell:
    """Une cellule draw.io (sommet ou arête), éventuellement porteuse de données.

    Si `data` est renseigné, la cellule est émise comme
    <object label=... clé=valeur id=...><mxCell .../></object>, ce qui rend les
    données visibles dans « Modifier les données » de draw.io.
    """
    id: str
    parent: str
    value: str = ""
    style: str = ""
    geometry: Optional[Geometry] = None
    vertex: bool = True
    source: Optional[str] = None
    target: Optional[str] = None
    data: dict[str, str] = field(default_factory=dict)

    def to_xml(self) -> ET.Element:
        if self.data:
            obj = ET.Element("object", {"label": self.value})
            for k, v in self.data.items():
                obj.set(k, str(v))
            obj.set("id", self.id)
            cell = ET.SubElement(obj, "mxCell")
            root = obj
        else:
            cell = ET.Element("mxCell", {"id": self.id})
            if self.value:
                cell.set("value", self.value)
            root = cell
        if self.style:
            cell.set("style", self.style)
        cell.set("parent", self.parent)
        if self.vertex:
            cell.set("vertex", "1")
        else:
            cell.set("edge", "1")
            if self.source:
                cell.set("source", self.source)
            if self.target:
                cell.set("target", self.target)
        (self.geometry or Geometry(relative=not self.vertex)).to_xml(cell)
        return root


# --------------------------------------------------------------------------
# Modèle de graphe / fichier
# --------------------------------------------------------------------------
def graph_model(cells: Iterable[Cell], page_w: int = 1654, page_h: int = 1169) -> ET.Element:
    """<mxGraphModel> complet (A3 paysage par défaut, en px à 96 dpi ~ 1654x1169)."""
    model = ET.Element("mxGraphModel", {
        "dx": "1200", "dy": "800", "grid": "1", "gridSize": "10", "guides": "1",
        "tooltips": "1", "connect": "1", "arrows": "1", "fold": "1", "page": "1",
        "pageScale": "1", "pageWidth": str(page_w), "pageHeight": str(page_h),
        "math": "0", "shadow": "0"})
    root = ET.SubElement(model, "root")
    ET.SubElement(root, "mxCell", {"id": "0"})
    ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})
    for c in cells:
        root.append(c.to_xml() if isinstance(c, Cell) else c)
    return model


def mxfile(pages: list[tuple[str, ET.Element]]) -> ET.Element:
    f = ET.Element("mxfile", {"host": "WABdrawio", "compressed": "false"})
    for i, (name, model) in enumerate(pages):
        d = ET.SubElement(f, "diagram", {"id": make_id("page", str(i)), "name": name})
        d.append(model)
    return f


def to_string(elem: ET.Element) -> str:
    ET.indent(elem, space="  ")
    return ET.tostring(elem, encoding="unicode")


def write_drawio(path: str | Path, pages: list[tuple[str, ET.Element]]) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_string(mxfile(pages)), encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# Compression draw.io
# --------------------------------------------------------------------------
def compress(xml: str) -> str:
    raw = urllib.parse.quote(xml, safe="~()*!.'")
    co = zlib.compressobj(9, zlib.DEFLATED, -15)
    data = co.compress(raw.encode("utf-8")) + co.flush()
    return base64.b64encode(data).decode("ascii")


def decompress(data: str) -> str:
    raw = zlib.decompress(base64.b64decode(data), -15).decode("utf-8")
    return urllib.parse.unquote(raw)


def read_models(path_or_text: str | Path) -> list[tuple[str, ET.Element]]:
    """Lit un .drawio / .xml (compressé ou non) -> [(nom de page, mxGraphModel)]."""
    if isinstance(path_or_text, Path) or (isinstance(path_or_text, str) and not path_or_text.lstrip().startswith("<")):
        text = Path(path_or_text).read_text(encoding="utf-8")
    else:
        text = path_or_text
    root = ET.fromstring(text)
    if root.tag == "mxGraphModel":
        return [("Page-1", root)]
    pages = []
    for d in root.iter("diagram"):
        model = d.find("mxGraphModel")
        if model is None and (d.text or "").strip():
            model = ET.fromstring(decompress(d.text.strip()))
        if model is not None:
            pages.append((d.get("name", ""), model))
    return pages
