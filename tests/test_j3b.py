"""J3 (suite) : formats A4-A0 et police minimale, taille des connecteurs, routage avec zones
d'exclusion, fusion des renvois devenus inutiles, localisation des erreurs — carte DEMO-IO."""
import json
import threading
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.app.server import serve
from wabdrawio.drawio.board import draw_board_detailed
from wabdrawio.drawio.connector import FONT
from wabdrawio.drawio.core import graph_model, read_models, write_drawio
from wabdrawio.drawio.folio import FolioGeometry, folio_geometry_of
from wabdrawio.drawio.layout import new_page, place
from wabdrawio.drawio.merge import merge_board_into_pages
from wabdrawio.drawio.reader import abs_rect, index_cells
from wabdrawio.drawio.router import route_page, route_pages
from wabdrawio.drawio.terminals import OFFPAGE_STYLE
from wabdrawio.drawio.wires import all_logical_wires, merge_obsolete_offpage
from wabdrawio.library import load_library, load_project
from wabdrawio.model import BoardInstance, DisplaySettings, Project, TitleBlock
from wabdrawio.plan import build_plan, choose_layout
from wabdrawio.settings import effective_display, save_plan_settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


def proj(n=2, **display):
    base = load_project()
    return Project(id="T", categories=base.categories, default_category=base.default_category,
                   instances=[BoardInstance(board="DEMO-IO", instance=f"D{k}") for k in range(n)],
                   title_block=TitleBlock(drawing_number="X T"), display=DisplaySettings(**display))


# ---------------------------------------------------------------- formats et police
@pytest.mark.parametrize("fmt,px,grid", [("A3", (1654, 1169), (16, 8)), ("A0", (4681, 3311), (45, 23)),
                                         ("A4", (1169, 827), (11, 6))])
def test_formats(fmt, px, grid):
    g = FolioGeometry(1, fmt)
    assert g.page == px and g.grid == grid
    assert g.zone(g.inner.right - 1, g.inner.bottom - 1) == f"{'ABCDEFGHJKLMNPQRSTUVWXYZ'[grid[1] - 1]}{grid[0]}"
    # cartouche de même taille imprimée quel que soit le format
    assert g.title_block.w == FolioGeometry(1, "A3").title_block.w


def test_auto_format_keeps_everything_on_one_folio(lib):
    """Petit équipement : A3 suffit ; beaucoup de cartes : format plus grand, toujours un folio."""
    for n, expected in ((2, "A3"), (12, "A1")):
        pages = []
        rep = build_plan(pages, lib, proj(n))
        assert rep.single_folio and rep.fmt == expected, (n, rep.fmt)
        assert FolioGeometry(rep.scale, rep.fmt).printed_pt(FONT) >= 7


def test_min_font_forces_bigger_format():
    sizes = [(2000, 900)]
    d = DisplaySettings(min_font_pt=7)
    fmt, s, single = choose_layout(sizes, d, 1.0)
    assert s * 1 <= FONT * 0.72 / 7 + 1e-9 and single and fmt != "A3"


def test_format_and_scale_are_remembered(lib):
    pages = []
    rep = build_plan(pages, lib, proj(2, format="A2"))
    g = folio_geometry_of(pages[0][1])
    assert (g.fmt, g.s) == ("A2", rep.scale)
    rep2 = build_plan(pages, lib, proj(2, format="A2"))        # régénération : même mise en page
    assert (rep2.fmt, rep2.scale) == ("A2", rep.scale)


# ---------------------------------------------------------------- taille des connecteurs
def test_connector_scale_shrinks_drawing(lib):
    demo = lib.boards["DEMO-IO"]
    big, small = draw_board_detailed(lib, demo, k=1.0), draw_board_detailed(lib, demo, k=0.6)
    assert small.width < big.width * 0.7 and small.height < big.height * 0.7
    pin = next(c for c in small.cells if c.id == "wab:pin:DEMO:P1:1")
    assert "fontSize=6.6" in pin.style


