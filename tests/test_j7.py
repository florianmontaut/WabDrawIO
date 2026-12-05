"""J7 : bibliothèque — générateur de connecteurs, enregistrement, copies dans le plan et mise
à jour, connecteur posé seul, catalogue (sans écran)."""
import json
import os
import shutil
import threading
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from wabdrawio.app.server import serve
from wabdrawio.connector_gen import FAMILIES, derive, generate
from wabdrawio.drawio.core import read_models
from wabdrawio.drawio.reader import index_cells
from wabdrawio.drc import run_drc
from wabdrawio.library import load_library
from wabdrawio.library_store import LibraryConflict, save_connector_type
from wabdrawio.model import BoardInstance, PinKind, template_pins
from wabdrawio.plan_library import embedded, library_changes, update_from_library
from wabdrawio.project_store import create_plan, new_project, project_for

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "library"


# ---------------------------------------------------------------- générateur
def test_generator_families():
    m12 = generate("M12", 5, "F", "A")
    assert (m12.id, m12.label, m12.gender) == ("M12_A5_F", "M12 A 5 pts femelle", "femelle")
    assert [p.n for p in m12.pins] == ["1", "2", "3", "4", "5"] and m12.pins[0].kind == PinKind.SIGNAL
    han = generate("Han D", 8, "M")
    assert han.id == "HAN8D_M" and [p.n for p in han.pins][-2:] == ["8", "PE"] and han.n_points == 9
    assert han.pins[-1].kind == PinKind.GROUND
    assert generate("SUB-D", 9, "M").id == "SUBD9_M"
    assert [p.n for p in generate("D3000", 10, None).pins][:6] == ["A1", "A2", "A3", "A4", "A5", "B1"]
    assert generate("Générique", 7, None).id == "GEN_7"
    for bad in (("M12", 6, "F", "A"), ("M12", 5, "F", "Z"), ("Inconnue", 3, "F", None)):
        with pytest.raises(ValueError):
            generate(*bad)
    male = derive(m12)
    assert (male.id, male.label, male.gender) == ("M12_A5_M", "M12 A 5 pts mâle", "mâle")


def test_template_pins_without_model():
    lib = load_library([LIB])
    pins = template_pins(lib.connector_types["DSUB9_F"])
    assert [p.n for p in pins] == [str(i) for i in range(1, 10)] and all(p.name == "" for p in pins)


# ---------------------------------------------------------------- enregistrement
def test_save_conflict_and_trash(tmp_path):
    lib = load_library([LIB])
    ct = generate("M12", 4, "M", "D")
    path = save_connector_type(tmp_path, ct, lib)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))["connector_types"][0]
    assert data["id"] == "M12_D4_M" and data["pins"][0] == {"n": "1", "name": "", "kind": "signal"}
    assert load_library([tmp_path]).connector_types["M12_D4_M"].pins[0].kind == PinKind.SIGNAL
    with pytest.raises(LibraryConflict):
        save_connector_type(tmp_path, ct, lib)
    save_connector_type(tmp_path, ct.model_copy(update={"caption": "M12 D Ethernet"}), lib, overwrite=True)
    assert list((tmp_path / "_corbeille").rglob("M12_D4_M.yaml"))
    with pytest.raises(LibraryConflict):           # id déjà défini ailleurs (bibliothèque livrée)
        save_connector_type(tmp_path, lib.connector_types["DSUB9_F"], lib)


# ---------------------------------------------------------------- copies dans le plan
def _plan_with_demo(tmp_path, library: Path) -> Path:
    pr = new_project(None, "N 7", "Essai").model_copy(
        update={"instances": [BoardInstance(board="DEMO-IO", instance="D")]})
    return create_plan(tmp_path / "p.drawio", pr, load_library([library]))


def test_plan_keeps_its_copies_until_update(tmp_path):
    work = tmp_path / "lib"
    shutil.copytree(LIB, work)
    plan = _plan_with_demo(tmp_path, work)
    pages = read_models(plan)
    copies = embedded(pages)
    assert "DEMO-IO" in copies.boards and copies.connector_types      # carte et types de ses connecteurs
    first = copies.boards["DEMO-IO"].connectors[0]
    old_name = first.pins[0].name
    # la bibliothèque change : un nom de broche
    f = work / "boards" / "DEMO-IO.yaml"
    f.write_text(f.read_text(encoding="utf-8").replace(old_name, "RENOMME", 1), encoding="utf-8")
    lib = load_library([work])
    changes = library_changes(lib, pages)
    assert [c.key for c in changes] == ["board:DEMO-IO"] and changes[0].updatable
    assert any("RENOMME" in d for d in changes[0].details)
    # régénérer sans mise à jour : la copie du plan prime
    from wabdrawio.plan import build_plan
    build_plan(pages, lib, project_for(plan))
    names = {c.value for _, m in pages for c in index_cells(m).values() if c.id.startswith("wab:pinname:D:")}
    assert old_name in names and "RENOMME" not in names
    # mise à jour demandée : nouvelle version, puis régénération
    assert update_from_library(pages, lib, ["board:DEMO-IO"]) == ["board:DEMO-IO"]
    build_plan(pages, lib, project_for(plan))
    names = {c.value for _, m in pages for c in index_cells(m).values() if c.id.startswith("wab:pinname:D:")}
    assert "RENOMME" in names and library_changes(lib, pages) == []


