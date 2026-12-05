"""J8 : import de cartes — export CSV Zuken (fictif), schéma PDF vectoriel (fabriqué par le
test), brouillon, carte, enregistrement, dialogue de vérification (sans écran)."""
import os
from pathlib import Path

import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from wabdrawio.board_import import (assign_types, board_yaml, differences, from_zuken_csv, guess_type,
                                    retained_name, save_board, to_board)
from wabdrawio.library import load_library
from wabdrawio.library_store import LibraryConflict
from wabdrawio.model import PinKind

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "library"
CSV = ROOT / "tests" / "data" / "zuken_pins_fictif.csv"


# ---------------------------------------------------------------- CSV Zuken
def test_name_rule():
    assert retained_name("LCD_D[0]", "SIGN007174") == ("LCD_D[0]", "")
    assert retained_name("", "VLED") == ("VLED", "")
    assert retained_name("", "SIGN007176") == ("", "nom automatique (SIGN007176)")
    assert retained_name("", "") == ("", "sans nom")


def test_zuken_csv_draft():
    d = from_zuken_csv(CSV)
    assert [c.ref for c in d.connectors] == ["CN1", "J2"]                    # R1 écarté
    assert "R1" in d.warnings[0]
    cn1 = {p.n: p for p in d.connector("CN1").pins}
    assert len(cn1) == 16 and cn1["1"].name == "VLED" and cn1["13"].name == "LCD_D[0]"
    assert cn1["14"].name == "LCD_D[2]" and cn1["15"].name == "LCD_D[1]"     # ordre de la carte respecté
    assert cn1["16"].name == "" and "SIGN007176" in cn1["16"].flag
    only = from_zuken_csv(CSV, components=["R1"])
    assert [c.ref for c in only.connectors] == ["R1"]
    with pytest.raises(ValueError):
        from_zuken_csv(CSV, {"pin": "Broche"})


def test_types_board_and_yaml(tmp_path):
    lib = load_library([LIB])
    assert guess_type(lib, 10, "HEADER HE10 10-PTS") == "HE10_10"
    assert guess_type(lib, 16, "") == ""                                     # ambigu : au choix de l'utilisateur
    assert guess_type(lib, 3, "") == "D3100_1x3"
    d = from_zuken_csv(CSV)
    assign_types(d, lib)
    with pytest.raises(ValueError):
        to_board(d)                                                          # CN1 : type à choisir
    d.connector("CN1").type_id = "HE10_16"
    d.board_id, d.name, d.prefix = "TEST-ZK", "Carte d'essai Zuken", "ZK"
    board = to_board(d)
    pin16 = board.connector("CN1").pin("16")
    assert pin16.name == "" and pin16.kind == PinKind.SIGNAL                  # sans nom : signal, pas NC
    path = save_board(tmp_path, board, lib, source=str(CSV))
    back = load_library([tmp_path]).boards["TEST-ZK"]
    assert back.model_dump() == board.model_dump()                           # aller-retour exact
    assert "pins_text" in path.read_text(encoding="utf-8")
    assert differences(load_library([tmp_path]), board) == ["identique à la carte en bibliothèque"]
    with pytest.raises(LibraryConflict):
        save_board(tmp_path, board, load_library([tmp_path]))
    d.connector("CN1").pins[0].name = "VLED_A"
    changed = to_board(d)
    assert any("VLED_A" in x for x in differences(load_library([tmp_path]), changed))
    save_board(tmp_path, changed, load_library([tmp_path]), overwrite=True)
    assert list((tmp_path / "_corbeille").rglob("TEST-ZK.yaml"))


# ---------------------------------------------------------------- schéma PDF
@pytest.fixture(scope="module")
def schematic(tmp_path_factory):
    pytest.importorskip("matplotlib")
    pytest.importorskip("pdfminer")
    pytest.importorskip("pypdfium2")
    return make_schematic(tmp_path_factory.mktemp("pdf") / "999999_A00.pdf")


def make_schematic(path: Path) -> Path:
    """Schéma fictif au motif des schémas Zuken : légende, puis un symbole par broche
    (repère, numéro à côté, nom du signal dessous) ; un repère à caractères espacés."""
    import matplotlib as mpl
    mpl.use("Agg")
    import matplotlib.pyplot as plt
    mpl.rcParams["pdf.fonttype"] = 42
    fig = plt.figure(figsize=(8.27, 5.83))                     # A5 paysage, en points : 595 x 420
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 595)
    ax.set_ylim(0, 420)
    ax.axis("off")
    kw = dict(fontsize=7, family="DejaVu Sans", va="bottom", ha="left")
    ax.text(40, 395, "J1", **kw)
    ax.text(70, 395, "HEADER HE10 10-PTS", **kw)
    ax.text(40, 380, "J2", **kw)
    ax.text(70, 380, "CPC CONNECTOR 16-PTS", **kw)
    names = ["+24V", "0V", "CAN_H", "CAN_L", "SHIELD"]
    for i, name in enumerate(names):
        y = 330 - 30 * i
        ax.text(100, y, "J1", **kw)
        ax.text(120, y - 1, str(i + 1), **kw)                  # numéro à droite du repère
        ax.text(95, y - 8, name, **kw)                         # nom du signal dessous
        ax.plot([80, 95], [y - 4, y - 4], color="k", lw=0.5)
    for i, (n, name) in enumerate([("A1", "RELAY_1"), ("A2", "RELAY_2"), ("B1", "")]):
        y = 330 - 30 * i
        ax.text(300, y, "J 2", **kw)                           # caractères espacés
        ax.text(282, y - 1, n, **kw)                           # numéro à gauche
        if name:
            ax.text(300, y - 8, name, **kw)
    ax.text(100, 150, "J1", **kw)                              # broche 2 redessinée, autre nom : conflit
    ax.text(120, 149, "2", **kw)
    ax.text(95, 142, "GND", **kw)
    fig.savefig(path)
    plt.close(fig)
    return path


