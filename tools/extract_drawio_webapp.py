"""Extrait l'application web draw.io (open source, Apache 2.0) depuis
l'installation de draw.io desktop, pour l'intégrer hors ligne à WABdrawio.

    python tools/extract_drawio_webapp.py ["C:/Program Files/draw.io/resources/app.asar"] [vendor/drawio]

Aucun téléchargement : on lit l'archive Electron (format asar) déjà installée.
"""
from __future__ import annotations

import json
import shutil
import struct
import sys
from pathlib import Path

DEFAULT_ASAR = Path("C:/Program Files/draw.io/resources/app.asar")
PREFIX = ("drawio", "src", "main", "webapp")


def extract(asar: Path, dest: Path) -> int:
    with asar.open("rb") as f:
        _, header_size, _, json_len = struct.unpack("<4I", f.read(16))
        header = json.loads(f.read(json_len))
        base = 8 + header_size

        node = header
        for part in PREFIX:
            node = node["files"][part]

        if dest.exists():
            shutil.rmtree(dest)
        count = 0

        def walk(n, rel: Path):
            nonlocal count
            for name, entry in n["files"].items():
                target = rel / name
                if "files" in entry:
                    walk(entry, target)
                    continue
                out = dest / target
                out.parent.mkdir(parents=True, exist_ok=True)
                if entry.get("unpacked"):
                    src = Path(str(asar) + ".unpacked").joinpath(*PREFIX, target)
                    shutil.copyfile(src, out)
                else:
                    f.seek(base + int(entry["offset"]))
                    out.write_bytes(f.read(entry["size"]))
                count += 1

        walk(node, Path())
    return count


if __name__ == "__main__":
    asar = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_ASAR
    dest = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[1] / "vendor" / "drawio"
    n = extract(asar, dest)
    print(f"{n} fichiers extraits dans {dest}")
