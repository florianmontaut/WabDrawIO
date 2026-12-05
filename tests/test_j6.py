"""J6 : diffusion — projet porté par le plan, nouveau plan depuis un gabarit, jeton du
serveur local, réglages et bibliothèque de l'application, dialogues (sans écran)."""
import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from wabdrawio.app.server import serve
from wabdrawio.drawio.core import read_models
from wabdrawio.drawio.reader import index_cells
from wabdrawio.library import load_library, load_project
from wabdrawio.project_store import (PROJECT_ID, create_plan, embedded_project, new_project, project_for,
                                     store_project, templates, update_title_block)

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "library"


def test_project_is_stored_in_plan_and_read_back(tmp_path):
    hvac = load_project(LIB / "projects" / "exemple_hvac.yaml")
    plan = tmp_path / "p.drawio"
    create_plan(plan, new_project(LIB / "projects" / "exemple_hvac.yaml", "X 1", "Essai"),
                load_library([LIB] + [Path(p) for p in hvac.libraries]))
    pages = read_models(plan)
    pr = embedded_project(pages)
    assert pr.id == "X 1" and pr.title_block.drawing_number == "X 1"
    assert pr.instances == []                                    # les cartes sont dans le dessin
    assert {c.id for c in pr.categories} >= {"pn8", "hy8"} and pr.locations["+A1"]
    assert any(e.get("wab_type") == "board" for _, m in pages for e in m.find("root"))
    # sans YAML : le projet du plan ; avec YAML : le YAML
    assert project_for(plan).id == "X 1"
    assert project_for(plan, LIB / "projects" / "exemple.yaml").id == "EX-0001"


def test_blank_plan_has_both_folios_and_title_block(tmp_path):
    plan = create_plan(tmp_path / "vierge.drawio", new_project(None, "N 42", "Plan vierge", drawn="ABC"),
                       load_library([LIB]))
    pages = read_models(plan)
    assert [n for n, _ in pages] == ["Câblage 1", "Synoptique 1"]
    text = " ".join((c.value or "") for _, m in pages for c in index_cells(m).values())
    assert "N 42" in text and "Plan vierge" in text
    pr = embedded_project(pages)
    assert [r.rev for r in pr.title_block.revisions] in ([], ["A"])
    with pytest.raises(FileExistsError):
        create_plan(plan, pr, load_library([LIB]))


def test_store_and_update_title_block(tmp_path):
    plan = create_plan(tmp_path / "p.drawio", new_project(None, "N 1", "Avant"), load_library([LIB]))
    pages = read_models(plan)
    pr = update_title_block(pages, embedded_project(pages), title="Après", drawn="XYZ", company=["Wabtec"])
    again = embedded_project(pages)
    assert again.title_block.title == "Après" and again.title_block.drawn == "XYZ" and again.title == "Après"
    store_project(pages, pr)
    assert sum(1 for _, m in pages for e in m.find("root") if e.get("id") == PROJECT_ID) == 1


def test_templates_list_blank_first():
    names = [t.name for t in templates([LIB])]
    assert names[0] == "default" and {"exemple", "exemple_hvac"} <= set(names)


def test_server_token(tmp_path):
    plan = create_plan(tmp_path / "p.drawio", new_project(None, "N 1", "T"), load_library([LIB]))
    httpd, url = serve(plan, port=0, roots=["library"], token=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = url.split("?")[0]
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(base + "api/plan")
        assert err.value.code == 403
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(urllib.request.Request(base + "api/plan", data=b"{}", method="POST"))
        r = urllib.request.urlopen(url)                       # page avec le jeton : cookie posé
        cookie = r.headers["Set-Cookie"].split(";")[0]
        assert "HttpOnly" in r.headers["Set-Cookie"] and "SameSite=Strict" in r.headers["Set-Cookie"]
        data = json.loads(urllib.request.urlopen(urllib.request.Request(base + "api/project",
                                                                        headers={"Cookie": cookie})).read())
        assert data["id"] == "N 1"                            # projet lu dans le plan
        bad = urllib.request.Request(base + "api/project", headers={"Cookie": "wab_token=faux"})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(bad)
        # changement de plan (fenêtre : Ouvrir) sans relancer le serveur
        other = create_plan(tmp_path / "q.drawio", new_project(None, "N 2", "U"), load_library([LIB]))
        httpd.state.open(other)
        data = json.loads(urllib.request.urlopen(urllib.request.Request(base + "api/project",
                                                                        headers={"Cookie": cookie})).read())
        assert data["id"] == "N 2"
    finally:
        httpd.shutdown()


def test_settings_recent_and_library(tmp_path, monkeypatch):
    monkeypatch.setenv("QTSOCLE_DATA_DIR", str(tmp_path / "data"))
    from wabdrawio.app.window import Settings, ensure_library
    s = Settings()
    plans = []
    for i in range(10):
        p = tmp_path / f"p{i}.drawio"
        p.write_text("<mxfile/>", encoding="utf-8")
        s.add_recent(p)
        plans.append(p)
    assert [p.name for p in Settings().recent()][:2] == ["p9.drawio", "p8.drawio"] and len(s.recent()) == 8
    s.add_recent(plans[3])
    assert s.recent()[0].name == "p3.drawio"
    lib = ensure_library(tmp_path / "biblio")
    s.library_dir = lib
    assert Settings().library_dir == lib
    assert all((lib / d).is_dir() for d in ("connectors", "boards", "projects"))
    assert (lib / "LISEZMOI.txt").exists()


def test_new_plan_dialog_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("QTSOCLE_DATA_DIR", str(tmp_path / "data"))
    from qtsocle import testing
    from wabdrawio.app.window import NewPlanDialog, PropertiesDialog
    testing.get_app()
    dlg = NewPlanDialog([LIB], tmp_path)
    assert dlg.template.count() >= 3 and "Vierge" in dlg.template.itemText(0)
    dlg.number.setText("U A1234")
    v = dlg.values()
    assert v["path"] == tmp_path / "U_A1234.drawio" and v["number"] == "U A1234"
    props = PropertiesDialog(load_project().title_block)
    props.edits["title"].setText("Titre")
    props.company.setPlainText("Ligne 1\n\nLigne 2")
    assert props.values()["title"] == "Titre" and props.values()["company"] == ["Ligne 1", "Ligne 2"]
    testing.dispose(dlg, props)


def test_start_dialog_buttons_fit_their_text(tmp_path, monkeypatch):
    monkeypatch.setenv("QTSOCLE_DATA_DIR", str(tmp_path / "data"))
    from qtsocle import testing
    from wabdrawio.app.window import StartDialog
    testing.get_app()
    dlg = StartDialog()
    for b in dlg.buttons.values():
        assert b.minimumWidth() >= b.fontMetrics().horizontalAdvance(b.text())
    assert dlg.minimumWidth() >= sum(b.minimumWidth() for b in dlg.buttons.values())
    dlg.buttons["open"].click()
    assert dlg.choice == "open"
    testing.dispose(dlg)
