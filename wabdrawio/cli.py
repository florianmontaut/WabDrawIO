"""Ligne de commande WABdrawio.

    python -m wabdrawio check
    python -m wabdrawio board 586675 -o out/586675.drawio [--render ports] [--merge]
    python -m wabdrawio compare 586675 -o out/D1_table_vs_ports.drawio
    python -m wabdrawio library -o out/wabdrawio_lib.xml
    python -m wabdrawio wires out/586675.drawio
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .drawio.board import draw_board_detailed, draw_board_simplified
from .drawio.core import graph_model, write_drawio
from .drawio.merge import merge_board
from .drawio.mxlibrary import write_library
from .drawio.reader import extract_wires
from .library import load_library

DEFAULT_ROOTS = ["library", "local_data"]


def _lib(args):
    lib = load_library(args.roots or DEFAULT_ROOTS)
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

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
