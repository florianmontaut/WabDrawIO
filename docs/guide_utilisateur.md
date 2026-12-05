# WABdrawio – Guide utilisateur

WABdrawio produit les **plans de câblage** et **synoptiques** des équipements à
partir d'une bibliothèque de cartes. On décrit chaque carte une seule fois ;
l'outil la dessine, on trace les fils dans draw.io, l'outil les numérote, les
contrôle, les route et produit le PDF et la liste des fils.

> Les plans, schémas et la base des connecteurs sont **confidentiels** : ils
> restent dans `local_data/` et `docs/examples/`, jamais versionnés ni envoyés.

## 1. Lancer l'application

**Exécutable** (poste sans Python) : `WABdrawio.exe`, dans le dossier livré
(`dist\WABdrawio`, à copier tel quel). Au premier lancement, l'accueil propose
de créer un plan, d'en ouvrir un, ou d'ouvrir un plan d'essai ; ensuite, le
dernier plan est rouvert. Réglages, journal des erreurs et bibliothèque par
défaut : `%APPDATA%\WABdrawio`. Construire l'exécutable : `build_exe.bat`
(PyInstaller, qtsocle ; draw.io extrait au préalable dans `vendor\drawio`).

**Depuis VS Code** : ouvrir le dossier du dépôt, interpréteur Python 3.11
(Ctrl+Maj+P > « Python: Select Interpreter »), onglet « Exécuter et déboguer »
(Ctrl+Maj+D), configuration « WABdrawio : application (projet AMI) », **F5**.

**Depuis un terminal**, dans le dossier du dépôt :

```powershell
python -m wabdrawio.app --project local_data/projects/<projet>.yaml
```

La fenêtre réunit à gauche les commandes, au centre draw.io, en bas le contrôle
(DRC) et la liste des fils. Tout est enregistré automatiquement dans le plan.

### Menus de la fenêtre

| Menu | Commande | Effet |
| --- | --- | --- |
| Fichier | Nouveau plan… | gabarit (vierge, exemples, gabarits du service), n° de plan, titres, dessinateur, fichier : le plan est créé avec ses folios et son cartouche (révision A) |
| Fichier | Ouvrir…, Plans récents | ouvre un plan .drawio |
| Fichier | Propriétés du projet… | cartouche du plan (n°, titres, dessinateur, vérificateur, approbateur, société) |
| Bibliothèque | Catalogue | affiche ou masque le panneau de la bibliothèque (§ 1 bis) |
| Bibliothèque | Nouveau connecteur… | générateur par famille (M12, M8, SUB-D, HE10, Han D / E / A, D3000…) |
| Bibliothèque | Importer une carte : export Zuken (CSV)… / schéma PDF… | crée ou met à jour une carte de ma bibliothèque (§ 1 ter) |
| Bibliothèque | Mettre à jour le plan depuis la bibliothèque… | différences entre les copies du plan et la bibliothèque, reprise des objets cochés |
| Bibliothèque | Dossier de la bibliothèque… | choisit le dossier des connecteurs, cartes et gabarits (local par défaut, réseau plus tard) |
| Aide | Guide utilisateur, À propos | ce guide ; version et dossiers utilisés |

Le **plan porte son projet** (cartouche, catégories de fils, emplacements,
borniers…) : un seul fichier .drawio à transmettre. Un projet YAML reste
possible (`--project`) ; il est alors prioritaire et recopié dans le plan à
chaque régénération. Les **gabarits** de « Nouveau plan » sont les projets YAML
du dossier `projects` de chaque bibliothèque.

## 1 bis. La bibliothèque

Le panneau **Bibliothèque** (à gauche) liste les cartes et équipements, puis les
connecteurs et raccords. Origine : *livrée* (avec l'application), *perso* (ma
bibliothèque), *plan* (l'objet n'existe plus que dans la copie du plan). « ● » :
objet posé dans le plan. Filtre sur la référence, la désignation, la famille.

* **Insérer** : sélectionner puis « Câblage » / « Synoptique » (ou double-clic).
  Une carte demande son repère (instance) ; un **connecteur seul** (un M12
  femelle, un Han D…) demande son repère (J1, X2…), sa fonction, son
  emplacement et, si besoin, les noms des broches. Une broche sans nom prend le
  nom de l'autre extrémité des fils (pas d'écart de signal).
