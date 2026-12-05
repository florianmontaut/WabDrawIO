"""Décisions du DRC mémorisées dans le plan : dérogations, erreurs ignorées, noms retenus.

* Dérogation : écart accepté en connaissance de cause (justification facultative).
  Surligné en gris, compté à part, figure dans l'export.
* Ignorer : erreur mise de côté (à traiter plus tard). Surlignée en orange.
* Nom retenu (« Retenir X ») : porté par le fil (`wab_signal`) ; les broches dont le nom
  carte diffère affichent le nom retenu, en italique, le nom carte en info-bulle.

Une dérogation ou un « ignorer » vise un écart précis (empreinte : règle, fil,
message) : si les noms changent, ce n'est plus le même écart et il réapparaît.
Les décisions sont stockées dans une cellule invisible du premier folio de
câblage (`wab:decisions`), pour que le plan reste autonome.
"""
from __future__ import annotations

import datetime as dt
import json
import xml.etree.ElementTree as ET
from typing import Optional

from .drawio.reader import index_cells
from .drawio.wires import all_logical_wires, ensure_object, is_wiring_page, set_style_keys

DECISIONS_ID = "wab:decisions"
MODES = ("derogation", "ignore")
RETAINED_COLOR = "#7A3E00"


def fingerprint(code: str, wire: Optional[str], message: str) -> str:
    return f"{code}|{wire or ''}|{message}"


def _cell(pages: list, create: bool = False) -> Optional[ET.Element]:
    for name, model in pages:
        for e in model.find("root"):
            if e.get("id") == DECISIONS_ID:
                return e
    if not create:
        return None
    target = next((m for n, m in pages if is_wiring_page(n)), pages[0][1] if pages else None)
    if target is None:
        return None
    obj = ET.SubElement(target.find("root"), "object", {"label": "", "wab_type": "decisions",
                                                         "wab_waivers": "{}", "id": DECISIONS_ID})
    c = ET.SubElement(obj, "mxCell", {"parent": "1", "vertex": "1",
                                      "style": "text;opacity=0;movable=0;resizable=0;deletable=0;editable=0;"
                                               "connectable=0;selectable=0;"})
    ET.SubElement(c, "mxGeometry", {"width": "1", "height": "1", "as": "geometry"})
    return obj


def load_waivers(pages: list) -> dict[str, dict]:
    cell = _cell(pages)
    if cell is None:
        return {}
    try:
        return json.loads(cell.get("wab_waivers") or "{}")
    except json.JSONDecodeError:
        return {}


def set_waiver(pages: list, fp: str, mode: Optional[str], note: str = "", author: str = "") -> dict:
    """mode : derogation | ignore | None (rétablit l'erreur)."""
    if mode is not None and mode not in MODES:
        raise ValueError(f"décision inconnue : {mode}")
    waivers = load_waivers(pages)
    if mode is None:
        waivers.pop(fp, None)
    else:
        waivers[fp] = {"mode": mode, "note": note, "author": author, "date": dt.date.today().isoformat()}
    cell = _cell(pages, create=True)
    cell.set("wab_waivers", json.dumps(waivers, ensure_ascii=False, sort_keys=True))
    return waivers


# --------------------------------------------------------------------------
# Étiquettes des broches : nom retenu
# --------------------------------------------------------------------------
def retained_names(pages: list, project_signals: Optional[dict] = None) -> dict[str, tuple[str, str]]:
    """{broche: (nom retenu, origine)} : noms du projet (YAML) puis choix faits sur les fils."""
    out = {ref: (name, "projet") for ref, name in (project_signals or {}).items()}
    wires, _ = all_logical_wires(pages)
    for w in wires:
        if w.signal and w.signal != "*":
            for end in (w.a, w.b):
                if end:
                    out[end] = (w.signal, f"fil {w.number or w.id}")
    return out


def apply_signal_labels(pages: list, project_signals: Optional[dict] = None) -> int:
    """Met à jour les noms de broches affichés ; rétablit le nom carte ailleurs."""
    names = retained_names(pages, project_signals)
    changed = 0
    for _, model in pages:
        root = model.find("root")
        cells = index_cells(model)
        for c in list(cells.values()):
            if c.data.get("wab_type") != "pin" or not c.id.startswith("wab:pin:"):
                continue   # (côté droit d'une borne de bornier : pas d'étiquette propre)
            ref = c.data["wab_pin"]
            board_name = c.data.get("signal_board", "")
            name_cell = cells.get(c.id.replace("wab:pin:", "wab:pinname:", 1))
            if name_cell is None:
                continue
            retained = names.get(ref)
            differs = bool(retained and retained[0] != board_name)
            if not differs and name_cell.elem.tag == "mxCell":
                continue  # étiquette d'origine, jamais modifiée
            obj = ensure_object(root, name_cell)
            mx = obj.find("mxCell")
            if differs:
                label = retained[0]
                tooltip = f"Nom carte : {board_name} - nom retenu ({retained[1]}) : {retained[0]}"
                style = set_style_keys(mx.get("style", ""), fontStyle=2, fontColor=RETAINED_COLOR)
            else:
                label, tooltip = board_name, ""
                style = set_style_keys(mx.get("style", ""), fontStyle=None, fontColor=None)
                if "NC" == board_name.upper() or board_name.upper() == "REMOVED":
                    style = set_style_keys(style, fontColor="#999999")
            if obj.get("label") != label or mx.get("style") != style or (obj.get("tooltip") or "") != tooltip:
                changed += 1
            obj.set("label", label)
            if tooltip:
                obj.set("tooltip", tooltip)
            else:
                obj.attrib.pop("tooltip", None)
            mx.set("style", style)
    return changed
