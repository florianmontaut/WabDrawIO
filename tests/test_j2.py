"""J2 : numérotation, DRC, liste des fils, import — carte fictive DEMO-IO uniquement."""
from pathlib import Path

import pytest

from wabdrawio.drawio.board import draw_board_detailed
from wabdrawio.drawio.core import Cell, Geometry, graph_model, read_models, write_drawio
from wabdrawio.drawio.reader import index_cells
from wabdrawio.drawio.wires import number_wires, plan_wires, set_wire_signal
from wabdrawio.drc import DRC_LAYER, run_drc, write_drc_layer
from wabdrawio.exports import export_wiring, wire_rows
from wabdrawio.importers import diff_board, extract_pins, merge_into_board_yaml, read_table
from wabdrawio.library import load_library, load_project
from wabdrawio.model import Project
from wabdrawio.xlsx import read_xlsx, write_xlsx

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


@pytest.fixture(scope="module")
def project():
    return load_project()


def _edge(eid, a, b, color=None):
    style = "edgeStyle=orthogonalEdgeStyle;endArrow=none;" + (f"strokeColor={color};" if color else "")
    return Cell(id=eid, parent="1", style=style, vertex=False, source=a, target=b, geometry=Geometry(relative=True))


def _plan(tmp_path, lib, edges):
    demo = lib.boards["DEMO-IO"]
    d1 = draw_board_detailed(lib, demo, "DEMO", 0, 0)
    d2 = draw_board_detailed(lib, demo, "DEMO2", 900, 0)
    path = tmp_path / "plan.drawio"
    write_drawio(path, [("Câblage", graph_model(d1.cells + d2.cells + edges))])
    return path


P = "wab:pin:{}:{}:{}".format


@pytest.fixture
def plan(tmp_path, lib):
    return _plan(tmp_path, lib, [
        _edge("w_ok", P("DEMO", "P3", "A2"), P("DEMO2", "P3", "A2")),        # DIN_0 = DIN_0
        _edge("w_gap", P("DEMO", "P3", "A3"), P("DEMO2", "P3", "B2")),       # DIN_1 ≠ DIN_2
        _edge("w_nc", P("DEMO", "P1", "9"), P("DEMO2", "P1", "9")),          # NC
        _edge("w_open", P("DEMO", "P4", "4"), None),                          # non accroché
        _edge("w_rib", P("DEMO", "P1", "1"), P("DEMO2", "P1", "1"), "#0000FF"),  # nappe 26 pts 1:1
        _edge("w_rib_bad", P("DEMO", "P6", "1"), P("DEMO2", "P2", "1"), "#0000FF"),  # 6 br. vs 6 br. mais noms ≠
    ])


def codes(issues):
    return sorted((i.code, i.wire) for i in issues)


def test_default_project_categories(project):
    assert project.category("signal").numbers == (50, 199)
    assert project.category_for_number(201).kind == "ribbon_1to1"


def test_overlapping_ranges_rejected():
    with pytest.raises(ValueError):
        Project(id="x", default_category="a", categories=[
            {"id": "a", "label": "a", "numbers": [1, 10]}, {"id": "b", "label": "b", "numbers": [10, 20]}])


def test_numbering_assigns_ranges_and_labels(plan, lib, project):
    pages = read_models(plan)
    rep = number_wires(pages, project)
    assert len(rep.numbered) == 6
    wires = {w.id: w for w in plan_wires("Câblage", index_cells(pages[0][1]))}
    assert wires["w_rib"].number in (200, 201) and wires["w_rib"].category == "ribbon26"
    assert 50 <= wires["w_ok"].number <= 199 and wires["w_ok"].category == "signal"
    cells = index_cells(pages[0][1])
    n = wires["w_ok"].number
    assert cells["w_ok:a"].value == f"{n} - DEMO2-P3/A2"
    assert cells["w_ok:b"].value == f"{n} - DEMO-P3/A2"
    assert cells["w_rib:a"].value.endswith(" - DEMO2-P1")       # renvoi au connecteur pour une nappe
    assert "strokeColor=#009900" in cells["w_ok"].style          # style de catégorie appliqué
    # renuméroter ne change rien
    again = number_wires(pages, project)
    assert again.numbered == []


def test_drc_rules(plan, lib, project):
    pages = read_models(plan)
    number_wires(pages, project)
    got = codes(i for i in run_drc(pages, lib, project) if i.code != "bibliotheque")
    assert ("ecart_signal", "w_gap") in got
    assert ("broche_nc", "w_nc") in got
    assert ("fil_non_accroche", "w_open") in got
    assert ("ecart_signal", "w_rib_bad") in got      # nappe : noms différents conducteur par conducteur
    assert not any(w == "w_ok" for _, w in got)
    assert not any(w == "w_rib" for _, w in got)     # même connecteur des deux côtés : aucun écart
    assert ("broche_multiple", "w_rib") not in got


