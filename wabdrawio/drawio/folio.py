"""Folios A4 à A0 : cadre, grille de repérage, cartouche, légende (EF-13).

Un folio est une page draw.io au format choisi (paysage). draw.io exporte 1 px
pour 0,72 pt : 1654 x 1169 px donnent exactement un A3 en PDF, 4682 x 3311 px
un A0. Quand le dessin ne tient pas à l'échelle 1, le folio est dessiné à
l'échelle s (page s fois plus grande) et l'export PDF le ramène au format.
La grille suit la maille du cartouche Wabtec A3 (16 x 8) : 45 x 23 en A0.
Le cartouche et la légende gardent la même taille imprimée quel que soit le
format.

Le cadre et le cartouche vivent sur un calque « Cartouche » verrouillé, placé
sous le dessin et régénéré à chaque passage : le dessinateur ne peut pas le
déplacer par erreur et toute modification du projet (révision, titre) se
reporte sur tous les folios.
"""
from __future__ import annotations

import base64
import json
import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..model import FORMATS_MM, Project, Revision, TitleBlock
from .core import Cell, Geometry, style

A3_W, A3_H = 1654, 1169
PX_PER_MM = 3.937          # draw.io : 100 px par pouce
COLS, ROWS = 16, 8               # grille du format A3
ROW_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"   # sans I ni O (ISO 5457)
FOLIO_LAYER = "wab:layer:cartouche"

# dimensions à l'échelle 1 (px draw.io)
MARGIN = 20      # bord de page -> cadre extérieur
BAND = 22        # bande des repères de grille
TB_W, TB_H = 640, 200     # cartouche
LEG_W, LEG_H = 330, 170   # légende
PAD = 16


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    def overlaps(self, o: "Rect", gap: float = 0) -> bool:
        return not (self.right + gap <= o.x or o.right + gap <= self.x or
                    self.bottom + gap <= o.y or o.bottom + gap <= self.y)


def format_px(fmt: str) -> tuple[float, float]:
    w, h = FORMATS_MM[fmt]
    return round(w * PX_PER_MM), round(h * PX_PER_MM)


@dataclass(frozen=True)
class FolioGeometry:
    s: float
    fmt: str = "A3"

    @property
    def page(self) -> tuple[float, float]:
        w, h = format_px(self.fmt)
        return w * self.s, h * self.s

    @property
    def grid(self) -> tuple[int, int]:
        w, h = FORMATS_MM[self.fmt]
        return max(4, round(COLS * w / 420)), min(len(ROW_LETTERS), max(4, round(ROWS * h / 297)))

    @property
    def outer(self) -> Rect:
        m = MARGIN * self.s
        w, h = self.page
        return Rect(m, m, w - 2 * m, h - 2 * m)

    @property
    def inner(self) -> Rect:
        o, b = self.outer, BAND * self.s
        return Rect(o.x + b, o.y + b, o.w - 2 * b, o.h - 2 * b)

    @property
    def title_block(self) -> Rect:
        i = self.inner
        return Rect(i.right - TB_W * self.s, i.bottom - TB_H * self.s, TB_W * self.s, TB_H * self.s)

    @property
    def legend(self) -> Rect:
        i = self.inner
        return Rect(i.x, i.bottom - LEG_H * self.s, LEG_W * self.s, LEG_H * self.s)

    @property
    def work(self) -> Rect:
        """Zone de dessin : intérieur du cadre, au-dessus de la bande cartouche / légende."""
        i, p = self.inner, PAD * self.s
        bottom = min(self.title_block.y, self.legend.y) - p
        return Rect(i.x + p, i.y + p, i.w - 2 * p, bottom - i.y - p)

    def zone(self, x: float, y: float) -> str:
        """Repère de grille d'un point : « C4 »."""
        i = self.inner
        cols, rows = self.grid
        col = min(cols, max(1, int((x - i.x) / (i.w / cols)) + 1))
        row = min(rows - 1, max(0, int((y - i.y) / (i.h / rows))))
        return f"{ROW_LETTERS[row]}{col}"

    def printed_pt(self, font_px: float) -> float:
        """Taille imprimée (pt) d'une police de font_px dessinée sur ce folio."""
        return font_px * 0.72 / self.s


def needed_scale(sizes: list[tuple[float, float]], minimum: float = 1.0, fmt: str = "A3") -> float:
    """Plus petite échelle (au quart près) pour que chaque dessin tienne dans la zone de dessin."""
    w1 = FolioGeometry(1, fmt).work
    need = minimum
    for w, h in sizes:
        need = max(need, w / w1.w, h / w1.h)
    return math.ceil(need * 4) / 4


