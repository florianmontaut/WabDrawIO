"""Contrôles de cohérence du plan de câblage (DRC, exigence EF-12).

Règles :
  E fil_non_accroche     une extrémité n'est pas sur une broche
  E broche_inconnue      la broche n'existe pas dans la bibliothèque (carte absente, broche supprimée)
  E broche_nc            fil sur une broche NC ou REMOVED
  E numero_double        deux fils portent le même numéro
  E numero_hors_plage    numéro hors de la plage de sa catégorie
  E nappe_incompatible   nappe 1:1 entre connecteurs de tailles différentes, ou pas de broche 1 à 1
  E ecart_signal         noms différents aux deux bouts (fil ou conducteur de nappe), non tranché
  A sans_numero          fil pas encore numéroté
  A broche_multiple      plusieurs fils sur la même broche (plus de deux sur une borne de bornier)
  E bibliotheque         erreur de la bibliothèque elle-même
  E borne_inconnue       fil vers une borne externe absente du plan
  E renvoi_orphelin      renvoi de folio sans moitié correspondante
  E renvoi_multiple      plus de deux moitiés sur le même libellé de renvoi
  E renvoi_numeros       les deux moitiés d'un fil portent des numéros différents
  E fil_inter_folio      fil rattaché à une broche d'un autre folio (à remplacer par des renvois)
  E domaine_incompatible liaison entre domaines différents (fil électrique sur un orifice pneumatique,
                         tube pneumatique sur un orifice hydraulique…) ou catégorie d'un autre domaine
  E diametre_incompatible  Ø du tube (catégorie) différent du Ø du raccord
  A raccord_incomplet    orifice raccordé sans filetage ou sans Ø (nomenclature des raccords incomplète)
  A etancheite           étanchéité incohérente avec le filetage (filetage conique avec joint,
                         filetage cylindrique G avec PTFE / pâte)
  A liaison_inter_armoire  fil direct entre cartes de deux emplacements différents, sans bornier
                         ni connecteur de traversée

Un écart de signal est tranché en renseignant `wab_signal` sur le fil (un des
deux noms, ou « * » pour accepter l'écart). Les broches en cause sont
surlignées en rouge sur le calque « DRC » du plan.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from typing import Optional

from .decisions import fingerprint, load_waivers
from .drawio.folio import clear_layer
from .drawio.reader import CellInfo, abs_rect, index_cells
from .drawio.wires import (PairingIssue, PlanWire, category_of, conn_of, is_wiring_page, logical_wires,
                           pin_ids, plan_wires, split_pin)
from .library import EXTERNAL_BOARD, with_externals
import re

from .model import BORNIER_FAMILY, BoardConnector, ConnectorType, Library, Pin, PinKind, Project

DRC_LAYER = "wab:layer:drc"


@dataclass
class Issue:
    severity: str            # E (erreur) | A (avertissement)
    code: str
    message: str
    page: str = ""
    wire: Optional[str] = None
    pins: list[str] = field(default_factory=list)
    choices: list[str] = field(default_factory=list)   # noms proposés pour trancher un écart
    status: str = "active"   # active | derogation | ignore
    note: str = ""           # justification d'une dérogation
    fp: str = ""             # empreinte (dérogations / erreurs ignorées)
    ref_fp: str = ""         # avertissement « dérogation non justifiée » : empreinte de l'erreur visée

    @property
    def counts(self) -> bool:
        """Erreur qui compte (ni dérogation, ni ignorée)."""
        return self.severity == "E" and self.status == "active"

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PlanIndex:
    """Ce que le plan contient : cartes posées, broches dessinées, fils."""
    instances: dict[str, str] = field(default_factory=dict)          # LV -> 586675
    pin_cells: dict[str, tuple[str, CellInfo, dict]] = field(default_factory=dict)  # LV-P3/A6 -> (page, cell, cells)
    terminals: dict[str, str] = field(default_factory=dict)          # X1 -> « +HV »
    wires: list[PlanWire] = field(default_factory=list)              # fils logiques (moitiés appariées)
    pairing: list[PairingIssue] = field(default_factory=list)


def is_terminal(ref: Optional[str]) -> bool:
    return bool(ref) and "/" not in ref


def index_plan(pages: list) -> PlanIndex:
    idx = PlanIndex()
    halves = []
    everywhere = pin_ids(pages)
    for name, model in pages:
        cells = index_cells(model)
        for c in cells.values():
            if c.data.get("wab_type") == "board" and c.data.get("wab_view") == "detailed":
                idx.instances[c.data["wab_instance"]] = c.data["wab_board"]
            elif c.data.get("wab_type") == "pin":
                idx.pin_cells.setdefault(c.data["wab_pin"], (name, c, cells))
            elif c.data.get("wab_type") == "terminal":
                idx.terminals[c.data["wab_term"]] = c.data.get("signal_board", c.data["wab_term"])
        if is_wiring_page(name):
            halves += plan_wires(name, cells, everywhere)
    idx.wires, idx.pairing = logical_wires(halves)
    idx.instances.setdefault("", EXTERNAL_BOARD)   # connecteurs externes (broches « J3/1 »)
    return idx


def lib_pin(lib: Library, idx: PlanIndex, pin_ref: str) -> Optional[Pin]:
    if is_terminal(pin_ref):
        return None
    inst, ref, n = split_pin(pin_ref)
    board = lib.boards.get(idx.instances.get(inst, ""))
    conn = board.connector(ref) if board else None
    return conn.pin(n) if conn else None


def pin_context(lib: Library, idx: PlanIndex, pin_ref: str
                ) -> tuple[Optional[BoardConnector], Optional[ConnectorType], Optional[Pin]]:
    """(connecteur, type, broche) d'une broche du plan ; (None, None, None) pour une borne."""
    if is_terminal(pin_ref):
        return None, None, None
    inst, ref, n = split_pin(pin_ref)
    board = lib.boards.get(idx.instances.get(inst, ""))
    conn = board.connector(ref) if board else None
    if conn is None:
        return None, None, None
    return conn, lib.connector_types.get(conn.type), conn.pin(n)


