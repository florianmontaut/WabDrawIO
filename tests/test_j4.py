"""J4 : révisions et différentiel, connecteurs externes et alias, import de fils — carte DEMO-IO."""
import base64
import json
import threading
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.app.server import serve
from wabdrawio.decisions import set_waiver
from wabdrawio.drawio.core import mxfile, read_models, to_string, write_drawio
from wabdrawio.drawio.reader import index_cells
from wabdrawio.drawio.wires import all_logical_wires, number_wires
from wabdrawio.drc import run_drc
from wabdrawio.exports import export_wiring, wire_rows
from wabdrawio.library import load_library, load_project
from wabdrawio.model import BoardConnector, BoardInstance, Project, Revision, TitleBlock
from wabdrawio.plan import build_plan
from wabdrawio.revisions import archive, diff_plans, new_revision, next_letter, plan_revisions
from wabdrawio.wire_import import import_wires
from wabdrawio.xlsx import read_xlsx, write_xlsx

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


@pytest.fixture
def project():
    base = load_project()
    return Project(
        id="T", categories=base.categories, default_category=base.default_category,
        instances=[BoardInstance(board="DEMO-IO", instance="A"), BoardInstance(board="DEMO-IO", instance="B")],
        connectors=[BoardConnector(ref="J3", type="DSUB9_F", function="RS422 client",
                                   layout={"style": "single", "pin_side": "right"},
                                   pins_text="1 -RX\n2 -TX\n3 +RX\n4 +TX\n9 0V_RS422\n")],
        aliases={"A-P4": "J2"},
        title_block=TitleBlock(drawing_number="X T", revisions=[Revision(rev="A", description="Première émission")]))


def edge(pages, eid, a, b, k=0):
    root = pages[k][1].find("root")
    e = ET.SubElement(root, "mxCell", {"id": eid, "parent": "1", "edge": "1", "source": a, "target": b})
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})


@pytest.fixture
def pages(lib, project):
    pages = []
    build_plan(pages, lib, project)
    return pages


# ---------------------------------------------------------------- connecteurs externes, alias
def test_external_connector_is_drawn_and_checked(pages, lib, project):
    cells = index_cells(pages[0][1])
    assert cells["wab:pin::J3:1"].data["wab_pin"] == "J3/1"
    assert cells["wab:conn::J3"].data.get("wab_external") == "1"
    edge(pages, "w", "wab:pin:A:P5:1", "wab:pin::J3:1")          # -RX -> -RX
    edge(pages, "v", "wab:pin:A:P5:2", "wab:pin::J3:3")          # -TX -> +RX : écart
    number_wires(pages, project)
    issues = run_drc(pages, lib, project)
    assert not [i for i in issues if i.wire == "w"]
    assert [i.code for i in issues if i.wire == "v"] == ["ecart_signal"]
    from wabdrawio.library import with_externals
    rows = wire_rows(pages, with_externals(lib, project), project)
    assert any(r[2] == "A-P5/1" and r[4] == "J3/1" and r[3] == "-RX" and r[5] == "-RX" for r in rows)


def test_alias_shown_in_connector_header(pages):
    head = index_cells(pages[0][1])["wab:table:A:P4"]
    assert "A-P4" in head.value and "J2" in head.value and "#FF0000" in head.value


# ---------------------------------------------------------------- révisions
def test_next_letter_skips_i_and_o():
    assert next_letter([Revision(rev="H")]) == "J" and next_letter([]) == "A"


