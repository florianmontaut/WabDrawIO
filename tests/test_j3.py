"""J3 : folios A3, cartouche, placement, bornes, renvois de folio, PDF — carte fictive DEMO-IO."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.drawio.board import draw_board_detailed
from wabdrawio.drawio.core import graph_model, mxfile, read_models, to_string, write_drawio
from wabdrawio.drawio.folio import FOLIO_LAYER, FolioGeometry, apply_folios, needed_scale
from wabdrawio.drawio.layout import locate, occupied, place
from wabdrawio.drawio.reader import index_cells
from wabdrawio.drawio.terminals import OFFPAGE_STYLE
from wabdrawio.drawio.wires import all_logical_wires, number_wires
from wabdrawio.drc import run_drc
from wabdrawio.library import load_library, load_project
from wabdrawio.model import BoardInstance, Project, Terminal, TitleBlock
from wabdrawio.plan import build_plan

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


@pytest.fixture
def project():
    base = load_project()
    return Project(id="T", title="Test", categories=base.categories, default_category=base.default_category,
                   instances=[BoardInstance(board="DEMO-IO", instance="DEMO"),
                              BoardInstance(board="DEMO-IO", instance="DEMO2")],
                   terminals=[Terminal(id="X1", label="+HV", page="both")],
                   title_block=TitleBlock(drawing_number="X T-001", title="Plan test"),
                   synoptic_title_block=TitleBlock(drawing_number="Y T-002", title="Synoptique test"),
                   folio_scale=1)


def texts(model) -> str:
    return " ".join(c.value for c in index_cells(model).values())


# ---------------------------------------------------------------- géométrie
def test_folio_geometry_and_zones():
    g = FolioGeometry(1)
    assert g.page == (1654, 1169)
    i = g.inner
    assert g.zone(i.x + 1, i.y + 1) == "A1"
    assert g.zone(i.right - 1, i.bottom - 1) == "H16"
    assert g.work.bottom < g.title_block.y and g.work.right <= i.right
    g2 = FolioGeometry(2)
    assert g2.page == (3308, 2338) and g2.zone(2 * (i.x + 1), 2 * (i.y + 1)) == "A1"


def test_needed_scale_rounds_to_quarter():
    w = FolioGeometry(1).work
    assert needed_scale([(w.w * 0.5, 10)]) == 1
    assert needed_scale([(w.w * 1.6, 10)]) == 1.75


def test_folios_are_idempotent_and_numbered_per_document(project):
    pages = [("Câblage 1", graph_model([])), ("Câblage 2", graph_model([])), ("Synoptique 1", graph_model([]))]
    apply_folios(pages, project, 1)
    apply_folios(pages, project, 1)  # deux passages : pas de doublon
    for name, model in pages:
        cells = index_cells(model)
        assert sum(1 for c in cells if c == FOLIO_LAYER) == 1
        layers = [c.get("id") for c in model.find("root") if c.get("parent") == "0"]
        assert layers[0] == "1" and FOLIO_LAYER in layers   # le calque de dessin reste le premier
    assert "2 / 2" in texts(pages[1][1]) and "X T-001" in texts(pages[1][1])
    assert "1 / 1" in texts(pages[2][1]) and "Y T-002" in texts(pages[2][1])


# ---------------------------------------------------------------- placement
def test_place_packs_then_adds_folio(lib):
    demo = lib.boards["DEMO-IO"]
    pages = []
    placed = [place(pages, draw_board_detailed(lib, demo, f"D{k}"), "wiring", 1) for k in range(6)]
    assert placed[0].page == "Câblage 1"
    assert any(p.page == "Câblage 2" for p in placed)       # la page 1 est pleine
    rects = occupied(pages[0][1])
    for a in range(len(rects)):
        for b in range(a + 1, len(rects)):
            assert not rects[a].overlaps(rects[b])
    work = FolioGeometry(1).work
    assert all(work.x <= r.x and r.right <= work.right and r.bottom <= work.bottom for r in rects)


def test_regeneration_keeps_board_moved_to_another_folio(tmp_path, lib, project):
    path = tmp_path / "plan.drawio"
    pages = []
    build_plan(pages, lib, project)
    write_drawio(path, pages)
    # le dessinateur déplace DEMO2 sur un nouveau folio « Câblage 9 »
    pages = read_models(path)
    k = locate(pages, "wab:board:DEMO2")
    root = pages[k][1].find("root")
    cells = index_cells(pages[k][1])
    subtree = {"wab:board:DEMO2"}
    grew = True
    while grew:  # la carte et tous ses descendants
        grew = False
        for cid, c in cells.items():
            if c.parent in subtree and cid not in subtree:
                subtree.add(cid)
                grew = True
    model9 = graph_model([])
    for cid in subtree:
        root.remove(cells[cid].elem)
        model9.find("root").append(cells[cid].elem)
    pages.append(("Câblage 9", model9))
    write_drawio(path, pages)
    # régénération : DEMO2 reste sur « Câblage 9 », pas de doublon
    pages = read_models(path)
    rep = build_plan(pages, lib, project)
    assert [pl.page for lab, pl in rep.placed if lab.startswith("DEMO2 ") and "synoptique" not in lab] == ["Câblage 9"]
    assert sum(1 for _, m in pages for e in m.find("root") if e.get("id") == "wab:board:DEMO2") == 1


# ---------------------------------------------------------------- bornes et renvois
def _edge(root, eid, src, tgt, value=""):
    e = ET.SubElement(root, "mxCell", {"id": eid, "value": value, "parent": "1", "edge": "1",
                                       "source": src, "target": tgt, "style": "endArrow=none;"})
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})


def _offpage(root, oid, key, x=10, y=10):
    obj = ET.SubElement(root, "object", {"label": key, "wab_type": "offpage", "id": oid})
    c = ET.SubElement(obj, "mxCell", {"style": OFFPAGE_STYLE, "parent": "1", "vertex": "1"})
    ET.SubElement(c, "mxGeometry", {"x": str(x), "y": str(y), "width": "30", "height": "30", "as": "geometry"})


@pytest.fixture
def two_folios(lib, project):
    """DEMO sur le folio 1, DEMO2 déplacé sur le folio 2, borne X1 sur le folio 1."""
    pages = []
    demo = lib.boards["DEMO-IO"]
    place(pages, draw_board_detailed(lib, demo, "DEMO"), "wiring", 1)
    from wabdrawio.drawio.layout import new_page
    from wabdrawio.drawio.merge import merge_board_into_pages
    from wabdrawio.drawio.terminals import draw_terminal
    k = new_page(pages, "wiring", 1)
    merge_board_into_pages(pages, draw_board_detailed(lib, demo, "DEMO2"), k, (100, 100))
    place(pages, draw_terminal(project.terminals[0]), "wiring", 1)
    apply_folios(pages, project, 1)
    return pages


def test_terminal_is_a_valid_wire_end(two_folios, lib, project):
    pages = two_folios
    _edge(pages[0][1].find("root"), "wt", "wab:pin:DEMO:P4:2", "wab:termpt:X1")
    (w,), _ = all_logical_wires(pages)
    assert (w.a, w.b) == ("DEMO-P4/2", "X1")
    codes = {i.code for i in run_drc(pages, lib, project) if i.wire == "wt"}
    assert "fil_non_accroche" not in codes and "broche_inconnue" not in codes
    assert "ecart_signal" in codes                       # +V_CAN ≠ +HV


def test_offpage_halves_are_paired_and_labelled(two_folios, lib, project):
    pages = two_folios
    r1, r2 = pages[0][1].find("root"), pages[1][1].find("root")
    _offpage(r1, "o1", "R1"); _offpage(r2, "o2", "R1")
    _edge(r1, "h1", "wab:pin:DEMO:P3:A2", "o1")
    _edge(r2, "h2", "o2", "wab:pin:DEMO2:P3:A2")
    ws, issues = all_logical_wires(pages)
    assert issues == [] and len(ws) == 1
    w = ws[0]
    assert (w.a, w.b) == ("DEMO-P3/A2", "DEMO2-P3/A2") and w.page == "Câblage 1 / Câblage 2"
    number_wires(pages, project)
    c1, c2 = index_cells(pages[0][1]), index_cells(pages[1][1])
    assert c1["h1"].data["wab_wire"] == c2["h2"].data["wab_wire"]
    n = c1["h1"].data["wab_wire"]
    assert re.fullmatch(rf"{n} - DEMO2-P3/A2 \(f2/[A-H]\d+\)", c1["h1:a"].value)   # près de la broche
    assert re.fullmatch(rf"{n} → f2/[A-H]\d+", c1["h1:b"].value)                  # près du renvoi
    assert re.fullmatch(rf"{n} → f1/[A-H]\d+", c2["h2:a"].value)
    assert not [i for i in run_drc(pages, lib, project) if i.code.startswith("renvoi")]


def test_orphan_offpage_is_reported(two_folios, lib, project):
    pages = two_folios
    r1 = pages[0][1].find("root")
    _offpage(r1, "o1", "R9")
    _edge(r1, "h1", "wab:pin:DEMO:P3:A2", "o1")
    assert "renvoi_orphelin" in {i.code for i in run_drc(pages, lib, project)}


def test_synoptic_edges_are_not_wires(lib, project):
    pages = []
    build_plan(pages, lib, project)
    syn = next(m for n, m in pages if n.startswith("Synoptique"))
    _edge(syn.find("root"), "flow", "wab:port:DEMO:P1", "wab:synterm:X1")  # flux de synoptique
    ws, _ = all_logical_wires(pages)
    assert ws == []
    assert not [i for i in run_drc(pages, lib, project) if i.wire == "flow"]


# ---------------------------------------------------------------- PDF
def test_pdf_export_is_a3(tmp_path, lib, project):
    pdf = pytest.importorskip("wabdrawio.pdf")
    try:
        pdf.find_drawio()
    except FileNotFoundError:
        pytest.skip("draw.io desktop absent")
    pages = []
    project.folio_scale = 1.5
    build_plan(pages, lib, project)
    plan = tmp_path / "plan.drawio"
    write_drawio(plan, pages)
    out = pdf.export_pdf(plan, tmp_path / "plan_cablage.pdf", document="wiring")
    data = out.read_bytes()
    boxes = re.findall(rb"/MediaBox\s*\[\s*0 0 ([\d.]+) ([\d.]+)", data)
    n_wiring = sum(1 for n, _ in pages if n.startswith("Câblage"))
    assert len(re.findall(rb"/Type\s*/Page[^s]", data)) == n_wiring
    w, h = map(float, boxes[0])
    assert abs(w - 1190.55) < 2 and abs(h - 841.89) < 2   # A3 paysage en points


def test_cell_dropped_on_generated_layer_is_never_deleted(lib, project):
    """Une broche arrachée à son connecteur et tombée sur le calque DRC n'est pas effacée
    par le DRC ; la régénération la remplace sans doublon."""
    from collections import Counter
    from wabdrawio.drc import DRC_LAYER, write_drc_layer, Issue
    pages = []
    build_plan(pages, lib, project)
    model = pages[0][1]
    write_drc_layer(pages, [Issue("E", "x", "x", pins=["DEMO-P3/A2"])])
    cells = index_cells(model)
    table = cells["wab:pin:DEMO:P3:A2"]
    (table.elem if table.elem.tag == "mxCell" else table.elem.find("mxCell")).set("parent", DRC_LAYER)
    write_drc_layer(pages, [])                                  # régénération du calque DRC
    cells = index_cells(model)
    assert "wab:pin:DEMO:P3:A2" in cells and cells["wab:pin:DEMO:P3:A2"].parent == "1"
    build_plan(pages, lib, project, relayout=True)
    for _, m in pages:
        ids = Counter(e.get("id") for e in m.find("root"))
        assert not [i for i, n in ids.items() if n > 1]
    assert index_cells(pages[0][1])["wab:pin:DEMO:P3:A2"].parent == "wab:conn:DEMO:P3"