def end_domain(lib: Library, idx: PlanIndex, pin_ref: str) -> str:
    _, ct, _ = pin_context(lib, idx, pin_ref)
    return ct.domain if ct else "electric"


TAPER_THREADS = ("R", "RC", "NPT", "NPTF", "BSPT", "PT")


def _sealing_issue(thread: str, sealing: str) -> Optional[str]:
    """Incohérence filetage / étanchéité, sinon None."""
    head = re.match(r"[A-Za-z]+", thread.strip())
    if not head or not sealing:
        return None
    kind, s = head.group(0).upper(), sealing.lower()
    if kind in TAPER_THREADS and "joint" in s:
        return f"filetage conique {thread} avec {sealing} (étanchéité par le filet : PTFE, pâte)"
    if kind == "G" and any(x in s for x in ("ptfe", "téflon", "teflon", "pâte", "pate")):
        return f"filetage cylindrique {thread} avec {sealing} (étanchéité par joint)"
    return None


def signal_name(lib: Library, project: Project, idx: PlanIndex, pin_ref: str) -> Optional[str]:
    if pin_ref in project.signals:
        return project.signals[pin_ref]
    if is_terminal(pin_ref):
        return idx.terminals.get(pin_ref)
    p = lib_pin(lib, idx, pin_ref)
    return p.name if p else None


