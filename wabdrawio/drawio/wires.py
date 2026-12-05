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

Un fil qui change de folio est tracé en deux moitiés, chacune terminée sur un
renvoi de folio (`wab_type=offpage`) de même libellé. Les deux moitiés forment
un seul fil logique : même numéro, et chaque bout renvoie à l'autre extrémité
avec son folio et sa zone de grille (« 67 - PO-P202/A6 (f2/C4) »).
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Optional

from ..model import Project, WireCategory
from .folio import FolioGeometry, folio_scale_of
from .reader import CellInfo, abs_rect, index_cells, pin_of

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
# Lecture des fils
# --------------------------------------------------------------------------
@dataclass
class PlanWire:
    id: str
    page: str
    a: Optional[str]                 # extrémité source : broche (LV-P3/A6) ou borne (X1)
    b: Optional[str]
    number: Optional[int]
    category: Optional[str]
    signal: Optional[str]
    style: str
    info: CellInfo = field(repr=False, default=None)
    off_a: Optional[str] = None      # libellé du renvoi de folio côté source
    off_b: Optional[str] = None
    halves: list["PlanWire"] = field(default_factory=list, repr=False)  # fil logique : ses moitiés
    cross_page: bool = False         # extrémité sur un autre folio (incohérent pour draw.io)

    @property
    def complete(self) -> bool:
        return bool(self.a and self.b)


def _offpage_key(cells: dict[str, CellInfo], cid: Optional[str]) -> Optional[str]:
    c = cells.get(cid) if cid else None
    if c is not None and c.data.get("wab_type") == "offpage":
        return re.sub(r"<[^>]+>", "", c.data.get("label", c.value) or "").strip() or c.id
    return None


def plan_wires(page: str, cells: dict[str, CellInfo],
               elsewhere: Optional[dict[str, str]] = None) -> list[PlanWire]:
    """Arêtes de la page reliées à une broche, une borne ou un renvoi (moitiés non appariées).
    elsewhere : {id de cellule: broche} des autres folios, pour résoudre une extrémité
    rattachée par erreur à une broche qui n'est plus sur ce folio (marquée `cross_page`)."""
    out = []
    for c in cells.values():
        if not c.edge or is_end_label(c.id):
            continue
        a, b = pin_of(cells, c.source), pin_of(cells, c.target)
        cross = False
        if elsewhere:
            if a is None and c.source not in cells and c.source in elsewhere:
                a, cross = elsewhere[c.source], True
            if b is None and c.target not in cells and c.target in elsewhere:
                b, cross = elsewhere[c.target], True
        oa, ob = _offpage_key(cells, c.source), _offpage_key(cells, c.target)
        if not (a or b or oa or ob or c.data.get("wab_wire")):
            continue  # arête sans lien avec une broche (flèche de légende…)
        num = c.data.get("wab_wire") or (c.value if c.value.isdigit() else None)
        w = PlanWire(c.id, page, a, b, int(num) if num and num.isdigit() else None,
                     c.data.get("wab_category"), c.data.get("wab_signal") or None, c.style, c, oa, ob)
        w.cross_page = cross
        out.append(w)
    return out


def pin_ids(pages: list) -> dict[str, str]:
    """{id de cellule: broche ou borne} sur tout le plan."""
    out = {}
    for _, model in pages:
        for c in index_cells(model).values():
            ref = c.data.get("wab_pin") or c.data.get("wab_term")
            if ref and c.data.get("wab_type") in ("pin", "terminal"):
                out[c.id] = ref
            elif c.id.startswith("wab:pinname:"):
                out[c.id] = c.id  # résolu plus bas
    for cid in list(out):
        if cid.startswith("wab:pinname:"):
            out[cid] = out.get(cid.replace("wab:pinname:", "wab:pin:", 1), "")
    return out


@dataclass
class PairingIssue:
    code: str          # renvoi_orphelin | renvoi_multiple | renvoi_numeros
    key: str
    halves: list[PlanWire]


