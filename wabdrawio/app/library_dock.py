"""Catalogue de la bibliothèque (panneau de la fenêtre) et ses dialogues (jalon J7).

    Catalogue        cartes et équipements, connecteurs et raccords ; filtre ; origine
                     (bibliothèque livrée, ma bibliothèque, copie du plan) ; « ● » : posé
    Insérer          carte (câblage ou synoptique) ou connecteur seul (repère, fonction,
                     emplacement, noms des broches facultatifs)
    Nouveau connecteur…   générateur par famille (M12, SUB-D, Han D…), enregistré dans
                     « ma bibliothèque »
    Dériver…         variante d'un type existant (ex. version mâle)
    Mettre à jour le plan…   différences entre les copies du plan et la bibliothèque,
                     reprise des objets cochés

Les insertions passent par la page (draw.io) : le plan affiché et le fichier restent
synchrones.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, Optional

from PyQt6 import QtCore, QtGui, QtWidgets

from ..connector_gen import FAMILIES, GENDERS, derive, generate
from ..drawio.core import read_models
from ..library_store import LibraryConflict, save_connector_type
from ..model import ConnectorType, template_pins
from ..plan_library import embedded, library_changes, used_ids

ROLE_KEY = QtCore.Qt.ItemDataRole.UserRole


def _origin(path: Optional[str], user_dir: Path) -> str:
    if not path:
        return "plan"
    try:
        Path(path).resolve().relative_to(Path(user_dir).resolve())
        return "perso"
    except ValueError:
        return "livrée"


class LibraryDock(QtWidgets.QDockWidget):
    """Panneau du catalogue ; `controller` fournit l'état (plan, bibliothèque) et la page."""

    def __init__(self, controller, parent=None):
        super().__init__("Bibliothèque", parent)
        self.c = controller
        self.setObjectName("bibliotheque")
        self.setAllowedAreas(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
                             | QtCore.Qt.DockWidgetArea.RightDockWidgetArea)
        body = QtWidgets.QWidget()
        bar = QtWidgets.QToolBar()
        bar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.act_wiring = bar.addAction("Câblage", lambda: self.insert("detailed"))
        self.act_synoptic = bar.addAction("Synoptique", lambda: self.insert("simplified"))
        self.act_wiring.setToolTip("Insérer l'objet choisi sur le plan de câblage")
        self.act_synoptic.setToolTip("Insérer la carte choisie sur le synoptique")
        bar.addSeparator()
        self.act_new = bar.addAction("Nouveau…", self.new_connector)
        self.act_new.setToolTip("Nouveau type de connecteur (générateur par famille)")
        self.act_derive = bar.addAction("Dériver…", self.derive_connector)
        self.act_derive.setToolTip("Variante du connecteur choisi (ex. version mâle)")
        # actions secondaires : menu contextuel du catalogue
        self.act_file = QtGui.QAction("Ouvrir le fichier YAML", self, triggered=self.open_file)
        self.act_refresh = QtGui.QAction("Actualiser", self, triggered=self.refresh)
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filtrer (référence, désignation, famille)")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Objet", "Référence", "Origine"])
        self.tree.setToolTip("Origine : livrée (avec l'application), perso (ma bibliothèque), "
                             "plan (copie conservée dans le plan seulement) ; ● : posé dans le plan")
        head = self.tree.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.itemSelectionChanged.connect(self._selection)
        self.tree.itemDoubleClicked.connect(lambda *_: self.insert("detailed"))
        self.info = QtWidgets.QLabel()
        self.info.setWordWrap(True)
        lay = QtWidgets.QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(bar)
        lay.addWidget(self.filter)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.info)
        self.setWidget(body)
        self.refresh()

    # ------------------------------------------------------------ contenu
    def refresh(self):
        state = self.c.state
        lib = state.raw_library()
        try:
            pages = read_models(state.plan)
        except Exception:      # plan illisible : catalogue seul
            pages = []
        copies = embedded(pages)
        used_b, used_t = used_ids(pages, state.project())
        user_dir = self.c.settings.library_dir
        self.tree.clear()
        groups = {}
        for key, title in (("board", "Cartes et équipements"), ("type", "Connecteurs et raccords")):
            g = QtWidgets.QTreeWidgetItem([title])
            g.setFlags(g.flags() & ~QtCore.Qt.ItemFlag.ItemIsSelectable)
            f = g.font(0)
            f.setBold(True)
            g.setFont(0, f)
            self.tree.addTopLevelItem(g)
            groups[key] = g
        boards = {**{k: v for k, v in copies.boards.items()}, **lib.boards}
        for bid, b in sorted(boards.items(), key=lambda kv: kv[1].title("fr").lower()):
            src = lib.sources.get(f"board:{bid}") if bid in lib.boards else None
            mark = "● " if bid in used_b else ""
            item = QtWidgets.QTreeWidgetItem([mark + b.title("fr"), bid, _origin(src, user_dir)])
            item.setData(0, ROLE_KEY, json.dumps({"kind": "board", "id": bid, "prefix": b.default_prefix,
                                                  "source": src or "", "n": len(b.connectors)}))
            item.setToolTip(0, f"{b.title('fr')} — {len(b.connectors)} connecteur(s)"
                               + (" — posée dans le plan" if mark else ""))
            groups["board"].addChild(item)
        types = {**copies.connector_types, **lib.connector_types}
        for tid, ct in sorted(types.items(), key=lambda kv: (kv[1].family.lower(), kv[0])):
            src = lib.sources.get(f"type:{tid}") if tid in lib.connector_types else None
            mark = "● " if tid in used_t else ""
            item = QtWidgets.QTreeWidgetItem([mark + ct.label, tid, _origin(src, user_dir)])
            item.setData(0, ROLE_KEY, json.dumps({"kind": "type", "id": tid, "source": src or ""}))
            item.setToolTip(0, f"{ct.label} — {ct.family} · {ct.n_points} pts" + (f" · {ct.domain}" if ct.fluid else ""))
            groups["type"].addChild(item)
        for g in groups.values():
            g.setExpanded(True)
            g.setText(0, f"{g.text(0)} ({g.childCount()})")
        self._lib, self._types = lib, types
        self._apply_filter(self.filter.text())
        self._selection()

    def _menu(self, pos):
        menu = QtWidgets.QMenu(self)
        for act in (self.act_wiring, self.act_synoptic, None, self.act_derive, self.act_file, None, self.act_refresh):
            menu.addSeparator() if act is None else menu.addAction(act)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _apply_filter(self, text: str):
        words = text.lower().split()
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                it = g.child(j)
                hay = " ".join(it.text(k) for k in range(3)).lower() + " " + (it.toolTip(0) or "").lower()
                it.setHidden(not all(w in hay for w in words))

    def selected(self) -> Optional[dict]:
        items = self.tree.selectedItems()
        if not items or items[0].data(0, ROLE_KEY) is None:
            return None
        return json.loads(items[0].data(0, ROLE_KEY))

    def _selection(self):
        s = self.selected()
        self.act_wiring.setEnabled(s is not None)
        self.act_synoptic.setEnabled(bool(s) and s["kind"] == "board")
        self.act_derive.setEnabled(bool(s) and s["kind"] == "type")
        self.act_file.setEnabled(bool(s) and bool(s["source"]))
        if not s:
            self.info.setText("Choisir un objet ; double-clic : insérer sur le câblage.")
        elif s["kind"] == "board":
            self.info.setText(f"Carte {s['id']} · {s['n']} connecteur(s) · repère proposé {s['prefix']}")
        else:
            ct = self._types.get(s["id"])
            pins = template_pins(ct) if ct else []
            self.info.setText(f"{ct.label if ct else s['id']} · broches {', '.join(p.n for p in pins[:12])}"
                              + ("…" if len(pins) > 12 else ""))

    # ------------------------------------------------------------ actions
    def insert(self, view: str):
        s = self.selected()
        if not s:
            return
        if s["kind"] == "board":
            instance, ok = QtWidgets.QInputDialog.getText(self, "Insérer une carte", "Repère (instance) :",
                                                          text=s["prefix"])
            if ok and instance.strip():
                self.c.run_js(f"wabInsertBoard({json.dumps(s['id'])}, {json.dumps(view)}, "
                              f"{json.dumps(instance.strip())})")
                QtCore.QTimer.singleShot(1500, self.refresh)
            return
        if self.c.state.project_path:
            QtWidgets.QMessageBox.information(self, "Insérer un connecteur",
                                              "Ce plan est piloté par un projet YAML : y déclarer le connecteur "
                                              "(rubrique connectors).")
            return
        ct = self._types[s["id"]]
        project = self.c.state.project()
        dlg = InsertConnectorDialog(ct, project, self)
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.c.run_js(f"wabInsertConnector({json.dumps(dlg.values(), ensure_ascii=False)})")
            QtCore.QTimer.singleShot(1500, self.refresh)

    def new_connector(self, base: Optional[ConnectorType] = None):
        dlg = ConnectorGeneratorDialog(base, self)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        ct = dlg.result_type()
        folder = self.c.ensure_library()
        try:
            path = save_connector_type(folder, ct, self._lib)
        except LibraryConflict as exc:
            answer = QtWidgets.QMessageBox.question(
                self, "Nouveau connecteur", f"{exc}.\n\nRemplacer ? (l'ancienne version part dans la corbeille "
                                            "de la bibliothèque si elle est dans ma bibliothèque)")
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            path = save_connector_type(folder, ct, self._lib, overwrite=True)
        self.c.status(f"Type {ct.id} enregistré : {path}")
        self.refresh()
        self._select(ct.id)

    def derive_connector(self):
        s = self.selected()
        if s and s["kind"] == "type":
            self.new_connector(derive(self._types[s["id"]]))

    def open_file(self):
        s = self.selected()
        if s and s["source"]:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(s["source"]))

    def _select(self, tid: str):
        for i in range(self.tree.topLevelItemCount()):
            g = self.tree.topLevelItem(i)
            for j in range(g.childCount()):
                if g.child(j).text(1) == tid:
                    self.tree.setCurrentItem(g.child(j))
                    return


