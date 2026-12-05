"""J5 : généralisation HVAC / AGTU — raccords fluides, borniers, repérage d'armoire
(équipements fictifs de library/domains/hvac)."""
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.drawio.reader import index_cells
from wabdrawio.drawio.wires import number_wires
from wabdrawio.drc import run_drc
from wabdrawio.exports import export_wiring, port_rows, terminal_block_rows, wire_rows
from wabdrawio.library import load_library, load_project, with_externals
from wabdrawio.model import BoardConnector, Pin, TerminalBlock, WireCategory
from wabdrawio.plan import build_plan
from wabdrawio.xlsx import read_xlsx

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "library" / "projects" / "exemple_hvac.yaml"

WIRES = [  # (id, de, vers, catégorie)
    ("e1", "API:DO:1", ":X10:1", None), ("e2", "R::X10:1", ":X20:1", None), ("e3", "R::X20:1", "EV1:Y:1", None),
    ("e4", "API:DO:2", ":X10:2", None), ("e5", "R::X10:3", ":X20:2", None), ("e6", "R::X20:2", "EV1:Y:2", None),
    ("e7", "SP1:E:4", "R::X30:2", None), ("e8", ":X30:2", "R::X10:5", None), ("e9", ":X10:5", "API:DI:2", None),
    ("t1", "FR1:P:2", "EV1:V:1", "pn8"), ("t2", "EV1:V:4", "V1:V:1", "pn6"), ("t3", "EV1:V:2", "V1:V:2", "pn6"),
    ("h1", "GH1:H:1", "SP1:H:1", "hy8"),
]


@pytest.fixture(scope="module")
def project():
    return load_project(PROJECT)


@pytest.fixture(scope="module")
def lib(project):
    return load_library([ROOT / "library"] + [Path(p) for p in project.libraries])


def add(pages, eid, a, b, cat=None):
    root = pages[0][1].find("root")
    attrs = {"label": "", "id": eid, **({"wab_category": cat} if cat else {})}
    obj = ET.SubElement(root, "object", attrs)
    cid = lambda x: f"wab:pinR:{x[2:]}" if x.startswith("R:") else f"wab:pin:{x}"   # « R: » : côté droit d'une borne
    c = ET.SubElement(obj, "mxCell", {"parent": "1", "edge": "1", "source": cid(a), "target": cid(b)})
    ET.SubElement(c, "mxGeometry", {"relative": "1", "as": "geometry"})


@pytest.fixture
def pages(lib, project):
    pages = []
    build_plan(pages, lib, project)
    for w in WIRES:
        add(pages, *w)
    number_wires(pages, project)
    return pages


def test_project_and_library_load(lib, project):
    assert project.libraries and lib.check() == []
    assert {c.id for c in project.categories} >= {"pn8", "pn6", "hy8"}
    assert project.location_of("EV1-V/1") == "+B1" and project.location_of("X10/1") == "+A1"
    ct = lib.connector_types["PN_EV52_G18_D6"]
    assert ct.fluid and ct.label == "Embase 5/2 G1/8"


def test_plan_draws_terminal_blocks_ports_and_locations(pages):
    cells = {k: v for _, m in pages for k, v in index_cells(m).items()}
    x10 = cells["wab:conn::X10"]
    assert "fillColor=#E6E6E6" in x10.style and x10.value.startswith("+A1 X10")
    assert cells["wab:pin::X10:PE"].data["wab_pin"] == "X10/PE"
    bridge = [c for c in cells.values() if c.data.get("wab_type") == "bridge"]
    assert [b.data["wab_bridge"] for b in bridge] == ["X10/2-3"]
    assert cells["wab:pinR::X10:1"].data["wab_pin"] == "X10/1"     # borne : côté terrain à droite
    assert cells["wab:pinR::X10:1"].value == "1"
    port = cells["wab:pinname:EV1:V:1"]
    assert port.value == "P · G1/4 · Ø8"                      # surcharge de l'orifice 1
    assert cells["wab:pinname:EV1:V:4"].value == "A · G1/8 · Ø6"
    assert "fillColor=#D5E8D4" in cells["wab:conn:EV1:V"].style      # pneumatique
    assert "fillColor=#F8CECC" in cells["wab:conn:GH1:H"].style      # hydraulique
    assert "+C1" in cells["wab:board:GH1"].value and cells["wab:board:GH1"].data["wab_location"] == "+C1"