def logical_wires(page_wires: list[PlanWire]) -> tuple[list[PlanWire], list[PairingIssue]]:
    """Apparie les moitiés de fils de part et d'autre des renvois de folio."""
    out, issues = [], []
    groups: dict[str, list[PlanWire]] = {}
    for w in page_wires:
        key = w.off_a or w.off_b
        if key is None:
            w.halves = [w]
            out.append(w)
        else:
            groups.setdefault(key, []).append(w)
    for key, hs in groups.items():
        if len(hs) != 2:
            issues.append(PairingIssue("renvoi_orphelin" if len(hs) == 1 else "renvoi_multiple", key, hs))
            for h in hs:  # chaque moitié reste visible, extrémité renvoi = non accrochée
                h.halves = [h]
                out.append(h)
            continue
        h1, h2 = hs
        end1 = h1.b if h1.off_a else h1.a
        end2 = h2.b if h2.off_a else h2.a
        nums = {h.number for h in hs if h.number is not None}
        if len(nums) > 1:
            issues.append(PairingIssue("renvoi_numeros", key, hs))
        out.append(PlanWire(f"{h1.id}+{h2.id}", f"{h1.page} / {h2.page}" if h1.page != h2.page else h1.page,
                            end1, end2, min(nums) if nums else None, h1.category or h2.category,
                            h1.signal or h2.signal, h1.style, h1.info, halves=[h1, h2]))
    return out, issues


def is_wiring_page(name: str) -> bool:
    """Les fils ne se lisent que sur les folios de câblage (pas sur le synoptique)."""
    return not name.startswith("Synoptique")


def all_logical_wires(pages: list) -> tuple[list[PlanWire], list[PairingIssue]]:
    ws = []
    for name, model in pages:
        if is_wiring_page(name):
            ws += plan_wires(name, index_cells(model))
    return logical_wires(ws)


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


class _Locator:
    """Folio et zone de grille d'une extrémité (broche ou borne)."""

    def __init__(self, pages: list):
        self.where: dict[str, tuple[int, float, float]] = {}
        for k, (_, model) in enumerate(pages, start=1):
            cells = index_cells(model)
            s = folio_scale_of(model)
            for c in cells.values():
                ref = c.data.get("wab_pin") or c.data.get("wab_term")
                if ref and ref not in self.where:
                    x, y, w, h = abs_rect(cells, c.id)
                    self.where[ref] = (k, s, x + w / 2, y + h / 2)

    def ref(self, end: Optional[str]) -> str:
        if not end or end not in self.where:
            return ""
        k, s, x, y = self.where[end]
        return f"f{k}/{FolioGeometry(s).zone(x, y)}"


def _end_text(number: int, other: Optional[str], ribbon: bool, where: str = "") -> str:
    if not other:
        return str(number)
    text = f"{number} - {conn_of(other) if ribbon else other}"
    return f"{text} ({where})" if where else text


def number_wires(pages: list, project: Project) -> NumberingReport:
    """Numérote les fils sans numéro, applique le style de catégorie, pose les renvois."""
    report = NumberingReport()
    per_page = {}
    halves = []
    for name, model in pages:
        if not is_wiring_page(name):
            continue
        cells = index_cells(model)
        per_page[name] = (model, cells)
        halves += plan_wires(name, cells)
    wires, _ = logical_wires(halves)
    used = {w.number for w in wires if w.number is not None}
    loc = _Locator(pages)

    for w in sorted(wires, key=lambda w: (w.number is not None, w.id)):
        cat = category_of(w, project)
        if w.number is None:
            free = next((n for n in range(cat.numbers[0], cat.numbers[1] + 1) if n not in used), None)
            if free is None:
                report.exhausted.append(f"{cat.id} {cat.numbers}")
                continue
            w.number = free
            used.add(free)
            report.numbered.append(f"{free} : {w.a or '?'} - {w.b or '?'}")
        ribbon = cat.kind == "ribbon_1to1"
        paired = len(w.halves) == 2
        for h in w.halves:
            model, cells = per_page[h.page]
            root = model.find("root")
            obj = ensure_object(root, h.info)
            obj.set("wab_wire", str(w.number))
            obj.set("wab_category", cat.id)
            obj.set("label", "")
            if w.signal:
                obj.set("wab_signal", w.signal)
            cell = _mxcell(obj)
            cell.set("style", set_style_keys(cell.get("style", ""), strokeColor=cat.stroke_color,
                                             strokeWidth=cat.stroke_width, endArrow="none",
                                             dashed=1 if cat.dashed else None))
            if paired:
                mine = h.b if h.off_a else h.a          # extrémité de cette moitié côté broche
                other = w.b if mine == w.a else w.a     # extrémité de l'autre moitié
                pin_end_text = _end_text(w.number, other, ribbon, loc.ref(other))
                off_text = f"{w.number} → {loc.ref(other) or '?'}"
                # :a est posé côté source, :b côté cible. Près de la broche : l'autre bout du fil ;
                # près du renvoi : le folio et la zone où le fil continue.
                texts = (pin_end_text, off_text) if h.off_b else (off_text, pin_end_text)
                _set_end_labels(root, cells, h, texts)
            else:
                _set_end_labels(root, cells, h, (_end_text(w.number, w.b, ribbon), _end_text(w.number, w.a, ribbon)))
    return report


