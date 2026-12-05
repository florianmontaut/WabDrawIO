"""Liste des fils et nomenclature de câblage, générées depuis le plan (EF-15).

Le dessin fait foi : chaque fil tracé produit une ligne ; une nappe 1:1 produit
une ligne par conducteur (201.1, 201.2…). Classeur Excel, usage interne.
"""
from __future__ import annotations

from pathlib import Path

from .drawio.wires import category_of, conn_of, split_pin
from .drc import Issue, index_plan, is_terminal, lib_pin, run_drc, signal_name
from .library import with_externals
from .model import Library, Project
from .xlsx import write_xlsx

WIRE_HEADER = ["N°", "Catégorie", "De", "Signal de", "Vers", "Signal vers", "Signal retenu", "Page", "DRC",
               "Emplacement de", "Emplacement vers"]


def wire_rows(pages: list, lib: Library, project: Project, issues: list[Issue] | None = None) -> list[list]:
    idx = index_plan(pages)
    issues = issues if issues is not None else run_drc(pages, lib, project)
    by_wire: dict[str, list[str]] = {}
    for i in issues:
        if i.wire and i.severity == "E":
            tag = {"derogation": f"{i.code} (dérogation)", "ignore": f"{i.code} (ignoré)"}.get(i.status, i.code)
            by_wire.setdefault(i.wire, []).append(tag)
    rows = []
    for w in sorted(idx.wires, key=lambda w: (w.number is None, w.number or 0, w.id)):
        cat = category_of(w, project)
        drc = ", ".join(sorted(set(by_wire.get(w.id, [])))) or "OK"
        num = w.number if w.number is not None else ""
        if cat.kind == "ribbon_1to1" and w.complete:
            ia, ra, _ = split_pin(w.a)
            ib, rb, _ = split_pin(w.b)
            ba, bb = lib.boards.get(idx.instances.get(ia, "")), lib.boards.get(idx.instances.get(ib, ""))
            ca, cb = (ba.connector(ra) if ba else None), (bb.connector(rb) if bb else None)
            if ca and cb:
                for p in ca.sorted_pins():
                    q = cb.pin(p.n)
                    if q is None:
                        continue
                    a, b = f"{conn_of(w.a)}/{p.n}", f"{conn_of(w.b)}/{p.n}"
                    sa = project.signals.get(a, p.name)
                    sb = project.signals.get(b, q.name if q else "")
                    kept = sa if sa == sb else ("dérogation" if w.signal == "*" else (w.signal or ""))
                    rows.append([f"{num}.{p.n}" if num != "" else "", cat.label, a, sa, b, sb, kept, w.page, drc,
                                 project.location_of(a) or "", project.location_of(b) or ""])
                continue
        sa = signal_name(lib, project, idx, w.a) if w.a else ""
        sb = signal_name(lib, project, idx, w.b) if w.b else ""
        kept = sa if sa == sb else ("dérogation" if w.signal == "*" else (w.signal or ""))
        if cat.domain != "electric":     # tube : les noms d'orifices (P, A…) ne se comparent pas
            kept = ""
        rows.append([num, cat.label, w.a or "?", sa or "", w.b or "?", sb or "", kept or "", w.page, drc,
                     project.location_of(w.a) or "" if w.a else "", project.location_of(w.b) or "" if w.b else ""])
    return rows


def connector_rows(pages: list, lib: Library, project: Project) -> list[list]:
    """Connecteurs effectivement câblés : un par repère, avec sa référence article."""
    idx = index_plan(pages)
    used: dict[str, set[str]] = {}
    for w in idx.wires:
        ribbon = category_of(w, project).kind == "ribbon_1to1"
        for end in (w.a, w.b):
            if not end:
                continue
            if is_terminal(end):
                used.setdefault(end, set()).add(end)
                continue
            pins = used.setdefault(conn_of(end), set())
            p = lib_pin(lib, idx, end)
            if ribbon and p is not None:  # une nappe 1:1 câble toutes les broches du connecteur
                inst, ref, _ = split_pin(end)
                board = lib.boards[idx.instances[inst]]
                pins.update(f"{conn_of(end)}/{q.n}" for q in board.connector(ref).pins)
            else:
                pins.add(end)
    rows = []
    for ref in sorted(used):
        if is_terminal(ref) and ref in idx.terminals:
            rows.append([ref, "", idx.terminals[ref], "Borne externe", 1, len(used[ref]), "", ""])
            continue
        inst, cref, _ = split_pin(ref + "/x")
        board = lib.boards.get(idx.instances.get(inst, ""))
        conn = board.connector(cref) if board else None
        ct = lib.connector_types.get(conn.type) if conn else None
        rows.append([ref, idx.instances.get(inst, "?"), board.title("en") if board else "?",
                     ct.label if ct else "?", ct.n_points if ct else "", len(used[ref]),
                     (ct.article_code or "") if ct else "", (ct.manufacturer or "") if ct else ""])
    return rows


