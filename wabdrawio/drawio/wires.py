"""Fils tracés à la main : identification, catégorie, numérotation, renvois.

Le dessin fait foi (décision D2). Un fil est une arête draw.io dont au moins
une extrémité est une broche (`wab_pin`). Ses données sont portées par
l'arête elle-même (élément <object>) :

    wab_wire      numéro (« 67 »)
    wab_category  catégorie du projet (signal, power, ribbon26…)
    wab_signal    signal retenu quand les deux bouts ne portent pas le même
                  nom (« * » = écart accepté tel quel)

Les renvois aux deux bouts (« 67 - LV-P3/A6 ») sont des étiquettes filles de
l'arête, d'identifiants `<arête>:a` / `<arête>:b`, régénérées à chaque
numérotation.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

from ..model import Project, WireCategory
from .reader import CellInfo, index_cells, pin_of

LABEL_SUFFIXES = (":a", ":b")


def is_end_label(cid: str) -> bool:
    return cid.endswith(LABEL_SUFFIXES)


def conn_of(pin_ref: Optional[str]) -> Optional[str]:
    """'LV-P3/A6' -> 'LV-P3'."""
    return pin_ref.split("/", 1)[0] if pin_ref else None


def split_pin(pin_ref: str) -> tuple[str, str, str]:
    """'OF1-P6/12' -> ('OF1', 'P6', '12')."""
    conn, _, pin = pin_ref.partition("/")
    inst, _, ref = conn.rpartition("-")
    return inst, ref, pin


# --------------------------------------------------------------------------
# Édition des cellules
# --------------------------------------------------------------------------
def ensure_object(root: ET.Element, info: CellInfo) -> ET.Element:
    """Transforme <mxCell> en <object><mxCell/></object> pour y porter des données."""
    elem = info.elem
    if elem.tag != "mxCell":
        return elem
    obj = ET.Element("object", {"label": elem.attrib.pop("value", ""), "id": elem.attrib.pop("id")})
    idx = list(root).index(elem)
    root.remove(elem)
    obj.append(elem)
    root.insert(idx, obj)
    info.elem = obj
    return obj


def _mxcell(elem: ET.Element) -> ET.Element:
    return elem if elem.tag == "mxCell" else elem.find("mxCell")


def set_style_keys(style: str, **kw) -> str:
    parts = [p for p in style.split(";") if p]
    keys = {p.split("=", 1)[0] for p in parts if "=" in p}
    out = []
    for p in parts:
        k = p.split("=", 1)[0]
        if k in kw:
            if kw[k] is not None:
                out.append(f"{k}={kw[k]}")
        else:
            out.append(p)
    out += [f"{k}={v}" for k, v in kw.items() if k not in keys and v is not None]
    return ";".join(out) + ";"


def _style_value(style: str, key: str) -> Optional[str]:
    m = re.search(rf"(?:^|;){re.escape(key)}=([^;]*)", style or "")
    return m.group(1) if m else None


# --------------------------------------------------------------------------
# Lecture des fils d'une page
# --------------------------------------------------------------------------
@dataclass
class PlanWire:
    id: str
    page: str
    a: Optional[str]                 # broche source (LV-P3/A6)
    b: Optional[str]
    number: Optional[int]
    category: Optional[str]
    signal: Optional[str]
    style: str
    info: CellInfo = field(repr=False, default=None)

    @property
    def complete(self) -> bool:
        return bool(self.a and self.b)


def plan_wires(page: str, cells: dict[str, CellInfo]) -> list[PlanWire]:
    out = []
    for c in cells.values():
        if not c.edge or is_end_label(c.id):
            continue
        a, b = pin_of(cells, c.source), pin_of(cells, c.target)
        if not (a or b or c.data.get("wab_wire")):
            continue  # arête sans lien avec une broche (flèche de légende…)
        num = c.data.get("wab_wire") or (c.value if c.value.isdigit() else None)
        out.append(PlanWire(c.id, page, a, b, int(num) if num and num.isdigit() else None,
                            c.data.get("wab_category"), c.data.get("wab_signal") or None, c.style, c))
    return out


def category_of(w: PlanWire, project: Project) -> WireCategory:
    """Catégorie : donnée explicite, sinon numéro, sinon couleur du trait, sinon défaut."""
    cat = project.category(w.category)
    if cat:
        return cat
    if w.number is not None:
        cat = project.category_for_number(w.number)
        if cat:
            return cat
    color = (_style_value(w.style, "strokeColor") or "").upper()
    for c in project.categories:
        if c.stroke_color.upper() == color:
            return c
    return project.category(project.default_category)


# --------------------------------------------------------------------------
# Numérotation
# --------------------------------------------------------------------------
@dataclass
class NumberingReport:
    numbered: list[str] = field(default_factory=list)      # « 67 : LV-P3/A6 - PO-P202/A6 »
    exhausted: list[str] = field(default_factory=list)     # catégories sans numéro libre


def _end_text(number: int, other: Optional[str], ribbon: bool) -> str:
    if not other:
        return str(number)
    return f"{number} - {conn_of(other) if ribbon else other}"


def number_wires(pages: list, project: Project) -> NumberingReport:
    """Numérote les fils sans numéro, applique le style de catégorie, pose les renvois."""
    report = NumberingReport()
    all_wires = []
    per_page = []
    for name, model in pages:
        cells = index_cells(model)
        ws = plan_wires(name, cells)
        per_page.append((model, cells, ws))
        all_wires += ws
    used = {w.number for w in all_wires if w.number is not None}

    for model, cells, ws in per_page:
        root = model.find("root")
        for w in sorted(ws, key=lambda w: (w.number is not None, w.id)):
            cat = category_of(w, project)
            if w.number is None:
                free = next((n for n in range(cat.numbers[0], cat.numbers[1] + 1) if n not in used), None)
                if free is None:
                    report.exhausted.append(f"{cat.id} {cat.numbers}")
                    continue
                w.number = free
                used.add(free)
                report.numbered.append(f"{free} : {w.a or '?'} - {w.b or '?'}")
            obj = ensure_object(root, w.info)
            obj.set("wab_wire", str(w.number))
            obj.set("wab_category", cat.id)
            obj.set("label", "")
            cell = _mxcell(obj)
            cell.set("style", set_style_keys(cell.get("style", ""), strokeColor=cat.stroke_color,
                                             strokeWidth=cat.stroke_width, endArrow="none",
                                             dashed=1 if cat.dashed else None))
            _set_end_labels(root, cells, w, cat)
    return report


LABEL_STYLE = ("edgeLabel;html=1;align=center;verticalAlign=middle;resizable=0;points=[];"
               "fontSize=9;labelBackgroundColor=#FFFFFF;connectable=0;")


def _set_end_labels(root: ET.Element, cells: dict[str, CellInfo], w: PlanWire, cat: WireCategory) -> None:
    ribbon = cat.kind == "ribbon_1to1"
    for suffix, other, x in ((":a", w.b, "-0.7"), (":b", w.a, "0.7")):
        lid = w.id + suffix
        if lid in cells:
            root.remove(cells[lid].elem)
        lbl = ET.SubElement(root, "mxCell", {"id": lid, "value": _end_text(w.number, other, ribbon),
                                             "style": LABEL_STYLE, "parent": w.id, "vertex": "1"})
        g = ET.SubElement(lbl, "mxGeometry", {"x": x, "relative": "1", "as": "geometry"})
        ET.SubElement(g, "mxPoint", {"as": "offset"})


def set_wire_signal(pages: list, wire_id: str, signal: str) -> bool:
    """Retient un nom de signal pour un fil (résolution d'un écart, décision Q7)."""
    for _, model in pages:
        cells = index_cells(model)
        if wire_id in cells and cells[wire_id].edge:
            obj = ensure_object(model.find("root"), cells[wire_id])
            if signal:
                obj.set("wab_signal", signal)
            else:
                obj.attrib.pop("wab_signal", None)
            return True
    return False
