"""Tests WABdrawio - n'utilisent que la carte fictive DEMO-IO (versionnée)."""
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from wabdrawio.drawio.board import draw_board_detailed, draw_board_simplified
from wabdrawio.drawio.connector import layout_rows
from wabdrawio.drawio.core import Cell, Geometry, compress, decompress, graph_model, read_models, write_drawio
from wabdrawio.drawio.merge import merge_board
from wabdrawio.drawio.mxlibrary import build_library
from wabdrawio.drawio.reader import extract_wires, index_cells
from wabdrawio.library import load_library
from wabdrawio.model import BoardConnector, natural_key

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


@pytest.fixture(scope="module")
def demo(lib):
    return lib.boards["DEMO-IO"]


def _row_text(row):
    return [s.pin.n if s.role == "num" else s.pin.name if s.role == "name" else "" for s in row]


# ---------------------------------------------------------------- modèle
def test_library_is_consistent(lib):
    assert lib.check() == []


def test_natural_sort():
    assert sorted(["B1", "A10", "A2", "A1"], key=natural_key) == ["A1", "A2", "A10", "B1"]
    assert sorted(["10", "2", "1"], key=natural_key) == ["1", "2", "10"]


def test_duplicate_pin_rejected():
    with pytest.raises(ValueError):
        BoardConnector(ref="P1", type="X", pins=[{"n": 1}, {"n": "1"}])


def test_nc_inferred(demo):
    assert demo.connector("P1").pin("9").kind.value == "nc"
    assert demo.connector("P3").pin("A4").kind.value == "removed"


# ---------------------------------------------------------------- 5 formes
def test_dual_odd_even(demo):
    rows = layout_rows(demo.connector("P1"))
    assert _row_text(rows[0]) == ["1", "+15V", "0V", "2"]
    assert len(rows) == 5


def test_dual_mirror(demo):
    rows = layout_rows(demo.connector("P2"))
    assert _row_text(rows[0]) == ["2", "+15V", "0V", "1"]


def test_ab_rows(demo):
    rows = layout_rows(demo.connector("P3"))
    assert _row_text(rows[0]) == ["A1", "+24V", "0V", "B1"]
    assert len(rows) == 5


def test_single_left_and_right(demo):
    assert _row_text(layout_rows(demo.connector("P4"))[0]) == ["1", "SHIELD"]
    assert _row_text(layout_rows(demo.connector("P5"))[-1]) == ["0V_RS422", "9"]


def test_dual_incremental(demo):
    rows = layout_rows(demo.connector("P6"))
    assert _row_text(rows[0]) == ["1", "GPIO_0", "GPIO_3", "4"]


# ---------------------------------------------------------------- XML
def test_geometry_uses_as_attribute(lib, demo):
    d = draw_board_detailed(lib, demo)
    xml = ET.tostring(graph_model(d.cells), encoding="unicode")
    assert 'as="geometry"' in xml and "as_=" not in xml


def test_ids_are_deterministic(lib, demo):
    a = [c.id for c in draw_board_detailed(lib, demo).cells]
    b = [c.id for c in draw_board_detailed(lib, demo).cells]
    assert a == b and len(set(a)) == len(a)
    assert "wab:pin:DEMO:P3:A2" in a


@pytest.mark.parametrize("render", ["table", "ports"])
def test_each_pin_is_a_connectable_cell(lib, demo, render):
    d = draw_board_detailed(lib, demo, render=render)
    pins = [c for c in d.cells if c.data.get("wab_type") == "pin"]
    assert len(pins) == sum(len(c.pins) for c in demo.connectors)
    assert all("connectable=1" in c.style for c in pins)
    assert {c.data["wab_pin"] for c in pins} >= {"DEMO-P3/A2", "DEMO-P1/10"}


def test_compression_roundtrip():
    xml = '<mxGraphModel><root><mxCell id="0"/></root></mxGraphModel>'
    assert decompress(compress(xml)) == xml


def test_reads_prototype_library():
    """Le lib.xml du prototype (compressé par draw.io) se décode."""
    import json, re
    text = (ROOT / "samples/prototype/lib.xml").read_text(encoding="utf-8")
    entries = json.loads(re.search(r"<mxlibrary>(.*)</mxlibrary>", text, re.S).group(1))
    model = ET.fromstring(decompress(entries[0]["xml"]))
    assert model.tag == "mxGraphModel"