* **Nouveau…** : générateur. Famille, points, codage, genre, fabricant et codes ;
  l'identifiant (`M12_A5_F`, `HAN8D_M`, `SUBD9_M`…) et le libellé sont proposés.
  Le type est enregistré dans *ma bibliothèque* (`connectors/<id>.yaml`).
  **Dériver…** crée la variante d'un type choisi (ex. la version mâle).
  Un identifiant existant est signalé ; le remplacer met l'ancienne version
  dans `_corbeille/` (jamais de suppression).
* **Copies dans le plan** : le plan garde les définitions des cartes et
  connecteurs qu'il utilise. Il s'ouvre sans la bibliothèque, et une
  modification de la bibliothèque ne le change pas tant qu'on ne demande pas
  « Mettre à jour le plan depuis la bibliothèque » (différences affichées
  broche par broche, objets à cocher, régénération en gardant les fils).

## 1 ter. Importer une carte

**Depuis Zuken** (source à privilégier) : exporter la liste des broches en CSV
(colonnes *Component*, *Pin Name*, *Enet*, *Net*), puis *Bibliothèque > Importer
une carte : export Zuken (CSV)…*. Si les colonnes portent d'autres noms (autre
version de Zuken, autre CAO), l'outil demande de les associer.

* Seuls les connecteurs sont proposés (repères CN, J, P, X) ; les autres
  composants sont écartés et listés.
* Nom retenu : *Enet* s'il est rempli, sinon *Net* ; un nom généré par Zuken
  (SIGN007176…) n'est pas repris et la broche est **à vérifier**.

**Depuis un schéma PDF** (cartes anciennes, sans export CAO) : *Importer une
carte : schéma PDF…*. Le PDF doit être vectoriel (texte sélectionnable). L'outil
reconnaît les connecteurs dessinés broche par broche (repère, numéro à côté,
nom du signal dessous) et lit leur type dans la légende du folio. Rien n'est
envoyé hors du poste.

**Vérifier, puis enregistrer** : le dialogue montre chaque connecteur (à
importer ou non, type à choisir quand plusieurs conviennent) et ses broches ;
les broches à vérifier (sans nom, nom automatique, deux noms lus) sont
surlignées. Corriger le nom, ou *Marquer vérifiée(s)*. Pour un PDF, l'aperçu
montre le schéma, la broche choisie encadrée en rouge. *Comparer à la
bibliothèque* liste les écarts avec la carte de même référence.

Une carte **déjà en bibliothèque** n'a que son brochage remplacé : type,
disposition, fonction et groupe des connecteurs, nature des broches inchangées
et connecteurs non importés sont conservés ; l'ancienne version part dans la
corbeille. Les plans qui utilisent la carte ne changent qu'avec *Mettre à jour
le plan depuis la bibliothèque*.

## 2. Les notions

| Notion | Où | Contenu |
| --- | --- | --- |
| Type de connecteur | `library/connectors/*.yaml` | famille (HE10, D3000…), nombre de points, numérotation |
| Carte | `local_data/boards/<n°>.yaml` | connecteurs et broches (noms du schéma) |
| Projet | `local_data/projects/<projet>.yaml` | cartes montées, bornes, connecteurs externes, catégories de fils, cartouche, mise en page (modèle commenté : `library/projects/exemple.yaml`) |
| Plan | fichier `.drawio` du projet | folios de câblage et de synoptique, fils tracés, décisions DRC, révisions |

Le **dessin fait foi** pour les fils : on les trace dans draw.io.

## 3. Déroulé d'un plan