LABEL_STYLE = ("edgeLabel;html=1;verticalAlign=middle;resizable=0;points=[];"
               "fontSize=9;labelBackgroundColor=#FFFFFF;connectable=0;")


def _end_offset(cells: dict[str, CellInfo], end_id: Optional[str]) -> float:
    """Décalage horizontal du renvoi : du côté où le fil quitte la broche."""
    c = cells.get(end_id or "")
    if c is not None and c.id.startswith("wab:pinname:"):
        c = cells.get(c.id.replace("wab:pinname:", "wab:pin:", 1)) or c
    if c is not None and "[[1,0.5]]" in c.style:
        return 45.0
    return -45.0


def _set_end_labels(root: ET.Element, cells: dict[str, CellInfo], w: PlanWire, texts: tuple[str, str]) -> None:
    """texts = (étiquette côté source, étiquette côté cible), posées juste à la sortie de
    chaque extrémité (et non au milieu d'un long trajet)."""
    for suffix, text, x, end in ((":a", texts[0], "-1", w.info.source), (":b", texts[1], "1", w.info.target)):
        lid = w.id + suffix
        if lid in cells:
            root.remove(cells[lid].elem)
        lbl = ET.SubElement(root, "mxCell", {"id": lid, "value": text,
                                             "style": LABEL_STYLE + "align=" + ("right;" if _end_offset(cells, end) < 0 else "left;"),
                                             "parent": w.id, "vertex": "1"})
        g = ET.SubElement(lbl, "mxGeometry", {"x": x, "relative": "1", "as": "geometry"})
        ET.SubElement(g, "mxPoint", {"x": f"{_end_offset(cells, end):g}", "y": "-7", "as": "offset"})


def set_wire_signal(pages: list, wire_id: str, signal: str) -> bool:
    """Retient un nom de signal pour un fil (résolution d'un écart, décision Q7).
    Pour un fil apparié (« id1+id2 »), la donnée est portée par ses deux moitiés."""
    found = False
    for part in wire_id.split("+"):
        for _, model in pages:
            cells = index_cells(model)
            if part in cells and cells[part].edge:
                obj = ensure_object(model.find("root"), cells[part])
                if signal:
                    obj.set("wab_signal", signal)
                else:
                    obj.attrib.pop("wab_signal", None)
                found = True
                break
    return found


def merge_obsolete_offpage(pages: list) -> list[str]:
    """Après une réorganisation : un fil à renvois dont les deux broches sont désormais sur
    le même folio redevient un fil direct (numéro, catégorie, signal conservés) ; les deux
    moitiés et leurs renvois sont supprimés. Renvoie les numéros des fils fusionnés."""
    pin_page: dict[str, tuple[int, str]] = {}
    for k, (_, model) in enumerate(pages):
        for c in index_cells(model).values():
            ref = c.data.get("wab_pin") or c.data.get("wab_term")
            if ref and c.data.get("wab_type") in ("pin", "terminal"):
                pin_page.setdefault(ref, (k, c.id))
    everywhere = pin_ids(pages)
    halves = []
    for name, model in pages:
        if is_wiring_page(name):
            halves += plan_wires(name, index_cells(model), everywhere)
    wires, _ = logical_wires(halves)
    merged = []
    for w in wires:
        if len(w.halves) != 2 or not (w.a and w.b) or w.a not in pin_page or w.b not in pin_page:
            continue
        (ka, ida), (kb, idb) = pin_page[w.a], pin_page[w.b]
        if ka != kb:
            continue
        model = pages[ka][1]
        root = model.find("root")
        h1 = w.halves[0]
        attrs = {k: v for k, v in h1.info.data.items() if k.startswith("wab_") and k != "wab_type"}
        style = h1.info.style
        # suppression des moitiés, de leurs renvois d'extrémité et des symboles de renvoi
        for h in w.halves:
            for _, m in pages:
                r = m.find("root")
                cells = index_cells(m)
                if h.id not in cells:
                    continue
                c = cells[h.id]
                markers = [e for e in (c.source, c.target) if e in cells and cells[e].data.get("wab_type") == "offpage"]
                for cid in [h.id, h.id + ":a", h.id + ":b"] + markers:
                    if cid in cells and cells[cid].elem in list(r):
                        r.remove(cells[cid].elem)
        new_id = f"{h1.id}m"
        obj = ET.SubElement(root, "object", {"label": "", **attrs, "id": new_id})
        cell = ET.SubElement(obj, "mxCell", {"style": style, "parent": "1", "edge": "1",
                                             "source": ida, "target": idb})
        ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        merged.append(str(w.number or new_id))
    return merged
