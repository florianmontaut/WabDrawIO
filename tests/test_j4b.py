"""J4 (retours du pilote) : connecteurs déplaçables, changement de taille sans perte
des positions, différentiel du dessin et choix des versions comparées — carte DEMO-IO."""
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.drawio.core import read_models, write_drawio
from wabdrawio.drawio.reader import index_cells
from wabdrawio.library import load_library, load_project
from wabdrawio.model import BoardConnector, BoardInstance, Project
from wabdrawio.plan import build_plan
from wabdrawio.revisions import diff_plans, list_snapshots, resolve_version, snapshot_path

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


def proj(k=1.0):
    base = load_project()
    return Project(
        id="T", categories=base.categories, default_category=base.default_category,
        instances=[BoardInstance(board="DEMO-IO", instance="A")],
        connectors=[BoardConnector(ref="J3", type="DSUB9_F", pins_text="1 -RX\n2 -TX\n")],
        display=base.display.model_copy(update={"connector_scale": k}))


def geom(pages, cid):
    for _, m in pages:
        c = index_cells(m).get(cid)
        if c is not None:
            g = (c.elem if c.elem.tag == "mxCell" else c.elem.find("mxCell")).find("mxGeometry")
            return c, g
    raise KeyError(cid)


def move(pages, cid, x, y):
    _, g = geom(pages, cid)
    g.set("x", str(x)), g.set("y", str(y))


def test_connector_is_one_movable_block(lib):
    pages = []
    build_plan(pages, lib, proj())
    c, _ = geom(pages, "wab:conn:A:P3")
    assert c.data["wab_type"] == "connector" and "swimlane" in c.style and "movable=0" not in c.style
    assert c.parent == "wab:board:A" if "wab:board:A" in index_cells(pages[0][1]) else c.parent != "1"
    pin, _ = geom(pages, "wab:pin:A:P3:A2")
    assert pin.parent == "wab:conn:A:P3" and "movable=0" in pin.style
    ext, _ = geom(pages, "wab:conn::J3")
    assert ext.parent == "1" and "movable=0" not in ext.style      # connecteur externe : placement libre


def test_size_change_keeps_positions_from_board_corner(lib):
    pages = []
    build_plan(pages, lib, proj(1.0))
    board = geom(pages, "wab:conn:A:P3")[0].parent
    move(pages, "wab:conn:A:P3", 200, 120)
    move(pages, "wab:conn::J3", 1500, 300)
    _, fg = geom(pages, board)
    frame_xy = (fg.get("x"), fg.get("y"))
    build_plan(pages, lib, proj(0.5))                   # « Appliquer » : pas de réorganisation
    _, g = geom(pages, "wab:conn:A:P3")
    assert (float(g.get("x")), float(g.get("y"))) == (100, 60)     # homothétie depuis le coin de la carte
    _, fg = geom(pages, board)
    assert (fg.get("x"), fg.get("y")) == frame_xy
    _, eg = geom(pages, "wab:conn::J3")
    assert (float(eg.get("x")), float(eg.get("y"))) == (1500, 300)  # coin haut-gauche gardé
    c, _ = geom(pages, "wab:conn:A:P3")
    assert c.data["connector_scale"] == "0.5"
    build_plan(pages, lib, proj(1.0))                   # retour à 100 % : position initiale
    _, g = geom(pages, "wab:conn:A:P3")
    assert (float(g.get("x")), float(g.get("y"))) == (200, 120)


def test_diff_reports_drawing_changes(lib):
    pages = []
    build_plan(pages, lib, proj())
    old = [(n, ET.fromstring(ET.tostring(m))) for n, m in pages]
    move(pages, "wab:conn:A:P3", 300, 200)
    root = pages[0][1].find("root")
    t = ET.SubElement(root, "mxCell", {"id": "txt1", "value": "Note atelier", "style": "text;html=1;",
                                       "parent": "1", "vertex": "1"})
    ET.SubElement(t, "mxGeometry", {"x": "10", "y": "10", "width": "80", "height": "20", "as": "geometry"})
    d = diff_plans(old, pages, proj())
    kinds = {(c.kind, c.action) for c in d.changes}
    assert ("placement", "modification") in kinds and ("forme", "ajout") in kinds
    assert any(c.item.startswith("connecteur A-P3") for c in d.changes)
    assert "déplacé" in d.summary() and "forme(s)" in d.summary()


def test_choose_versions_to_compare(lib, tmp_path):
    plan = tmp_path / "p.drawio"
    pages = []
    build_plan(pages, lib, proj())
    write_drawio(plan, pages)
    snapshot_path(plan, "A").parent.mkdir()
    shutil.copyfile(plan, snapshot_path(plan, "A"))
    move(pages, "wab:conn:A:P3", 300, 200)
    write_drawio(plan, pages)
    shutil.copyfile(plan, snapshot_path(plan, "B"))
    assert [s["id"] for s in list_snapshots(plan)] == ["A", "B"]
    a, _ = resolve_version(plan, "A")
    b, label = resolve_version(plan, "current")
    assert b == plan and label == "plan actuel"
    assert diff_plans(read_models(a), read_models(b), proj()).changes
    assert not diff_plans(read_models(snapshot_path(plan, "B")), read_models(b), proj()).changes
    with pytest.raises(FileNotFoundError):
        resolve_version(plan, "../../x")


def test_overlap_after_size_change_is_reported(lib):
    pages = []
    build_plan(pages, lib, proj(0.5))
    board = geom(pages, "wab:conn:A:P3")[0].parent
    _, fg = geom(pages, board)
    move(pages, "wab:conn::J3", float(fg.get("x")) + 10, float(fg.get("y")) + 10)
    rep = build_plan(pages, lib, proj(1.0))
    assert any("chevauchement" in w and "Réorganiser" in w for w in rep.warnings)
    rep = build_plan(pages, lib, proj(1.0), relayout=True)
    assert not any("chevauchement" in w for w in rep.warnings)