PORT_HEADER = ["Orifice", "Équipement", "Emplacement", "Domaine", "Type de raccord", "Filetage", "Étanchéité",
               "Ø tube (mm)", "Tube"]
FITTING_HEADER = ["Domaine", "Type de raccord", "Filetage", "Étanchéité", "Ø tube (mm)", "Quantité",
                  "Code article", "Fabricant"]


def port_rows(pages: list, lib: Library, project: Project) -> tuple[list[list], list[list]]:
    """Orifices raccordés par un tube, puis nomenclature des raccords (regroupés par type)."""
    from .drc import pin_context
    from .model import DOMAIN_LABEL
    idx = index_plan(pages)
    ports, bom = [], {}
    for w in sorted(idx.wires, key=lambda w: (w.number is None, w.number or 0, w.id)):
        cat = category_of(w, project)
        if cat.domain == "electric":
            continue
        for end in (w.a, w.b):
            conn, ct, pin = pin_context(lib, idx, end) if end else (None, None, None)
            if ct is None or pin is None:
                continue
            inst = split_pin(end)[0]
            board = lib.boards.get(idx.instances.get(inst, ""))
            thread, sealing = pin.thread or ct.thread or "", pin.sealing or ct.sealing or ""
            diameter = pin.diameter or ct.diameter
            ports.append([end, board.title("fr") if board and inst else (conn.function or conn.ref),
                          project.location_of(end) or "", DOMAIN_LABEL[ct.domain], ct.id, thread, sealing,
                          diameter or "", w.number if w.number is not None else w.id])
            key = (ct.domain, ct.id, thread, sealing, diameter or "")
            entry = bom.setdefault(key, [DOMAIN_LABEL[ct.domain], ct.id, thread, sealing, diameter or "", 0,
                                         ct.article_code or "", ct.manufacturer or ""])
            entry[5] += 1
    return ports, sorted(bom.values(), key=lambda r: (r[0], r[1], str(r[2])))


TERMINAL_HEADER = ["Bornier", "Emplacement", "Borne", "Nom", "Pontet", "Fils"]


def terminal_block_rows(pages: list, project: Project) -> list[list]:
    """Plan de bornier : chaque borne, son pontet et les fils qui y arrivent (n° → autre extrémité)."""
    idx = index_plan(pages)
    rows = []
    for tb in project.terminal_blocks:
        conn = tb.to_connector()
        try:
            groups = conn.bridge_groups()
        except ValueError:
            groups = []
        for p in conn.sorted_pins():
            ref = f"{tb.id}/{p.n}"
            bridge = next(("-".join(g) for g in groups if p.n in g), "")
            wires = [f"{w.number if w.number is not None else w.id} → {w.b if w.a == ref else w.a}"
                     for w in idx.wires if ref in (w.a, w.b)]
            rows.append([tb.id, tb.location or "", p.n, p.name, bridge, " ; ".join(wires)])
    return rows


def summary_rows(pages: list, lib: Library, project: Project) -> list[list]:
    idx = index_plan(pages)
    rows = []
    for cat in project.categories:
        ws = [w for w in idx.wires if category_of(w, project).id == cat.id]
        nums = sorted(w.number for w in ws if w.number is not None)
        rows.append([cat.label, cat.kind, f"{cat.numbers[0]}-{cat.numbers[1]}", len(ws),
                     f"{nums[0]}-{nums[-1]}" if nums else ""])
    return rows


def export_wiring(path: str | Path, pages: list, lib: Library, project: Project) -> Path:
    from .plan_library import effective_library
    lib = with_externals(effective_library(lib, pages), project)
    issues = run_drc(pages, lib, project)
    sheets = [
        ("Fils", [WIRE_HEADER] + wire_rows(pages, lib, project, issues)),
        ("Connecteurs", [["Repère", "Carte", "Désignation", "Type", "Points", "Broches câblées",
                          "Code article", "Fabricant"]] + connector_rows(pages, lib, project)),
        ("Synthèse", [["Catégorie", "Type", "Plage", "Fils", "Numéros utilisés"]] + summary_rows(pages, lib, project)),
    ]
    ports, bom = port_rows(pages, lib, project)
    if ports:
        sheets += [("Raccords", [PORT_HEADER] + ports), ("Nomenclature raccords", [FITTING_HEADER] + bom)]
    if project.terminal_blocks:
        sheets.append(("Borniers", [TERMINAL_HEADER] + terminal_block_rows(pages, project)))
    if project.locations:
        sheets.append(("Emplacements", [["Emplacement", "Désignation"]] + [[k, v] for k, v in project.locations.items()]))
    sheets += [
        ("DRC", [["Gravité", "Règle", "Message", "Page", "Statut", "Justification"]] +
         [["Erreur" if i.severity == "E" else "Avertissement", i.code, i.message, i.page,
           {"active": "à traiter", "derogation": "dérogation", "ignore": "ignoré"}[i.status], i.note]
          for i in issues]),
    ]
    return write_xlsx(path, sheets)
