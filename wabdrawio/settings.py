"""Réglages d'affichage propres à un plan, mémorisés à côté de lui (`<plan>.wab.json`).

Ils complètent ceux du projet (`display` du YAML) : l'utilisateur règle la
taille des connecteurs ou le format depuis l'application sans toucher au YAML.
"""
from __future__ import annotations

import json
from pathlib import Path

from .model import DisplaySettings, Project

KEYS = ("format", "connector_scale", "min_font_pt", "route_clearance", "formats")


def settings_path(plan: str | Path) -> Path:
    plan = Path(plan)
    return plan.with_name(plan.name + ".wab.json") if plan.suffix != ".json" else plan


def load_plan_settings(plan: str | Path) -> dict:
    p = settings_path(plan)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return {k: v for k, v in data.items() if k in KEYS}


def save_plan_settings(plan: str | Path, **values) -> dict:
    current = load_plan_settings(plan)
    current.update({k: v for k, v in values.items() if k in KEYS})
    current = {k: v for k, v in current.items() if v is not None}
    settings_path(plan).write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return current


def effective_display(project: Project, plan: str | Path | None) -> DisplaySettings:
    """Réglages du projet, surchargés par ceux du plan."""
    overrides = load_plan_settings(plan) if plan else {}
    return DisplaySettings(**{**project.display.model_dump(), **overrides})


def clear_plan_setting(plan: str | Path, key: str) -> dict:
    current = load_plan_settings(plan)
    current.pop(key, None)
    settings_path(plan).write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return current