# --------------------------------------------------------------------------
# Dialogues
# --------------------------------------------------------------------------
def next_ref(project, prefix: str = "J") -> str:
    taken = {c.ref for c in project.external_connectors()} | {t.id for t in project.terminals}
    n = 1
    while f"{prefix}{n}" in taken:
        n += 1
    return f"{prefix}{n}"


class InsertConnectorDialog(QtWidgets.QDialog):
    """Pose d'un connecteur seul : repère, fonction, emplacement, noms des broches (facultatifs)."""

    def __init__(self, ctype: ConnectorType, project, parent=None):
        super().__init__(parent)
        self.ctype = ctype
        self.setWindowTitle(f"Insérer {ctype.label}")
        self.ref = QtWidgets.QLineEdit(next_ref(project, "X" if ctype.fluid else "J"))
        self.ref.setValidator(QtGui.QRegularExpressionValidator(QtCore.QRegularExpression(r"[A-Za-z0-9_.+]+")))
        self.function = QtWidgets.QLineEdit()
        self.location = QtWidgets.QComboBox()
        self.location.setEditable(True)
        self.location.addItem("")
        for loc, label in project.locations.items():
            self.location.addItem(loc, loc)
            self.location.setItemData(self.location.count() - 1, label, QtCore.Qt.ItemDataRole.ToolTipRole)
        self.pins = QtWidgets.QPlainTextEdit("\n".join(f"{p.n} {p.name}".rstrip() for p in template_pins(ctype)))
        self.pins.setToolTip("Une broche par ligne : « numéro nom ». Sans nom, la broche prend le nom de "
                             "l'autre extrémité des fils.")
        form = QtWidgets.QFormLayout()
        form.addRow("Repère", self.ref)
        form.addRow("Fonction", self.function)
        form.addRow("Emplacement", self.location)
        form.addRow("Broches", self.pins)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)
        from .widgets import fit_buttons
        fit_buttons(self)
        self.resize(420, 420)

    def values(self) -> dict:
        lines = [ln.strip() for ln in self.pins.toPlainText().splitlines() if ln.strip()]
        named = any(" " in ln for ln in lines)
        return {"type": self.ctype.id, "ref": self.ref.text().strip(), "function": self.function.text().strip(),
                "location": self.location.currentText().strip(),
                "pins_text": "\n".join(lines) if named or [ln for ln in lines] != [p.n for p in template_pins(self.ctype)]
                else ""}


