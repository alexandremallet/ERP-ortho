# Journal de nuit

## Au réveil — nuit du 12/11/2026

**Travail repris après une interruption** (limite d'utilisation du compte) : les trois sous-agents arrêtés ont été relancés sur leurs fichiers. Le résumé ci-dessous décrit l'état au moment de l'interruption ; il sera réécrit en fin de session.

- **Fait** : 10 commits sur `nuit-2026-11-12`, dernière suite complète relancée : 536 tests verts, plus 198 tests de règles et 8 tests d'avertissements ajoutés et verts depuis. Lot 0 terminé (socle, sauvegarde chiffrée restaurée, PDF d'essai). Lot 2 : calcul terminé (88,37 € = 53,02 + 35,35 ; 61,85 € ; 277,49 € ; circuits A–F). Lot 1 : modèles. Lot 4 : règles pures (relances, rapprochement, relevés).
- **Arrêté en cours de route, NON relu, NON commité** (fichiers présents dans le dossier de travail, à reprendre ou à jeter) : import CSV + données fictives (`apps/referentiels/importation.py`, `fictif.py`, `management/`) ; écrans du lot 1 (`apps/referentiels/views.py`, `urls.py`, `templates/referentiels/`, `templates/base.html`) ; documents, envois et connecteurs simulés (`apps/documents/models.py`, `stockage.py`, `envois.py`, `connecteurs/`). La suite de tests peut être rouge à cause de ces fichiers inachevés : `git stash -u` ou `git status` pour faire le tri.
- **Restant** : finir le lot 1 (écrans, import), écran de saisie des actes (lot 2), lot 3 (factures, numérotation, avoirs, PDF, envoi simulé), puis lots 4 à 9.
- **Décisions provisoires** : 12, listées dans `QUESTIONS_MATIN.md` (P1 à P12).
- **Questions qui t'attendent** : 10 dans `QUESTIONS_MATIN.md` (Q1 à Q10). À lire en premier : Q3 (`/sync-brief` pointe vers le brief d'un autre projet) et Q1 (architecture appliquée sans validation).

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
| 7 | `apps/socle` — premier compte, connexion, verrouillage, paramètres du cabinet, journal en ajout seul, tâches, gabarit maître-détail, édition en ligne, `manage.py lancer` sur 127.0.0.1 (sous-agent, middleware relu) | Commit `8cafeab`, 72 tests. Preuves : `sorties/lot0-accueil.png`, `sorties/lot0-parametres.png` |
| 8 | `apps/actes` — Nomenclature, GrilleTarifaire, TarifActe, Visite, Acte, NoteSeance, services, `charger_grille` (sous-agent, services relus) | Commit `d94e4a0`, 52 tests : critères du lot 2 vérifiés en base |
| 9 | Avertissements « disque non chiffré » et « sauvegarde en retard » branchés sur l'accueil _(moi)_ | Commit `97b9e7b` |
| 10 | Règles pures du lot 4 : `regles/relances.py`, `rapprochement.py`, `releves.py` (sous-agent) | Commit `1976c06`, 198 tests : relances à J+30/45/60/75/90, arrêt au paiement, virement CPAM groupé retrouvé, OFX et CSV lus |
| 11 | Interruption (limite d'utilisation du compte) puis reprise des trois sous-agents arrêtés | Rien de perdu |
| 12 | Documents, envois et connecteurs simulés — lot 3a (sous-agent, `expedier` relu) | Commit `e2ac68e`, 120 tests : rien ne part sans confirmation, attente du réseau, jamais deux envois, simulation seulement |
| 13 | Import CSV dédoublonné + jeu de données fictives — lot 1 (sous-agent ; essai de bout en bout refait par moi dans un dossier temporaire) | Commit `c851ecc`, 38 tests : 10 + 17 + 29 lignes lues, doublons reconnus, 2 lignes écartées avec leur motif, second import sans effet |
| 14 | Écrans maître-détail des référentiels + tâches « coordonnées manquantes » + « Médecins à appeler » — lot 1 (sous-agent, capture relue) | Commit `543b93c`, 54 tests. Preuves : `sorties/lot1-fiche-patient.png`, `lot1-fiche-lieu.png`, `lot1-fiche-medecins.png` |
| 15 | Corrections de modèle signalées par la revue : lien archivé exclu du destinataire des factures ; rattachement contact-lieu archivable _(moi)_ | Commit `1ef8a0a` |
| 16 | Règles pures du lot 5 : contrôle des ordonnances, courrier unique par médecin, suivi (sous-agent) | Commit `b1f340d`, 130 tests : un seul courrier pour trois patients, aucune date imposée (modèle verrouillé) |
| 17 | Écrans visites, actes, tarifs et veille mensuelle — lot 2 (sous-agent, capture relue) | Commit `b816c4f`, 54 tests. Preuves : `sorties/lot2-fiche-visite.png`, `lot2-fiche-visite-complete.png` (trois actes D, E, F ; 277,49 € ; un seul porteur) |
| 18 | Lien « Visites » et historique des actes sur la fiche patient _(moi)_ | Commit suivant, 3 tests |
| 19 | Factures, créances, numérotation, avoirs, PDF, envoi simulé — lot 3 (sous-agent, numérotation et émission relues) | Commit `b8e8828`, 69 tests. Preuve : `sorties/lot3-facture-fictive.pdf` (facture fictive de 40,30 € avec déplacement) |
| 20 | Sous-agents en cours : écrans de facturation (lot 3c) ; relevés, paiements, rapprochement, chèques (lot 4a) ; modèles et services des ordonnances et des demandes aux médecins (lot 5) | En cours |

**Lot 2 : terminé.** **Lot 3 : critères vérifiés** (35,35 € ; 88,37 € ; ALD sans facture avec créance CPAM de 88,37 € ; référence dans l'objet et le corps ; numéros sans trou) — écrans en cours.

**Lot 1 : terminé** — import sans doublon avec rapport, édition en ligne qui survit au rechargement. Reste mineur : bouton « retirer un contact d'un lieu » (le champ existe désormais).

**Lot 0 : terminé** — l'application démarre, une sauvegarde se restaure, un PDF d'essai sort (à rejouer sur la Surface avec Edge).
**Lot 2 : couche calcul terminée** — reste l'écran de saisie des visites et des actes.
