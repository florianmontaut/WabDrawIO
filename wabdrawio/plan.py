"""Construction d'un plan de projet : cartes, bornes, folios et cartouche.

Utilisé par la ligne de commande (`wabdrawio plan`) et par l'application.

Choix du format : l'objectif par défaut est un seul folio réunissant tout
l'équipement (synoptique-câblage imprimable, lisible en laboratoire). On prend
le plus petit format autorisé où tout tient sur un folio sans que les
caractères imprimés descendent sous la police minimale ; à défaut, le plus
grand format, sur plusieurs folios.

Régénérer un plan existant conserve tout ce que le dessinateur a fait :
positions des cartes (y compris sur un autre folio), fils, textes ajoutés.
`relayout=True` reprend la disposition des cartes (après un changement de
taille des connecteurs ou de format) en gardant les fils.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .drawio.board import BoardDrawing, draw_board_detailed, draw_board_simplified
from .drawio.connector import FONT, draw_connector
from .drawio.folio import FOLIO_LAYER, FolioGeometry, apply_folios, folio_geometry_of, needed_scale
from .drawio.layout import KIND_PREFIX, Placement, find_spot, pages_of_kind, place
from .drawio.folio import Rect
from .drawio.reader import index_cells
from .drawio.terminals import draw_terminal
from .decisions import apply_signal_labels
from .library import with_externals
from .plan_library import effective_library, store_used
from .drawio.wires import merge_obsolete_offpage
from .model import FORMATS_MM, BoardInstance, DisplaySettings, Library, Project

STEP = 0.25


@dataclass
class PlanReport:
    scale: float
    fmt: str = "A3"
    single_folio: bool = True
    placed: list[tuple[str, Placement]] = field(default_factory=list)   # (libellé, placement)
    warnings: list[str] = field(default_factory=list)


@dataclass
class Item:
    label: str
    drawing: BoardDrawing
    kind: str          # wiring | synoptic
    k: float = 1.0     # taille d'affichage des connecteurs


def plan_instances(pages: list) -> list[BoardInstance]:
    """Cartes posées dans le plan (vue câblage ou synoptique), même hors du projet
    (ajoutées depuis l'application)."""
    seen: dict[str, str] = {}
    for _, model in pages:
        for e in model.find("root"):
            if e.get("wab_type") == "board" and e.get("wab_instance"):
                seen.setdefault(e.get("wab_instance"), e.get("wab_board"))
    return [BoardInstance(board=b, instance=i) for i, b in seen.items()]


def _items(lib: Library, project: Project, display: DisplaySettings, render: str, lang: str,
           warnings: list[str], pages: Optional[list] = None) -> list[Item]:
    items: list[Item] = []
    declared = {i.instance for i in project.instances}
    extra = [i for i in plan_instances(pages or []) if i.instance not in declared]
    for inst in list(project.instances) + extra:
        board = lib.boards.get(inst.board)
        if board is None:
            warnings.append(f"{inst.instance} : carte {inst.board} absente de la bibliothèque")
            continue
        k = inst.connector_scale or display.connector_scale
        declared_inst = inst.instance in declared
        present = _present_ids(pages or [])
        det = draw_board_detailed(lib, board, inst.instance, render=render, lang=lang, k=k, aliases=project.aliases,
                                  location=inst.location)
        syn = draw_board_simplified(board, inst.instance, lang=lang, location=inst.location)
        if board.connectors and (declared_inst or det.root_id in present):
            items.append(Item(f"{inst.instance} ({inst.board})", det, "wiring", k))
        if declared_inst or syn.root_id in present:
            items.append(Item(f"{inst.instance} ({inst.board}) synoptique", syn, "synoptic"))
    ext_lib = with_externals(lib, project)
    for conn in project.external_connectors():
        ctype = ext_lib.connector_types.get(conn.type)
        if ctype is None:
            warnings.append(f"connecteur externe {conn.ref} : type {conn.type} inconnu")
            continue
        items.append(Item(f"connecteur {conn.ref}",
                          draw_connector("", conn, ctype, render=render, k=display.connector_scale, external=True),
                          "wiring", display.connector_scale))
    for term in project.terminals:
        if term.page in ("wiring", "both"):
            items.append(Item(f"borne {term.id}", draw_terminal(term), "wiring"))
        if term.page in ("synoptic", "both"):
            items.append(Item(f"borne {term.id} synoptique", draw_terminal(term, id_prefix="syn"), "synoptic"))
    return items


def _present_ids(pages: list) -> set[str]:
    return {e.get("id") for _, m in pages for e in m.find("root")}


def _fits_one_folio(sizes: list[tuple[float, float]], g: FolioGeometry) -> bool:
    taken: list[Rect] = []
    area = g.work
    for w, h in sorted(sizes, key=lambda s: -s[0] * s[1]):
        spot = find_spot(taken, w, h, area, 20 * g.s)
        if spot is None:
            return False
        taken.append(Rect(spot[0], spot[1], w, h))
    return True


def max_scale_for_font(display: DisplaySettings, min_k: float) -> float:
    """Échelle au-delà de laquelle la police des connecteurs passe sous le minimum imprimé."""
    return FONT * min_k * 0.72 / display.min_font_pt


def choose_layout(sizes: list[tuple[float, float]], display: DisplaySettings, min_k: float,
                  fixed_scale: Optional[float] = None) -> tuple[str, float, bool]:
    """(format, échelle, tout sur un folio ?)."""
    candidates = [display.format] if display.format else sorted(display.formats, key=lambda f: FORMATS_MM[f][0])
    s_font = max_scale_for_font(display, min_k)
    for fmt in candidates:
        s = fixed_scale or needed_scale(sizes, fmt=fmt)
        while s <= (fixed_scale or max(s_font, 1.0)) + 1e-9:
            if _fits_one_folio(sizes, FolioGeometry(s, fmt)):
                return fmt, s, True
            if fixed_scale:
                break
            s += STEP
    fmt = candidates[-1]
    s = fixed_scale or max(needed_scale(sizes, fmt=fmt), min(max(s_font, 1.0), 4.0))
    return fmt, s, False


def _remove_drawn(pages: list, root_ids: set[str]) -> None:
    """Retire cartes et bornes (pas les fils) avant de les reposer ; les fils dont le parent
    disparaît sont rattachés au calque."""
    for _, model in pages:
        root = model.find("root")
        cells = index_cells(model)
        doomed: set[str] = set()
        frontier = [r for r in root_ids if r in cells]
        doomed.update(frontier)
        while frontier:
            pid = frontier.pop()
            for c in cells.values():
                if c.parent == pid and c.id not in doomed:
                    doomed.add(c.id)
                    frontier.append(c.id)
        for cid in doomed:
            c = cells[cid]
            if c.edge:
                cell = c.elem if c.elem.tag == "mxCell" else c.elem.find("mxCell")
                cell.set("parent", "1")
            else:
                root.remove(c.elem)


def _drop_empty_folios(pages: list) -> None:
    keep = []
    for name, model in pages:
        if not name.startswith(tuple(KIND_PREFIX.values())):
            keep.append((name, model))
            continue
        cells = index_cells(model)
        content = [c for c in cells.values() if c.parent not in (None, "0", FOLIO_LAYER)
                   and not c.parent.startswith("wab:layer")]
        if content:
            keep.append((name, model))
    # renumérote « Câblage n » / « Synoptique n »
    out, counters = [], {}
    for name, model in keep:
        prefix = next((p for p in KIND_PREFIX.values() if name.startswith(p)), None)
        if prefix:
            counters[prefix] = counters.get(prefix, 0) + 1
            name = f"{prefix} {counters[prefix]}"
        out.append((name, model))
    pages[:] = out


def build_plan(pages: list, lib: Library, project: Project, render: str = "ports", lang: str = "en",
               scale: Optional[float] = None, fmt: Optional[str] = None,
               display: Optional[DisplaySettings] = None, relayout: bool = False) -> PlanReport:
    display = display or project.display
    if fmt:
        display = display.model_copy(update={"format": fmt})
    lib = effective_library(lib, pages)      # copies du plan d'abord (pas de changement silencieux)
    warnings: list[str] = []
    items = _items(lib, project, display, render, lang, warnings, pages)
    wiring = [it for it in items if it.kind == "wiring"]
    min_k = min((it.k for it in wiring), default=1.0)

    existing = bool(pages) and any(n.startswith(tuple(KIND_PREFIX.values())) for n, _ in pages)
    if existing and not relayout and not scale and not fmt:
        g = folio_geometry_of(pages[0][1])
        chosen = (g.fmt, project.folio_scale or g.s, None)
    else:
        sizes = [(it.drawing.width, it.drawing.height) for it in wiring]
        chosen = choose_layout(sizes, display, min_k, scale or project.folio_scale)
    the_fmt, s, single = chosen
    report = PlanReport(s, the_fmt, single if single is not None else True, warnings=warnings)

    if relayout:
        _remove_drawn(pages, {it.drawing.root_id for it in items})
    # les plus grands d'abord : meilleur remplissage du folio
    for it in sorted(items, key=lambda it: (it.kind != "wiring", -it.drawing.width * it.drawing.height)):
        pl = place(pages, it.drawing, it.kind, s, the_fmt, relayout=relayout)
        report.placed.append((it.label, pl))
        if pl.oversize:
            warnings.append(f"{it.label} dépasse la zone de dessin d'un folio {the_fmt} à l'échelle {s:g} : "
                            f"posée seule sur {pl.page}")
    if relayout:
        merged = merge_obsolete_offpage(pages)
        if merged:
            warnings.append(f"{len(merged)} fil(s) à renvoi de folio redevenus directs (même folio) : "
                            f"{', '.join(merged)} ; relancer « Numéroter » pour leurs renvois")
        _drop_empty_folios(pages)
    g = FolioGeometry(s, the_fmt)
    smallest = g.printed_pt(FONT * min_k)
    if smallest + 1e-6 < display.min_font_pt:
        warnings.append(f"caractères des connecteurs à {smallest:.1f} pt imprimés (minimum {display.min_font_pt:g} pt) : "
                        f"réduire la taille des connecteurs ne suffit pas, passer à un format plus grand")
    if not relayout:
        clash = overlapping(pages)
        if clash:
            warnings.append(f"{len(clash)} chevauchement(s) entre cartes / connecteurs ({', '.join(clash[:4])}"
                            f"{'…' if len(clash) > 4 else ''}) : les déplacer, ou « Réorganiser »")
    report.single_folio = len(pages_of_kind(pages, "wiring")) <= 1
    finish(pages, project, s, the_fmt, lib)
    return report


def overlapping(pages: list) -> list[str]:
    """Cartes, connecteurs externes et bornes qui se chevauchent sur un même folio de câblage."""
    out = []
    for name, model in pages:
        if not name.startswith(KIND_PREFIX["wiring"]):
            continue
        boxes = []
        for e in model.find("root"):
            if e.get("wab_type") not in ("board", "connector", "terminal"):
                continue
            cell = e.find("mxCell")
            g = cell.find("mxGeometry") if cell is not None else None
            if g is None or cell.get("parent") != "1":
                continue
            label = e.get("wab_instance") or e.get("wab_conn") or e.get("wab_term") or e.get("id")
            boxes.append((label, *(float(g.get(k, 0) or 0) for k in ("x", "y", "width", "height"))))
        for i, (la, ax, ay, aw, ah) in enumerate(boxes):
            for lb, bx, by, bw, bh in boxes[i + 1:]:
                if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                    out.append(f"{la} / {lb}")
    return out


def finish(pages: list, project: Project, scale: float, fmt: str = "A3", lib: Optional[Library] = None) -> None:
    """Ordre des folios (câblage puis synoptique) et cartouches à jour."""
    wiring = [pages[i] for i in pages_of_kind(pages, "wiring")]
    synoptic = [pages[i] for i in pages_of_kind(pages, "synoptic")]
    others = [p for p in pages if p not in wiring and p not in synoptic]
    pages[:] = wiring + synoptic + others
    apply_folios(pages, project, scale, fmt)
    apply_signal_labels(pages, project.signals)   # noms retenus sur les broches régénérées
    # le plan porte son projet (un seul fichier à transmettre) ; les cartes posées sont dans le dessin
    from .project_store import store_project
    if pages:
        store_project(pages, project.model_copy(update={"instances": []}))
        if lib is not None:   # copies des cartes et connecteurs utilisés
            store_used(pages, lib, project)


def plan_scale(pages: list, lib: Library, project: Project, render: str = "ports") -> float:
    """Compatibilité : échelle du plan existant, sinon celle que choisirait build_plan."""
    return plan_layout(pages, lib, project, render)[1]


def plan_layout(pages: list, lib: Library, project: Project, render: str = "ports") -> tuple[str, float]:
    if pages and any(n.startswith(tuple(KIND_PREFIX.values())) for n, _ in pages):
        g = folio_geometry_of(pages[0][1])
        return g.fmt, project.folio_scale or g.s
    items = _items(lib, project, project.display, render, "en", [], pages)
    wiring = [it for it in items if it.kind == "wiring"]
    fmt, s, _ = choose_layout([(it.drawing.width, it.drawing.height) for it in wiring], project.display,
                              min((it.k for it in wiring), default=1.0), project.folio_scale)
    return fmt, s
