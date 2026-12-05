"""Ligne de commande WABdrawio.

    python -m wabdrawio check
    python -m wabdrawio board 586675 -o out/586675.drawio [--render ports] [--merge]
    python -m wabdrawio compare 586675 -o out/D1_table_vs_ports.drawio
    python -m wabdrawio library -o out/wabdrawio_lib.xml
    python -m wabdrawio wires out/586675.drawio

    # J2 - projet, fils, contrôles, exports
    python -m wabdrawio plan --project local_data/projects/ami.yaml      # pose toutes les cartes du projet
    python -m wabdrawio number PLAN.drawio [--project P.yaml]            # numérote + renvois
    python -m wabdrawio drc PLAN.drawio [--project P.yaml] [--layer]     # contrôles (+ surlignage)
    python -m wabdrawio export PLAN.drawio -o fils.xlsx [--project P.yaml]
    python -m wabdrawio pdf [PLAN.drawio] [--project P.yaml] [-o plan.pdf]    # folios A3 sans le calque DRC
    python -m wabdrawio import export.csv --board 586675 --col-connector RefDes --col-pin Pin --col-name Net
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .drawio.board import draw_board_detailed, draw_board_simplified
from .drawio.core import graph_model, mxfile, read_models, to_string, write_drawio
from .drawio.merge import merge_board, merge_board_into_pages
from .drawio.mxlibrary import write_library
from .drawio.reader import extract_wires
from .drawio.wires import number_wires
from .decisions import apply_signal_labels
from .drc import run_drc, write_derogation_box, write_drc_layer
from .exports import export_wiring
from .importers import diff_board, extract_pins, merge_into_board_yaml, read_table
from .library import load_library, load_project
from .pdf import export_pdf
from .plan import build_plan
from .drawio.router import route_pages
from .revisions import archive, diff_plans, export_diff, new_revision
from .wire_import import import_wires_file
from .settings import effective_display, save_plan_settings

DEFAULT_ROOTS = ["library", "local_data"]


def _lib(args):
    roots = list(args.roots or DEFAULT_ROOTS)
    if getattr(args, "project", None):        # bibliothèques propres au projet
        roots += load_project(args.project).libraries
    elif getattr(args, "file", None) and Path(args.file).exists():
        from .project_store import project_for
        roots += project_for(Path(args.file)).libraries
    lib = load_library(roots)
    errors = lib.check()
    for e in errors:
        print(f"ERREUR bibliothèque : {e}", file=sys.stderr)
    return lib, errors


def _board(lib, bid):
    if bid not in lib.boards:
        sys.exit(f"Carte inconnue : {bid} (connues : {', '.join(sorted(lib.boards))})")
    return lib.boards[bid]


def cmd_check(args) -> int:
    lib, errors = _lib(args)
    print(f"{len(lib.connector_types)} types de connecteurs, {len(lib.boards)} cartes")
    for b in lib.boards.values():
        n = sum(len(c.pins) for c in b.connectors)
        print(f"  {b.id:<10} {b.title(args.lang):<32} {len(b.connectors)} connecteurs, {n} broches")
    return 1 if errors else 0


def cmd_board(args) -> int:
    lib, _ = _lib(args)
    board = _board(lib, args.board)
    det = draw_board_detailed(lib, board, args.instance, 40, 40, render=args.render, lang=args.lang)
    out = Path(args.output)
    if args.merge and out.exists():
        rep = merge_board(out, det)
        print(f"{out} : carte {'remplacée' if rep.replaced else 'ajoutée'} ; "
              f"positions conservées : {len(rep.kept_positions)}")
        for w in rep.orphan_wires:
            print(f"  ATTENTION fil {w} : extrémité disparue")
        return 0
    syn = draw_board_simplified(board, args.instance, 40, 40, lang=args.lang)
    write_drawio(out, [("Câblage", graph_model(det.cells)), ("Synoptique", graph_model(syn.cells))])
    print(f"{out} écrit ({len(det.cells)} cellules câblage, {len(syn.cells)} synoptique)")
    return 0


def cmd_compare(args) -> int:
    lib, _ = _lib(args)
    board = _board(lib, args.board)
    t = draw_board_detailed(lib, board, None, 40, 40, render="table", lang=args.lang)
    p = draw_board_detailed(lib, board, None, 40, 40, render="ports", lang=args.lang)
    write_drawio(args.output, [("D1 - table", graph_model(t.cells)), ("D1 - ports", graph_model(p.cells))])
    print(f"{args.output} écrit : une page par rendu")
    return 0


def cmd_library(args) -> int:
    lib, _ = _lib(args)
    path = write_library(args.output, lib, render=args.render, lang=args.lang)
    print(f"{path} écrit ({len(lib.boards)} cartes)")
    return 0


def cmd_wires(args) -> int:
    print("page;fil;extrémité A;extrémité B;étiquette")
    bad = 0
    for w in extract_wires(Path(args.file)):
        print(f"{w.page};{w.id};{w.a or '?'};{w.b or '?'};{w.label}")
        bad += not w.complete
    if bad:
        print(f"{bad} fil(s) non accroché(s) à une broche", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- J2
def _save(path: Path, pages) -> None:
    path.write_text(to_string(mxfile(pages)), encoding="utf-8")


def _project_and_plan(args, plan_args) -> tuple:
    """Projet (YAML --project, sinon celui enregistré dans le plan) et chemin du plan."""
    from .project_store import project_for
    explicit = getattr(plan_args, "file", None) or getattr(plan_args, "output", None)
    if getattr(args, "project", None):
        project = load_project(args.project)
        return project, _plan_path(plan_args, project)
    if not explicit:
        sys.exit("Plan non précisé (argument, ou --project avec un champ 'plan')")
    return project_for(Path(explicit)), Path(explicit)


def _plan_path(args, project) -> Path:
    p = getattr(args, "file", None) or getattr(args, "output", None) or project.plan
    if not p:
        sys.exit("Plan non précisé (argument ou champ 'plan' du projet)")
    return Path(p)


def cmd_plan(args) -> int:
    lib, _ = _lib(args)
    project, path = _project_and_plan(args, args)
    pages = read_models(path) if path.exists() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    if args.format or args.connector_scale:
        save_plan_settings(path, format=args.format, connector_scale=args.connector_scale)
    display = effective_display(project, path)
    rep = build_plan(pages, lib, project, render=args.render, lang=args.lang, scale=args.scale,
                     display=display, relayout=args.relayout or bool(args.format or args.connector_scale))
    for label, pl in rep.placed:
        print(f"  {label:<34} {'régénérée' if pl.report.replaced else 'posée'} sur {pl.page}")
    for w in rep.warnings:
        print(f"  ATTENTION {w}", file=sys.stderr)
    _save(path, pages)
    print(f"{path} : {len(pages)} folio(s) {rep.fmt}, échelle {rep.scale:g}, "
          f"connecteurs {display.connector_scale:.0%}"
          + (", tout l'équipement sur un folio" if rep.single_folio else ""))
    return 0


def cmd_pdf(args) -> int:
    project, path = _project_and_plan(args, argparse.Namespace(file=args.file))
    suffix = {"wiring": "_cablage", "synoptic": "_synoptique"}.get(args.document or "", "")
    out = Path(args.output) if args.output else path.with_name(path.stem + suffix + ".pdf")
    # encadré des dérogations à jour avant impression
    lib, _ = _lib(args)
    pages = read_models(path)
    write_derogation_box(pages, run_drc(pages, lib, project))
    _save(path, pages)
    export_pdf(path, out, args.drawio, document=args.document)
    print(f"{out} écrit")
    return 0


def cmd_number(args) -> int:
    project, path = _project_and_plan(args, args)
    pages = read_models(path)
    rep = number_wires(pages, project)
    _save(path, pages)
    for line in rep.numbered:
        print(f"  {line}")
    for c in rep.exhausted:
        print(f"  ATTENTION plus de numéro libre : {c}", file=sys.stderr)
    print(f"{len(rep.numbered)} fil(s) numéroté(s)")
    return 1 if rep.exhausted else 0


def cmd_drc(args) -> int:
    lib, _ = _lib(args)
    project, path = _project_and_plan(args, args)
    pages = read_models(path)
    issues = run_drc(pages, lib, project)
    for i in issues:
        kind = {"derogation": "dérog.", "ignore": "ignoré"}.get(i.status, "ERREUR" if i.severity == "E" else "avert.")
        print(f"{kind:<7} {i.code:<18} {i.message}" + (f"  [{i.note}]" if i.note else ""))
    if args.layer:
        apply_signal_labels(pages, project.signals)
        n = write_drc_layer(pages, issues)
        write_derogation_box(pages, issues)
        _save(path, pages)
        print(f"calque DRC : {n} broche(s) surlignée(s)")
    errors = sum(i.counts for i in issues)
    waived = sum(i.status != "active" for i in issues)
    warns = sum(i.severity == "A" and i.status == "active" for i in issues)
    print(f"{errors} erreur(s), {warns} avertissement(s), {waived} dérogation(s) / ignorée(s)")
    return 1 if errors else 0


def cmd_export(args) -> int:
    lib, _ = _lib(args)
    project, path = _project_and_plan(args, argparse.Namespace(file=args.file))
    out = export_wiring(args.output, read_models(path), lib, project)
    print(f"{out} écrit")
    return 0


def cmd_import(args) -> int:
    rows = read_table(args.table, args.sheet)
    res = extract_pins(rows, args.col_connector, args.col_pin, args.col_name, args.filter)
    lib = load_library(args.roots or DEFAULT_ROOTS)
    board = lib.boards.get(args.board)
    for d in diff_board(board, res.pins):
        if d.empty():
            print(f"  {d.connector} : inchangé")
            continue
        print(f"  {d.connector} : +{len(d.added)} -{len(d.removed)} ~{len(d.renamed)}")
        for line in d.added:
            print(f"      + {line}")
        for line in d.removed:
            print(f"      - {line}")
        for line in d.renamed:
            print(f"      ~ {line}")
    for s in res.skipped:
        print(f"  ignoré : {s}")
    if args.dry_run:
        print("(simulation : rien n'est écrit)")
        return 0
    target = Path(args.out_dir) / f"{args.board}.yaml"
    merge_into_board_yaml(target, res.pins, f"import {Path(args.table).name}", args.board,
                          args.name or "", args.prefix or "")
    print(f"{target} mis à jour ({sum(len(p) for p in res.pins.values())} broches)")
    return 0


# --------------------------------------------------------------------------- J4
def cmd_revision(args) -> int:
    project, path = _project_and_plan(args, argparse.Namespace(file=args.file))
    pages, res = new_revision(path, project, args.rev, args.desc or "", args.author or "")
    finish_folios(pages, project)
    _save(path, pages)
    archive(path, res)
    print(f"révision {res.revision.rev} ({res.revision.date}) : {res.revision.description}")
    print(f"  instantané : {res.snapshot}")
    if res.diff_file:
        print(f"  différentiel avec {res.compared_to.name} : {res.diff_file}")
    return 0


def cmd_diff(args) -> int:
    project = load_project(args.project)
    d = diff_plans(read_models(Path(args.old)), read_models(Path(args.new)), project)
    for c in d.changes:
        print(f"  {c.kind:<9} {c.action:<12} {c.item}" + (f" : {c.before} -> {c.after}" if c.before or c.after else ""))
    print(d.summary())
    if args.output:
        print(f"{export_diff(args.output, d, f'{args.old} -> {args.new}')} écrit")
    return 0


def cmd_import_wires(args) -> int:
    lib, _ = _lib(args)
    project, path = _project_and_plan(args, argparse.Namespace(file=args.plan))
    pages = read_models(path)
    rep = import_wires_file(pages, args.table, project, args.sheet)
    for line in rep.added:
        print(f"  + {line}")
    for line in rep.skipped:
        print(f"  = {line}")
    for line in rep.errors:
        print(f"  ERREUR {line}", file=sys.stderr)
    if rep.added and not args.dry_run:
        number_wires(pages, project)
        route_pages(pages, effective_display(project, path).route_clearance)
        _save(path, pages)
    print(f"{len(rep.added)} fil(s) importé(s), {len(rep.skipped)} ignoré(s), {len(rep.errors)} erreur(s)"
          + (" (simulation)" if args.dry_run else ""))
    return 1 if rep.errors else 0


def finish_folios(pages, project) -> None:
    """Cartouches à jour (révisions) sans changer la mise en page."""
    from .drawio.folio import apply_folios, folio_geometry_of
    if pages:
        g = folio_geometry_of(pages[0][1])
        apply_folios(pages, project, g.s, g.fmt)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # console Windows en cp1252
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    p = argparse.ArgumentParser(prog="wabdrawio")
    p.add_argument("--roots", nargs="*", help="dossiers de bibliothèque (défaut : library local_data)")
    p.add_argument("--lang", default="en", choices=["en", "fr"])
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("check").set_defaults(func=cmd_check)

    b = sub.add_parser("board")
    b.add_argument("board")
    b.add_argument("-o", "--output", required=True)
    b.add_argument("--instance")
    b.add_argument("--render", choices=["ports", "table"], default="ports")
    b.add_argument("--merge", action="store_true", help="régénère dans le fichier existant")
    b.set_defaults(func=cmd_board)

    c = sub.add_parser("compare")
    c.add_argument("board")
    c.add_argument("-o", "--output", required=True)
    c.set_defaults(func=cmd_compare)

    l = sub.add_parser("library")
    l.add_argument("-o", "--output", required=True)
    l.add_argument("--render", choices=["ports", "table"], default="ports")
    l.set_defaults(func=cmd_library)

    w = sub.add_parser("wires")
    w.add_argument("file")
    w.set_defaults(func=cmd_wires)

    def with_project(sp, file_arg=True):
        if file_arg:
            sp.add_argument("file", nargs="?", help="plan .drawio (défaut : champ 'plan' du projet)")
        sp.add_argument("--project", help="projet YAML (défaut : catégories par défaut)")
        return sp

    pl = with_project(sub.add_parser("plan", help="pose toutes les cartes du projet"), file_arg=False)
    pl.add_argument("-o", "--output")
    pl.add_argument("--render", choices=["ports", "table"], default="ports")
    pl.add_argument("--scale", type=float, help="échelle des folios (défaut : projet, plan existant ou calculée)")
    pl.add_argument("--format", choices=["A4", "A3", "A2", "A1", "A0"], help="format imposé (mémorisé pour ce plan)")
    pl.add_argument("--connector-scale", type=float, help="taille des connecteurs, ex. 0.8 (mémorisée pour ce plan)")
    pl.add_argument("--relayout", action="store_true", help="reprend la disposition des cartes (fils conservés)")
    pl.set_defaults(func=cmd_plan)

    pf = with_project(sub.add_parser("pdf", help="export PDF des folios (draw.io desktop)"))
    pf.add_argument("-o", "--output")
    pf.add_argument("--drawio", help="chemin de draw.io desktop (défaut : recherche automatique)")
    pf.add_argument("--document", choices=["wiring", "synoptic"], help="un seul document (défaut : tous les folios)")
    pf.set_defaults(func=cmd_pdf)

    with_project(sub.add_parser("number", help="numérote les fils et pose les renvois")).set_defaults(func=cmd_number)

    d = with_project(sub.add_parser("drc", help="contrôles du plan"))
    d.add_argument("--layer", action="store_true", help="écrit le calque DRC de surlignage")
    d.set_defaults(func=cmd_drc)

    e = with_project(sub.add_parser("export", help="liste des fils et nomenclature (Excel)"))
    e.add_argument("-o", "--output", required=True)
    e.set_defaults(func=cmd_export)

    im = sub.add_parser("import", help="importe des brochages depuis un CSV / Excel")
    im.add_argument("table")
    im.add_argument("--board", required=True)
    im.add_argument("--sheet")
    im.add_argument("--col-connector", default="Connecteur")
    im.add_argument("--col-pin", default="Broche")
    im.add_argument("--col-name", default="Nom")
    im.add_argument("--filter", help=r"regex sur le repère, ex. '^(P|J)\d+$'")
    im.add_argument("--out-dir", default="local_data/boards")
    im.add_argument("--name")
    im.add_argument("--prefix")
    im.add_argument("--dry-run", action="store_true")
    im.set_defaults(func=cmd_import)

    rv = with_project(sub.add_parser("revision", help="nouvelle révision : instantané, cartouche, différentiel"))
    rv.add_argument("--rev", help="lettre (défaut : suivante)")
    rv.add_argument("--desc", help="description (défaut : résumé du différentiel)")
    rv.add_argument("--author")
    rv.set_defaults(func=cmd_revision)

    df = sub.add_parser("diff", help="différences entre deux plans")
    df.add_argument("old")
    df.add_argument("new")
    df.add_argument("--project")
    df.add_argument("-o", "--output", help="classeur Excel des différences")
    df.set_defaults(func=cmd_diff)

    iw = sub.add_parser("import-wires", help="importe une liste de fils (Excel / CSV) dans le plan")
    iw.add_argument("table")
    iw.add_argument("--plan", help="plan .drawio (défaut : celui du projet)")
    iw.add_argument("--project")
    iw.add_argument("--sheet")
    iw.add_argument("--dry-run", action="store_true")
    iw.set_defaults(func=cmd_import_wires)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