def test_pdf_extraction(schematic):
    from wabdrawio.pdf_board import from_schematic_pdf
    d = from_schematic_pdf(schematic)
    assert [c.ref for c in d.connectors] == ["J1", "J2"] and d.schematic == "999999"
    j1 = {p.n: p for p in d.connector("J1").pins}
    assert {n: p.name for n, p in j1.items()} == {"1": "+24V", "2": "0V", "3": "CAN_H", "4": "CAN_L", "5": "SHIELD"}
    assert "conflit" in j1["2"].flag and j1["1"].box[0] == 0
    assert d.connector("J1").hint == "HEADER HE10 10-PTS"
    j2 = {p.n: p for p in d.connector("J2").pins}
    assert j2["A1"].name == "RELAY_1" and j2["A2"].name == "RELAY_2"
    assert j2["B1"].name == "" and j2["B1"].flag == "sans nom"
    assign_types(d, load_library([LIB]))
    assert d.connector("J1").type_id == "HE10_10" and d.connector("J2").type_id == "CPC_16_SS17"


def test_pdf_preview_and_errors(schematic, tmp_path):
    from wabdrawio.pdf_board import PdfBoardError, from_schematic_pdf, render_region
    d = from_schematic_pdf(schematic)
    p = d.connector("J1").pins[0]
    img = render_region(schematic, p.box[0], p.box[1:], margin=20, scale=2)
    assert img.width > 40 and img.height > 20
    bad = tmp_path / "pas_un.pdf"
    bad.write_bytes(b"%PDF-1.4 abime")
    with pytest.raises(PdfBoardError):
        from_schematic_pdf(bad)


# ---------------------------------------------------------------- dialogue (sans écran)
def test_import_dialog_offscreen(schematic, tmp_path, monkeypatch):
    monkeypatch.setenv("QTSOCLE_DATA_DIR", str(tmp_path / "data"))
    from qtsocle import testing
    from wabdrawio.app.board_import_dialog import BoardImportDialog, ColumnsDialog
    from wabdrawio.pdf_board import from_schematic_pdf
    testing.get_app()
    lib = load_library([LIB])
    dlg = BoardImportDialog(from_schematic_pdf(schematic), lib, tmp_path / "biblio", schematic)
    assert dlg.conns.topLevelItemCount() == 2 and dlg.type_boxes["J1"].currentData() == "HE10_10"
    dlg.board_id.setText("999999-A")
    dlg.prefix.setText("TS")
    dlg.conns.setCurrentItem(dlg.conns.topLevelItem(0))
    assert dlg.pins.rowCount() == 5
    dlg.pins.selectRow(1)
    dlg.mark_checked()                                           # nom lu confirmé (conflit tranché)
    assert dlg.draft.connector("J1").flagged == 0 and dlg.draft.connector("J1").sorted_pins()[1].name == "0V"
    dlg.conns.setCurrentItem(dlg.conns.topLevelItem(1))
    dlg.pins.item(2, 1).setText("RELAY_COM")                     # broche sans nom complétée
    assert dlg.draft.connector("J2").flagged == 0
    dlg.conns.setCurrentItem(dlg.conns.topLevelItem(0))
    dlg.pins.selectRow(0)
    assert dlg.image.pixmap() is not None and not dlg.image.pixmap().isNull()
    assert dlg.compare() == []                                   # carte nouvelle
    board = dlg.board()
    assert board.id == "999999-A" and board.default_prefix == "TS" and board.schematic == "999999"
    cols = ColumnsDialog(["Comp", "Broche", "Nom"])
    cols.combos["component"].setCurrentIndex(1)
    assert cols.columns()["component"] == "Comp"
    testing.dispose(dlg, cols)


def test_yaml_is_readable():
    d = from_zuken_csv(CSV)
    d.connector("CN1").type_id = "HE10_16"
    d.connector("J2").type_id = "D3100_1x3"
    d.board_id = "X"
    text = board_yaml(to_board(d), str(CSV))
    data = yaml.safe_load(text)["board_type"]
    assert data["connectors"][0]["pins_text"].splitlines()[0] == "1 VLED"
    assert data["connectors"][0]["pins"] == [{"n": "16", "name": "", "kind": "signal"}]


def test_reimport_keeps_curated_connector_data(tmp_path):
    """Réimporter une carte existante ne remplace que le brochage."""
    lib = load_library([LIB])
    base = lib.boards["DEMO-IO"]
    d = from_zuken_csv(CSV)
    d.board_id = "DEMO-IO"
    first = base.connectors[0]
    d.connectors[0].ref = first.ref                       # même repère qu'un connecteur existant
    assign_types(d, lib)
    assert d.connectors[0].type_id == first.type
    d.connector("J2").type_id = "D3100_1x3"
    board = to_board(d, base)
    kept = board.connector(first.ref)
    assert kept.layout == first.layout and kept.function == first.function and kept.type == first.type
    assert [p.name for p in kept.pins][:2] == ["VLED", "VLED"]
    assert board.name == base.name and board.default_prefix == base.default_prefix
    assert {c.ref for c in base.connectors} <= {c.ref for c in board.connectors}   # rien de perdu