def run_drc(pages: list, lib: Library, project: Project) -> list[Issue]:
    from .plan_library import effective_library
    lib = with_externals(effective_library(lib, pages), project)
    idx = index_plan(pages)
    # erreurs de bibliothèque des seules cartes posées dans le plan (et des connecteurs externes)
    used = set(idx.instances.values())
    issues: list[Issue] = [Issue("E", "bibliotheque", f"Bibliothèque : {e}") for e in lib.check()
                           if e.split("/")[0] in used]

    for pi in idx.pairing:
        pages_ = ", ".join(sorted({h.page for h in pi.halves}))
        msg = {"renvoi_orphelin": f"Renvoi « {pi.key} » ({pages_}) : pas de moitié correspondante sur un autre folio",
               "renvoi_multiple": f"Renvoi « {pi.key} » : {len(pi.halves)} moitiés de fil ({pages_}), 2 attendues",
               "renvoi_numeros": f"Renvoi « {pi.key} » : les deux moitiés portent des numéros différents "
                                 f"({', '.join(str(h.number) for h in pi.halves)})"}[pi.code]
        issues.append(Issue("E", pi.code, msg, pi.halves[0].page, pi.halves[0].id,
                            [e for h in pi.halves for e in (h.a, h.b) if e]))

    for w in idx.wires:
        if any(getattr(h, "cross_page", False) for h in (w.halves or [w])):
            issues.append(Issue("E", "fil_inter_folio",
                                f"Fil {w.number or w.id} : rattaché à une broche d'un autre folio ; "
                                f"tracer deux moitiés avec des renvois de folio", w.page, w.id,
                                [p for p in (w.a, w.b) if p]))

    numbers: dict[int, list[PlanWire]] = {}
    pin_use: dict[str, list[PlanWire]] = {}
    ports_seen: set[str] = set()
    for w in idx.wires:
        tag = f"Fil {w.number}" if w.number is not None else f"Fil {w.id}"
        cat = category_of(w, project)
        if not w.complete:
            issues.append(Issue("E", "fil_non_accroche", f"{tag} : extrémité non accrochée à une broche",
                                w.page, w.id, [p for p in (w.a, w.b) if p]))
        bad_end = False
        for end in (w.a, w.b):
            if not end:
                continue
            pin_use.setdefault(end, []).append(w)
            if is_terminal(end):
                if end not in idx.terminals:
                    bad_end = True
                    issues.append(Issue("E", "borne_inconnue", f"{tag} : borne {end} absente du plan", w.page, w.id))
                continue
            p = lib_pin(lib, idx, end)
            if p is None:
                bad_end = True
                issues.append(Issue("E", "broche_inconnue", f"{tag} : {end} absente de la bibliothèque", w.page, w.id, [end]))
            elif p.kind in (PinKind.NC, PinKind.REMOVED) and cat.kind != "ribbon_1to1":
                issues.append(Issue("E", "broche_nc", f"{tag} : {end} est {p.kind.value.upper()}", w.page, w.id, [end]))
        if w.number is None:
            issues.append(Issue("A", "sans_numero", f"{tag} : pas encore numéroté", w.page, w.id))
        else:
            numbers.setdefault(w.number, []).append(w)
            if not (cat.numbers[0] <= w.number <= cat.numbers[1]):
                issues.append(Issue("E", "numero_hors_plage",
                                    f"{tag} : hors plage {cat.numbers[0]}-{cat.numbers[1]} de « {cat.label} »", w.page, w.id))
        fluid = cat.domain != "electric"
        if w.complete and not bad_end:
            doms = {end: end_domain(lib, idx, end) for end in (w.a, w.b)}
            wrong = [f"{end} ({doms[end]})" for end in (w.a, w.b) if doms[end] != cat.domain]
            if wrong:
                issues.append(Issue("E", "domaine_incompatible",
                                    f"{tag} : « {cat.label} » ({cat.domain}) raccordé à {', '.join(wrong)}",
                                    w.page, w.id, [w.a, w.b]))
                continue
            if fluid:
                for end in (w.a, w.b):
                    issues += _check_port(lib, idx, end, cat, tag, w, ports_seen)
                continue
            la, lb = project.location_of(w.a), project.location_of(w.b)
            if la and lb and la != lb and not any(is_terminal(e) or split_pin(e)[0] == "" for e in (w.a, w.b)):
                issues.append(Issue("A", "liaison_inter_armoire",
                                    f"{tag} : {w.a} ({la}) → {w.b} ({lb}) sans bornier ni connecteur de traversée",
                                    w.page, w.id, [w.a, w.b]))
            if cat.kind == "ribbon_1to1":
                issues += _check_ribbon(w, tag, lib, project, idx)
            elif not w.signal or w.signal == "*":
                sa, sb = signal_name(lib, project, idx, w.a), signal_name(lib, project, idx, w.b)
                # broche sans nom (connecteur posé seul) : prend le nom de l'autre extrémité
                if sa != sb and sa != "" and sb != "":
                    i = Issue("E", "ecart_signal", f"{tag} : {w.a} « {sa} » ≠ {w.b} « {sb} »",
                              w.page, w.id, [w.a, w.b], [sa, sb])
                    if w.signal == "*":
                        i.status = "derogation"
                    issues.append(i)

    for n, ws in numbers.items():
        if len(ws) > 1:
            issues.append(Issue("E", "numero_double", f"Numéro {n} porté par {len(ws)} fils", ws[0].page, ws[0].id,
                                [p for w in ws for p in (w.a, w.b) if p]))
    for pin, ws in pin_use.items():
        conn, ct, _ = pin_context(lib, idx, pin)
        allowed = 2 if ct is not None and ct.family == BORNIER_FAMILY else 1   # borne : un fil de chaque côté
        if len(ws) > allowed:
            nums = ", ".join(str(w.number or w.id) for w in ws)
            issues.append(Issue("A", "broche_multiple", f"{pin} reçoit {len(ws)} fils ({nums})", ws[0].page, ws[0].id, [pin]))
    waivers = load_waivers(pages)
    for i in issues:
        i.fp = fingerprint(i.code, i.wire, i.message)
        decision = waivers.get(i.fp)
        if decision:
            i.status, i.note = decision["mode"], decision.get("note", "")
    # une dérogation sans justification reste visible : avertissement actif, non dérogeable
    for i in list(issues):
        if i.status == "derogation" and not i.note.strip():
            issues.append(Issue("A", "derogation_non_justifiee", f"Dérogation non justifiée : {i.message}",
                                i.page, i.wire, list(i.pins), ref_fp=i.fp,
                                fp=fingerprint("derogation_non_justifiee", i.wire, i.message)))
    return issues