def folio_geometry_of(model: ET.Element) -> FolioGeometry:
    """Format et échelle mémorisés dans le folio (à défaut : A3, échelle d'après la largeur)."""
    for e in model.find("root"):
        if e.get("wab_format"):
            try:
                return FolioGeometry(float(e.get("wab_scale", 1)), e.get("wab_format"))
            except ValueError:
                break
    try:
        return FolioGeometry(float(model.get("pageWidth", A3_W)) / A3_W)
    except ValueError:
        return FolioGeometry(1.0)


def folio_scale_of(model: ET.Element) -> float:
    return folio_geometry_of(model).s


# --------------------------------------------------------------------------
# Dessin du cadre et du cartouche
# --------------------------------------------------------------------------
def _text(cid, value, x, y, w, h, s, size=10, bold=False, align="center", valign="middle",
          border=True, color=None, fill=None) -> Cell:
    st = style("rounded=0" if border else "text", html=1, whiteSpace="wrap", fontSize=round(size * s, 1),
               fontStyle=1 if bold else None, align=align, verticalAlign=valign,
               spacingLeft=round(4 * s, 1) if align == "left" else None,
               strokeColor="#000000" if border else "none", fillColor=fill or "none",
               fontColor=color, strokeWidth=round(0.8 * s, 2) if border else None,
               connectable=0, editable=0)
    return Cell(cid, FOLIO_LAYER, value, st, Geometry(x, y, w, h))


def _logo_cell(cid: str, path: str, r: Rect) -> Optional[Cell]:
    p = Path(path)
    if not p.is_file():
        return None
    kind = {"png": "png", "jpg": "jpeg", "jpeg": "jpeg", "svg": "svg+xml"}.get(p.suffix.lower().lstrip("."))
    if not kind:
        return None
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    # draw.io attend « data:image/png,<base64> » (sans « ;base64 » : le « ; » casserait le style)
    st = f"shape=image;imageAspect=1;aspect=fixed;image=data:image/{kind},{data};connectable=0;editable=0;"
    return Cell(cid, FOLIO_LAYER, "", st, Geometry(r.x, r.y, r.w, r.h))