def test_clean_plan_has_no_error(pages, lib, project):
    issues = run_drc(pages, lib, project)
    assert [i.message for i in issues if i.severity == "E"] == []
    codes = {i.code for i in issues}
    assert "broche_multiple" not in codes                  # deux fils par borne : normal
    assert "liaison_inter_armoire" not in codes            # tout passe par des borniers
    assert "raccord_incomplet" not in codes and "etancheite" not in codes


def test_fluid_rules(pages, lib, project):
    add(pages, "bad1", "EV1:V:5", "V1:V:1", "pn8")       # tube Ø8 sur raccords Ø6
    add(pages, "bad2", "API:DO:1", "EV1:V:3", None)      # fil électrique sur un orifice
    add(pages, "bad3", "GH1:H:2", "FR1:P:1", "hy8")      # hydraulique sur un raccord pneumatique
    issues = run_drc(pages, lib, project)
    by = {i.wire: i.code for i in issues if i.severity == "E"}
    assert by == {"bad1": "diametre_incompatible", "bad2": "domaine_incompatible", "bad3": "domaine_incompatible"}


def test_inter_cabinet_and_sealing_warnings(pages, lib, project):
    add(pages, "direct", "API:DI:1", "SP1:E:1", None)    # +A1 -> +C1 sans bornier
    issues = run_drc(pages, lib, project)
    assert any(i.code == "liaison_inter_armoire" and i.wire == "direct" for i in issues)
    from wabdrawio.drc import _sealing_issue
    assert _sealing_issue("NPT1/4", "joint torique") and _sealing_issue("G1/4", "PTFE")
    assert not _sealing_issue("M14x1.5", "cône 24°") and not _sealing_issue("G1/8", "joint torique")


def test_bridge_names_are_checked():
    from wabdrawio.model import BoardType, Library
    tb = TerminalBlock(id="X1", pins_text="1 A\n2 B\n", bridges=["1-2"])
    lib = Library(connector_types={tb.type_id: tb.connector_type()},
                  boards={"b": BoardType(id="b", name={"fr": "b"}, default_prefix="", connectors=[tb.to_connector()])})
    assert any("pontet 1-2" in e for e in lib.check())
    with pytest.raises(ValueError):
        BoardConnector(ref="X", type="t", pins=[Pin(n="1")], bridges=["1-9"]).bridge_groups()


def test_exports(pages, lib, project, tmp_path):
    lib = with_externals(lib, project)
    rows = wire_rows(pages, lib, project)
    tube = next(r for r in rows if r[2] == "FR1-P/2")
    assert tube[1] == "Tube PU Ø8" and tube[-2:] == ["+B1", "+B1"] and tube[6] == ""
    cable = next(r for r in rows if r[2] == "X10/1" and r[4] == "X20/1")
    assert cable[-2:] == ["+A1", "+B1"]
    ports, bom = port_rows(pages, lib, project)
    assert len(ports) == 8
    ev = next(r for r in bom if r[1] == "PN_EV52_G18_D6" and r[2] == "G1/4")
    assert ev[5] == 1 and ev[4] == 8                      # orifice 1 : G1/4 Ø8
    tb = terminal_block_rows(pages, project)
    x10_2 = next(r for r in tb if r[0] == "X10" and r[2] == "2")
    assert x10_2[4] == "2-3" and "API-DO/2" in x10_2[5]
    path = export_wiring(tmp_path / "f.xlsx", pages, lib, project)
    for sheet in ("Raccords", "Nomenclature raccords", "Borniers", "Emplacements"):
        assert len(read_xlsx(path, sheet)) > 1
    assert read_xlsx(path, "Borniers")[0][:3] == ["Bornier", "Emplacement", "Borne"]


def test_category_tube_domain_validation():
    with pytest.raises(ValueError):
        WireCategory(id="x", label="x", numbers=(1, 2), kind="wire", domain="pneumatic")
