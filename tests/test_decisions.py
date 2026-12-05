"""Décisions du DRC : dérogation (gris), ignorer (orange), nom retenu affiché sur les broches."""
import json
import threading
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from wabdrawio.app.server import serve
from wabdrawio.decisions import apply_signal_labels, load_waivers, set_waiver
from wabdrawio.drawio.core import mxfile, read_models, to_string
from wabdrawio.drawio.reader import index_cells
from wabdrawio.drawio.wires import number_wires, set_wire_signal
from wabdrawio.drc import run_drc, write_drc_layer
from wabdrawio.library import load_library, load_project
from wabdrawio.model import BoardInstance, Project, TitleBlock
from wabdrawio.plan import build_plan

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def lib():
    return load_library([ROOT / "library"])


@pytest.fixture
def project():
    base = load_project()
    return Project(id="T", categories=base.categories, default_category=base.default_category,
                   instances=[BoardInstance(board="DEMO-IO", instance="A"), BoardInstance(board="DEMO-IO", instance="B")],
                   title_block=TitleBlock(drawing_number="X"))


@pytest.fixture
def pages(lib, project):
    pages = []
    build_plan(pages, lib, project)
    root = pages[0][1].find("root")
    e = ET.SubElement(root, "mxCell", {"id": "w1", "parent": "1", "edge": "1",
                                       "source": "wab:pin:A:P3:A3", "target": "wab:pin:B:P3:B2"})  # DIN_1 / DIN_2
    ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
    number_wires(pages, project)
    return pages


def gap(pages, lib, project):
    return next(i for i in run_drc(pages, lib, project) if i.code == "ecart_signal")


def marks(pages):
    return {e.get("id"): e.get("wab_status") for _, m in pages for e in m.find("root") if e.get("wab_type") == "drc_mark"}


@pytest.mark.parametrize("mode,color", [("derogation", "#9E9E9E"), ("ignore", "#FF9900")])
def test_waiver_stops_counting_and_changes_highlight(pages, lib, project, mode, color):
    i = gap(pages, lib, project)
    assert i.status == "active" and i.counts
    set_waiver(pages, i.fp, mode, note="validé par essai")
    i = gap(pages, lib, project)
    assert i.status == mode and not i.counts and (i.note == "validé par essai" or mode == "ignore")
    write_drc_layer(pages, run_drc(pages, lib, project))
    assert marks(pages)["wab:drc:A-P3/A3"] == mode
    mark = index_cells(pages[0][1])["wab:drc:A-P3/A3"]
    assert f"fillColor={color}" in mark.style
    set_waiver(pages, i.fp, None)                                 # rétablir
    assert gap(pages, lib, project).status == "active"


def test_waiver_survives_save_but_not_a_different_gap(pages, lib, project):
    i = gap(pages, lib, project)
    set_waiver(pages, i.fp, "derogation")
    pages = read_models(to_string(mxfile(pages)))                 # aller-retour fichier
    assert gap(pages, lib, project).status == "derogation"
    # le fil est raccroché ailleurs : autre écart, l'erreur redevient à traiter
    cells = index_cells(pages[0][1])
    cells["w1"].elem.find("mxCell").set("target", "wab:pin:B:P3:B3")    # DIN_1 / DIN_3
    assert gap(pages, lib, project).status == "active"


def test_retained_signal_updates_pin_labels_and_survives_regeneration(pages, lib, project):
    assert set_wire_signal(pages, "w1", "DIN_1")
    apply_signal_labels(pages)
    cells = index_cells(pages[0][1])
    b_name = cells["wab:pinname:B:P3:B2"]
    assert b_name.value == "DIN_1" and "fontStyle=2" in b_name.style
    assert "Nom carte : DIN_2" in b_name.data["tooltip"]
    assert cells["wab:pinname:A:P3:A3"].elem.tag == "mxCell"     # même nom : étiquette intacte
    assert not [i for i in run_drc(pages, lib, project) if i.code == "ecart_signal"]
    build_plan(pages, lib, project)                               # régénération des cartes
    assert index_cells(pages[0][1])["wab:pinname:B:P3:B2"].value == "DIN_1"
    set_wire_signal(pages, "w1", "")                              # choix annulé : nom carte rétabli
    apply_signal_labels(pages)
    b_name = index_cells(pages[0][1])["wab:pinname:B:P3:B2"]
    assert b_name.value == "DIN_2" and "fontStyle=2" not in b_name.style