1. **Cartes** : saisir ou importer les brochages (`python -m wabdrawio import export_cao.csv --board <n°> …`).
2. **Projet** : copier `library/projects/exemple.yaml`, lister les cartes (instances), bornes, connecteurs externes.
3. **Régénérer le plan** : l'outil pose les cartes, choisit le format (un seul folio si possible, police ≥ 7 pt) et dessine cadre et cartouche.
4. **Disposer** les cartes et connecteurs à la main : un connecteur de carte se déplace à l'intérieur du cadre de sa carte (il ne peut pas en sortir) ; un connecteur externe ou une borne se place librement. Régler au besoin **Affichage** (format, taille des connecteurs, marge des fils) puis **Appliquer** : les cartes restent en place et les connecteurs gardent leur position, mise à l'échelle depuis le coin haut-gauche de leur carte (un connecteur externe garde son coin haut-gauche). Si des cartes se chevauchent après un agrandissement, l'outil le signale : les déplacer, ou **Réorganiser** (disposition automatique de toutes les cartes, fils conservés).
5. **Tracer les fils** : depuis une broche (le numéro) vers une autre. Pour une catégorie précise, glisser le modèle de fil depuis la section « Fils » de la barre de formes. Une **nappe 1:1** se trace de broche 1 à broche 1. Un fil qui change de folio : deux moitiés terminées par des **renvois de folio** de même libellé.
6. **Numéroter** : numéros par catégorie, renvois « 67 - LV-P3/A6 » aux deux bouts.
7. **Router les fils** : contournement des connecteurs ; « Router après déplacement » le refait quand on déplace un connecteur.
8. **Contrôler** et traiter chaque erreur (§ 4).
9. **Nouvelle révision**, puis **PDF câblage / PDF synoptique** et **Exporter** (liste des fils Excel).

## 4. Contrôles (DRC) et décisions

Un clic sur une erreur ou sur un fil de la liste **localise** l'élément dans le
plan (folio, sélection, zoom). Pour chaque erreur :

| Action | Quand | Effet |
| --- | --- | --- |
| Retenir « X » | deux noms différents aux bouts d'un fil | X affiché en italique sur la broche concernée |
| Dérogation | écart accepté | surlignage gris ; justification facultative, mais **une dérogation non justifiée reste signalée** et figure en rouge sur le PDF |
| Ignorer | à traiter plus tard | surlignage orange |
| Rétablir | annuler une décision | l'erreur redevient à traiter |

Rouge = erreur à traiter. Le calque DRC n'est pas imprimé ; l'encadré
« Dérogations » l'est.

## 5. Révisions

**Nouvelle révision** archive le plan dans `revisions/`, ajoute la révision au
cartouche (lettre suivante, sans I ni O) et produit le classeur des différences
avec la révision précédente. Sans description, le résumé des modifications est
utilisé. **Comparer** produit le classeur des différences entre deux versions
choisies dans les listes (une révision archivée ou le plan actuel ; par défaut la
dernière révision et le plan actuel) : cartes, broches, fils, décisions DRC,
mais aussi le dessin (cartes, connecteurs, bornes et renvois déplacés ou
redimensionnés, trajets des fils, formes et textes ajoutés, supprimés ou modifiés).

## 6. Reprendre une liste de fils

