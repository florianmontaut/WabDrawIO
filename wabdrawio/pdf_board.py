"""Import d'une carte depuis son schéma PDF vectoriel (jalon J8), pour les cartes anciennes.

Pas d'image, pas d'IA : le texte du PDF et sa position (pdfminer.six). Le
résultat est un brouillon (`BoardDraft`) que l'utilisateur vérifie dans le
dialogue d'import, avec l'aperçu du schéma (pypdfium2) — l'import propose,
l'utilisateur vérifie.

Motif reconnu (schémas Zuken du service, ex. 586678) : chaque broche d'un
connecteur est un petit symbole qui porte

    le repère du connecteur      « P1 »
    le numéro de broche, à côté  « 1 », « A6 »
    le nom du signal, dessous    « +BATT »

et une légende en tête de folio donne le type de chaque connecteur
(« P2  HEADER HE10 10-PTS »). Les broches sans nom lu, ou lues deux fois avec
des noms différents, sont signalées.

Dépendances facultatives : pdfminer.six (MIT), pypdfium2 (Apache / BSD).
"""
from __future__ import annotations

import importlib.util
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .board_import import CONNECTOR_PREFIXES, BoardDraft, DraftConnector, DraftPin
from .model import natural_key

PIN_NUMBER = re.compile(r"^[A-Z]{0,2}\d{1,3}$")
LEGEND_WORDS = re.compile(r"CONNECTOR|HEADER|PTS|PINS|POINTS|SUB-?D|M12|HE10|D3[01]00", re.IGNORECASE)


class PdfBoardError(ValueError):
    """PDF illisible, sans texte, ou paquets manquants."""


def available() -> bool:
    return all(importlib.util.find_spec(m) is not None for m in ("pdfminer", "pypdfium2"))


@dataclass
class Text:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


def page_texts(path: str | Path) -> list[list[Text]]:
    """Lignes de texte de chaque page (coordonnées PDF, y vers le haut)."""
    if not available():
        raise PdfBoardError("import PDF indisponible : installer pdfminer.six et pypdfium2")
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTTextLineHorizontal
    pages = []
    try:
        for pno, page in enumerate(extract_pages(str(path))):
            out: list[Text] = []

            def walk(o):
                for x in o:
                    if isinstance(x, LTTextLineHorizontal):
                        t = x.get_text().strip()
                        compact = t.replace(" ", "")
                        # petits libellés à caractères espacés (« P 3 », « A 2 ») : recollés
                        if " " in t and len(compact) <= 4 and re.fullmatch(r"[A-Za-z]{0,2}\d{1,3}", compact):
                            t = compact
                        if t:
                            out.append(Text(pno, x.x0, x.y0, x.x1, x.y1, t))
                    elif hasattr(x, "__iter__"):
                        try:
                            walk(x)
                        except TypeError:
                            pass
            walk(page)
            pages.append(out)
    except Exception as exc:  # PDF chiffré, abîmé…
        raise PdfBoardError(f"{path} : PDF illisible ({exc})") from exc
    if not any(pages):
        raise PdfBoardError(f"{path} : aucun texte (PDF scanné ?) ; saisir la carte ou utiliser l'export CAO")
    return pages


def _is_ref(t: str, prefixes) -> bool:
    return any(re.fullmatch(rf"{re.escape(p)}\d+", t) for p in prefixes)


def _legend(texts: list[Text], prefixes) -> dict[str, Text]:
    """Repère -> description sur la même ligne, à droite (« HEADER HE10 10-PTS »)."""
    out = {}
    for t in texts:
        if not _is_ref(t.text, prefixes):
            continue
        right = [u for u in texts if u is not t and abs(u.cy - t.cy) < 2.5 and 0 <= u.x0 - t.x1 < 60
                 and LEGEND_WORDS.search(u.text)]
        if right:
            out[t.text] = min(right, key=lambda u: u.x0 - t.x1)
    return out


def _pin_number(ref: Text, texts: list[Text], prefixes) -> Optional[Text]:
    h = ref.y1 - ref.y0
    best, score = None, 1e9
    for u in texts:
        if u is ref or not PIN_NUMBER.match(u.text) or _is_ref(u.text, prefixes):
            continue
        dy = abs(u.cy - ref.cy)
        gap = max(u.x0 - ref.x1, ref.x0 - u.x1, 0)
        if dy <= 1.3 * h and gap <= 3.5 * h:
            s = gap + 2 * dy
            if s < score:
                best, score = u, s
    return best