def test_legacy_accept_is_a_derogation(pages, lib, project):
    set_wire_signal(pages, "w1", "*")
    i = gap(pages, lib, project)
    assert i.status == "derogation" and not i.counts


def test_api_waive(tmp_path):
    httpd, url = serve(tmp_path / "plan.drawio", port=0, roots=["library"])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(url + path.lstrip("/"), headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        return json.loads(urllib.request.urlopen(req).read())
    try:
        r = call("/api/insert", {"board": "DEMO-IO", "view": "detailed"})
        r = call("/api/insert", {"board": "DEMO-IO", "view": "detailed", "instance": "DEMO2", "xml": r["xml"]})
        pages = read_models(r["xml"])
        root = pages[0][1].find("root")
        e = ET.SubElement(root, "mxCell", {"id": "w1", "parent": "1", "edge": "1",
                                           "source": "wab:pin:DEMO:P3:A3", "target": "wab:pin:DEMO2:P3:B2"})
        ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
        r = call("/api/number", {"xml": to_string(mxfile(pages))})
        issue = next(i for i in r["issues"] if i["code"] == "ecart_signal")
        assert issue["status"] == "active" and r["errors"]
        r = call("/api/waive", {"xml": r["xml"], "fp": issue["fp"], "mode": "ignore"})
        issue = next(i for i in r["issues"] if i["code"] == "ecart_signal")
        assert issue["status"] == "ignore" and not r["errors"] and 'wab_status="ignore"' in r["xml"]
        r = call("/api/signal", {"xml": r["xml"], "wire": "w1", "signal": "DIN_2"})
        assert not [i for i in r["issues"] if i["code"] == "ecart_signal"]
        assert "Nom carte : DIN_1" in r["xml"]                    # l'autre broche affiche DIN_2
    finally:
        httpd.shutdown()


def test_unjustified_derogation_stays_visible_until_justified(pages, lib, project):
    from wabdrawio.drc import DEROG_LAYER, write_derogation_box
    i = gap(pages, lib, project)
    set_waiver(pages, i.fp, "derogation", note="")              # dérogation sans justification
    issues = run_drc(pages, lib, project)
    warn = next(x for x in issues if x.code == "derogation_non_justifiee")
    assert warn.severity == "A" and warn.status == "active" and warn.ref_fp == i.fp and warn.wire == "w1"
    # imprimée sur le folio, en rouge
    assert write_derogation_box(pages, issues) == 1
    box = index_cells(pages[0][1])[f"wab:derog:{pages[0][0]}"]
    assert box.parent == DEROG_LAYER and "NON JUSTIFIÉE" in box.value and "Fil" in box.value
    # justifiée : l'avertissement disparaît, la justification est imprimée
    set_waiver(pages, i.fp, "derogation", note="pont validé en essai")
    issues = run_drc(pages, lib, project)
    assert not [x for x in issues if x.code == "derogation_non_justifiee"]
    write_derogation_box(pages, issues)
    box = index_cells(pages[0][1])[f"wab:derog:{pages[0][0]}"]
    assert "pont validé en essai" in box.value and "NON JUSTIFIÉE" not in box.value
    # plus de dérogation : l'encadré disparaît
    set_waiver(pages, i.fp, None)
    write_derogation_box(pages, run_drc(pages, lib, project))
    assert DEROG_LAYER not in index_cells(pages[0][1])


def test_legacy_accept_counts_as_unjustified(pages, lib, project):
    set_wire_signal(pages, "w1", "*")
    assert [x for x in run_drc(pages, lib, project) if x.code == "derogation_non_justifiee"]
