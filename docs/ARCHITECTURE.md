# Architecture — proposition à valider

Reprend la proposition du brief §11 (Django, SQLite, rendu serveur, HTMX). Appliquée
provisoirement pendant la nuit du 12/11/2026 ; rien n'y est irréversible.

## Pile

| Sujet | Choix | Pourquoi |
| --- | --- | --- |
| Python | 3.14 (venv `.venv`) | Version déjà installée sur le poste |
| Cadre | Django 5.2 LTS | Maintenu jusqu'en avril 2028 ; passage à la 6.2 LTS ensuite |
| Serveur | waitress, lié à `127.0.0.1` | WSGI pur Python, rien à installer sur Windows |
| Fichiers statiques | whitenoise, HTMX embarqué dans `static/` | Aucun CDN : l'interface marche sans réseau |
| Base | SQLite, mode WAL, hors dépôt | Sauvegarde par copie cohérente (API `backup` de SQLite) |
| Chiffrement des sauvegardes | `cryptography` (AES-256-GCM, clé dérivée par scrypt) | Bibliothèque de référence, roues Windows |
| Secrets | `keyring` → gestionnaire d'identifiants de Windows | Brief §10 |
| PDF | HTML + CSS imprimés par Edge (ou Chrome) sans interface | Brief §11 ; essai au lot 0 |
| Tests | pytest + pytest-django, données fictives | Un scénario de bout en bout par lot |

## Arborescence

```
config/            réglages Django (settings.py, settings_test.py), urls, wsgi
regles/            règles de gestion PURES : ni Django, ni base, ni réseau, ni horloge
apps/socle/        connexion, verrouillage, Parametres, Journal, Tache, gabarit de base
apps/sauvegarde/   sauvegarde chiffrée, restauration, contrôle du chiffrement du disque
apps/documents/    génération PDF, stockage des fichiers (chemin + empreinte)
apps/referentiels/ Lieu, EntiteFacturation, Contact, Patient, liaisons, import CSV
apps/actes/        Visite, Acte, NoteSeance, Nomenclature, Tarif
apps/facturation/  Facture, LigneFacture, Avoir, Creance (lot 3)
connecteurs/       une interface par service externe + implémentation de simulation
tests/             tests/regles (sans Django), tests/<app>, scénarios de lot
```

Applications à venir : `paiements` (lot 4), `ordonnances` (lot 5), `bilans` (lot 7),
`soins2000` (lot 8).

## Conventions

- **Vocabulaire métier en français, sans accent dans les identifiants** : `Lieu`,
  `Acte`, `ticket_moderateur`. Jamais `amo` seul : `lettre_cle_amo`, `part_obligatoire`
  (brief §4).
- **Argent** : `Decimal`, arrondi au centime `ROUND_HALF_UP`, jamais de `float`.
  En base : `DecimalField(max_digits=9, decimal_places=2)` ; les coefficients ont
  2 décimales, la valeur de la lettre-clé 2, le tarif kilométrique 2.
- **Paramètres datés** : tarifs, indemnités, délais portent une date d'effet et sont
  lus à la date de l'acte ; aucune constante métier dans le code (brief §1).
- **Règles pures** : `regles/` reçoit des faits (dataclasses gelées) et rend un
  résultat ; les modèles Django l'appellent, jamais l'inverse. Testé par tables de cas.
- **Aucune suppression** : `archive_le` sur patients, lieux, contacts ; pas de vue
  de suppression ; `on_delete=PROTECT` sur les clés étrangères métier.
- **Journal d'audit** : `apps.socle.journal.tracer(action, objet, detail)` pour tout
  envoi, émission de facture, paiement, export, changement de statut.
- **Journaux techniques** : identifiants numériques seulement, jamais de nom de
  patient ni de contenu de document.
- **Flux sortants** : uniquement via `connecteurs/`, simulation par défaut
  (`settings.CONNECTEURS_MODE_SIMULATION`), aperçu et confirmation avant tout envoi.
- **Écritures de fichiers** : atomiques (fichier temporaire puis `os.replace`).
- **Données** : `ORTHO_DATA_DIR`, par défaut `%LOCALAPPDATA%\OrthoGestion` — base,
  documents, clé de session. Jamais dans le dépôt, jamais sur le Drive partagé.

## Stockage des rubriques du bilan (question du brief §8)

Proposition, à confirmer au lot 7 : JSON validé par un schéma versionné pour les
rubriques à choix, colonnes typées pour les données communes (titre, observations
générales, conclusion, projet thérapeutique). Les rubriques évolueront avec les
futurs types de bilan et ne servent ni aux calculs ni aux recherches ; un schéma
versionné évite une migration à chaque retouche du formulaire.

## Commandes

```
.venv\Scripts\python.exe -m pytest                 # toute la suite
.venv\Scripts\python.exe manage.py migrate         # crée ou met à jour la base
.venv\Scripts\python.exe manage.py lancer          # démarre l'application sur 127.0.0.1
.venv\Scripts\python.exe manage.py donnees_fictives  # jeu de données de démonstration
.venv\Scripts\python.exe manage.py sauvegarder     # sauvegarde chiffrée
.venv\Scripts\python.exe manage.py restaurer <fichier> --vers <dossier>
```
