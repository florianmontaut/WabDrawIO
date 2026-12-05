# WABdrawio

Synoptiques et plans de câblage **draw.io** générés depuis une bibliothèque de
cartes (PCB), pour remplacer AutoSketch. Une carte est décrite une fois (YAML) ;
ses vues sont générées : **détaillée** (tables de brochage, plan de câblage) et
**simplifiée** (bloc de synoptique). Les dessinateurs tracent les fils dans
draw.io ; l'outil relit le plan (le dessin fait foi).

Spécification : document « WABdrawio – Spécification v0.1 » (Claude Docs).

## Confidentialité

Les plans, schémas et la base de référence connecteurs **restent en local** :
`docs/examples/` et `local_data/` sont exclus de git. Les tests partagés
n'utilisent que la carte fictive `library/boards/DEMO-IO.yaml`.

## Installation

```powershell
python -m pip install pydantic pyyaml pytest
python tools/extract_drawio_webapp.py      # copie draw.io (Apache 2.0) depuis draw.io desktop -> vendor/drawio
```

Pour la fenêtre Qt (sinon l'interface s'ouvre dans le navigateur) :
`python -m pip install --upgrade PyQt6 PyQt6-WebEngine`. Si pip refuse le
certificat de PyPI (antivirus ou proxy qui inspecte le HTTPS), ajouter
`--use-feature=truststore` pour utiliser les certificats de Windows.

Sous le Python du Microsoft Store, le bac à sable Chromium de QtWebEngine
empêche tout rendu : l'application le désactive alors et, en compensation,
refuse toute navigation hors de 127.0.0.1.

Les broches sont rendues en « ports » par défaut (décision D1) ; le rendu
table reste disponible avec `--render table`.

## Lancer depuis VS Code

1. Ouvrir le dossier du dépôt (Fichier > Ouvrir le dossier).
2. Extension **Python** de Microsoft installée ; choisir l'interpréteur
   Python 3.11 (Ctrl+Maj+P > « Python: Select Interpreter »).
3. Onglet « Exécuter et déboguer » (Ctrl+Maj+D), choisir
   « WABdrawio : application (projet AMI) », puis **F5**.

Les configurations sont dans `.vscode/launch.json` (application, navigateur,
DRC en ligne de commande, tests). On peut aussi taper les commandes
ci-dessous dans le terminal de VS Code (Ctrl+ù), depuis le dossier du dépôt.

## Utilisation

```powershell
python -m wabdrawio check                                   # cohérence de la bibliothèque
python -m wabdrawio board 586675 -o out/586675.drawio       # vues câblage + synoptique
python -m wabdrawio board 586675 -o out/plan.drawio --merge # régénère sans perdre fils ni positions
python -m wabdrawio compare 586675 -o out/D1.drawio         # décision D1 : table vs ports
python -m wabdrawio library -o out/wabdrawio_lib.xml        # bibliothèque draw.io (Fichier > Ouvrir une bibliothèque)
python -m wabdrawio wires out/plan.drawio                   # fils relus sur le plan
python -m wabdrawio.app out/plan.drawio                     # application : cartes | draw.io | DRC
python -m pytest
```

### Projet, fils, contrôles (J2)

Un projet (YAML) liste les cartes posées (instances), les catégories de fils
avec leurs plages de numéros, et le plan. Les dessinateurs tracent les fils
dans draw.io (le dessin fait foi) ; l'outil numérote, contrôle et exporte.

```powershell
python -m wabdrawio.app --project local_data/projects/ami.yaml      # application sur un projet
python -m wabdrawio plan   --project local_data/projects/ami.yaml   # pose toutes les cartes du projet
python -m wabdrawio number --project local_data/projects/ami.yaml   # numéros + renvois « 67 - LV-P3/A6 »
python -m wabdrawio drc    --project local_data/projects/ami.yaml --layer   # contrôles + surlignage rouge
python -m wabdrawio export --project local_data/projects/ami.yaml -o fils.xlsx
python -m wabdrawio import export_cao.csv --board 586675 --col-connector RefDes --col-pin Pin --col-name Net --filter "^P\d+$" --dry-run
```

- **Catégories** (`library/projects/default.yaml`, provisoire en attendant la
  norme D5) : section de fil, nappe 1:1, barre de bus ; chacune a sa couleur et
  sa plage de numéros. Un fil prend la catégorie du modèle glissé depuis la
  section « Fils » de draw.io, sinon celle de son numéro, sinon de sa couleur.