def test_mxlibrary_entries(lib):
    text = build_library(lib, ["DEMO-IO"])
    import json
    entries = json.loads(text[len("<mxlibrary>"):-len("</mxlibrary>")])
    assert len(entries) == 2 + 6
    assert ET.fromstring(decompress(entries[0]["xml"])).tag == "mxGraphModel"


# ---------------------------------------------------------------- aller-retour
def _wire(wid, a, b, label):
    return Cell(id=wid, parent="1", value=label, style="edgeStyle=orthogonalEdgeStyle;endArrow=none;",
                vertex=False, source=a, target=b, geometry=Geometry(relative=True))


def test_hand_drawn_wire_survives_regeneration(tmp_path, lib, demo):
    path = tmp_path / "plan.drawio"
    d = draw_board_detailed(lib, demo, x=40, y=40)
    wire = _wire("w1", "wab:pin:DEMO:P1:5", "wab:pin:DEMO:P3:A2", "51")
    write_drawio(path, [("Câblage", graph_model(d.cells + [wire]))])

    # l'utilisateur déplace la carte dans draw.io
    pages = read_models(path)
    cells = index_cells(pages[0][1])
    cells["wab:board:DEMO"].elem.find("mxCell/mxGeometry").set("x", "400")
    write_drawio(path, pages)

    # la bibliothèque évolue (renommage d'une broche), on régénère
    demo2 = demo.model_copy(deep=True)
    demo2.connector("P3").pin("A2").name = "DIN_0_RENAMED"
    rep = merge_board(path, draw_board_detailed(lib, demo2, x=0, y=0))

    assert rep.replaced and rep.orphan_wires == []
    assert "wab:board:DEMO" in rep.kept_positions
    wires = extract_wires(path)
    assert [(w.a, w.b, w.label) for w in wires] == [("DEMO-P1/5", "DEMO-P3/A2", "51")]
    cells = index_cells(read_models(path)[0][1])
    assert cells["wab:board:DEMO"].elem.find("mxCell/mxGeometry").get("x") == "400"
    assert cells["wab:pinname:DEMO:P3:A2"].value == "DIN_0_RENAMED"


def test_removed_pin_reports_orphan_wire(tmp_path, lib, demo):
    path = tmp_path / "plan.drawio"
    d = draw_board_detailed(lib, demo)
    write_drawio(path, [("p", graph_model(d.cells + [_wire("w1", "wab:pin:DEMO:P6:6", "wab:pin:DEMO:P1:1", "")]))])
    demo2 = demo.model_copy(deep=True)
    demo2.connector("P6").pins = [p for p in demo2.connector("P6").pins if p.n != "6"]
    rep = merge_board(path, draw_board_detailed(lib, demo2))
    assert rep.orphan_wires == ["w1"]


def test_wire_to_pin_name_resolves_to_pin(tmp_path, lib, demo):
    path = tmp_path / "plan.drawio"
    d = draw_board_detailed(lib, demo)
    write_drawio(path, [("p", graph_model(d.cells + [_wire("w", "wab:pinname:DEMO:P4:4", None, "")]))])
    (w,) = extract_wires(path)
    assert w.a == "DEMO-P4/4" and w.b is None and not w.complete


def test_reads_compressed_file(tmp_path, lib, demo):
    d = draw_board_simplified(demo)
    xml = ET.tostring(graph_model(d.cells), encoding="unicode")
    path = tmp_path / "c.drawio"
    path.write_text(f'<mxfile><diagram name="S">{compress(xml)}</diagram></mxfile>', encoding="utf-8")
    (name, model), = read_models(path)
    assert name == "S" and "wab:synbox:DEMO" in index_cells(model)


def test_ports_is_default_and_only_pins_accept_wires(lib, demo):
    """Décision D1 : rendu « ports » ; seul le numéro de broche est connectable."""
    d = draw_board_detailed(lib, demo)
    assert any(c.style.startswith("swimlane") for c in d.cells)
    assert not any("shape=table" in c.style for c in d.cells)
    connectable = [c for c in d.cells if "connectable=0" not in c.style]
    assert connectable and all(c.data.get("wab_type") == "pin" for c in connectable)