**Importer…** (ou `python -m wabdrawio import-wires fils.xlsx --project …`) lit
un Excel / CSV aux colonnes de l'export : `N°, De, Vers, Catégorie, Signal
retenu`. Les broches doivent être posées dans le plan ; les numéros déjà
présents sont ignorés ; les fils entre folios reçoivent des renvois.

## 7. HVAC / AGTU : raccords fluides, borniers, emplacements

Exemple complet (équipements fictifs) : `library/projects/exemple_hvac.yaml`,
bibliothèque `library/domains/hvac/`.

```powershell
python -m wabdrawio.app --project library/projects/exemple_hvac.yaml
```

| Besoin | Où | Comment |
| --- | --- | --- |
| Raccord pneumatique / hydraulique | type de connecteur | `domain: pneumatic` ou `hydraulic`, `thread` (G1/4, M5, NPT1/4…), `sealing` (joint torique, cône 24°, PTFE…), `diameter` (Ø extérieur du tube, mm). Un orifice peut surcharger ces valeurs (`pins: [{n: "1", name: P, thread: G1/4, diameter: 8}]`). |
| Tube | catégorie de liaison | `kind: tube`, `domain`, `diameter`, `material`, plage de numéros propre ; dans un projet, `categories_extra` ajoute des catégories à celles héritées. |
| Bornier | projet, `terminal_blocks` | bornes « X10/1 » ; côté armoire à gauche, côté terrain à droite ; `bridges: ["2-3"]` pour les pontets. |
| Emplacement (IEC 81346) | projet, `locations` puis `location` sur une carte, un connecteur externe, une borne ou un bornier | « +A1 » affiché en violet devant le titre ; colonnes « Emplacement de / vers » dans la liste des fils. |
| Bibliothèque d'un domaine | projet, `libraries` | dossiers de bibliothèque supplémentaires, relatifs au fichier du projet. |

Le DRC contrôle en plus : liaison entre domaines différents (fil sur un
orifice, tube hydraulique sur un raccord pneumatique), Ø du tube différent du
raccord, raccord sans filetage ou sans Ø, étanchéité incohérente avec le
filetage (filetage conique avec joint, G avec PTFE), fil direct entre deux
armoires sans bornier ni connecteur. Les noms d'orifices (P, A, B…) ne sont pas
comparés. L'export ajoute les feuilles **Raccords**, **Nomenclature
raccords**, **Borniers** (plan de bornier : pontets, fils de chaque borne) et
**Emplacements**.

## 8. Ligne de commande (rappel)

```powershell
python -m wabdrawio check                                  # bibliothèque
python -m wabdrawio plan     --project P.yaml [--relayout] [--format A0] [--connector-scale 0.8]
python -m wabdrawio number   --project P.yaml
python -m wabdrawio drc      --project P.yaml --layer
python -m wabdrawio revision --project P.yaml [--desc "…"]
python -m wabdrawio diff ancien.drawio nouveau.drawio -o diff.xlsx
python -m wabdrawio pdf      --project P.yaml --document wiring
python -m wabdrawio export   --project P.yaml -o fils.xlsx
```

## 9. En cas de souci

| Symptôme | Cause probable | Remède |
| --- | --- | --- |
| Page draw.io blanche dans la fenêtre | protection Chromium sous le Python du Microsoft Store | déjà contournée ; sinon lancer avec `--browser` |
| Une décision « disparaît » | ancienne version : sauvegarde tardive de draw.io | corrigé ; relancer l'application |
| Fil « non accroché » | extrémité lâchée hors du numéro de broche | rattacher l'extrémité sur le numéro |
| Fil « rattaché à une broche d'un autre folio » | carte déplacée de folio | retracer avec deux moitiés et des renvois |
| Chevauchement après « Appliquer » | connecteurs agrandis, cartes disposées pour une taille plus petite | déplacer les cartes, ou « Réorganiser » |
| Caractères trop petits (avertissement) | trop de cartes pour le format | réduire la taille des connecteurs ou autoriser un format plus grand |

---

# Protocole du pilote (jalon J4)

**Objectif** : décider du déploiement en comparant WABdrawio à AutoSketch sur un
projet réel, avec 1 à 2 dessinateurs.

## Déroulé

1. **Choix du projet** : un petit équipement réel, nouveau ou en révision, de 5 à 10 cartes.
2. **Préparation** (référent) : cartes absentes de la bibliothèque saisies ou importées, projet YAML créé.
3. **Réalisation** par le dessinateur, en notant le temps passé par étape (tableau ci-dessous).
4. **Relecture** du PDF par une seconde personne, comme pour un plan AutoSketch.
5. **Retour d'expérience** : 30 minutes, à partir du questionnaire.

## Relevé des temps

| Étape | WABdrawio (h) | AutoSketch, estimation ou historique (h) | Remarques |
| --- | --- | --- | --- |
| Saisie / import des cartes manquantes | | | |
| Mise en place du plan (cartes, folios, cartouche) | | | |
| Tracé des fils | | | |
| Numérotation, renvois, routage | | | |
| Contrôles et corrections | | | |
| Révision suivante (une modification type) | | | |
| **Total** | | | |

## Questionnaire

1. Le plan PDF est-il lisible et exploitable au labo sans PC ?
2. Les tables de connecteurs ont-elles la bonne taille et la bonne forme ?
3. Le tracé et le routage des fils sont-ils plus rapides qu'avec AutoSketch ?
4. Les erreurs remontées par le DRC étaient-elles justes ? En a-t-il manqué ?
5. Qu'est-ce qui a manqué ou gêné ? (3 points maximum)
6. Recommanderiez-vous l'outil pour le prochain projet ? (oui / oui avec réserves / non)

## Critères de décision

- **Déploiement** si le temps total est inférieur ou égal à celui d'AutoSketch dès le premier projet, et inférieur sur la révision suivante.
- **Déploiement avec réserves** si les écarts restants sont listés et planifiés au jalon J5.
- **Arrêt / réorientation** si le plan imprimé n'est pas jugé exploitable par les dessinateurs.
