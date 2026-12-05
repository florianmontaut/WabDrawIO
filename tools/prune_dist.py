"""Allège l'exécutable construit (dist\WABdrawio) : ce que PyInstaller embarque par
précaution mais que WABdrawio n'utilise pas.

    python tools/prune_dist.py [dist\WABdrawio]

* traductions de Qt WebEngine : français et anglais seulement (≈ 44 Mo gagnés) ;
* Qt Quick 3D, Quick Controls 2, Multimedia et leurs modules QML (≈ 40 Mo) :
  l'interface est faite de widgets et de draw.io (web), sans QML ;
* ressources de débogage et outils de développement de Chromium (≈ 90 Mo).
Vérifier ensuite le démarrage : QTSOCLE_SMOKE_TEST=1 dist\WABdrawio\WABdrawio.exe
"""
import shutil
import sys
from pathlib import Path

KEEP_LOCALES = ("fr", "en-US", "en-GB")
DLL_PREFIXES = ("Qt6Quick3D", "Qt6QuickControls2", "Qt6QuickDialogs2", "Qt6QuickTemplates2",
                "Qt6QuickNativeStyle", "Qt6Multimedia", "Qt6ShaderTools", "Qt6QuickParticles",
                "Qt6QuickTimeline", "Qt6QuickEffects", "Qt6QuickShapes", "Qt6QuickVectorImage",
                "Qt6Charts", "Qt6DataVisualization", "Qt6Graphs", "Qt6Sensors", "Qt6Bluetooth",
                "Qt6Nfc", "Qt6SerialPort")
QML_DIRS = ("QtQuick3D", "QtQuick/Controls", "QtQuick/Dialogs", "QtQuick/Templates", "QtQuick/NativeStyle",
            "QtQuick/Particles", "QtQuick/Timeline", "QtQuick/Effects", "QtQuick/Shapes", "QtMultimedia",
            "Qt5Compat", "QtCharts", "QtDataVisualization", "QtGraphs", "QtSensors", "QtBluetooth", "QtNfc")


def size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.is_dir() else path.stat().st_size


def prune(dist: Path) -> int:
    qt = dist / "_internal" / "PyQt6" / "Qt6"
    if not qt.is_dir():
        raise SystemExit(f"{qt} introuvable : construire d'abord l'exécutable (build_exe.bat)")
    removed = []
    locales = qt / "translations" / "qtwebengine_locales"
    for f in locales.glob("*.pak"):
        if f.stem not in KEEP_LOCALES:
            removed.append(f)
    removed += [f for f in (qt / "bin").glob("*.dll") if f.name.startswith(DLL_PREFIXES)]
    removed += [qt / "qml" / d for d in QML_DIRS if (qt / "qml" / d).exists()]
    removed += [f for f in (qt / "resources").glob("*") if ".debug." in f.name or "devtools" in f.name]
    gained = 0
    for f in removed:
        gained += size(f)
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    return gained


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("dist") / "WABdrawio"
    print(f"{prune(target) / 1e6:.0f} Mo retirés de {target}")