def test_relayout_after_size_change_keeps_wires(tmp_path, lib):
    pages = []
    build_plan(pages, lib, proj(2))
    root = pages[0][1].find("root")
    e = ET.SubElement(root, "mxCell", {"id": "w1", "parent": "1", "edge": "1",
                                       "source": "wab:pin:D0:P3:A2", "target": "wab:pin:D1:P3:A2"})
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
    build_plan(pages, lib, proj(2, connector_scale=0.6), relayout=True)
    (w,), _ = all_logical_wires(pages)
    assert (w.a, w.b) == ("D0-P3/A2", "D1-P3/A2")
    table = index_cells(pages[0][1])["wab:table:D0:P3"]
    assert "fontSize=7.2" in table.style                         # 12 x 0,6


def test_plan_settings_override_project(tmp_path):
    plan = tmp_path / "p.drawio"
    save_plan_settings(plan, connector_scale=0.8, format="A1")
    d = effective_display(proj(1), plan)
    assert (d.connector_scale, d.format, d.min_font_pt) == (0.8, "A1", 7.0)


# ---------------------------------------------------------------- routage
def _two_boards(lib):
    pages = []
    demo = lib.boards["DEMO-IO"]
    place(pages, draw_board_detailed(lib, demo, "A"), "wiring", 1)
    place(pages, draw_board_detailed(lib, demo, "B"), "wiring", 1)
    from wabdrawio.drawio.folio import apply_folios
    apply_folios(pages, proj(0), 1)
    return pages


def _edge(root, eid, a, b):
    e = ET.SubElement(root, "mxCell", {"id": eid, "parent": "1", "edge": "1", "source": a, "target": b,
                                       "style": "edgeStyle=orthogonalEdgeStyle;endArrow=none;"})
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})


def _segments(points):
    return list(zip(points, points[1:]))


def test_routes_avoid_connector_exclusion_zones(lib):
    pages = _two_boards(lib)
    model = pages[0][1]
    root = model.find("root")
    pairs = [("A", "P1", "5", "B", "P3", "A2"), ("A", "P3", "B3", "B", "P1", "6"), ("A", "P4", "4", "B", "P5", "4"),
             ("A", "P6", "1", "B", "P6", "4")]
    for k, (ia, ca, pa, ib, cb, pb) in enumerate(pairs):
        _edge(root, f"w{k}", f"wab:pin:{ia}:{ca}:{pa}", f"wab:pin:{ib}:{cb}:{pb}")
    res = route_page(model, clearance=12)
    assert res.failed == [] and len(res.routes) == len(pairs)
    cells = index_cells(model)
    obstacles = []
    for c in cells.values():
        if c.data.get("wab_type") == "connector":
            x, y, w, h = abs_rect(cells, c.id)
            obstacles.append((x - 11, y - 11, x + w + 11, y + h + 11))
    for eid, r in res.routes.items():
        pts = r["points"]
        for (x0, y0), (x1, y1) in _segments(pts):
            assert x0 == x1 or y0 == y1                        # orthogonal
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            for ox0, oy0, ox1, oy1 in obstacles:               # jamais à travers une zone d'exclusion
                assert not (ox0 < mx < ox1 and oy0 < my < oy1), (eid, (mx, my))
        assert r["style"]["exitX"] in (0.0, 1.0) and r["style"]["exitPerimeter"] == 0


def test_route_pages_writes_waypoints_and_moved_filter(lib):
    pages = _two_boards(lib)
    root = pages[0][1].find("root")
    _edge(root, "w0", "wab:pin:A:P1:5", "wab:pin:B:P3:A2")
    _edge(root, "w1", "wab:pin:A:P4:4", "wab:pin:A:P5:4")
    res = route_page(pages[0][1], moved={"wab:conn:B:P3"})
    assert set(res.routes) == {"w0"}                           # seuls les fils du connecteur déplacé
    route_pages(pages, 12)
    geo = index_cells(pages[0][1])["w0"].elem.find("mxGeometry")
    assert geo.find("Array") is not None and len(geo.find("Array")) >= 2