class ConnectorGeneratorDialog(QtWidgets.QDialog):
    """Nouveau type de connecteur par famille, ou variante d'un type existant."""

    def __init__(self, base: Optional[ConnectorType] = None, parent=None):
        super().__init__(parent)
        self.base = base
        self.setWindowTitle("Dériver un connecteur" if base else "Nouveau connecteur")
        self.family = QtWidgets.QComboBox()
        self.family.addItems(list(FAMILIES))
        self.points = QtWidgets.QComboBox()
        self.points.setEditable(True)
        self.points.setValidator(QtGui.QIntValidator(1, 200))
        self.coding = QtWidgets.QComboBox()
        self.gender = QtWidgets.QComboBox()
        self.gender.addItem("femelle", "F")
        self.gender.addItem("mâle", "M")
        self.gender.addItem("(sans)", "")
        self.manufacturer = QtWidgets.QLineEdit()
        self.mref = QtWidgets.QLineEdit()
        self.article = QtWidgets.QLineEdit()
        self.type_id = QtWidgets.QLineEdit()
        self.caption = QtWidgets.QLineEdit()
        self.preview = QtWidgets.QLabel()
        self.preview.setWordWrap(True)
        self.error = QtWidgets.QLabel()
        self.error.setStyleSheet("color:#C00000")
        self._auto = True
        form = QtWidgets.QFormLayout()
        form.addRow("Famille", self.family)
        form.addRow("Points", self.points)
        form.addRow("Codage", self.coding)
        form.addRow("Genre", self.gender)
        form.addRow("Fabricant", self.manufacturer)
        form.addRow("Réf. fabricant", self.mref)
        form.addRow("Code article", self.article)
        form.addRow("Identifiant", self.type_id)
        form.addRow("Libellé", self.caption)
        form.addRow("Broches", self.preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                                  | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.error)
        lay.addWidget(self.buttons)
        from .widgets import fit_buttons
        fit_buttons(self)
        self.resize(460, 0)
        self.family.currentTextChanged.connect(self._family_changed)
        for w in (self.points, self.coding, self.gender):
            (w.currentTextChanged if isinstance(w, QtWidgets.QComboBox) else w.textChanged).connect(self._update)
        self.points.editTextChanged.connect(self._update)
        if base is not None:
            self._load(base)
        else:
            self.family.setCurrentText("M12")
            self._family_changed("M12")

    def _family_changed(self, name: str):
        fam = FAMILIES[name]
        self.points.blockSignals(True)
        self.points.clear()
        self.points.addItems([str(n) for n in fam.points])
        self.points.blockSignals(False)
        self.coding.blockSignals(True)
        self.coding.clear()
        self.coding.addItems(list(fam.codings))
        self.coding.setEnabled(bool(fam.codings))
        self.coding.blockSignals(False)
        self._update()

    def _load(self, ct: ConnectorType):
        """Variante : champs repris du type de départ (identifiant et libellé recalculés)."""
        if ct.family in FAMILIES:
            self.family.setCurrentText(ct.family)
            self._family_changed(ct.family)
            n = len([p for p in ct.pins if p.n != "PE"]) if ct.pins else ct.n_points
            self.points.setCurrentText(str(n))
            if ct.coding:
                self.coding.setCurrentText(ct.coding)
            g = {"femelle": "F", "mâle": "M"}.get(ct.gender or "", "")
            self.gender.setCurrentIndex(max(0, self.gender.findData(g)))
        self.manufacturer.setText(ct.manufacturer or "")
        self.mref.setText(ct.manufacturer_ref or "")
        self.article.setText(ct.article_code or "")
        self._auto = ct.family in FAMILIES
        self.type_id.setText(ct.id)
        self.caption.setText(ct.caption or "")
        self._update()

    def _make(self) -> ConnectorType:
        if self.base is not None and self.base.family not in FAMILIES:     # type hors générateur : copie
            return self.base.model_copy(update={"id": self.type_id.text().strip() or self.base.id,
                                                "caption": self.caption.text().strip() or None,
                                                "manufacturer": self.manufacturer.text().strip() or None,
                                                "manufacturer_ref": self.mref.text().strip() or None,
                                                "article_code": self.article.text().strip() or None})
        return generate(self.family.currentText(), int(self.points.currentText() or 0),
                        self.gender.currentData() or None, self.coding.currentText() or None,
                        self.manufacturer.text().strip(), self.mref.text().strip(), self.article.text().strip())

    def _update(self, *_):
        try:
            ct = self._make()
        except ValueError as exc:
            self.error.setText(str(exc))
            self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setEnabled(False)
            return
        self.error.setText("")
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setEnabled(True)
        if self._auto:
            self.type_id.setText(ct.id)
            self.caption.setText(ct.caption or "")
        pins = ct.pins or template_pins(ct)
        self.preview.setText(", ".join(p.n for p in pins[:16]) + ("…" if len(pins) > 16 else ""))

    def result_type(self) -> ConnectorType:
        ct = self._make()
        return ct.model_copy(update={"id": self.type_id.text().strip() or ct.id,
                                     "caption": self.caption.text().strip() or ct.caption})

    def _accept(self):
        tid = self.type_id.text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_.+-]+", tid):
            self.error.setText("Identifiant : lettres, chiffres, « _ », « - », « . », « + »")
            return
        self.accept()


