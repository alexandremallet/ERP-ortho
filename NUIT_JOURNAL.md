# Journal de nuit

## Au réveil — nuit du 12/11/2026

_(rempli en fin de nuit)_

---

## Plan de la nuit du 12/11/2026

**État des lieux au départ**
- Brief : doc en révision 50, identique à `docs/BRIEF.md` → aucune synchronisation.
- Code : aucun. Dossier sans dépôt git, `.venv` vide (Python 3.14.6), `docs/QUESTIONS.md` vide.
- `CLAUDE.md` n'a pas de section « Prochaines étapes » : je suis l'ordre des lots du brief §12.
- Le brief §1 demande questions + plan validé avant le premier code ; la consigne de ce soir
  est de démarrer tout de suite. J'applique donc l'architecture proposée au brief §11
  (résumée dans `docs/ARCHITECTURE.md`) et je range tout ce qui t'appartient dans
  `QUESTIONS_MATIN.md`.

**Ordre de travail** (ce qui débloque le plus d'abord)
1. Dépôt git, branche `nuit-2026-11-12`, squelette Django, dépendances. _(moi)_
2. En parallèle :
   - `regles/` — tarifs, déplacement, circuits de facturation, module pur (cœur du lot 2) ;
   - `apps/socle` — connexion, verrouillage, paramètres du cabinet, journal d'audit, gabarit maître-détail (lot 0) ;
   - `apps/sauvegarde` + `apps/documents` — sauvegarde chiffrée et restauration, essai PDF (lot 0).
3. Lot 1 — référentiels : modèles, écran maître-détail avec édition en ligne, import CSV dédoublonné.
4. Lot 2 — visites, actes, nomenclature et tarifs datés branchés sur `regles/`.
5. Lot 3 — factures (ticket modérateur, total), numérotation, avoirs, PDF, envoi simulé.
6. Si le temps le permet : règles pures du lot 4 (calendrier de relance, rapprochement).

**Règles que je m'applique**
- Aucune donnée réelle, aucun appel payant, aucun envoi réel : simulation partout.
- Un commit par tâche, toute la suite pytest verte avant chaque commit, pas de `git push`.
- Je ne modifie ni `CLAUDE.md` ni `docs/BRIEF.md`.

---

## Déroulé

| Étape | Tâche | Résultat |
| --- | --- | --- |
| 1 | Dépôt git, branche `nuit-2026-11-12`, squelette Django, `docs/ARCHITECTURE.md` | Commits `f60880e`, `3c7d5da` |
| 2 | Dépendances installées dans `.venv` (Django 5.2.19, waitress, whitenoise, cryptography, keyring, pytest) | Très lent sur le Drive, voir Q4 |
| 3 | HTMX 2.0.4 embarqué (`static/vendor/htmx.min.js`) ; grille FNO du 23/02/2026 transcrite dans `apps/actes/donnees/grille_fno_2026-02-23.json` (30 actes, tarif = coef × 2,60 et parts = tarif vérifiés ligne à ligne) | À commiter avec le lot 2 |
| 4 | `regles/` — tarifs, déplacement, circuits (module pur, sous-agent, relu) | Commit `3857357`, 255 tests verts : 88,37 € = 53,02 + 35,35 ; 61,85 € ; IK 9,88 € ; 277,49 € ; circuits A–F |
| 5 | `apps/referentiels/models.py` + migration (Lieu, EntiteFacturation, Contact, Patient, liaisons) _(moi)_ | Écrit, tests à lancer quand le socle est livré |
| 5 bis | Référentiels commités | Commit `51cf77f`, 31 tests verts |
| 6 | `apps/sauvegarde` + `apps/documents` (sous-agent, chiffrement relu ligne à ligne) | Commit `7df4b97`, 126 tests verts. Preuves : aller-retour sauvegarde → restauration identique ; `sorties/essai.pdf` (1 page A4, 60 481 octets, produit avec Chrome, Edge absent de ce poste) |
| 7 | `apps/actes` — Nomenclature, GrilleTarifaire, TarifActe, Visite, Acte, NoteSeance, services, `charger_grille` (sous-agent, services relus) | Livré, 52 tests verts ; commit en attente du socle (dépend de `apps/socle/horloge.py`) |
| 8 | Sous-agents en cours : `apps/socle` ; règles pures du lot 4 (`regles/relances.py`, `rapprochement.py`, `releves.py`) | En cours |
