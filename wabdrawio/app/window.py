"""Fenêtre de l'application (socle qtsocle) : draw.io intégré au centre, menus autour.

    Fichier       Nouveau plan…, Ouvrir…, Plans récents, Propriétés du projet…,
                  Ouvrir le dossier du plan, Quitter
    Bibliothèque  Dossier de la bibliothèque…, Ouvrir le dossier
    Aide          Guide utilisateur, À propos

Le serveur local tourne dans le même processus : changer de plan modifie son état
puis recharge la page. Il n'écoute que sur 127.0.0.1, sur un port libre, et son API
exige le jeton de session transmis à la page.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

# QtWebEngineWidgets doit être importé avant la création de l'application Qt
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWebEngineCore import QWebEnginePage
from PyQt6.QtWebEngineWidgets import QWebEngineView

from .. import __version__
from ..library import load_library
from ..project_store import create_plan, new_project, templates, update_title_block
from .server import ROOT
from .widgets import fit_buttons  # noqa: F401 (réexporté)

APP_NAME = "WABdrawio"
MAX_RECENT = 8
LIBRARY_DIRS = ("connectors", "boards", "projects")


# --------------------------------------------------------------------------
# Emplacements et réglages
# --------------------------------------------------------------------------
def is_frozen() -> bool:
    from qtsocle import paths
    return paths.is_frozen()


def data_dir() -> Path:
    """%APPDATA%\\WABdrawio (exécutable) ; local_data\\app depuis les sources (ignoré par git)."""
    from qtsocle import paths
    return paths.user_data_dir(APP_NAME, dev_root=ROOT / "local_data" / "app")


def default_library_dir() -> Path:
    """Bibliothèque de l'utilisateur : dans ses données (exécutable), local_data (sources)."""
    return data_dir() / "bibliotheque" if is_frozen() else ROOT / "local_data"


def ensure_library(folder: Path) -> Path:
    """Crée l'arborescence d'une bibliothèque (connecteurs, cartes, gabarits de projet)."""
    for sub in LIBRARY_DIRS:
        (folder / sub).mkdir(parents=True, exist_ok=True)
    readme = folder / "LISEZMOI.txt"
    if not readme.exists():
        readme.write_text(
            "Bibliothèque WABdrawio\n\n"
            "connectors/  types de connecteurs et de raccords (YAML, clé connector_types)\n"
            "boards/      une carte ou un équipement par fichier (YAML, clé board_type)\n"
            "projects/    gabarits proposés par « Nouveau plan » (projets YAML)\n", encoding="utf-8")
    return folder


class Settings:
    """Réglages de l'utilisateur (JSON) : plans récents, dossier de la bibliothèque."""

    def __init__(self, path: Optional[Path] = None):
        from qtsocle import settings
        self._io = settings
        self.path = path or data_dir() / "reglages.json"
        self.values = settings.load(self.path, {"recent": [], "library_dir": ""})

    def save(self) -> None:
        self._io.save(self.path, self.values)

    @property
    def library_dir(self) -> Path:
        return Path(self.values.get("library_dir") or default_library_dir())

    @library_dir.setter
    def library_dir(self, folder: Path) -> None:
        self.values["library_dir"] = str(folder)
        self.save()

    def recent(self) -> list[Path]:
        return [Path(p) for p in self.values.get("recent", []) if Path(p).exists()]

    def add_recent(self, plan: Path) -> None:
        plan = str(Path(plan).resolve())
        items = [plan] + [p for p in self.values.get("recent", []) if p != plan]
        self.values["recent"] = items[:MAX_RECENT]
        self.save()