def test_revision_snapshot_title_block_and_diff(tmp_path, pages, lib, project):
    plan = tmp_path / "plan.drawio"
    write_drawio(plan, pages)
    # première révision du plan : B (A vient du projet), pas de différentiel
    pages, res = new_revision(plan, project, author="ABC")
    assert res.revision.rev == "B" and res.diff is None
    write_drawio(plan, pages)
    archive(plan, res)
    assert res.snapshot.exists() and plan_revisions(read_models(plan))[0].rev == "B"
    # modifications : un fil, une décision
    pages = read_models(plan)
    edge(pages, "w1", "wab:pin:A:P3:A2", "wab:pin:B:P3:A2")
    edge(pages, "w2", "wab:pin:A:P3:A3", "wab:pin:B:P3:B2")
    number_wires(pages, project)
    gap = next(i for i in run_drc(pages, lib, project) if i.code == "ecart_signal")
    set_waiver(pages, gap.fp, "derogation", "essai")
    write_drawio(plan, pages)
    pages, res = new_revision(plan, project, description="")
    assert res.revision.rev == "C" and res.compared_to.name == "plan_B.drawio"
    assert res.diff.count("fil", "ajout") == 2 and res.diff.count("décision", "ajout") == 1
    assert "2 fil(s) ajouté(s)" in res.revision.description          # description automatique
    write_drawio(plan, pages)
    archive(plan, res)
    assert res.diff_file.exists() and read_xlsx(res.diff_file, "Différences")[0][0] == "Type"
    # cartouche : révisions du projet + celles du plan
    from wabdrawio.drawio.folio import apply_folios
    apply_folios(pages, project, 1)
    text = " ".join(c.value for c in index_cells(pages[0][1]).values())
    assert "Première émission" in text and "2 fil(s) ajouté(s)" in text
    with pytest.raises(ValueError):
        new_revision(plan, project, rev="C")


def test_diff_detects_board_pin_and_wire_changes(pages, lib, project):
    old = read_models(to_string(mxfile(pages)))
    edge(old, "w1", "wab:pin:A:P3:A2", "wab:pin:B:P3:A2")
    number_wires(old, project)
    new = read_models(to_string(mxfile(old)))
    # fil raccroché ailleurs, broche renommée, carte ajoutée
    p2 = project.model_copy(update={"instances": project.instances + [BoardInstance(board="DEMO-IO", instance="C")]})
    build_plan(new, lib, p2)
    cells = index_cells(new[0][1])
    cells["w1"].elem.find("mxCell").set("target", "wab:pin:B:P3:A3")
    cells["wab:pin:A:P3:A5"].elem.set("signal_board", "DOUT_X")   # broche renommée dans la bibliothèque
    d = diff_plans(old, new, project)
    kinds = {(c.kind, c.action) for c in d.changes}
    assert ("carte", "ajout") in kinds and ("broche", "modification") in kinds
    mod = next(c for c in d.changes if c.kind == "fil" and c.action == "modification")
    assert "extrémités" in mod.item and "B-P3/A2" in mod.before and "B-P3/A3" in mod.after


# ---------------------------------------------------------------- import de fils
def test_import_wires_same_folio_ribbon_existing_and_errors(pages, lib, project):
    edge(pages, "w0", "wab:pin:A:P1:1", "wab:pin:B:P1:1")
    number_wires(pages, project)
    existing = next(w for w in all_logical_wires(pages)[0]).number
    rows = [
        {"N°": "60", "De": "A-P3/A2", "Vers": "B-P3/A2", "Catégorie": "#16 AWG Signal wire", "Signal retenu": ""},
        {"N°": "201.1", "De": "A-P6/1", "Vers": "B-P6/1", "Catégorie": "1:1 26 pins ribbon cable", "Signal retenu": ""},
        {"N°": "201.2", "De": "A-P6/2", "Vers": "B-P6/2", "Catégorie": "", "Signal retenu": ""},
        {"N°": str(existing), "De": "A-P3/A3", "Vers": "B-P3/A3", "Catégorie": "", "Signal retenu": ""},
        {"N°": "61", "De": "A-P3/A9", "Vers": "B-P3/A3", "Catégorie": "", "Signal retenu": ""},
        {"N°": "62", "De": "A-P5/1", "Vers": "J3/1", "Catégorie": "", "Signal retenu": "-RX"},
    ]
    rep = import_wires(pages, rows, project)
    assert [a.split(" :")[0] for a in rep.added] == ["60", "201", "62"]
    assert rep.skipped == [f"{existing} : déjà dans le plan"] and "A-P3/A9" in rep.errors[0]
    number_wires(pages, project)
    wires = {w.number: w for w in all_logical_wires(pages)[0]}
    assert wires[201].category == "ribbon26" and (wires[201].a, wires[201].b) == ("A-P6/1", "B-P6/1")
    assert wires[62].signal == "-RX"


