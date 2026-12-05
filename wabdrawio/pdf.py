"""Export PDF des folios via draw.io desktop en ligne de commande (EF-14).

Le calque DRC (surlignages rouges) n'est pas imprimé : on exporte une copie
temporaire du plan sans ce calque. Des folios dessinés à l'échelle s > 1 sont
ramenés au format A3 (draw.io : 1654 px de large = 420 mm).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from .drawio.core import mxfile, read_models, to_string
from .drawio.folio import A3_W, document_of, folio_scale_of
from .drc import DRC_LAYER

CANDIDATES = [
    Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "draw.io" / "draw.io.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "draw.io" / "draw.io.exe",
    Path("/Applications/draw.io.app/Contents/MacOS/draw.io"),
    Path("/usr/bin/drawio"),
]


def find_drawio(explicit: Optional[str] = None) -> Path:
    for c in [explicit, os.environ.get("WAB_DRAWIO"), shutil.which("draw.io"), shutil.which("drawio")]:
        if c and Path(c).is_file():
            return Path(c)
    for c in CANDIDATES:
        if c.is_file():
            return c
    raise FileNotFoundError("draw.io desktop introuvable : installer draw.io ou définir WAB_DRAWIO")


def strip_drc(pages: list) -> list:
    for _, model in pages:
        root = model.find("root")
        for child in list(root):
            cell = child if child.tag == "mxCell" else child.find("mxCell")
            if child.get("id") == DRC_LAYER or (cell is not None and cell.get("parent") == DRC_LAYER):
                root.remove(child)
    return pages


def export_pdf(plan: str | Path, out: str | Path, drawio: Optional[str] = None, timeout: int = 300,
               document: Optional[str] = None) -> Path:
    """document : None (tous les folios), « wiring » ou « synoptic »."""
    plan, out = Path(plan), Path(out)
    exe = find_drawio(drawio)
    pages = strip_drc(read_models(plan))
    if document:
        pages = [p for p in pages if document_of(p[0]) == document]
        if not pages:
            raise ValueError(f"aucun folio de type {document} dans {plan}")
    scale = folio_scale_of(pages[0][1]) if pages else 1.0
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / (plan.stem + ".drawio")
        src.write_text(to_string(mxfile(pages)), encoding="utf-8")
        args = [str(exe), "-x", "-f", "pdf", "-a", "-o", str(out.resolve()), str(src)]
        if abs(scale - 1) > 1e-6:
            args[1:1] = ["--width", str(A3_W)]
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0 or not out.exists():
            raise RuntimeError(f"export PDF draw.io en échec ({res.returncode}) : {res.stderr.strip() or res.stdout.strip()}")
    return out
