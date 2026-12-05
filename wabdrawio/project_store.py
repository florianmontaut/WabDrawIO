"""Le projet porté par le plan : un seul fichier .drawio à transmettre (jalon J6).

Le cartouche, les catégories de fils, les emplacements, les borniers, les
connecteurs externes… sont enregistrés dans une cellule invisible du plan
(`wab:project`), comme les révisions et les décisions DRC. Les cartes posées
sont relues dans le dessin (le dessin fait foi).

Ordre de lecture du projet d'un plan :
  1. un projet YAML explicitement donné (usage historique, automatisation) ;
  2. le projet enregistré dans le plan ;
  3. le projet par défaut (catégories de fils seules).

« Nouveau » crée un plan à partir d'un gabarit : un projet YAML de la
bibliothèque (`<bibliothèque>/projects/*.yaml`), sans obligation d'écrire du YAML.
"""
from __future__ import annotations

import datetime as dt
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from .drawio.core import graph_model, mxfile, read_models, to_string
from .library import DEFAULT_PROJECT, LibraryError, load_project
from .model import Project, TitleBlock

PROJECT_ID = "wab:project"


def _cell(pages: list) -> Optional[ET.Element]:
    for _, model in pages:
        for e in model.find("root"):
            if e.get("id") == PROJECT_ID:
                return e
    return None


def embedded_project(pages: list) -> Optional[Project]:
    """Projet enregistré dans le plan, ou None (absent ou illisible)."""
    e = _cell(pages)
    if e is None:
        return None
    try:
        return Project(**json.loads(e.get("wab_project") or "{}"))
    except (ValueError, TypeError):
        return None


def store_project(pages: list, project: Project) -> None:
    """Enregistre le projet dans le plan (pages modifiées en place)."""
    # valeurs complètes : une broche sans nom garde sa nature « signal » à la relecture
    data = project.model_dump(mode="json", exclude={"plan"})
    data["id"] = project.id
    text = json.dumps(data, ensure_ascii=False)
    e = _cell(pages)
    if e is not None:
        e.set("wab_project", text)
        return
    root = pages[0][1].find("root")
    obj = ET.SubElement(root, "object", {"label": "", "wab_type": "project", "id": PROJECT_ID,
                                         "wab_project": text})
    c = ET.SubElement(obj, "mxCell", {"parent": "1", "vertex": "1",
                                      "style": "text;opacity=0;movable=0;resizable=0;deletable=0;editable=0;"
                                               "connectable=0;selectable=0;"})
    ET.SubElement(c, "mxGeometry", {"width": "1", "height": "1", "as": "geometry"})


def project_for(plan: Optional[Path], yaml: Optional[Path] = None) -> Project:
    """Projet d'un plan : YAML donné, sinon celui du plan, sinon le projet par défaut."""
    if yaml:
        return load_project(yaml)
    if plan is not None and Path(plan).exists():
        try:
            found = embedded_project(read_models(plan))
        except (ET.ParseError, ValueError, OSError):
            found = None
        if found is not None:
            return found
    return load_project()


# --------------------------------------------------------------------------
# Gabarits et nouveau plan
# --------------------------------------------------------------------------
@dataclass
class Template:
    name: str            # « exemple_hvac »
    title: str           # libellé affiché
    path: Path


def templates(roots: Iterable[Path]) -> list[Template]:
    """Projets YAML de chaque bibliothèque (`projects/*.yaml`), proposés comme gabarits."""
    out, seen = [], set()
    for root in roots:
        for f in sorted((Path(root) / "projects").glob("*.yaml")):
            if f.stem in seen:
                continue
            try:
                pr = load_project(f)
            except LibraryError:
                continue
            seen.add(f.stem)
            label = "Vierge (catégories de fils par défaut)" if f.resolve() == DEFAULT_PROJECT.resolve() \
                else (pr.title or f.stem)
            out.append(Template(f.stem, label, f))
    out.sort(key=lambda t: (t.path.resolve() != DEFAULT_PROJECT.resolve(), t.title.lower()))
    return out


def new_project(template: Optional[Path], number: str, title: str, subtitle: str = "",
                drawn: str = "", company: Optional[list[str]] = None) -> Project:
    """Projet d'un nouveau plan : le gabarit (catégories, emplacements, cartes d'exemple…)
    avec le numéro, le titre et un cartouche neufs (révision A)."""
    base = load_project(template) if template else load_project()
    today = dt.date.today().isoformat()
    tb = TitleBlock(drawing_number=number, title=title, subtitle=subtitle, drawn=drawn, date=today,
                    company=company if company is not None else list(base.title_block.company),
                    logo=base.title_block.logo)
    tb.revisions = [type(r)(rev="A", date=today, description="Première émission", author=drawn)
                    for r in base.title_block.revisions[:1]] or []
    return base.model_copy(update={"id": number or base.id, "title": title or base.title, "plan": None,
                                   "title_block": tb, "synoptic_title_block": None})


def create_plan(path: Path, project: Project, lib) -> Path:
    """Écrit un nouveau plan : folios de câblage et de synoptique, cartouches, projet enregistré.
    Les cartes du gabarit (le cas échéant) sont posées."""
    from .drawio.layout import new_page, pages_of_kind
    from .plan import build_plan, finish
    path = Path(path)
    if path.exists():
        raise FileExistsError(f"{path} existe déjà")
    pages = []
    rep = build_plan(pages, lib, project)
    for kind in ("wiring", "synoptic"):      # un folio de chaque document, même vide
        if not pages_of_kind(pages, kind):
            new_page(pages, kind, rep.scale, rep.fmt)
    finish(pages, project, rep.scale, rep.fmt, lib)
    # les cartes posées vivent désormais dans le dessin (le dessin fait foi)
    store_project(pages, project.model_copy(update={"instances": []}))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_string(mxfile(pages)), encoding="utf-8")
    return path


def update_title_block(pages: list, project: Project, **fields) -> Project:
    """Modifie le cartouche du projet enregistré dans le plan (Propriétés du projet)."""
    tb = project.title_block.model_copy(update={k: v for k, v in fields.items() if v is not None})
    updated = project.model_copy(update={"title_block": tb,
                                         "title": fields.get("title") or project.title,
                                         "id": fields.get("drawing_number") or project.id})
    store_project(pages, updated)
    return updated
