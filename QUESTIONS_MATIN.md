# Questions du matin

Réponds sous chaque question par une ligne `RÉPONSE : …`. À la prochaine session,
j'applique la décision et je déplace la question dans « Traitées ».

## En attente

### Q1 — Architecture appliquée sans validation préalable
- **Contexte.** Le brief §1 demande un plan validé avant le premier code ; tu m'as demandé
  de démarrer tout de suite. J'ai appliqué la proposition du brief §11 telle quelle.
- **Ce qui est fait.** Django 5.2 LTS, SQLite, HTMX embarqué, waitress sur `127.0.0.1`,
  règles de gestion dans un module pur `regles/`. Détail : `docs/ARCHITECTURE.md`.
- **Recommandation.** Valider tel quel. Rien n'est irréversible à ce stade.
- **Fichiers.** `docs/ARCHITECTURE.md`, `config/settings.py`, `requirements.txt`.

### Q2 — `CLAUDE.md` importe le brief, alors que le brief dit de ne pas l'importer
- **Contexte.** Le brief §1 dit : « Cite donc le brief par son chemin, sans l'importer »
  et vise moins de 200 lignes. `CLAUDE.md` contient `@docs/BRIEF.md` : 75 Ko chargés à
  chaque session et dans chaque sous-agent.
- **Options.** (a) Garder l'import. (b) Remplacer `@docs/BRIEF.md` par un simple renvoi
  `docs/BRIEF.md` et ajouter les commandes de test et de lancement.
- **Recommandation.** (b). Je n'ai pas touché à `CLAUDE.md` ; je peux proposer le texte.

### Q3 — Fichiers `.claude/` hérités du projet « Papier Peint »
- **Contexte.** `.claude/commands/sync-brief.md` pointe vers l'artifact « Brief Catalogue
  Papier Peint » et réécrirait `CLAUDE.md` avec le brief de l'autre projet si on lançait
  `/sync-brief`. `.claude/settings.local.json` ne contient que des autorisations de
  l'autre projet. Le modèle de travail de nuit parle de « plateformes de vente » et de
  « Prochaines étapes » qui n'existent pas ici.
- **Recommandation.** Supprimer `sync-brief.md` (la procédure de `CLAUDE.md` suffit) et
  repartir d'un `settings.local.json` vide. Je n'ai rien supprimé : ces fichiers ne sont
  pas de moi.

### Q4 — Dépôt git et environnement Python sur le Drive partagé
- **Contexte.** Le projet est dans `G:\Drive partagés\…`. Git et le `.venv` y fonctionnent
  mais lentement (l'installation des dépendances a pris plusieurs minutes), et Google
  Drive synchronise `.git` et `.venv` fichier par fichier.
- **Ce qui est fait.** La base SQLite et les documents sont hors du Drive
  (`%LOCALAPPDATA%\OrthoGestion`), comme l'exige le brief §10.
- **Options.** (a) Rester sur le Drive. (b) Déplacer le dépôt sur un disque local et
  pousser vers un dépôt distant privé pour la sauvegarde du code.
- **Recommandation.** (b), au moins pour `.venv`.

### Q5 — Edge absent de ce poste de développement
- **Contexte.** Le brief §11 prévoit de produire les PDF avec Edge. Ce poste (SRV1) n'a
  que Chrome. Le code cherche Edge puis Chrome ; l'essai PDF de cette nuit est fait avec Chrome.
- **À faire de ton côté.** Rejouer l'essai sur la Surface (`manage.py essai_pdf`).

## Décisions provisoires prises cette nuit

Toutes marquées `# DÉCISION PROVISOIRE` dans le code et faciles à changer.

- **P1 — Bascule E → F jamais automatique.** Le brief §6.3 dit que l'application
  « propose » de facturer le payeur après le second délai. Le circuit ne passe donc à F
  que si l'utilisatrice l'a validé (`bascule_payeur_decidee`). `regles/circuits.py`.
- **P2 — ALD en accès direct.** Sans ordonnance, il n'y a pas de zone ALD à comparer à la
  fiche. Provisoirement : fiche « oui » + soin déclaré en rapport → circuit C ; fiche
  « non » → D ; fiche « inconnue » → E (ALD à préciser). `regles/circuits.py`.
- **P3 — IFN et IFS possibles en même temps** (acte AMO 15,6/15,7 dans les 35 jours après
  une hospitalisation) : IFN retenue. Montants identiques aujourd'hui (4 €).
  `regles/deplacement.py`.
- **P4 — Indemnités de déplacement en circuit D** : 60 % CPAM, 40 % payeur, comme proposé
  au brief §7 (question déjà listée au §14). Paramètre `taux_part_obligatoire_indemnites`.
- **P5 — Clé de session Django** dans `%LOCALAPPDATA%\OrthoGestion\cle_session.txt`
  (hors dépôt), en attendant le gestionnaire d'identifiants de Windows. `config/settings.py`.
- **P6 — Codes de nomenclature.** La NGAP n'a pas de code d'acte et un même coefficient de
  renouvellement (23,79) sert à deux bilans : j'ai créé des codes internes lisibles
  (`BILAN_OMF_ORALITE`, `REEDUC_DYSPHAGIES`…). `apps/actes/donnees/grille_fno_2026-02-23.json`.
- **P7 — Grille tarifaire d'amorçage.** Transcrite depuis l'affiche FNO citée au brief ;
  à relire contre la source avant tout usage réel.

## Traitées

_(vide)_
