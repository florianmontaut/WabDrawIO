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
  n'est pas tranché ; dans l'application, « Retenir « X » » ou « Accepter l'écart »
  (donnée `wab_signal` du fil).
- **Import** CSV / Excel (sans dépendance) : colonnes au choix, filtre sur les
  repères, rapport des broches ajoutées / supprimées / renommées.

## Organisation

| Dossier | Contenu |
| --- | --- |
| `wabdrawio/model.py` | Modèle : `ConnectorType`, `BoardType`, `BoardConnector`, `Pin`, `PinLayout`, `Project`, `WireCategory` |
| `wabdrawio/drawio/` | XML draw.io : connecteurs (5 formes), vues carte, bibliothèque, relecture, régénération, fils |
| `wabdrawio/drc.py` | Contrôles du plan et calque DRC |
| `wabdrawio/exports.py`, `xlsx.py` | Liste des fils, nomenclature (Excel, sans dépendance) |
| `wabdrawio/importers.py` | Import de brochages CSV / Excel |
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
