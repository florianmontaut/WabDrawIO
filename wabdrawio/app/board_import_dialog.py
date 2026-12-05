"""Dialogue de vérification d'une carte importée (export Zuken CSV ou schéma PDF), jalon J8.

    en haut      référence, schéma, révision, désignation, repère proposé
    à gauche     connecteurs : à importer (case), broches, signalements, type
    à droite     broches du connecteur choisi : numéro, nom (modifiable), signalement,
                 origine ; pour un PDF, aperçu du schéma autour de la broche choisie
    en bas       avertissements, écarts avec la carte déjà en bibliothèque, Enregistrer

L'import propose, l'utilisateur vérifie : rien n'est écrit avant « Enregistrer ».
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6 import QtCore, QtGui, QtWidgets

from ..board_import import (ZUKEN_COLUMNS, BoardDraft, assign_types, differences, from_zuken_csv, save_board,
                            to_board)
from ..importers import read_table
from ..library_store import LibraryConflict
from ..model import Library

FLAG_COLOR = QtGui.QColor("#FCE4D6")


class ColumnsDialog(QtWidgets.QDialog):
    """Colonnes d'un export dont les noms diffèrent de ceux de Zuken (autre version, autre CAO)."""

    def __init__(self, header: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Colonnes de l'export")
        form = QtWidgets.QFormLayout()
        self.combos = {}
        labels = {"component": "Repère du composant", "pin": "Numéro de broche",
                  "enet": "Nom de signal (Enet)", "net": "Net"}
        for key, label in labels.items():
            cb = QtWidgets.QComboBox()
            cb.addItem("(aucune)", "")
            for h in header:
                cb.addItem(h, h)
            guess = next((h for h in header if h.lower() == ZUKEN_COLUMNS[key].lower()), "")
            cb.setCurrentIndex(max(0, cb.findData(guess)))
            form.addRow(label, cb)
            self.combos[key] = cb
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel("Associer les colonnes du fichier :"))
        lay.addLayout(form)
        lay.addWidget(buttons)
        from .widgets import fit_buttons
        fit_buttons(self)

    def columns(self) -> dict[str, str]:
        return {k: cb.currentData() or f"__absent_{k}__" for k, cb in self.combos.items()}