# ---------------------------------------------------------------- renvois devenus inutiles
def test_offpage_pair_merged_when_boards_share_a_folio(lib):
    pages = []
    demo = lib.boards["DEMO-IO"]
    place(pages, draw_board_detailed(lib, demo, "A"), "wiring", 1)
    k = new_page(pages, "wiring", 1)
    merge_board_into_pages(pages, draw_board_detailed(lib, demo, "B"), k, (100, 100))
    for (name, model), (oid, end, side) in zip(pages, (("o1", "wab:pin:A:P3:A2", "a"), ("o2", "wab:pin:B:P3:A2", "b"))):
        r = model.find("root")
        obj = ET.SubElement(r, "object", {"label": "R1", "wab_type": "offpage", "id": oid, "wab_wire": "60"})
        c = ET.SubElement(obj, "mxCell", {"style": OFFPAGE_STYLE, "parent": "1", "vertex": "1"})
        ET.SubElement(c, "mxGeometry", {"x": "10", "y": "10", "width": "30", "height": "30", "as": "geometry"})
        _edge(r, f"h{side}", end, oid)
    # la carte B rejoint le folio 1 : les deux moitiés deviennent un fil direct
    from wabdrawio.plan import _remove_drawn
    _remove_drawn(pages, {"wab:board:B"})
    place(pages, draw_board_detailed(lib, demo, "B"), "wiring", 1)
    assert len(merge_obsolete_offpage(pages)) == 1
    (w,), issues = all_logical_wires(pages)
    assert (w.a, w.b) == ("A-P3/A2", "B-P3/A2") and issues == [] and len(w.halves) == 1
    assert not [e for _, m in pages for e in m.find("root") if e.get("wab_type") == "offpage"]


# ---------------------------------------------------------------- API : localisation, affichage, routage
def _call(url, path, body=None):
    req = urllib.request.Request(url + path.lstrip("/"), headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())


def test_api_locate_display_and_route(tmp_path):
    httpd, url = serve(tmp_path / "plan.drawio", port=0, roots=["library"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "detailed"})
        r = _call(url, "/api/insert", {"board": "DEMO-IO", "view": "detailed", "instance": "DEMO2", "xml": r["xml"]})
        pages = read_models(r["xml"])
        root = next(m for n, m in pages if n.startswith("Câblage")).find("root")
        _edge(root, "wx", "wab:pin:DEMO:P3:A3", "wab:pin:DEMO2:P3:B2")       # écart DIN_1 / DIN_2
        from wabdrawio.drawio.core import mxfile, to_string
        r = _call(url, "/api/plan", {"xml": to_string(mxfile(pages))})
        gap = next(i for i in r["issues"] if i["code"] == "ecart_signal")
        assert gap["locate"] == {"page": "Câblage 1", "ids": ["wx"]}
        assert r["wires"][0]["locate"]["ids"] == ["wx"]

        d = _call(url, "/api/display")
        assert d["connector_scale"] == 1.0
        r = _call(url, "/api/display", {"connector_scale": 0.7, "format": "A2", "route_clearance": 10})
        assert r["fmt"] == "A2" and r["single"] and r["display"]["connector_scale"] == 0.7
        assert "fontSize=8.4" in r["xml"]                                     # 12 x 0,7
        assert json.loads((tmp_path / "plan.drawio.wab.json").read_text())["format"] == "A2"

        r = _call(url, "/api/route", {"xml": r["xml"]})
        assert r["routed"] == 1 and r["failed"] == []
        page_xml = ET.tostring(next(m for n, m in read_models(r["xml"]) if n.startswith("Câblage")), encoding="unicode")
        rp = _call(url, "/api/route-page", {"xml": page_xml, "moved": ["wab:conn:DEMO2:P3"]})
        assert list(rp["routes"]) == ["wx"]
    finally:
        httpd.shutdown()