def folio_cells(g: FolioGeometry, project: Project, page_name: str, folio: int, total: int,
                key: str, tb: Optional[TitleBlock] = None) -> list[Cell]:
    s = g.s
    tb = tb or project.title_block
    cid = lambda n: f"wab:folio:{key}:{n}"
    out: list[Cell] = []
    o, i = g.outer, g.inner
    frame = style("rounded=0", fillColor="none", strokeColor="#000000", connectable=0, editable=0)
    # rectangle invisible aux dimensions de la page : l'export PDF, qui recadre sur le
    # contenu, produit alors exactement le format A3
    pw, ph = g.page
    out.append(Cell(cid("page"), FOLIO_LAYER, "", style("rounded=0", fillColor="none", strokeColor="none",
                                                        connectable=0, editable=0), Geometry(0, 0, pw, ph)))
    out.append(Cell(cid("outer"), FOLIO_LAYER, "", style(frame, strokeWidth=round(1.5 * s, 2)), Geometry(o.x, o.y, o.w, o.h)))
    out.append(Cell(cid("inner"), FOLIO_LAYER, "", style(frame, strokeWidth=round(1 * s, 2)), Geometry(i.x, i.y, i.w, i.h)))

    # grille : n° de colonnes en haut / en bas, lettres de rangées à gauche / à droite
    cols, rows = g.grid
    cw, rh, b = i.w / cols, i.h / rows, BAND * s
    for c in range(cols):
        for side, y in (("t", o.y), ("b", i.bottom)):
            out.append(_text(cid(f"col{side}{c + 1}"), str(c + 1), i.x + c * cw, y, cw, b, s, 10))
    for r in range(rows):
        for side, x in (("l", o.x), ("r", i.right)):
            out.append(_text(cid(f"row{side}{r}"), ROW_LETTERS[r], x, i.y + r * rh, b, rh, s, 10))

    # cartouche
    t = g.title_block
    u = lambda v: v * s
    out.append(Cell(cid("tb"), FOLIO_LAYER, "", style(frame, fillColor="#FFFFFF", strokeWidth=round(1.2 * s, 2)),
                    Geometry(t.x, t.y, t.w, t.h)))
    # révisions (la plus récente en haut), 3 lignes + en-tête
    cols = [("Rév.", 40), ("Date", 80), ("Modification", 440), ("Auteur", 80)]
    x = t.x
    for k, (name, w) in enumerate(cols):
        out.append(_text(cid(f"revh{k}"), name, x, t.y, u(w), u(18), s, 9, bold=True, fill="#F2F2F2"))
        x += u(w)
    revs = list(reversed(tb.revisions))[:3]
    for r in range(3):
        rv = revs[r] if r < len(revs) else None
        vals = [rv.rev, rv.date, rv.description, rv.author] if rv else ["", "", "", ""]
        x = t.x
        for k, (_, w) in enumerate(cols):
            out.append(_text(cid(f"rev{r}_{k}"), vals[k], x, t.y + u(18 + 16 * r), u(w), u(16), s, 9,
                             align="left" if k == 2 else "center"))
            x += u(w)
    y0 = t.y + u(66)
    lower = t.h - u(66)
    # colonne gauche : société (+ logo) puis visa
    company = "<br>".join(tb.company) or "&nbsp;"
    out.append(_text(cid("company"), company, t.x, y0, u(220), lower - u(48), s, 8, align="left", valign="top"))
    if tb.logo:
        logo = _logo_cell(cid("logo"), tb.logo, Rect(t.x + u(150), y0 + u(4), u(64), u(36)))
        if logo:
            out.append(logo)
    for k, (lab, val) in enumerate((("Dessiné", tb.drawn), ("Vérifié", tb.checked), ("Approuvé", tb.approved))):
        yy = t.y + t.h - u(48) + u(16) * k
        out.append(_text(cid(f"visa{k}l"), lab, t.x, yy, u(70), u(16), s, 8, align="left", fill="#F2F2F2"))
        out.append(_text(cid(f"visa{k}v"), val, t.x + u(70), yy, u(80), u(16), s, 8))
        out.append(_text(cid(f"visa{k}d"), tb.date if k == 0 else "", t.x + u(150), yy, u(70), u(16), s, 8))
    # colonne centrale : titre, sous-titre, nom du folio, n° de plan
    title = f"<b>{tb.title or project.title}</b>"
    if tb.subtitle:
        title += f"<br>{tb.subtitle}"
    title += f"<br><i>{page_name}</i>"
    out.append(_text(cid("title"), title, t.x + u(220), y0, u(300), lower - u(48), s, 13))
    out.append(_text(cid("number"), tb.drawing_number or project.id, t.x + u(220), t.y + t.h - u(48), u(300), u(48),
                     s, 18, bold=True))
    # colonne droite : folio, format
    out.append(_text(cid("foliol"), "Folio", t.x + u(520), y0, u(120), u(20), s, 8, fill="#F2F2F2"))
    out.append(_text(cid("folio"), f"{folio} / {total}", t.x + u(520), y0 + u(20), u(120), lower - u(68), s, 18, bold=True))
    fmt = g.fmt + (f" - échelle {1 / s:.2g}" if s != 1 else "")
    out.append(_text(cid("format"), fmt, t.x + u(520), t.y + t.h - u(48), u(120), u(48), s, 9))

    # légende : catégories de liaisons + surlignage DRC
    lg = g.legend
    out.append(Cell(cid("leg"), FOLIO_LAYER, "", style(frame, fillColor="#FFFFFF"), Geometry(lg.x, lg.y, lg.w, lg.h)))
    out.append(_text(cid("legt"), "<b>Légende</b>", lg.x, lg.y, lg.w, u(18), s, 9, border=False, align="left"))
    rows = [(c.stroke_color, c.stroke_width, c.dashed, f"{c.label} : {c.numbers[0]}-{c.numbers[1]}")
            for c in project.categories]
    step = min(u(18), (lg.h - u(22)) / max(len(rows) + 1, 1))
    for k, (color, width, dashed, label) in enumerate(rows):
        yy = lg.y + u(20) + step * k
        out.append(Cell(cid(f"legl{k}"), FOLIO_LAYER, "",
                        style("line", strokeColor=color, strokeWidth=round(width * s, 2),
                              dashed=1 if dashed else None, connectable=0, editable=0),
                        Geometry(lg.x + u(8), yy + step / 2 - 1, u(46), 2)))
        out.append(_text(cid(f"legx{k}"), label, lg.x + u(60), yy, lg.w - u(64), step, s, 8, border=False, align="left"))
    yy = lg.y + u(20) + step * len(rows)
    out.append(Cell(cid("legdrc"), FOLIO_LAYER, "",
                    style("rounded=0", fillColor="#FF0000", opacity=35, strokeColor="#FF0000", connectable=0, editable=0),
                    Geometry(lg.x + u(8), yy + step * 0.2, u(46), step * 0.6)))
    out.append(_text(cid("legdrcx"), "Broche en erreur (calque DRC, non imprimé)", lg.x + u(60), yy,
                     lg.w - u(64), step, s, 8, border=False, align="left"))
    return out


