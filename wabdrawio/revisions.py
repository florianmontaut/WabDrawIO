"""Révisions d'un plan : instantanés, cartouche, différentiel entre révisions (EF-16).

* `new_revision` archive une copie du plan (`revisions/<plan>_<rév>.drawio`),
  ajoute la révision au plan (cellule invisible `wab:revisions`, reprise dans
  le cartouche après celles du projet) et calcule le différentiel avec la
  révision précédente.
* `diff_plans` compare deux plans : cartes posées, broches (noms carte),
  fils (repérés par leur numéro, sinon par leurs extrémités), décisions DRC.
"""
from __future__ import annotations

import datetime as dt
import json
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .decisions import load_waivers
from .drawio.core import read_models
from .drawio.reader import index_cells
from .drawio.wires import all_logical_wires, category_of
from .model import Project, Revision
from .xlsx import write_xlsx

REVISIONS_ID = "wab:revisions"
LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"


# --------------------------------------------------------------------------
# Révisions mémorisées dans le plan
# --------------------------------------------------------------------------
def plan_revisions(pages: list) -> list[Revision]:
    for _, model in pages:
        for e in model.find("root"):
            if e.get("id") == REVISIONS_ID:
                try:
                    return [Revision(**r) for r in json.loads(e.get("wab_revisions") or "[]")]
                except (json.JSONDecodeError, TypeError):
                    return []
    return []


def _store(pages: list, revs: list[Revision]) -> None:
    for _, model in pages:
        for e in model.find("root"):
            if e.get("id") == REVISIONS_ID:
                e.set("wab_revisions", json.dumps([r.model_dump() for r in revs], ensure_ascii=False))
                return
    model = pages[0][1]
    obj = ET.SubElement(model.find("root"), "object", {
        "label": "", "wab_type": "revisions", "id": REVISIONS_ID,
        "wab_revisions": json.dumps([r.model_dump() for r in revs], ensure_ascii=False)})
    c = ET.SubElement(obj, "mxCell", {"parent": "1", "vertex": "1",
                                      "style": "text;opacity=0;movable=0;resizable=0;deletable=0;editable=0;"
                                               "connectable=0;selectable=0;"})
    ET.SubElement(c, "mxGeometry", {"width": "1", "height": "1", "as": "geometry"})


def all_revisions(project: Project, pages: list) -> list[Revision]:
    """Révisions du projet (YAML) puis celles enregistrées dans le plan, sans doublon de lettre."""
    out, seen = [], set()
    for r in list(project.title_block.revisions) + plan_revisions(pages):
        if r.rev not in seen:
            out.append(r)
            seen.add(r.rev)
    return out


def next_letter(revs: list[Revision]) -> str:
    if not revs:
        return "A"
    last = revs[-1].rev
    if last in LETTERS and LETTERS.index(last) + 1 < len(LETTERS):
        return LETTERS[LETTERS.index(last) + 1]
    return last + "1"


def revisions_dir(plan: Path) -> Path:
    return plan.parent / "revisions"


def snapshot_path(plan: Path, rev: str) -> Path:
    return revisions_dir(plan) / f"{plan.stem}_{rev}.drawio"


def previous_snapshot(plan: Path, before: Optional[str] = None) -> Optional[Path]:
    snaps = sorted(revisions_dir(plan).glob(f"{plan.stem}_*.drawio"), key=lambda p: p.stat().st_mtime)
    if before:
        snaps = [s for s in snaps if s.stem != f"{plan.stem}_{before}"]
    return snaps[-1] if snaps else None


# --------------------------------------------------------------------------
# Différentiel
# --------------------------------------------------------------------------
@dataclass
class Change:
    kind: str        # carte | broche | fil | décision
    action: str      # ajout | suppression | modification
    item: str
    before: str = ""
    after: str = ""


@dataclass
class PlanDiff:
    changes: list[Change] = field(default_factory=list)

    def count(self, kind: str, action: str) -> int:
        return sum(1 for c in self.changes if c.kind == kind and c.action == action)

    def summary(self) -> str:
        """Résumé en une ligne, utilisable comme description de révision."""
        parts = []
        labels = {"carte": "carte(s)", "fil": "fil(s)", "broche": "broche(s)", "décision": "décision(s) DRC"}
        verbs = {"ajout": "ajouté(s)", "suppression": "supprimé(s)", "modification": "modifié(s)"}
        for kind in ("carte", "fil", "broche", "décision"):
            for action in ("ajout", "suppression", "modification"):
                n = self.count(kind, action)
                if n:
                    parts.append(f"{n} {labels[kind]} {verbs[action]}")
        return ", ".join(parts) if parts else "aucune modification"


def _boards(pages: list) -> dict[str, str]:
    out = {}
    for _, m in pages:
        for e in m.find("root"):
            if e.get("wab_type") == "board" and e.get("wab_view") == "detailed":
                out[e.get("wab_instance")] = e.get("wab_board")
    return out


def _pins(pages: list) -> dict[str, str]:
    out = {}
    for _, m in pages:
        for c in index_cells(m).values():
            if c.data.get("wab_type") == "pin":
                out[c.data["wab_pin"]] = c.data.get("signal_board", "")
    return out