def test_import_wires_across_folios_uses_offpage_pairs(lib, project):
    from wabdrawio.drawio.board import draw_board_detailed
    from wabdrawio.drawio.layout import new_page, place
    from wabdrawio.drawio.merge import merge_board_into_pages
    pages = []
    place(pages, draw_board_detailed(lib, lib.boards["DEMO-IO"], "A"), "wiring", 1)
    k = new_page(pages, "wiring", 1)
    merge_board_into_pages(pages, draw_board_detailed(lib, lib.boards["DEMO-IO"], "B"), k, (100, 100))
    rep = import_wires(pages, [{"N°": "70", "De": "A-P3/A2", "Vers": "B-P3/A2"}], project)
    assert rep.added and not rep.errors
    (w,), issues = all_logical_wires(pages)
    assert (w.a, w.b, w.number) == ("A-P3/A2", "B-P3/A2", 70) and issues == [] and len(w.halves) == 2


def test_export_then_import_round_trip(tmp_path, pages, lib, project):
    edge(pages, "w1", "wab:pin:A:P3:A2", "wab:pin:B:P3:A2")
    edge(pages, "w2", "wab:pin:A:P1:1", "wab:pin:B:P1:1")
    number_wires(pages, project)
    xlsx = export_wiring(tmp_path / "fils.xlsx", pages, lib, project)
    blank = []
    build_plan(blank, lib, project)
    from wabdrawio.wire_import import import_wires_file
    rep = import_wires_file(blank, str(xlsx), project)
    assert len(rep.added) == 2 and not rep.errors
    before = sorted((w.number, w.a, w.b) for w in all_logical_wires(pages)[0])
    after = sorted((w.number, w.a, w.b) for w in all_logical_wires(blank)[0])
    assert before == after


# ---------------------------------------------------------------- API
def test_api_revision_diff_and_import(tmp_path):
    httpd, url = serve(tmp_path / "plan.drawio", port=0, roots=["library"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(url + path.lstrip("/"), headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        return json.loads(urllib.request.urlopen(req).read())
    try:
        r = call("/api/insert", {"board": "DEMO-IO", "view": "detailed"})
        r = call("/api/insert", {"board": "DEMO-IO", "view": "detailed", "instance": "DEMO2", "xml": r["xml"]})
        r = call("/api/revision", {"xml": r["xml"], "description": "Première émission"})
        assert r["revision"]["rev"] == "A" and Path(r["snapshot"]).exists()
        x = write_xlsx(tmp_path / "f.xlsx", [("Fils", [["N°", "De", "Vers"], [55, "DEMO-P3/A2", "DEMO2-P3/A2"]])])
        r = call("/api/import-wires", {"xml": r["xml"], "filename": "f.xlsx",
                                       "content": base64.b64encode(x.read_bytes()).decode()})
        assert r["added"] == ["55 : DEMO-P3/A2 - DEMO2-P3/A2"] and r["import_errors"] == []
        d = call("/api/diff-prev", {"xml": r["xml"]})
        assert d["summary"] == "1 fil(s) ajouté(s)" and d["against"] == "plan_A.drawio"
        r = call("/api/revision", {"xml": r["xml"]})
        assert r["revision"]["rev"] == "B" and r["summary"] == "1 fil(s) ajouté(s)" and r["diff_file"]
    finally:
        httpd.shutdown()


def test_ribbon_tolerates_unmatched_nc_pins_only(pages, lib, project):
    """HE10 10 pts (broches 9-10 NC) vers 6 pts : seules les broches 7-8 (signal) posent problème."""
    root = pages[0][1].find("root")
    e = ET.SubElement(root, "mxCell", {"id": "r", "parent": "1", "edge": "1", "style": "strokeColor=#0000FF;",
                                       "source": "wab:pin:A:P1:1", "target": "wab:pin:B:P2:1"})
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
    number_wires(pages, project)
    (i,) = [i for i in run_drc(pages, lib, project) if i.wire == "r" and i.code == "nappe_incompatible"]
    assert i.pins == ["A-P1/7", "A-P1/8"]