def _check_port(lib: Library, idx: PlanIndex, end: str, cat, tag: str, w: PlanWire, seen: set[str]) -> list[Issue]:
    """Orifice d'un raccord fluide : Ø du tube, filetage, étanchéité (une fois par orifice)."""
    _, ct, pin = pin_context(lib, idx, end)
    if ct is None or pin is None:
        return []
    out = []
    diameter = pin.diameter or ct.diameter
    if cat.diameter and diameter and abs(cat.diameter - diameter) > 1e-6:
        out.append(Issue("E", "diametre_incompatible",
                         f"{tag} : tube Ø{cat.diameter:g} sur {end} (raccord Ø{diameter:g})", w.page, w.id, [end]))
    if end in seen:
        return out
    seen.add(end)
    thread, sealing = pin.thread or ct.thread, pin.sealing or ct.sealing
    missing = [x for x, v in (("filetage", thread), ("Ø du tube", diameter)) if not v]
    if missing:
        out.append(Issue("A", "raccord_incomplet", f"{end} : {' et '.join(missing)} non renseigné(s) "
                         f"(type {ct.id})", w.page, w.id, [end]))
    problem = _sealing_issue(thread or "", sealing or "")
    if problem:
        out.append(Issue("A", "etancheite", f"{end} : {problem}", w.page, w.id, [end]))
    return out


