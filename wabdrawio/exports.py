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

WIRE_HEADER = ["N°", "Catégorie", "De", "Signal de", "Vers", "Signal vers", "Signal retenu", "Page", "DRC"]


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
                    rows.append([f"{num}.{p.n}" if num != "" else "", cat.label, a, sa, b, sb, kept, w.page, drc])
                continue
        sa = signal_name(lib, project, idx, w.a) if w.a else ""
        sb = signal_name(lib, project, idx, w.b) if w.b else ""
        kept = sa if sa == sb else ("dérogation" if w.signal == "*" else (w.signal or ""))
        rows.append([num, cat.label, w.a or "?", sa or "", w.b or "?", sb or "", kept or "", w.page, drc])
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
    lib = with_externals(lib, project)
    issues = run_drc(pages, lib, project)
    sheets = [
        ("Fils", [WIRE_HEADER] + wire_rows(pages, lib, project, issues)),
        ("Connecteurs", [["Repère", "Carte", "Désignation", "Type", "Points", "Broches câblées",
                          "Code article", "Fabricant"]] + connector_rows(pages, lib, project)),
        ("Synthèse", [["Catégorie", "Type", "Plage", "Fils", "Numéros utilisés"]] + summary_rows(pages, lib, project)),
        ("DRC", [["Gravité", "Règle", "Message", "Page", "Statut", "Justification"]] +
         [["Erreur" if i.severity == "E" else "Avertissement", i.code, i.message, i.page,
           {"active": "à traiter", "derogation": "dérogation", "ignore": "ignoré"}[i.status], i.note]
          for i in issues]),
    ]
    return write_xlsx(path, sheets)