class UpdateDialog(QtWidgets.QDialog):
    """Différences entre les copies du plan et la bibliothèque ; reprise des objets cochés."""

    def __init__(self, changes: list, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mettre à jour le plan depuis la bibliothèque")
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Objet", "État"])
        for ch in changes:
            it = QtWidgets.QTreeWidgetItem([ch.label, ch.status])
            it.setData(0, ROLE_KEY, ch.key)
            if ch.updatable:
                it.setFlags(it.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, QtCore.Qt.CheckState.Checked)
            for d in ch.details:
                it.addChild(QtWidgets.QTreeWidgetItem([d, ""]))
            self.tree.addTopLevelItem(it)
            it.setExpanded(len(ch.details) <= 8)
        self.tree.resizeColumnToContents(0)
        text = ("Le plan garde une copie des cartes et connecteurs qu'il utilise. Les objets cochés reprennent "
                "la version de la bibliothèque ; le plan est ensuite régénéré (fils conservés).")
        if not changes:
            text = "Le plan est à jour : ses copies sont identiques à la bibliothèque."
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Mettre à jour")
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(
            any(c.updatable for c in changes))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(label)
        lay.addWidget(self.tree, 1)
        lay.addWidget(buttons)
        from .widgets import fit_buttons
        fit_buttons(self)
        self.resize(640, 420)

    def keys(self) -> list[str]:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable and it.checkState(0) == QtCore.Qt.CheckState.Checked:
                out.append(it.data(0, ROLE_KEY))
        return out


def show_update(parent, state, run_js: Callable[[str], None]) -> None:
    changes = library_changes(state.raw_library(), read_models(state.plan))
    dlg = UpdateDialog(changes, parent)
    if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted and dlg.keys():
        run_js(f"wabLibraryUpdate({json.dumps(dlg.keys())})")