def _check_ribbon(w: PlanWire, tag: str, lib: Library, project: Project, idx: PlanIndex) -> list[Issue]:
    if is_terminal(w.a) or is_terminal(w.b):
        return [Issue("E", "nappe_incompatible", f"{tag} : une nappe relie deux connecteurs, pas une borne",
                      w.page, w.id, [p for p in (w.a, w.b) if not is_terminal(p)])]
    ia, ra, na = split_pin(w.a)
    ib, rb, nb = split_pin(w.b)
    if na != "1" or nb != "1":
        return [Issue("E", "nappe_incompatible", f"{tag} : une nappe 1:1 se trace de broche 1 à broche 1 ({w.a} - {w.b})",
                      w.page, w.id, [w.a, w.b])]
    ba, bb = lib.boards.get(idx.instances.get(ia, "")), lib.boards.get(idx.instances.get(ib, ""))
    ca, cb = (ba.connector(ra) if ba else None), (bb.connector(rb) if bb else None)
    if not ca or not cb:
        return []
    # broches sans vis-à-vis (ex. HE10 10 points sertie sur une D-SUB9) : tolérées si NC / REMOVED
    dangling = [f"{conn_of(w.a)}/{p.n}" for p in ca.pins if cb.pin(p.n) is None and p.kind not in (PinKind.NC, PinKind.REMOVED)]
    dangling += [f"{conn_of(w.b)}/{q.n}" for q in cb.pins if ca.pin(q.n) is None and q.kind not in (PinKind.NC, PinKind.REMOVED)]
    if dangling:
        return [Issue("E", "nappe_incompatible", f"{tag} : broche(s) sans vis-à-vis sur la nappe : {', '.join(dangling)}",
                      w.page, w.id, dangling)]
    if w.signal and w.signal != "*":
        return []
    diffs, pins = [], []
    for p in ca.sorted_pins():
        q = cb.pin(p.n)
        if q is None:
            continue
        ref_a, ref_b = f"{conn_of(w.a)}/{p.n}", f"{conn_of(w.b)}/{p.n}"
        sa = project.signals.get(ref_a, p.name)
        sb = project.signals.get(ref_b, q.name if q else None)
        if sa != sb and sa != "" and sb != "":
            diffs.append(f"{p.n} : {sa} ≠ {sb}")
            pins += [ref_a, ref_b]
    if not diffs:
        return []
    shown = " ; ".join(diffs[:6]) + (f" ; … (+{len(diffs) - 6})" if len(diffs) > 6 else "")
    i = Issue("E", "ecart_signal", f"{tag} (nappe {conn_of(w.a)} ↔ {conn_of(w.b)}) : {len(diffs)} écart(s) : {shown}",
              w.page, w.id, pins, [])
    if w.signal == "*":
        i.status = "derogation"
    return [i]


# --------------------------------------------------------------------------
# Calque DRC : surlignage des broches en cause
# --------------------------------------------------------------------------
DEROG_LAYER = "wab:layer:derogations"