class BoardImportDialog(QtWidgets.QDialog):
    def __init__(self, draft: BoardDraft, lib: Library, folder: Path, pdf: Optional[Path] = None, parent=None):
        super().__init__(parent)
        self.draft, self.lib, self.folder, self.pdf = draft, lib, Path(folder), pdf
        self.saved: Optional[Path] = None
        self.setWindowTitle(f"Importer une carte — {Path(draft.source).name}")
        assign_types(draft, lib)

        self.board_id = QtWidgets.QLineEdit(draft.board_id)
        self.schematic = QtWidgets.QLineEdit(draft.schematic)
        self.revision = QtWidgets.QLineEdit(draft.revision)
        self.name = QtWidgets.QLineEdit(draft.name)
        self.prefix = QtWidgets.QLineEdit(draft.prefix)
        self.board_id.setPlaceholderText("référence d'assemblage, ex. 586675")
        self.board_id.setToolTip("Carte déjà en bibliothèque : seul le brochage est remplacé "
                                 "(type, disposition, fonction des connecteurs conservés)")
        self.board_id.editingFinished.connect(self._known_board)
        self.prefix.setPlaceholderText("ex. LV")
        top = QtWidgets.QGridLayout()
        for i, (label, w) in enumerate((("Référence", self.board_id), ("Schéma", self.schematic),
                                        ("Révision", self.revision), ("Désignation", self.name),
                                        ("Repère proposé", self.prefix))):
            top.addWidget(QtWidgets.QLabel(label), i // 3, 2 * (i % 3))
            top.addWidget(w, i // 3, 2 * (i % 3) + 1)

        self.conns = QtWidgets.QTreeWidget()
        self.conns.setHeaderLabels(["Connecteur", "Broches", "À vérifier", "Type"])
        self.conns.setRootIsDecorated(False)
        types = sorted(lib.connector_types.values(), key=lambda ct: (ct.family, ct.id))
        self.type_boxes = {}
        for c in draft.connectors:
            it = QtWidgets.QTreeWidgetItem([c.ref, str(len(c.pins)), str(c.flagged) if c.flagged else "", ""])
            it.setFlags(it.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.CheckState.Checked if c.include else QtCore.Qt.CheckState.Unchecked)
            if c.hint:
                it.setToolTip(0, f"Lu sur le document : {c.hint}")
            self.conns.addTopLevelItem(it)
            cb = QtWidgets.QComboBox()
            cb.addItem("(à choisir)", "")
            for ct in types:
                if not ct.fluid and ct.n_points >= len(c.pins):
                    cb.addItem(f"{ct.label} [{ct.id}]", ct.id)
            cb.setCurrentIndex(max(0, cb.findData(c.type_id)))
            cb.currentIndexChanged.connect(lambda _=0, conn=c, box=cb: setattr(conn, "type_id", box.currentData()))
            self.conns.setItemWidget(it, 3, cb)
            self.type_boxes[c.ref] = cb
        self.conns.itemSelectionChanged.connect(self._show_connector)
        self.conns.itemChanged.connect(self._include_changed)
        for col in range(3):
            self.conns.resizeColumnToContents(col)

        self.pins = QtWidgets.QTableWidget(0, 4)
        self.pins.setHorizontalHeaderLabels(["N°", "Nom", "À vérifier", "Origine"])
        self.pins.verticalHeader().hide()
        self.pins.horizontalHeader().setStretchLastSection(True)
        self.pins.itemChanged.connect(self._pin_edited)
        self.pins.itemSelectionChanged.connect(self._preview)
        self.image = QtWidgets.QLabel("Aperçu du schéma" if pdf else "")
        self.image.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumHeight(180 if pdf else 0)
        self.image.setVisible(pdf is not None)
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.pins, 2)
        self.ok_btn = QtWidgets.QPushButton("Marquer vérifiée(s)")
        self.ok_btn.setToolTip("Le nom lu est le bon : retire le signalement des broches choisies")
        self.ok_btn.clicked.connect(self.mark_checked)
        rl.addWidget(self.ok_btn, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        rl.addWidget(self.image, 1)
        split = QtWidgets.QSplitter()
        split.addWidget(self.conns)
        split.addWidget(right)
        split.setSizes([430, 470])

        self.notes = QtWidgets.QLabel()
        self.notes.setWordWrap(True)
        self.notes.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setText("Enregistrer dans ma bibliothèque")
        self.check_btn = buttons.addButton("Comparer à la bibliothèque", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.check_btn.clicked.connect(self.compare)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        lay.addWidget(self.notes)
        lay.addWidget(buttons)
        from .widgets import fit_buttons
        fit_buttons(self)
        self.resize(1000, 680)
        self._notes()
        if self.conns.topLevelItemCount():
            self.conns.setCurrentItem(self.conns.topLevelItem(0))

    # ------------------------------------------------------------ affichage
    def _current(self):
        items = self.conns.selectedItems()
        return self.draft.connector(items[0].text(0)) if items else None

    def _show_connector(self):
        c = self._current()
        self.pins.blockSignals(True)
        self.pins.setRowCount(0)
        if c:
            for p in c.sorted_pins():
                r = self.pins.rowCount()
                self.pins.insertRow(r)
                cells = [QtWidgets.QTableWidgetItem(p.n), QtWidgets.QTableWidgetItem(p.name),
                         QtWidgets.QTableWidgetItem(p.flag), QtWidgets.QTableWidgetItem(p.source)]
                for k, cell in enumerate(cells):
                    if k != 1:
                        cell.setFlags(cell.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                    if p.flag:
                        cell.setBackground(FLAG_COLOR)
                    self.pins.setItem(r, k, cell)
            self.pins.resizeColumnsToContents()
        self.pins.blockSignals(False)
        self._preview()

    def _pin_edited(self, cell):
        c = self._current()
        if not c or cell.column() != 1:
            return
        n = self.pins.item(cell.row(), 0).text()
        pin = next(p for p in c.pins if p.n == n)
        pin.name = cell.text().strip()
        self._clear_flag(c, cell.row())                       # corrigée par l'utilisateur
        self._notes()

    def _clear_flag(self, c, row: int):
        n = self.pins.item(row, 0).text()
        pin = next(p for p in c.pins if p.n == n)
        if not pin.flag:
            return
        pin.flag = ""
        self.pins.blockSignals(True)
        for k in range(4):
            self.pins.item(row, k).setBackground(QtGui.QBrush())
        self.pins.item(row, 2).setText("")
        self.pins.blockSignals(False)
        items = self.conns.selectedItems()
        if items:
            items[0].setText(2, str(c.flagged) if c.flagged else "")

    def mark_checked(self):
        c = self._current()
        if not c:
            return
        for row in sorted({i.row() for i in self.pins.selectedItems()}):
            self._clear_flag(c, row)
        self._notes()

    def _include_changed(self, item, column):
        if column == 0:
            c = self.draft.connector(item.text(0))
            if c:
                c.include = item.checkState(0) == QtCore.Qt.CheckState.Checked

    def _preview(self):
        if not self.pdf:
            return
        c = self._current()
        if not c:
            return
        rows = {i.row() for i in self.pins.selectedItems()}
        pins = c.sorted_pins()
        chosen = [pins[r] for r in rows if r < len(pins)] or pins
        boxes = [p.box for p in chosen if p.box]
        if not boxes:
            self.image.setText("Pas d'aperçu pour ce connecteur")
            return
        page = boxes[0][0]
        boxes = [b for b in boxes if b[0] == page]
        region = (min(b[1] for b in boxes), min(b[2] for b in boxes), max(b[3] for b in boxes), max(b[4] for b in boxes))
        try:
            from ..pdf_board import render_region
            marks = tuple(b[1:] for b in boxes) if len(chosen) < len(pins) else ()
            img = render_region(self.pdf, page, region, margin=30, scale=2.5 if len(chosen) <= 2 else 1.5,
                                highlight=marks)
        except Exception as exc:          # aperçu facultatif
            self.image.setText(f"Aperçu indisponible : {exc}")
            return
        data = img.convert("RGB").tobytes("raw", "RGB")
        qimg = QtGui.QImage(data, img.width, img.height, 3 * img.width, QtGui.QImage.Format.Format_RGB888).copy()
        pix = QtGui.QPixmap.fromImage(qimg)
        self.image.setPixmap(pix.scaled(self.image.width(), max(180, self.image.height()),
                                        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                        QtCore.Qt.TransformationMode.SmoothTransformation))

    def _known_board(self):
        """Référence d'une carte existante : reprendre ses types de connecteurs et son identité."""
        self._sync()
        base = self.lib.boards.get(self.draft.board_id)
        if base is None:
            return
        for c in self.draft.connectors:
            known = base.connector(c.ref)
            box = self.type_boxes.get(c.ref)
            if known is not None and box is not None and box.findData(known.type) >= 0:
                box.setCurrentIndex(box.findData(known.type))
        for edit, value in ((self.name, base.title("fr")), (self.prefix, base.default_prefix),
                            (self.schematic, base.schematic or ""), (self.revision, base.revision or "")):
            if not edit.text().strip():
                edit.setText(value)
        self._notes(f"Carte {base.id} déjà en bibliothèque : seul le brochage sera remplacé.")

    def _sync(self):
        d = self.draft
        d.board_id, d.schematic = self.board_id.text().strip(), self.schematic.text().strip()
        d.revision, d.name, d.prefix = self.revision.text().strip(), self.name.text().strip(), self.prefix.text().strip()

    def _notes(self, extra: str = ""):
        flagged = sum(c.flagged for c in self.draft.connectors if c.include)
        parts = list(self.draft.warnings)
        if flagged:
            parts.append(f"{flagged} broche(s) à vérifier (surlignées) : compléter ou corriger le nom.")
        if extra:
            parts.append(extra)
        self.notes.setText("\n".join(parts) or "Rien à signaler.")

    # ------------------------------------------------------------ actions
    def board(self):
        self._sync()
        return to_board(self.draft, self.lib.boards.get(self.draft.board_id))

    def compare(self) -> list[str]:
        try:
            diff = differences(self.lib, self.board())
        except ValueError as exc:
            self._notes(str(exc))
            return []
        self._notes("Nouvelle carte (absente de la bibliothèque)." if not diff else
                    "Écarts avec la carte en bibliothèque : " + " ; ".join(diff[:12])
                    + (f" ; … (+{len(diff) - 12})" if len(diff) > 12 else ""))
        return diff

    def save(self):
        try:
            board = self.board()
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Importer une carte", str(exc))
            return
        flagged = sum(c.flagged for c in self.draft.connectors if c.include)
        if flagged and QtWidgets.QMessageBox.question(
                self, "Importer une carte", f"{flagged} broche(s) restent à vérifier. Enregistrer quand même ?") \
                != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        try:
            self.saved = save_board(self.folder, board, self.lib, source=self.draft.source)
        except LibraryConflict as exc:
            diff = differences(self.lib, board)
            text = f"{exc}.\n\nÉcarts : " + ("; ".join(diff[:10]) or "aucun") + \
                   "\n\nRemplacer ? (l'ancienne version de ma bibliothèque part dans la corbeille)"
            if QtWidgets.QMessageBox.question(self, "Importer une carte", text) \
                    != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            self.saved = save_board(self.folder, board, self.lib, overwrite=True, source=self.draft.source)
        self.accept()


def import_board(parent, kind: str, lib: Library, folder: Path, start: Path) -> tuple[Optional[Path], Optional[Path]]:
    """Choix du fichier, lecture (CSV Zuken ou schéma PDF), vérification, enregistrement.
    Renvoie (carte enregistrée, fichier source)."""
    flt = "Export Zuken (*.csv *.txt *.xlsx)" if kind == "csv" else "Schéma PDF (*.pdf)"
    path, _ = QtWidgets.QFileDialog.getOpenFileName(parent, "Importer une carte", str(start), flt)
    if not path:
        return None, None
    path = Path(path)
    try:
        if kind == "csv":
            try:
                draft = from_zuken_csv(path)
            except ValueError:
                rows = read_table(path)
                if not rows:
                    raise
                cols = ColumnsDialog(list(rows[0]), parent)
                if cols.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    return None, path
                draft = from_zuken_csv(path, cols.columns())
        else:
            from ..pdf_board import from_schematic_pdf
            draft = from_schematic_pdf(path)
    except ValueError as exc:
        QtWidgets.QMessageBox.warning(parent, "Importer une carte", str(exc))
        return None, path
    dlg = BoardImportDialog(draft, lib, folder, path if kind == "pdf" else None, parent)
    if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
        return dlg.saved, path
    return None, path