- **Nappe 1:1** : se trace de la broche 1 à la broche 1 ; elle relie toutes les
  broches de même numéro (DRC et liste des fils conducteur par conducteur).
- **Écart de signal** (noms différents aux deux bouts) : erreur DRC tant qu'il
  n'est pas tranché. « Retenir « X » » enregistre le nom sur le fil
  (`wab_signal`) et l'affiche, en italique, sur la broche dont le nom carte
  diffère (nom carte en info-bulle), y compris après régénération.
- **Décisions du DRC** sur toute erreur : « Dérogation » (justification
  facultative, surlignage gris) ou « Ignorer » (à traiter plus tard,
  surlignage orange) ; « Rétablir » annule. Elles sont mémorisées dans le plan
  et visent un écart précis : s'il change, l'erreur réapparaît. Elles figurent
  dans la feuille DRC de l'export Excel.
- **Dérogation non justifiée** : la justification reste facultative (l'utilisateur
  prend la décision et le risque), mais une dérogation sans justification reste
  visible : avertissement « Dérogation non justifiée » (bouton « Justifier ») et,
  sur chaque folio de câblage imprimé, encadré « Dérogations » entre la légende
  et le cartouche, « NON JUSTIFIÉE » en rouge.
- **Import** CSV / Excel (sans dépendance) : colonnes au choix, filtre sur les
  repères, rapport des broches ajoutées / supprimées / renommées.

### Folios, cartouche, PDF (J3)

```powershell
python -m wabdrawio plan --project local_data/projects/ami.yaml         # folios A3 + cartouche, régénération en place
python -m wabdrawio pdf  --project local_data/projects/ami.yaml --document wiring    # PDF du câblage
python -m wabdrawio pdf  --project local_data/projects/ami.yaml --document synoptic  # PDF du synoptique
```

- **Folios A3** : chaque page du plan est un folio A3 paysage avec cadre, grille
  de repérage 1–16 × A–H, cartouche et légende, sur un calque « Cartouche »
  verrouillé. Si une carte ne tient pas à l'échelle 1, tous les folios sont
  dessinés à l'échelle s (calculée, ou `folio_scale` du projet) et le PDF est
  ramené au format A3.
- **Deux documents** dans un même fichier : folios « Câblage n » (cartouche
  `title_block`) et « Synoptique n » (cartouche `synoptic_title_block`),
  numérotés séparément.
- **Régénération** : une carte déjà dans le plan est régénérée à sa place, même
  si le dessinateur l'a déplacée sur un autre folio ; une nouvelle carte est
  posée au premier emplacement libre, un folio est ajouté si besoin.
- **Bornes externes** (`terminals` du projet : X1…, PE) : extrémités de fil
  valides, posées sur le câblage et/ou le synoptique.
- **Renvois de folio** : un fil qui change de folio se trace en deux moitiés
  terminées chacune par un renvoi (section « Fils » de draw.io) de même
  libellé. Elles forment un seul fil : même numéro, renvois
  « 201 - CPU-P105 (f2/A4) » près de la broche et « 201 → f2/A4 » près du renvoi.
- **PDF** par draw.io desktop en ligne de commande (`WAB_DRAWIO` pour un chemin
  particulier), sans le calque DRC.

### Format, taille des connecteurs, routage, localisation des erreurs

```powershell
python -m wabdrawio plan --project local_data/projects/ami.yaml --connector-scale 0.8   # réorganise, fils conservés
python -m wabdrawio plan --project local_data/projects/ami.yaml --format A0
```

- **Un seul folio par défaut** : le format est choisi automatiquement (A3 → A0,
  `display.formats`) pour que tout l'équipement tienne sur un folio sans que
  les caractères imprimés descendent sous `display.min_font_pt` (7 pt par
  défaut) ; à défaut, plusieurs folios au plus grand format. Le cartouche et la
  légende gardent leur taille imprimée ; la grille suit le format (16 × 8 en
  A3, 45 × 23 en A0).
- **Taille d'affichage des connecteurs** (`display.connector_scale`, ou par
  carte `instances[].connector_scale`) : réduit lignes, colonnes et polices
  pour laisser de la place à la symbolique de l'équipement.