def _net_name(ref: Text, number: Optional[Text], texts: list[Text], prefixes) -> Optional[Text]:
    h = ref.y1 - ref.y0
    best, score = None, 1e9
    for u in texts:
        if u is ref or u is number or _is_ref(u.text, prefixes) or PIN_NUMBER.match(u.text):
            continue
        below = ref.y0 - u.y1                      # texte juste sous le repère
        overlap = min(u.x1, ref.x1 + 2 * h) - max(u.x0, ref.x0 - 2 * h)
        if -0.6 * h <= below <= 0.9 * h and overlap > 0 and abs(u.x0 - ref.x0) < 3 * h + (u.x1 - u.x0):
            s = abs(below) + 0.3 * abs(u.x0 - ref.x0)
            if s < score:
                best, score = u, s
    return best


def from_schematic_pdf(path: str | Path, prefixes=CONNECTOR_PREFIXES) -> BoardDraft:
    """Brouillon de carte depuis un schéma PDF vectoriel (connecteurs dessinés broche par broche)."""
    pages = page_texts(path)
    stem = Path(path).stem
    draft = BoardDraft(source=str(path), board_id="", schematic=re.sub(r"_.*$", "", stem))
    conns: dict[str, DraftConnector] = {}
    for pno, texts in enumerate(pages):
        legend = _legend(texts, prefixes)
        legend_refs = {id(t) for t in texts if t.text in legend and abs(t.cy - legend[t.text].cy) < 2.5}
        for ref, desc in legend.items():
            c = conns.setdefault(ref, DraftConnector(ref))
            c.hint = c.hint or desc.text
        for t in texts:
            if id(t) in legend_refs or not _is_ref(t.text, prefixes):
                continue
            number = _pin_number(t, texts, prefixes)
            if number is None:
                continue
            net = _net_name(t, number, texts, prefixes)
            conn = conns.setdefault(t.text, DraftConnector(t.text))
            parts = [t, number] + ([net] if net else [])
            box = (pno, min(p.x0 for p in parts), min(p.y0 for p in parts),
                   max(p.x1 for p in parts), max(p.y1 for p in parts))
            name = net.text if net else ""
            twin = next((p for p in conn.pins if p.n == number.text), None)
            if twin is not None:
                if twin.name != name and name:
                    if not twin.name:
                        twin.name, twin.flag, twin.box = name, "", box
                    else:
                        twin.flag = f"conflit : « {twin.name} » / « {name} »"
                continue
            conn.pins.append(DraftPin(number.text, name, "" if name else "sans nom", f"page {pno + 1}", box))
    draft.connectors = [c for c in sorted(conns.values(), key=lambda c: natural_key(c.ref)) if c.pins]
    for ref in sorted(set(conns) - {c.ref for c in draft.connectors}, key=natural_key):
        draft.warnings.append(f"{ref} : dans la légende, aucune broche reconnue (connecteur dessiné en bloc ?)")
    if not draft.connectors:
        draft.warnings.append("aucun connecteur reconnu : schéma d'une autre forme, saisir la carte "
                              "ou passer par l'export CAO")
    return draft


def render_region(path: str | Path, page: int, box: tuple, margin: float = 40, scale: float = 3.0,
                  highlight: tuple = ()):
    """Image PIL d'une zone du schéma (aperçu du dialogue) ; box en coordonnées PDF (y vers le haut).
    highlight : zones (x0, y0, x1, y1) encadrées en rouge (broche choisie)."""
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(path))
    try:
        pg = doc[page]
        w, h = pg.get_size()
        x0, y0, x1, y1 = box
        left, bottom = max(0, x0 - margin), max(0, y0 - margin)
        right, top = max(0, w - x1 - margin), max(0, h - y1 - margin)
        img = pg.render(scale=scale, crop=(left, bottom, right, top)).to_pil().convert("RGB")
    finally:
        doc.close()
    if highlight:
        from PIL import ImageDraw
        draw = ImageDraw.Draw(img)
        for hx0, hy0, hx1, hy1 in highlight:
            # origine de l'image : (left, h - top) en coordonnées PDF, y vers le bas
            draw.rectangle([(hx0 - left - 2) * scale, (h - top - hy1 - 2) * scale,
                            (hx1 - left + 2) * scale, (h - top - hy0 + 2) * scale],
                           outline=(220, 0, 0), width=max(2, int(scale)))
    return img
