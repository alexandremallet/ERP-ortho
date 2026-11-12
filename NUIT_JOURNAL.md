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
| 20 | Ordonnances : capture, contrôle, demande unique par médecin, tâche d'appel, suivi, réception — lot 5 (sous-agent, préparation d'envoi relue) | Commit `e7f5dbb`, 48 tests : trois patients → une seule demande ; sans e-mail ni Apicrypt → tâche d'appel, puis envoi « à confirmer » dès l'adresse saisie |
| 21 | Relevés, paiements, rapprochement, chèques, soldes, synthèses — lot 4a (sous-agent) | Commit `8701a79`, 48 tests (le message de commit dit 77 par erreur) : sur un relevé OFX fictif, chaque virement nominatif trouve sa facture et le virement CPAM groupé sa combinaison ; rien n'est rapproché sans validation |
| 22 | Écrans de facturation : à facturer, aperçu, émission confirmée, envoi, avoir, attestations, créances, paramètres — lot 3c (sous-agent, capture relue) | Commit `4c579ea`, 29 tests. Preuves : `sorties/lot3-tableau-facturation.png`, `lot3-apercu-brouillon.png`, `lot3-apercu-envoi.png` |
| 23 | Correction : une facture redevient « envoyée » quand son rapprochement est annulé, feuille de soins sans objet _(moi)_ | Commit `a1d9860` |
| 24 | Écrans des ordonnances : capture (caméra, fichier, glisser-déposer), redressement pour Soins 2000, liste de contrôle, demandes aux médecins, fiche d'appel, suivi, réception — lot 5 (sous-agent, capture relue, vérifié par moi dans une copie isolée du dépôt) | Commit `0556b38`, 25 tests. Preuves : `sorties/lot5-controle-ordonnance.png`, `lot5-demande-medecin.png` (+ pages entières). Non vérifiable sans vrai navigateur : caméra, glisser-déposer, rotation et recadrage au doigt |
| 25 | Factures d'établissement par patient et mensuelles multi-entités — lot 6 (sous-agent, capture relue) | Commit `f09a2ac`, 38 tests. Critère : un mois fictif EHPAD + SMR → deux factures, 325,20 € et 189,12 € (somme 514,32 € = somme des parts établissement). Preuves : `sorties/lot6-facture-mensuelle-fictive.pdf`, `lot6-etablissements.png` |
| 26 | Relances et recouvrement : calendrier, lot, mise en demeure, arrêts, décisions, export du dossier, revue hebdomadaire — lot 4b (sous-agent) | Commit `e19aaa5`, 69 tests. Critère : étapes à J+30, J+45, J+60, J+75, fin à J+90 ; un paiement rapproché à J+50 annule la relance préparée. Preuve : `sorties/lot4-mise-en-demeure-fictive.pdf` |
| 27 | Relances des factures d'établissement (e-mail de facturation, sans contact) + annulation automatique d'un envoi (sous-agent) | Commit `90c4640`, 9 tests de plus |
| 28 | Fiche de saisie Soins 2000 en quatorze étapes, liste du soir, statuts — lot 8 (sous-agent, capture relue) | Commit `9b9edec`, 61 tests : chaque valeur de l'annexe A à la bonne étape ; le code CPS n'est ni demandé ni stocké. Preuves : `sorties/lot8-fiche-saisie.png`, `lot8-liste-du-soir.png` |
| 29 | Navigation sur une ligne (menu « Plus »), lien Soins 2000, test de paiements ajusté, liste des fonctions d'entretien périodique dans les réglages _(moi)_ | Commits `f9fffb3`, `0846712`, `ff0171d` |
| 30 | CRBO de déglutition : formulaire tactile, schéma versionné, PDF, envoi, fiche-patient — lot 7 (sous-agent, capture relue) | Commit `983e07e`, 141 tests : toutes les rubriques de l'annexe B dans le PDF ; pictogrammes entourés exactement ceux choisis. Preuves : `sorties/lot7-crbo-fictif.pdf`, `lot7-fiche-patient-fictive.pdf`, `lot7-formulaire-bilan.png` |
| 31 | `openpyxl` installé pour lire les couleurs du classeur de suivi _(moi)_ | Commit `13ebd73` |
| 32 | Sous-agents en cours : écrans de la revue hebdomadaire, des paiements et des relances (lot 4c) ; entretien périodique, sauvegarde quotidienne automatique, export des données d'un patient (compléments du lot 0) ; reprise du classeur de suivi sur un classeur fictif (lot 4d) | En cours |

**Lots 7 et 8 : terminés.** Le lot 7 attend trois pièces de ta part : le modèle de CRBO, les images des pictogrammes, les libellés des trois textures.

**Lot 6 : terminé.** **Lot 4 : données et services terminés**, écrans en cours ; reste la reprise du classeur de suivi (annexe F), qui demande une bibliothèque de lecture de tableur.

**À corriger par moi** : la barre de navigation passe sur deux lignes à 1440 px depuis l'ajout des liens Visites, Facturation et Ordonnances.

**Lot 5 : terminé côté code** — à essayer sur la Surface pour la caméra et le recadrage tactile ; l'issue du courrier dépend de la réponse de la CPAM (Q8 quinquies).

**Lot 3 : terminé** (il reste le remplissage du formulaire PDF de feuille de soins, qui attend le formulaire).

**Lot 2 : terminé.** **Lot 3 : critères vérifiés** (35,35 € ; 88,37 € ; ALD sans facture avec créance CPAM de 88,37 € ; référence dans l'objet et le corps ; numéros sans trou) — écrans en cours.

**Lot 1 : terminé** — import sans doublon avec rapport, édition en ligne qui survit au rechargement. Reste mineur : bouton « retirer un contact d'un lieu » (le champ existe désormais).

**Lot 0 : terminé** — l'application démarre, une sauvegarde se restaure, un PDF d'essai sort (à rejouer sur la Surface avec Edge).
**Lot 2 : couche calcul terminée** — reste l'écran de saisie des visites et des actes.