- Les réglages faits dans l'application (format, taille, marge) sont mémorisés
  à côté du plan dans `<plan>.wab.json`.
- **Routage des fils** : chaque fil contourne les connecteurs, bornes et
  renvois agrandis d'une zone d'exclusion (`display.route_clearance`), sur des
  pistes parallèles ; le trajet est enregistré en points de passage draw.io
  (identique dans draw.io desktop et en PDF). Dans l'application, « Router les
  fils », et « Router après déplacement » reroute les fils d'un connecteur
  déplacé sans recharger le plan.
- **Localisation des erreurs** : un clic sur une erreur du DRC ou sur un fil
  de la liste affiche le folio, sélectionne le fil (ou les broches) et zoome
  dessus (pont `wab-bridge.js` injecté dans draw.io par le serveur local).
- Réorganiser rassemble les cartes : un fil à renvois de folio dont les deux
  broches se retrouvent sur le même folio redevient un fil direct.

### Révisions, connecteurs externes, import de fils (J4)

Guide complet et protocole du pilote : [docs/guide_utilisateur.md](docs/guide_utilisateur.md).
Modèle de projet commenté : [library/projects/exemple.yaml](library/projects/exemple.yaml).

```powershell
python -m wabdrawio revision --project P.yaml [--desc "…"]          # instantané + cartouche + différentiel
python -m wabdrawio diff ancien.drawio nouveau.drawio -o diff.xlsx
python -m wabdrawio import-wires fils.xlsx --project P.yaml          # colonnes de l'export : N°, De, Vers…
```

- **Révisions** : archivées dans `revisions/`, ajoutées au cartouche après celles
  du projet ; différentiel (cartes, broches, fils, décisions DRC) en Excel.
- **Connecteurs externes** (`connectors` du projet, ex. J3 D-SUB9) : broches
  « J3/1 », contrôlées comme celles d'une carte. **Alias** (`aliases`) : repère
  client d'un connecteur de carte, affiché en rouge (« LV-P1 / J1 »).
- **Nappe 1:1** entre connecteurs de tailles différentes : tolérée si les
  broches sans vis-à-vis sont NC / REMOVED.

## Organisation

| Dossier | Contenu |
| --- | --- |
| `wabdrawio/model.py` | Modèle : `ConnectorType`, `BoardType`, `BoardConnector`, `Pin`, `PinLayout`, `Project`, `WireCategory` |
| `wabdrawio/drawio/` | XML draw.io : connecteurs (5 formes), vues carte, bibliothèque, relecture, régénération, fils, folios, placement, bornes, routage |
| `wabdrawio/drc.py` | Contrôles du plan et calque DRC |
| `wabdrawio/plan.py`, `pdf.py`, `settings.py` | Construction / régénération d'un plan (format, échelle), export PDF, réglages du plan |
| `wabdrawio/exports.py`, `xlsx.py` | Liste des fils, nomenclature (Excel, sans dépendance) |
| `wabdrawio/importers.py`, `wire_import.py` | Import de brochages et de listes de fils (CSV / Excel) |
| `wabdrawio/revisions.py`, `decisions.py` | Révisions et différentiel ; décisions du DRC |
| `wabdrawio/app/` | Serveur local 127.0.0.1 + page hôte draw.io embarqué + fenêtre Qt |
| `library/` | Types de connecteurs génériques, carte fictive, catégories par défaut (versionnés) |
| `local_data/` | Cartes, projets et plans réels (non versionnés) |
| `samples/prototype/` | Premier prototype (référence historique) |

## Formes de tables de connecteurs (`layout.style`)

| Style | Exemple | Usage |
| --- | --- | --- |
| `dual_odd_even` | `1 +15V  0V 2` | HE10, PC104 |
| `dual_odd_even` + `mirror` | `2 +15V  0V 1` | connecteur vu côté opposé |
| `ab_rows` | `A1 +24V  0V B1` | D3000 / D3100 |
| `single` + `pin_side: left/right` | `1 TR_CAN` / `+BATT 1` | CPC, M12, D-SUB |
| `dual_incremental` | `1 … 4` | moitié gauche / moitié droite |

Chaque numéro de broche est une cellule draw.io connectable
(`wab:pin:<instance>:<connecteur>:<broche>`, donnée `wab_pin = LV-P3/A6`).