def test_plan_opens_without_library(tmp_path):
    work = tmp_path / "lib"
    shutil.copytree(LIB, work)
    plan = _plan_with_demo(tmp_path, work)
    (work / "boards" / "DEMO-IO.yaml").unlink()                       # carte retirée de la bibliothèque
    lib = load_library([work])
    pages = read_models(plan)
    assert not [i for i in run_drc(pages, lib, project_for(plan)) if i.code == "broche_inconnue"]
    ch = library_changes(lib, pages)
    assert ch[0].status == "absent de la bibliothèque" and not ch[0].updatable


# ---------------------------------------------------------------- API : connecteur seul
def test_api_insert_connector_and_unnamed_pins(tmp_path):
    user = tmp_path / "ma_biblio"
    save_connector_type(user, generate("M12", 5, "F", "A"), load_library([LIB]))
    plan = _plan_with_demo(tmp_path, LIB)
    httpd, url = serve(plan, port=0, roots=["library", str(user)])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def call(path, body=None):
        req = urllib.request.Request(url + path.lstrip("/"), headers={"Content-Type": "application/json"},
                                     data=json.dumps(body).encode() if body is not None else None)
        return json.loads(urllib.request.urlopen(req).read())
    try:
        r = call("/api/insert-connector", {"type": "M12_A5_F", "ref": "J1", "function": "Capteur"})
        assert r["ref"] == "J1"
        pages = read_models(plan)
        cells = {k: v for _, m in pages for k, v in index_cells(m).items()}
        assert cells["wab:pin::J1:5"].data["wab_pin"] == "J1/5"
        pr = project_for(plan)
        assert [c.ref for c in pr.connectors] == ["J1"] and pr.connectors[0].pins[0].kind == PinKind.SIGNAL
        assert "M12_A5_F" in embedded(pages).connector_types              # copié dans le plan
        # fil d'une broche sans nom vers une broche nommée : pas d'écart de signal
        root = pages[0][1].find("root")
        e = ET.SubElement(root, "mxCell", {"id": "w1", "parent": "1", "edge": "1",
                                           "source": "wab:pin:D:P3:A2", "target": "wab:pin::J1:1"})
        ET.SubElement(e, "mxGeometry", {"relative": "1", "as": "geometry"})
        codes = {i.code for i in run_drc(pages, load_library([LIB, user]), pr) if i.wire == "w1"}
        assert "ecart_signal" not in codes and "broche_nc" not in codes
        for bad in ({"type": "M12_A5_F", "ref": "J1"}, {"type": "M12_A5_F", "ref": "J-2"},
                    {"type": "INCONNU", "ref": "J3"}):
            with pytest.raises(urllib.error.HTTPError):
                call("/api/insert-connector", bad)
        r = call("/api/insert-connector", {"type": "M12_A5_F", "ref": "J2", "pins_text": "1 +24V\n3 0V\n4 OUT"})
        pr = project_for(plan)
        assert [p.name for p in pr.connectors[1].pins] == ["+24V", "0V", "OUT"]
        assert call("/api/library-changes")["changes"] == []
    finally:
        httpd.shutdown()


# ---------------------------------------------------------------- catalogue (sans écran)
def test_dock_and_dialogs_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("QTSOCLE_DATA_DIR", str(tmp_path / "data"))
    from qtsocle import testing
    from wabdrawio.app.library_dock import ConnectorGeneratorDialog, InsertConnectorDialog, LibraryDock, UpdateDialog
    from wabdrawio.app.window import Settings
    testing.get_app()
    plan = _plan_with_demo(tmp_path, LIB)
    httpd, _ = serve(plan, port=0, roots=["library"])

    class Ctrl:
        state = httpd.state
        settings = Settings()
        js = []

        def run_js(self, code):
            self.js.append(code)

        def status(self, text):
            pass

        def ensure_library(self):
            return tmp_path / "ma_biblio"

    ctrl = Ctrl()
    dock = LibraryDock(ctrl)
    boards = dock.tree.topLevelItem(0)
    assert boards.childCount() >= 1 and any(boards.child(i).text(0).startswith("● ")
                                            for i in range(boards.childCount()))
    dock.filter.setText("dsub9")
    types = dock.tree.topLevelItem(1)
    visible = [types.child(i).text(1) for i in range(types.childCount()) if not types.child(i).isHidden()]
    assert visible == ["DSUB9_F"]
    gen = ConnectorGeneratorDialog()
    gen.family.setCurrentText("Han D")
    gen.points.setCurrentText("8")
    gen.gender.setCurrentIndex(gen.gender.findData("M"))
    assert gen.result_type().id == "HAN8D_M" and gen.type_id.text() == "HAN8D_M"
    gen.points.setCurrentText("9")
    assert "non prévu" in gen.error.text()
    der = ConnectorGeneratorDialog(generate("M12", 8, "F", "A"))
    assert der.result_type().id == "M12_A8_F"
    ins = InsertConnectorDialog(load_library([LIB]).connector_types["DSUB9_F"], project_for(plan))
    assert ins.ref.text() == "J1" and ins.values()["pins_text"] == ""
    ins.pins.setPlainText("1 TX\n2 RX")
    assert ins.values()["pins_text"] == "1 TX\n2 RX"
    upd = UpdateDialog([])
    assert upd.keys() == []
    testing.dispose(dock, gen, der, ins, upd)
    httpd.server_close()