def _wires(pages: list, project: Project) -> dict[str, dict]:
    wires, _ = all_logical_wires(pages)
    out = {}
    for w in wires:
        ends = tuple(sorted([w.a or "?", w.b or "?"]))
        key = f"fil {w.number}" if w.number is not None else f"fil {ends[0]} - {ends[1]}"
        out[key] = {"ends": " - ".join(ends), "category": category_of(w, project).label,
                    "signal": "dérogation" if w.signal == "*" else (w.signal or "")}
    return out


def diff_plans(old_pages: list, new_pages: list, project: Project) -> PlanDiff:
    d = PlanDiff()
    ob, nb = _boards(old_pages), _boards(new_pages)
    for inst in sorted(set(nb) - set(ob)):
        d.changes.append(Change("carte", "ajout", inst, after=nb[inst]))
    for inst in sorted(set(ob) - set(nb)):
        d.changes.append(Change("carte", "suppression", inst, before=ob[inst]))
    for inst in sorted(set(ob) & set(nb)):
        if ob[inst] != nb[inst]:
            d.changes.append(Change("carte", "modification", inst, ob[inst], nb[inst]))
    op, np_ = _pins(old_pages), _pins(new_pages)
    common_boards = set(ob) & set(nb)
    for ref in sorted(set(op) | set(np_)):
        inst = ref.split("/")[0].rpartition("-")[0]
        if inst not in common_boards:
            continue  # broches d'une carte ajoutée ou retirée : déjà comptées avec la carte
        if ref not in op:
            d.changes.append(Change("broche", "ajout", ref, after=np_[ref]))
        elif ref not in np_:
            d.changes.append(Change("broche", "suppression", ref, before=op[ref]))
        elif op[ref] != np_[ref]:
            d.changes.append(Change("broche", "modification", ref, op[ref], np_[ref]))
    ow, nw = _wires(old_pages, project), _wires(new_pages, project)
    for k in sorted(set(nw) - set(ow)):
        d.changes.append(Change("fil", "ajout", k, after=f"{nw[k]['ends']} ({nw[k]['category']})"))
    for k in sorted(set(ow) - set(nw)):
        d.changes.append(Change("fil", "suppression", k, before=f"{ow[k]['ends']} ({ow[k]['category']})"))
    for k in sorted(set(ow) & set(nw)):
        for field_, label in (("ends", "extrémités"), ("category", "catégorie"), ("signal", "signal retenu")):
            if ow[k][field_] != nw[k][field_]:
                d.changes.append(Change("fil", "modification", f"{k} : {label}", ow[k][field_], nw[k][field_]))
    owv, nwv = load_waivers(old_pages), load_waivers(new_pages)
    for fp in sorted(set(nwv) | set(owv)):
        a, b = owv.get(fp), nwv.get(fp)
        msg = fp.split("|", 2)[-1]
        fmt = lambda x: f"{x['mode']}" + (f" ({x['note']})" if x.get("note") else "") if x else ""
        if a is None:
            d.changes.append(Change("décision", "ajout", msg, after=fmt(b)))
        elif b is None:
            d.changes.append(Change("décision", "suppression", msg, before=fmt(a)))
        elif fmt(a) != fmt(b):
            d.changes.append(Change("décision", "modification", msg, fmt(a), fmt(b)))
    return d


def export_diff(path: str | Path, diff: PlanDiff, title: str = "") -> Path:
    rows = [["Type", "Action", "Élément", "Avant", "Après"]]
    rows += [[c.kind, c.action, c.item, c.before, c.after] for c in diff.changes]
    return write_xlsx(path, [("Différences", rows), ("Synthèse", [["Comparaison", "Résumé"], [title, diff.summary()]])])


# --------------------------------------------------------------------------
# Nouvelle révision
# --------------------------------------------------------------------------
@dataclass
class RevisionResult:
    revision: Revision
    snapshot: Path
    diff: Optional[PlanDiff]
    compared_to: Optional[Path]
    diff_file: Optional[Path]


def new_revision(plan: Path, project: Project, rev: Optional[str] = None, description: str = "",
                 author: str = "", pages: Optional[list] = None) -> tuple[list, RevisionResult]:
    """Ajoute la révision au plan (pages modifiées en place) et archive l'instantané.
    Sans description, le résumé du différentiel avec la révision précédente est utilisé."""
    pages = pages if pages is not None else read_models(plan)
    revs = all_revisions(project, pages)
    rev = rev or next_letter(revs)
    if any(r.rev == rev for r in revs):
        raise ValueError(f"la révision {rev} existe déjà")
    prev = previous_snapshot(plan)
    diff = diff_plans(read_models(prev), pages, project) if prev else None
    revision = Revision(rev=rev, date=dt.date.today().isoformat(),
                        description=description or (diff.summary() if diff else "Première émission"),
                        author=author)
    _store(pages, plan_revisions(pages) + [revision])
    return pages, RevisionResult(revision, snapshot_path(plan, rev), diff, prev, None)


def archive(plan: Path, result: RevisionResult) -> RevisionResult:
    """Copie le plan (déjà enregistré avec sa nouvelle révision) et écrit le différentiel."""
    result.snapshot.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(plan, result.snapshot)
    if result.diff is not None:
        result.diff_file = result.snapshot.with_name(result.snapshot.stem + "_diff.xlsx")
        export_diff(result.diff_file, result.diff,
                    f"{result.compared_to.stem if result.compared_to else '?'} -> {result.snapshot.stem}")
    return result
