@echo off
rem Construit dist\WABdrawio\WABdrawio.exe (exécutable livré en dossier : démarrage rapide,
rem moins d'alertes antivirus qu'un fichier unique). À lancer depuis ce dossier, dans
rem l'environnement Python du projet (PyQt6-WebEngine, qtsocle, pyinstaller).
rem Prérequis : draw.io extrait dans vendor\drawio (python tools\extract_drawio_webapp.py).
rem Ne sont embarqués que la bibliothèque publique, draw.io, l'interface et le guide :
rem jamais local_data\ ni docs\examples\ (données confidentielles).
if not exist vendor\drawio\index.html (
  echo vendor\drawio absent : lancer d'abord python tools\extract_drawio_webapp.py
  exit /b 1
)
python -m qtsocle.build main.py --name WABdrawio --data library --data vendor --data wabdrawio\app\static ^
  --onedir --collect-data qdarktheme --add-data "docs\guide_utilisateur.md;docs" ^
  --exclude-module pytest --exclude-module scipy --exclude-module matplotlib --exclude-module sphinx ^
  --exclude-module babel --exclude-module h5py --exclude-module PIL --exclude-module IPython ^
  --exclude-module pandas --exclude-module tkinter --exclude-module cryptography --exclude-module docutils ^
  --exclude-module pythonwin --exclude-module win32com --exclude-module jedi
if errorlevel 1 exit /b 1
python tools\prune_dist.py dist\WABdrawio