def document_of(page_name: str) -> str:
    """Chaque type de folio forme un document : câblage (ex. 586654), synoptique (ex. 586652)."""
    return "synoptic" if page_name.startswith("Synoptique") else "wiring"


def _parent_of(elem: ET.Element):
    cell = elem if elem.tag == "mxCell" else elem.find("mxCell")
    return cell.get("parent") if cell is not None else None


def clear_layer(root: ET.Element, layer_id: str, own_prefix: str) -> None:
    """Supprime un calque généré et ses cellules ; une cellule du dessin tombée par erreur
    sur ce calque (glissé dans draw.io) est rendue au calque de dessin, jamais effacée."""
    for child in list(root):
        cid = child.get("id") or ""
        parent = _parent_of(child)
        if cid == layer_id:
            root.remove(child)
        elif parent == layer_id:
            if cid.startswith(own_prefix):
                root.remove(child)
            else:
                cell = child if child.tag == "mxCell" else child.find("mxCell")
                cell.set("parent", "1")


def _plan_revisions(pages: list) -> list[Revision]:
    for _, model in pages:
        for e in model.find("root"):
            if e.get("id") == "wab:revisions":
                try:
                    return [Revision(**r) for r in json.loads(e.get("wab_revisions") or "[]")]
                except (ValueError, TypeError):
                    return []
    return []


def apply_folios(pages: list, project: Project, scale: float, fmt: str = "A3") -> int:
    """(Re)dessine cadre + cartouche sur chaque page, au format fmt x scale.
    Les folios sont numérotés par document (câblage d'un côté, synoptique de l'autre)."""
    g = FolioGeometry(scale, fmt)
    pw, ph = g.page
    extra_revs = _plan_revisions(pages)
    docs: dict[str, list[str]] = {}
    for name, _ in pages:
        docs.setdefault(document_of(name), []).append(name)
    for name, model in pages:
        doc = document_of(name)
        n, total = docs[doc].index(name) + 1, len(docs[doc])
        tb = project.synoptic_title_block if doc == "synoptic" and project.synoptic_title_block else project.title_block
        if doc == "wiring" and extra_revs:   # révisions enregistrées dans le plan (« Nouvelle révision »)
            known = {r.rev for r in tb.revisions}
            tb = tb.model_copy(update={"revisions": list(tb.revisions) + [r for r in extra_revs if r.rev not in known]})
        model.set("pageWidth", f"{pw:g}")
        model.set("pageHeight", f"{ph:g}")
        model.set("pageScale", "1")
        root = model.find("root")
        clear_layer(root, FOLIO_LAYER, "wab:folio:")
        # calque juste après le calque de dessin « 1 » : celui-ci reste le premier, donc le
        # calque courant de draw.io (les nouveaux dessins y vont, jamais dans le cartouche)
        first = next((k for k, c in enumerate(root) if c.get("id") == "1"), None)
        idx = len(root) if first is None else first + 1
        while idx < len(root) and _parent_of(root[idx]) not in ("0", None):
            idx += 1
        elems = [ET.Element("mxCell", {"id": FOLIO_LAYER, "value": "Cartouche", "style": "locked=1;", "parent": "0"})]
        key = f"{doc[0]}{n}"
        elems += [c.to_xml() for c in folio_cells(g, project, name, n, total, key, tb)]
        # format et échelle mémorisés dans le folio (cellule invisible)
        settings = ET.Element("object", {"label": "", "wab_format": fmt, "wab_scale": f"{scale:g}",
                                         "id": f"wab:folio:{key}:settings"})
        sc = ET.SubElement(settings, "mxCell", {"style": "text;opacity=0;connectable=0;editable=0;",
                                                "parent": FOLIO_LAYER, "vertex": "1"})
        ET.SubElement(sc, "mxGeometry", {"width": "1", "height": "1", "as": "geometry"})
        elems.append(settings)
        for k, e in enumerate(elems):
            root.insert(idx + k, e)
    return len(pages)