def test_signal_choice_resolves_gap(plan, lib, project):
    pages = read_models(plan)
    number_wires(pages, project)
    assert set_wire_signal(pages, "w_gap", "DIN_1")
    assert ("ecart_signal", "w_gap") not in codes(run_drc(pages, lib, project))


def test_duplicate_and_out_of_range_numbers(tmp_path, lib, project):
    path = _plan(tmp_path, lib, [_edge("x1", P("DEMO", "P3", "A2"), P("DEMO2", "P3", "A2")),
                                 _edge("x2", P("DEMO", "P3", "A3"), P("DEMO2", "P3", "A3"))])
    pages = read_models(path)
    cells = index_cells(pages[0][1])
    for cid in ("x1", "x2"):
        cells[cid].elem.set("value", "5")                # numéro saisi à la main, catégorie signal
    got = codes(run_drc(pages, lib, project))
    assert ("numero_double", "x1") in got
    assert ("numero_hors_plage", "x1") not in got        # 5 = catégorie « power » déduite du numéro


def test_drc_layer_marks_pins(plan, lib, project):
    pages = read_models(plan)
    issues = run_drc(pages, lib, project)
    n = write_drc_layer(pages, issues)
    cells = index_cells(pages[0][1])
    assert n > 0 and DRC_LAYER in cells
    mark = cells["wab:drc:DEMO-P3/A3"]
    assert mark.parent == DRC_LAYER and "≠" in mark.data["tooltip"]
    # repasser le DRC remplace le calque sans doublon
    write_drc_layer(pages, issues)
    assert sum(1 for c in index_cells(pages[0][1]) if c == DRC_LAYER) == 1
    # le calque DRC n'est jamais lu comme un fil
    assert all(not w.id.startswith("wab:drc") for w in plan_wires("p", index_cells(pages[0][1])))


def test_wire_list_export(tmp_path, plan, lib, project):
    pages = read_models(plan)
    number_wires(pages, project)
    rows = wire_rows(pages, lib, project)
    rib = [r for r in rows if str(r[0]).startswith(("200.", "201."))]
    assert len(rib) == 10 + 6                            # deux nappes détaillées conducteur par conducteur
    out = export_wiring(tmp_path / "fils.xlsx", pages, lib, project)
    back = read_xlsx(out, "Fils")
    assert back[0][:3] == ["N°", "Catégorie", "De"] and len(back) == len(rows) + 1
    assert read_xlsx(out, "Connecteurs")[0][0] == "Repère"


def test_xlsx_roundtrip(tmp_path):
    p = write_xlsx(tmp_path / "t.xlsx", [("A", [["x", "y"], [1, "é & <b>"]]), ("B", [["z"]])])
    assert read_xlsx(p, "A") == [["x", "y"], ["1", "é & <b>"]]
    assert read_xlsx(p, "B") == [["z"]]


def test_import_csv_and_diff(tmp_path, lib):
    csv_path = tmp_path / "export_cao.csv"
    csv_path.write_text("RefDes;Pin;Net\nP4;1;SHIELD\nP4;2;+V_CAN\nP4;4;CAN_HIGH\nP4;6;SPARE\nR12;1;X\nP4;2;dup\n",
                        encoding="utf-8")
    res = extract_pins(read_table(csv_path), "RefDes", "Pin", "Net", r"^P\d+$")
    assert res.pins["P4"] == [("1", "SHIELD"), ("2", "+V_CAN"), ("4", "CAN_HIGH"), ("6", "SPARE")]
    assert any("double" in s for s in res.skipped)
    (d,) = diff_board(lib.boards["DEMO-IO"], res.pins)
    assert d.added == ["6 SPARE"] and d.renamed == ["4 : CAN_H -> CAN_HIGH"]
    assert sorted(d.removed) == ["3 0V_CAN", "5 CAN_L"]


def test_import_xlsx_creates_board_yaml(tmp_path):
    x = write_xlsx(tmp_path / "pins.xlsx", [("Pins", [["Connecteur", "Broche", "Nom"], ["J1", 1, "+24V"], ["J1", 2, "0V"]])])
    res = extract_pins(read_table(x), "Connecteur", "Broche", "Nom")
    out = merge_into_board_yaml(tmp_path / "boards" / "X1.yaml", res.pins, "test", "X1", "Carte X", "X")
    (tmp_path / "connectors").mkdir()
    (tmp_path / "connectors" / "c.yaml").write_text("connector_types:\n  - {id: TBD, family: TBD, n_points: 2}\n")
    lib2 = load_library([tmp_path])
    assert [p.name for p in lib2.boards["X1"].connector("J1").pins] == ["+24V", "0V"]