def write_derogation_box(pages: list, issues: list[Issue]) -> int:
    """Encadré « Dérogations » imprimé sur chaque folio de câblage concerné, entre la
    légende et le cartouche : chaque dérogation et sa justification, « NON JUSTIFIÉE »
    en rouge sinon. Renvoie le nombre de dérogations listées."""
    from html import escape
    from .drawio.folio import folio_geometry_of
    derogs = [i for i in issues if i.status == "derogation"]
    listed = 0
    for name, model in pages:
        root = model.find("root")
        clear_layer(root, DEROG_LAYER, "wab:derog:")
        if not is_wiring_page(name):
            continue
        mine = [i for i in derogs if (i.page or "").split(" / ")[0] == name or (not i.page and name == pages[0][0])]
        if not mine:
            continue
        g = folio_geometry_of(model)
        s, lg, tb = g.s, g.legend, g.title_block
        x, w = lg.right + 10 * s, tb.x - lg.right - 20 * s
        if w < 120 * s:
            continue
        line_h, font = 11 * s, round(8 * s, 1)
        max_lines = max(1, int((lg.h - 16 * s) / line_h))
        rows = []
        for i in mine[:max_lines]:
            just = (f"<i>{escape(i.note)}</i>" if i.note.strip()
                    else '<b><font color="#CC0000">NON JUSTIFIÉE</font></b>')
            rows.append(f"{escape(i.message)} — {just}")
        if len(mine) > max_lines:
            rows.append(f"… et {len(mine) - max_lines} autre(s) : voir l'export Excel, feuille DRC")
        html = f"<b>Dérogations ({len(mine)})</b><br>" + "<br>".join(rows)
        ET.SubElement(root, "mxCell", {"id": DEROG_LAYER, "value": "Dérogations", "style": "locked=1;", "parent": "0"})
        cell = ET.SubElement(root, "mxCell", {
            "id": f"wab:derog:{name}", "value": html, "parent": DEROG_LAYER, "vertex": "1",
            "style": f"rounded=0;html=1;whiteSpace=wrap;align=left;verticalAlign=top;spacingLeft={round(6 * s)};"
                     f"spacingTop={round(4 * s)};fontSize={font};fillColor=#FFFFFF;strokeColor=#9E9E9E;"
                     "connectable=0;overflow=hidden;"})
        ET.SubElement(cell, "mxGeometry", {"x": f"{x:.1f}", "y": f"{lg.y:.1f}", "width": f"{w:.1f}",
                                           "height": f"{lg.h:.1f}", "as": "geometry"})
        listed += len(mine)
    return listed


MARK_COLORS = {"active": "#FF0000", "ignore": "#FF9900", "derogation": "#9E9E9E"}
MARK_PRIORITY = {"active": 3, "ignore": 2, "derogation": 1}


def write_drc_layer(pages: list, issues: list[Issue]) -> int:
    """Remplace le calque DRC de chaque page ; renvoie le nombre de surlignages.
    Rouge : erreur ; orange : erreur ignorée ; gris : dérogation."""
    flagged: dict[str, tuple[str, str]] = {}
    for i in issues:
        if i.severity != "E":
            continue
        for p in i.pins:
            cur = flagged.get(p)
            if cur is None or MARK_PRIORITY[i.status] > MARK_PRIORITY[cur[0]]:
                label = {"active": "", "ignore": "Ignoré : ", "derogation": "Dérogation : "}[i.status]
                flagged[p] = (i.status, label + i.message + (f" ({i.note})" if i.note else ""))
    count = 0
    for name, model in pages:
        root = model.find("root")
        clear_layer(root, DRC_LAYER, "wab:drc:")
        cells = index_cells(model)
        pins_here = {(c.data.get("wab_pin") or c.data.get("wab_term")): c for c in cells.values()
                     if c.data.get("wab_type") in ("pin", "terminal")}
        marks = [(ref, pins_here[ref]) for ref in flagged if ref in pins_here]
        if not marks:
            continue
        # calque verrouillé, au-dessus du dessin : on ne peut ni y dessiner ni déplacer les marques
        ET.SubElement(root, "mxCell", {"id": DRC_LAYER, "value": "DRC", "style": "locked=1;", "parent": "0"})
        for ref, cell in marks:
            status, tip = flagged[ref]
            color = MARK_COLORS[status]
            x, y, w, h = abs_rect(cells, cell.id)
            obj = ET.SubElement(root, "object", {"label": "", "tooltip": tip, "wab_type": "drc_mark",
                                                 "wab_status": status, "id": f"wab:drc:{ref}"})
            r = ET.SubElement(obj, "mxCell", {
                "parent": DRC_LAYER, "vertex": "1",
                "style": f"rounded=0;fillColor={color};opacity=35;strokeColor={color};strokeWidth=2;connectable=0;"})
            ET.SubElement(r, "mxGeometry", {"x": f"{x - 2:.1f}", "y": f"{y - 2:.1f}",
                                            "width": f"{w + 4:.1f}", "height": f"{h + 4:.1f}", "as": "geometry"})
            count += 1
    return count
