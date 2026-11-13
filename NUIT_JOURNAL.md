# Journal de nuit

## Au réveil — session du 12 au 13/11/2026

- **Fait** : 57 commits sur `nuit-2026-11-12`, rien n'est poussé, dossier de travail propre. Lots 0 à 8 terminés côté code, plus le module « Demandes » (brief §6.2), l'Annuaire Santé local, un scénario de bout en bout et un jeu de démonstration fictif. **Suite complète sur l'état final : 1946 tests verts, 1 test en attente** (relance par e-mail d'une facture reprise du classeur, qui attend ta décision — Q8 decies).
- **Le scénario de bout en bout** a révélé cinq défauts d'enchaînement entre applications ; les cinq sont corrigés.
- **En cours** : rien. **Restant** : formulaire de feuille de soins (attend le formulaire PDF) ; lot 9 (options, sur tes décisions) ; connecteurs réels (messagerie, Pingen, Apicrypt : tout est en simulation) ; essais sur la Surface (PDF avec Edge, caméra et recadrage des ordonnances, bouton Copier, glisser-déposer).
- **Décisions provisoires** : P1 à P12 dans `QUESTIONS_MATIN.md`, plus celles notées dans chaque question ; toutes marquées `# DÉCISION PROVISOIRE` dans le code.
- **Questions qui t'attendent** : Q1 à Q10 dans `QUESTIONS_MATIN.md` (une trentaine de sous-questions). En premier : Q8 quinquies (réponse de la CPAM sur l'ordonnance de régularisation : un seul paramètre à changer ensuite), Q3 (`/sync-brief` pointe vers le brief d'un autre projet), Q1 (architecture appliquée sans validation préalable).
- **Deux gestes de ta part** : arrêter le processus `python.exe` bloqué (PID 14716, laissé par un test) ; supprimer `%LOCALAPPDATA%\OrthoGestion` (base vide créée par un essai) avant le premier usage réel.
- **Pour essayer** : voir « Pour essayer l'application » plus bas (`manage.py demonstration` dans un dossier `ORTHO_DATA_DIR` de ton choix). Preuves de chaque lot dans `sorties/`.

---

## Plan de la session du 13/11/2026 (« continuer le développement au global »)

**État au départ** : brief toujours en révision 50 ; aucune réponse écrite dans `QUESTIONS_MATIN.md` ; 57 commits, 1946 tests verts, dossier de travail propre ; application de démonstration lancée sur le port 8790.

**Ce qui peut avancer sans tes décisions**
1. **Tests dans un vrai navigateur.** Personne n'avait cliqué dans l'interface : Playwright pilote le Chrome installé (essai fait : connexion, modification en ligne enregistrée à la perte de focus et relue après rechargement). Couvrir les gestes de chaque module et corriger ce qui casse.
2. **Sécurité et socle.** Temporisation après des mots de passe faux (Q10), écran de gestion des comptes, démarrage à l'ouverture de session (brief §11), audit de sécurité de tout le code.
3. **Messagerie réelle.** Connecteur SMTP et mode « brouillon ouvert dans la messagerie » (brief §9), désactivés par défaut, secrets dans le gestionnaire d'identifiants de Windows ; vérifiés sur un faux serveur local, jamais sur un vrai.

**Toujours bloqué par tes décisions ou tes pièces** : lot 9, Pingen et Apicrypt réels, formulaire de feuille de soins, modèle de CRBO et pictogrammes.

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
| 32 | Seconde interruption (limite d'utilisation) puis reprise des trois sous-agents arrêtés | Rien de perdu |
| 33 | Suite complète sur une copie isolée du dépôt _(moi)_ | 1641 tests verts |
| 34 | Écrans de la revue hebdomadaire, des créances, des encaissements, des paiements et des réglages — lot 4c (sous-agent, capture relue) | Commit `d95a7bf`, 34 tests. Preuves : `sorties/lot4-revue-hebdomadaire.png`, `lot4-rapprochement.png`, `lot4-relances-a-valider.png` |
| 35 | Reprise du classeur de suivi sur un classeur fictif — lot 4d (sous-agent) | Commit `93cf989`, 57 tests : 30 lignes lues, 18 factures reprises, 5 terminées non reprises, 6 écartées avec leur motif. Preuves : `sorties/lot4-classeur-fictif.xlsx`, `lot4-rapport-reprise.txt` |
| 36 | Entretien périodique au démarrage puis toutes les 15 minutes, sauvegarde quotidienne automatique et son écran, export complet des données d'un patient (sous-agent) ; lien « Sauvegarde » dans le menu « Plus » _(moi)_ | Commit `06f2651`, 357 tests socle, sauvegarde et référentiels verts. `manage.py entretien` sur une base vide : 11 fonctions, aucune erreur |
| 37 | Module « Demandes » (brief §6.2) : saisie rapide, bilans en attente par lieu, visite créée en choisissant un jour, e-mail d'annonce listant les pièces à préparer (sous-agent, capture relue) ; test de couverture des URL adapté et signalement des demandes anciennes branché sur l'entretien _(moi)_ | Commit `1499da8`, 37 tests. Preuves : `sorties/demandes-en-attente.png`, `demandes-annonce-visite.png` |
| 38 | Scénario de bout en bout sur tous les lots, parcours de 529 adresses sans erreur, jeu de démonstration fictif `manage.py demonstration` (sous-agent) | Commit `53a2096`, 12 tests + 5 tests en attente pour les 5 défauts d'enchaînement trouvés |
| 39 | Trois défauts corrigés : lien « Créances et encaissements » dans le menu ; nom du payeur retiré des libellés de tâches ; jeu fictif indépendant de la date du jour _(moi)_ | Commit `654bbf9` |
| 40 | Annuaire Santé interrogé en local : import en flux des deux fichiers publics, recherche, proposition sur la fiche d'appel et la fiche contact, reprise champ par champ sur clic (sous-agent) | Commit `4e44a4a`, 303 tests référentiels, ordonnances et connecteurs verts. Aucun téléchargement fait : les deux fichiers se téléchargent à la main depuis data.gouv.fr (`manage.py importer_annuaire --help`) |
| 41 | Défaut n° 1 du scénario : proposition « facture entière » quand un virement règle une facture à plusieurs actes (sous-agent) | Commit `730197e`, 37 tests de plus |
| 42 | Défaut n° 2 du scénario : un acte dont l'ordonnance de régularisation est reçue garde une issue (tâche, proposition de facture totale sur confirmation) ; recontrôle automatique quand un paramètre de contrôle change (sous-agent) | Commit `d4e5977`, 8 tests de plus |
| 43 | Suite complète sur l'état final _(moi)_ | **1946 tests verts, 1 en attente** (Q8 decies) |

**À faire par toi** :
- un processus `python.exe` (PID 14716), resté bloqué après un test d'un sous-agent, tourne encore : le sous-agent n'a pas eu le droit de l'arrêter et je ne l'ai pas fait à sa place. Il s'arrête par le Gestionnaire des tâches ;
- le dossier `%LOCALAPPDATA%\OrthoGestion` existe depuis 11:58 avec une base vide et une clé de session, créées par un essai de développement : à supprimer avant le premier usage réel, pour repartir d'un dossier neuf.

**Pour essayer l'application** (données entièrement fictives, jamais le dossier par défaut) :
```
set ORTHO_DATA_DIR=C:\Temp\ortho-demo
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py demonstration
.venv\Scripts\python.exe manage.py lancer
```
La commande `demonstration` affiche une seule fois le mot de passe du compte « demonstration ».

**Lot 4 : terminé.**

**Lots 7 et 8 : terminés.** Le lot 7 attend trois pièces de ta part : le modèle de CRBO, les images des pictogrammes, les libellés des trois textures.

**Lot 6 : terminé.** **Lot 4 : données et services terminés**, écrans en cours ; reste la reprise du classeur de suivi (annexe F), qui demande une bibliothèque de lecture de tableur.

**À corriger par moi** : la barre de navigation passe sur deux lignes à 1440 px depuis l'ajout des liens Visites, Facturation et Ordonnances.

**Lot 5 : terminé côté code** — à essayer sur la Surface pour la caméra et le recadrage tactile ; l'issue du courrier dépend de la réponse de la CPAM (Q8 quinquies).

**Lot 3 : terminé** (il reste le remplissage du formulaire PDF de feuille de soins, qui attend le formulaire).

**Lot 2 : terminé.** **Lot 3 : critères vérifiés** (35,35 € ; 88,37 € ; ALD sans facture avec créance CPAM de 88,37 € ; référence dans l'objet et le corps ; numéros sans trou) — écrans en cours.

**Lot 1 : terminé** — import sans doublon avec rapport, édition en ligne qui survit au rechargement. Reste mineur : bouton « retirer un contact d'un lieu » (le champ existe désormais).

**Lot 0 : terminé** — l'application démarre, une sauvegarde se restaure, un PDF d'essai sort (à rejouer sur la Surface avec Edge).
**Lot 2 : couche calcul terminée** — reste l'écran de saisie des visites et des actes.