# --------------------------------------------------------------------------
# Dialogues
# --------------------------------------------------------------------------
class NewPlanDialog(QtWidgets.QDialog):
    """Nouveau plan : gabarit, n° de plan, titres, dessinateur, fichier."""

    def __init__(self, roots: list[Path], folder: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nouveau plan")
        self.folder = folder
        self.template = QtWidgets.QComboBox()
        for t in templates(roots):
            self.template.addItem(t.title, str(t.path))
        self.number = QtWidgets.QLineEdit()
        self.number.setPlaceholderText("ex. U A586654")
        self.title_ = QtWidgets.QLineEdit()
        self.subtitle = QtWidgets.QLineEdit()
        self.drawn = QtWidgets.QLineEdit(os.environ.get("USERNAME", "")[:3].upper())
        self.file = QtWidgets.QLineEdit()
        browse = QtWidgets.QPushButton("…")
        browse.clicked.connect(self._browse)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.file)
        row.addWidget(browse)
        self.number.textChanged.connect(self._suggest)
        form = QtWidgets.QFormLayout()
        form.addRow("Gabarit", self.template)
        form.addRow("N° de plan", self.number)
        form.addRow("Titre", self.title_)
        form.addRow("Sous-titre", self.subtitle)
        form.addRow("Dessiné par", self.drawn)
        form.addRow("Fichier", row)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(QtWidgets.QLabel("Le gabarit apporte les catégories de fils, les emplacements et,\n"
                                       "pour un exemple, ses cartes. Le cartouche commence en révision A."))
        lay.addWidget(buttons)
        fit_buttons(self)
        self.resize(520, 0)
        self._suggest()

    def _suggest(self, *_):
        stem = "".join(ch for ch in self.number.text().strip() if ch.isalnum() or ch in "-_ ") or "nouveau_plan"
        self.file.setText(str(self.folder / f"{stem.replace(' ', '_')}.drawio"))

    def _browse(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Fichier du plan", self.file.text(),
                                                        "Plans draw.io (*.drawio)")
        if path:
            self.file.setText(path if path.lower().endswith(".drawio") else path + ".drawio")

    def _accept(self):
        if Path(self.file.text()).exists():
            QtWidgets.QMessageBox.warning(self, "Nouveau plan", "Ce fichier existe déjà : choisir un autre nom.")
            return
        self.accept()

    def values(self) -> dict:
        return {"template": Path(self.template.currentData()) if self.template.currentData() else None,
                "number": self.number.text().strip(), "title": self.title_.text().strip(),
                "subtitle": self.subtitle.text().strip(), "drawn": self.drawn.text().strip(),
                "path": Path(self.file.text())}


class PropertiesDialog(QtWidgets.QDialog):
    """Propriétés du projet enregistrées dans le plan : cartouche."""
    FIELDS = (("drawing_number", "N° de plan"), ("title", "Titre"), ("subtitle", "Sous-titre"),
              ("drawn", "Dessiné par"), ("checked", "Vérifié par"), ("approved", "Approuvé par"),
              ("date", "Date"))

    def __init__(self, title_block, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Propriétés du projet")
        form = QtWidgets.QFormLayout()
        self.edits = {}
        for key, label in self.FIELDS:
            self.edits[key] = QtWidgets.QLineEdit(str(getattr(title_block, key) or ""))
            form.addRow(label, self.edits[key])
        self.company = QtWidgets.QPlainTextEdit("\n".join(title_block.company))
        self.company.setFixedHeight(70)
        form.addRow("Société (lignes)", self.company)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                             | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)
        fit_buttons(self)
        self.resize(460, 0)

    def values(self) -> dict:
        out = {k: e.text().strip() for k, e in self.edits.items()}
        out["company"] = [line for line in self.company.toPlainText().splitlines() if line.strip()]
        return out


class StartDialog(QtWidgets.QDialog):
    """Accueil sans plan : nouveau plan, ouvrir, ou plan d'essai."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.choice = "scratch"
        text = QtWidgets.QLabel("<b>Aucun plan ouvert.</b><br><br>Créer un nouveau plan à partir "
                                "d'un gabarit, ou ouvrir un plan existant.")
        text.setWordWrap(True)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.buttons = {}
        for key, label in (("new", "Nouveau plan…"), ("open", "Ouvrir…"), ("scratch", "Plan d'essai")):
            b = QtWidgets.QPushButton(label)
            b.clicked.connect(lambda _=False, k=key: self._choose(k))
            row.addWidget(b)
            self.buttons[key] = b
        self.buttons["new"].setDefault(True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(text)
        lay.addSpacing(8)
        lay.addLayout(row)
        m = lay.contentsMargins()
        self.setMinimumWidth(fit_buttons(self) + row.spacing() * 3 + m.left() + m.right())

    def _choose(self, key: str):
        self.choice = key
        self.accept()


def ask_start(parent=None) -> str:
    """Accueil sans plan : « new », « open » ou « scratch »."""
    dlg = StartDialog(parent)
    dlg.exec()
    return dlg.choice


# --------------------------------------------------------------------------
# Fenêtre
# --------------------------------------------------------------------------
class LocalOnlyPage(QWebEnginePage):
    """N'affiche que l'application locale ; tout autre lien part dans le navigateur."""

    def __init__(self, origin: str, debug: bool, parent=None):
        super().__init__(parent)
        self.origin, self.debug = origin, debug

    def acceptNavigationRequest(self, target, nav_type, is_main_frame):
        u = target.toString()
        if u.startswith(self.origin) or u.startswith(("about:", "data:", "blob:")):
            return True
        if self.debug:
            print(f"[navigation refusée] {u}", flush=True)
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QtGui.QDesktopServices.openUrl(target)
        return False

    def javaScriptConsoleMessage(self, level, message, line, source):
        if self.debug:
            print(f"[console {level.name}] {message} ({source}:{line})", flush=True)

    def createWindow(self, _type):  # pas de fenêtres popup
        return None


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, url: str, debug: bool = False):
        super().__init__()
        self.url = url
        self.view = QWebEngineView()
        self.page = LocalOnlyPage(url.split("/?")[0].rstrip("/"), debug, self.view)
        self.view.setPage(self.page)
        self.setCentralWidget(self.view)
        self.resize(1600, 950)

        bar = self.menuBar()
        f = bar.addMenu("&Fichier")
        self.act_new = f.addAction("&Nouveau plan…")
        self.act_new.setShortcut(QtGui.QKeySequence.StandardKey.New)
        self.act_open = f.addAction("&Ouvrir…")
        self.act_open.setShortcut(QtGui.QKeySequence.StandardKey.Open)
        self.menu_recent = f.addMenu("Plans &récents")
        f.addSeparator()
        self.act_props = f.addAction("&Propriétés du projet…")
        self.act_folder = f.addAction("Ouvrir le &dossier du plan")
        f.addSeparator()
        self.act_quit = f.addAction("&Quitter")
        self.act_quit.setShortcut(QtGui.QKeySequence.StandardKey.Quit)
        b = bar.addMenu("&Bibliothèque")
        self.menu_library = b
        self.act_newconn = b.addAction("&Nouveau connecteur…")
        self.act_import_csv = b.addAction("Importer une carte : export &Zuken (CSV)…")
        self.act_import_pdf = b.addAction("Importer une carte : &schéma PDF…")
        self.act_update = b.addAction("&Mettre à jour le plan depuis la bibliothèque…")
        b.addSeparator()
        self.act_libdir = b.addAction("&Dossier de la bibliothèque…")
        self.act_libopen = b.addAction("&Ouvrir le dossier")
        h = bar.addMenu("&Aide")
        self.act_guide = h.addAction("&Guide utilisateur")
        self.act_about = h.addAction("À &propos")

    def load(self):
        sep = "&" if "?" in self.url else "?"
        self.view.setUrl(QtCore.QUrl(f"{self.url}{sep}shell=qt"))   # la page masque son panneau de cartes

    def closeEvent(self, event):
        # ordre de destruction : la page avant la vue
        self.view.setPage(None)
        self.page.deleteLater()
        super().closeEvent(event)


class Controller:
    """Actions des menus ; l'état du serveur (plan courant) est modifié directement."""

    def __init__(self, window: MainWindow, state, settings: Settings):
        self.w, self.state, self.settings = window, state, settings
        w = window
        w.act_new.triggered.connect(self.new_plan)
        w.act_open.triggered.connect(self.open_dialog)
        w.act_props.triggered.connect(self.properties)
        w.act_folder.triggered.connect(lambda: self._startfile(self.state.plan.parent))
        w.act_quit.triggered.connect(w.close)
        w.act_libdir.triggered.connect(self.choose_library)
        w.act_libopen.triggered.connect(lambda: self._startfile(ensure_library(self.settings.library_dir)))
        w.act_guide.triggered.connect(self.guide)
        w.act_about.triggered.connect(self.about)
        from .library_dock import LibraryDock, show_update
        self.dock = LibraryDock(self, w)
        w.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.dock)
        w.resizeDocks([self.dock], [440], QtCore.Qt.Orientation.Horizontal)
        w.menu_library.insertAction(w.act_newconn, self.dock.toggleViewAction())
        self.dock.toggleViewAction().setText("&Catalogue")
        w.act_newconn.triggered.connect(lambda: self.dock.new_connector())
        w.act_update.triggered.connect(lambda: show_update(w, self.state, self.run_js))
        w.act_import_csv.triggered.connect(lambda: self.import_board("csv"))
        w.act_import_pdf.triggered.connect(lambda: self.import_board("pdf"))
        self._refresh()

    # ------------------------------------------------------------ utilitaires
    def run_js(self, code: str) -> None:
        """Action dans la page (draw.io) : le plan affiché et le fichier restent synchrones."""
        self.w.page.runJavaScript(code)

    def status(self, text: str) -> None:
        import json
        self.run_js(f"status({json.dumps(text)}, '')")

    def ensure_library(self) -> Path:
        return ensure_library(self.settings.library_dir)

    def roots(self) -> list[Path]:
        return [ROOT / "library", self.settings.library_dir]

    def _startfile(self, path: Path):
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))

    def _refresh(self):
        self.w.setWindowTitle(f"{APP_NAME} {__version__} - {self.state.plan}")
        self.w.menu_recent.clear()
        for plan in self.settings.recent():
            act = self.w.menu_recent.addAction(str(plan))
            act.triggered.connect(lambda _=False, p=plan: self.open(p))
        self.w.menu_recent.setEnabled(bool(self.settings.recent()))
        self.w.act_props.setEnabled(self.state.project_path is None)

    # ------------------------------------------------------------ actions
    def open(self, plan: Path, project: Optional[Path] = None):
        self.state.open(Path(plan), project)
        self.settings.add_recent(plan)
        self._refresh()
        self.w.load()
        self.dock.refresh()

    def open_dialog(self):
        start = str(self.state.plan.parent)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self.w, "Ouvrir un plan", start, "Plans draw.io (*.drawio)")
        if path:
            self.open(Path(path))

    def new_plan(self) -> bool:
        folder = self.state.plan.parent if self.state.plan.parent.exists() else Path.home()
        dlg = NewPlanDialog(self.roots(), folder, self.w)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return False
        v = dlg.values()
        project = new_project(v["template"], v["number"], v["title"], v["subtitle"], v["drawn"])
        lib = load_library(self.roots() + [Path(x) for x in project.libraries])
        try:
            create_plan(v["path"], project, lib)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.critical(self.w, "Nouveau plan", str(exc))
            return False
        self.open(v["path"])
        return True

    def properties(self):
        from ..drawio.core import mxfile, read_models, to_string
        from ..plan import finish, plan_layout
        project = self.state.project()
        dlg = PropertiesDialog(project.title_block, self.w)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        with self.state.lock:
            pages = read_models(self.state.plan)
            updated = update_title_block(pages, project, **dlg.values())
            fmt, scale = plan_layout(pages, self.state.library(), updated)
            finish(pages, updated, scale, fmt)
            self.state.plan.write_text(to_string(mxfile(pages)), encoding="utf-8")
        self.w.load()

    def import_board(self, kind: str):
        from .board_import_dialog import import_board
        start = Path(self.settings.values.get("import_dir") or Path.home())
        saved, source = import_board(self.w, kind, self.state.raw_library(), self.ensure_library(), start)
        if source:
            self.settings.values["import_dir"] = str(source.parent)
            self.settings.save()
        if saved:
            self.dock.refresh()
            self.status(f"Carte enregistrée dans ma bibliothèque : {saved.name}")

    def choose_library(self):
        folder = QtWidgets.QFileDialog.getExistingDirectory(self.w, "Dossier de la bibliothèque",
                                                            str(self.settings.library_dir))
        if not folder:
            return
        self.settings.library_dir = ensure_library(Path(folder))
        self.state.roots = [str(p) for p in self.roots()]
        self.w.load()
        self.dock.refresh()

    def guide(self):
        self._startfile(ROOT / "docs" / "guide_utilisateur.md")

    def about(self):
        QtWidgets.QMessageBox.about(
            self.w, APP_NAME,
            f"<b>{APP_NAME} {__version__}</b><br>Synoptiques et plans de câblage draw.io.<br><br>"
            f"Plan : {self.state.plan}<br>Bibliothèque : {self.settings.library_dir}<br>"
            f"Données : {data_dir()}")


def initial_plan(settings: Settings, interactive: bool) -> tuple[Optional[Path], str]:
    """Plan à ouvrir au démarrage : le dernier ouvert, sinon l'accueil (nouveau, ouvrir, essai)."""
    recent = settings.recent()
    if recent:
        return recent[0], "recent"
    if not interactive:
        return None, "scratch"
    return None, ask_start()


def scratch_plan() -> Path:
    return data_dir() / "plans" / "plan_essai.drawio"


def resolve_start(choice: str, settings: Settings, roots: list[Path]) -> Path:
    """Exécute le choix de l'accueil avant l'ouverture de la fenêtre."""
    if choice == "new":
        dlg = NewPlanDialog(roots, Path.home() / "Documents")
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            v = dlg.values()
            project = new_project(v["template"], v["number"], v["title"], v["subtitle"], v["drawn"])
            lib = load_library(roots + [Path(x) for x in project.libraries])
            create_plan(v["path"], project, lib)
            return v["path"]
    elif choice == "open":
        path, _ = QtWidgets.QFileDialog.getOpenFileName(None, "Ouvrir un plan", str(Path.home() / "Documents"),
                                                        "Plans draw.io (*.drawio)")
        if path:
            return Path(path)
    return scratch_plan()

