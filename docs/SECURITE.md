# Audit de sécurité — 13/11/2026

Portée : tout le code du dépôt (`apps/**`, `connecteurs/**`, `config/**`, `templates/**`,
`static/js/**`, `requirements.txt`), relu au regard du brief §10 (sécurité, confidentialité,
conformité), §11 (lancement, tâches planifiées) et §3 (deux utilisateurs, jamais en même
temps). Lecture seule hors de `apps/socle` ; les constats du socle sont corrigés (avec test),
les autres sont décrits avec le correctif à appliquer.

Pendant l'audit, deux autres chantiers écrivaient en parallèle (`apps/documents`,
`connecteurs/smtp.py`, `connecteurs/brouillon.py`, interface des autres applications) : leur
état relu est celui du 13/11 en milieu de journée, à revoir quand ils seront terminés.

Gravités : **critique** (fuite ou altération de données sans action de l'utilisatrice),
**élevé**, **moyen**, **faible**, **information**.

**Mot de passe à l'ouverture : facultatif.** Choix de l'utilisatrice du 13/11/2026
(réponse à Q10 : « pas besoin de mot de passe et de login pour l'instant ») : par défaut,
l'application ouvre d'office la session d'un compte local « cabinet » (sans mot de passe
utilisable) ; ni connexion ni verrouillage après inactivité. Les données sont alors protégées
par la session Windows (à verrouiller, Windows + L), le chiffrement du disque (BitLocker,
contrôlé à l'accueil) et le serveur limité à 127.0.0.1. La case « Demander un mot de passe à
l'ouverture » (Paramètres > Sécurité) ou le réglage `FORCER_MOT_DE_PASSE`
(`ORTHO_FORCER_MOT_DE_PASSE=1`) rétablissent la connexion, le verrouillage, la
temporisation (S1) et l'écran « Comptes » ; les constats ci-dessous qui supposent une
connexion (S1, S8, R6) ne valent que dans ce mode.

## 1. Synthèse

| # | Gravité | Fichier | Constat | État |
| --- | --- | --- | --- | --- |
| S1 | moyen | `apps/socle/views.py` (connexion, déverrouillage) | Aucun frein aux essais de mot de passe | **corrigé** |
| S2 | moyen | `apps/socle/middleware.py` | Aucune politique de contenu (CSP) ni `Cache-Control: no-store` sur les pages de patients | **corrigé** |
| S3 | moyen | `apps/socle/admin.py` | Administration Django : comptes et groupes modifiables et supprimables, tâches modifiables (dont `url_cible`) | **corrigé** (socle) ; reste R4 |
| S4 | faible | `templates/socle/_tache.html` | Lien de tâche rendu sans contrôle : `javascript:` possible si `url_cible` est modifiée hors des services | **corrigé** |
| S5 | faible | `apps/socle/avertissements.py:57` | `logger.exception` : trace complète (message d'erreur, valeurs) dans le journal technique | **corrigé** |
| S6 | faible | `templates/socle/journal.html`, `taches.html` | Gestionnaires `onchange` en ligne, incompatibles avec une CSP stricte | **corrigé** |
| S7 | information | `apps/socle/management/commands/lancer.py` | Port occupé par un autre programme : la fenêtre s'ouvrait sur ce programme | **corrigé** |
| S8 | faible | `apps/socle/middleware.py` | `/admin/login/` restait joignable par une session ouverte et authentifiait sans temporisation (essais illimités sur le compte administrateur) | **corrigé** |
| R1 | **moyen** | `apps/relances/views.py:623-648`, `apps/relances/forms.py:64-77` | Avis de réception téléversé sans contrôle du contenu, puis servi `inline` avec un type déduit du NOM fourni : un `.html`/`.svg` s'exécute dans l'origine de l'application | à corriger |
| R2 | **moyen** | `apps/sauvegarde/forms.py:17-26` | Destination de sauvegarde : un chemin réseau `\\serveur\partage` est accepté (sauvegarde hors du poste ; `is_dir()` ouvre une connexion SMB) | à corriger |
| R3 | **moyen** | `apps/sauvegarde/service.py:152,309`, `apps/documents/pdf.py:112`, `apps/relances/views.py:725` | Base en clair, zip de sauvegarde, HTML des PDF et dossiers de recouvrement écrits dans `%TEMP%` (hors du dossier des données) ; restes en clair si le processus est tué | à corriger |
| R4 | **moyen** | `apps/actes/admin.py`, `apps/ordonnances/admin.py`, `apps/facturation/admin.py`, `apps/paiements/admin.py`, `apps/relances/admin.py` | Administration Django : actes, visites, notes de séance, nomenclature, grilles tarifaires, ordonnances, paramètres modifiables hors des règles métier | à corriger |
| R5 | **moyen** | `.claude/` (absent : `settings.json`) | Brief §10 : « dossier des données réelles interdit de lecture à Claude Code par une règle de permission » — aucune règle `deny` | à corriger |
| R6 | faible | `apps/sauvegarde/views.py:85-107` | La phrase secrète des sauvegardes se remplace sans ressaisir le mot de passe du compte | à corriger |
| R7 | faible | `apps/ordonnances/views.py:101-115, 798-815` | Des GET écrivent : ouverture de la tâche d'appel, `url_cible` des tâches | à corriger |
| R8 | faible | `apps/relances/dossier.py:60-68,177` | `preuves.csv` : cellules `adresse` et `identifiant_externe` non neutralisées (formules de tableur) | à corriger |
| R9 | faible | `apps/soins2000/services.py:296`, `apps/sauvegarde/disque.py:62` | `explorer.exe` et `powershell.exe` lancés par leur nom : résolus aussi dans le dossier courant (ici le Drive partagé) | à corriger |
| R10 | faible | `config/settings.py` | Réglages à durcir : cookie CSRF, durée de session, dossier temporaire des téléversements, journal technique | à corriger (§5) |
| R11 | faible | `templates/soins2000/liste.html:14`, `templates/referentiels/contacts.html:13,17`, `templates/ordonnances/liste.html:10` | `onchange="this.form.submit()"` en ligne : toléré par empreinte dans la CSP, à migrer | à corriger |
| R12 | information | `requirements.txt` | Bornes basses seulement (sauf Django) ; aucun fichier de versions figées | à corriger |
| R13 | information | `apps/facturation/reprise.py:504` | `openpyxl` sans `defusedxml` pour lire un classeur | à décider |
| R14 | information | `apps/sauvegarde/chiffrement.py:53-55`, `service.py:254-261` | Restauration : bornes scrypt jusqu'à 2 Gio de mémoire ; taille d'une entrée contrôlée après extraction | à décider |
| R15 | information | `apps/socle/management/commands/lancer.py` (profil Edge) | Le cookie de session « expire à la fermeture du navigateur » : Edge peut rester actif en arrière-plan (démarrage rapide) | information |
| R16 | information | `config/urls.py` | Recommandation sur l'administration Django : la garder en lecture seule, ou la retirer | décision (§4) |

Aucun constat critique ni élevé.

## 2. Constats corrigés dans le socle

### S1 — Temporisation après des mots de passe faux (moyen) — corrigé
Avant : essais illimités à la connexion et au déverrouillage (un poste laissé verrouillé
pouvait être attaqué au clavier ou par un script local sur 127.0.0.1).
Correctif : `apps/socle/temporisation.py`, modèle `CompteurEchecs` (migration
`socle/0003`). Compteur par compte ET pour le poste, en base ; à partir de N échecs
consécutifs (paramètre « Mots de passe faux de suite avant une attente », défaut 5 ; poste :
2N), attente de 30 s, 1 min, 2 min… plafonnée à 15 min ; pendant l'attente, le mot de passe
n'est pas vérifié ; message « nouvel essai possible dans … » (réponse 429) ; remise à zéro à
la connexion réussie ; jamais de blocage définitif ; chaque mise en attente tracée
(`connexion_temporisee`, sans le nom saisi). Le nom saisi n'est jamais conservé : un nom
inconnu compte dans « compte:inconnu ». Couvre aussi « Changer mon mot de passe ».
Tests : `tests/socle/test_temporisation.py`.

### S2 — En-têtes de sécurité (moyen) — corrigé
`apps/socle/securite.py`, posé par `VerrouillageMiddleware` sur toute réponse (redirections
de connexion et de verrouillage, 401 HTMX, PDF et téléchargements compris) :
- pages HTML : `default-src 'self'` ; `script-src <origine>/static/` seulement (pas même
  `'self'` : un fichier téléversé ne peut pas devenir un script — atténue R1) ; ni
  `unsafe-eval`, ni `unsafe-inline` pour les scripts ; `object-src 'none'` ;
  `base-uri 'none'` ; `form-action 'self'` ; `frame-ancestors 'self'` ;
  `img-src 'self' data: blob:` (pictogrammes intégrés aux aperçus de compte rendu, aperçu
  local de la photo d'ordonnance) ;
- PDF : `frame-ancestors 'self'` seul (le lecteur PDF de Chromium ne s'affiche pas sous un
  `object-src` ou `default-src` restrictif) ; images et autres fichiers affichés :
  `sandbox; frame-ancestors 'self'` (un SVG n'exécute rien) ; téléchargements :
  `frame-ancestors 'self'` ;
- partout : `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`,
  `X-Frame-Options: SAMEORIGIN` (cohérent avec `frame-ancestors`), `Cache-Control: no-store`
  (toute page porte au moins l'arborescence des patients ; une valeur existante qui contient
  déjà `no-store` est gardée).
- `htmx-config` : `allowEval:false` (`templates/base.html`).
- Feuilles de style et images de l'habillage (`static/css/theme.css`, icônes SVG locales de
  `static/icones/` employées en `mask`) : couvertes par `style-src 'self'` et
  `img-src 'self'` ; aucune ressource externe n'est permise.

Ce qui oblige à garder des exceptions :
- `style-src 'unsafe-inline'` : l'aperçu de facture est un cadre `srcdoc`
  (`templates/facturation/apercu.html:35`) qui hérite de la politique de la page et contient
  le bloc `<style>` de `apps/facturation/templates/facturation/pdf/_base.html` ; les aperçus
  HTML des comptes rendus et de la fiche-patient (`templates/bilans/pdf/crbo.html`,
  `fiche_patient.html`) ont un bloc `<style>` ; deux attributs `style=""`
  (`templates/referentiels/patient.html:10`, `templates/bilans/pdf/fiche_patient.html:49`).
  Retirer cette exception demande des feuilles de style externes pour ces gabarits.
- `'unsafe-hashes'` + empreinte de `this.form.submit()` : seul gestionnaire en ligne
  autorisé, le temps de migrer R11.
Effet de bord voulu : `relances:document` (lettre de mise en demeure dans un cadre de
`templates/relances/mise_en_demeure.html:14`) n'avait pas `xframe_options_sameorigin` ; il
s'affiche maintenant dans son cadre.
Tests : `tests/socle/test_entetes.py` (politique, fichiers, redirections, sonde de santé,
toutes les URL) ; suite complète et tests d'interface (vrai navigateur, échec sur toute
erreur de console, donc sur toute violation de CSP) verts.

### S3 — Administration Django du socle (moyen) — corrigé
Avant : `auth.User` et `auth.Group` avec ajout, modification (droits, mot de passe) et
suppression ; `Tache` modifiable (dont `url_cible`, `libelle`) ; `ParametresCabinet`
modifiable hors de l'écran. Correctif : `apps/socle/admin.py` — tout en consultation seule,
y compris comptes et groupes (désinscrits puis réinscrits en lecture seule). Les comptes se
gèrent par l'écran « Comptes ». Tests : `test_aucune_suppression_par_l_administration_technique`,
`tests/socle/test_journal.py::test_admin_en_lecture_seule`.

### S4 — Lien de tâche (faible) — corrigé
`Tache.lien_sur` ne rend `url_cible` que si c'est un chemin local (« /… », pas « // », ni
`\`, ni caractère de contrôle) ; `_tache.html` l'utilise. Test : `test_lien_de_tache_toujours_local`.

### S5 — Trace complète dans le journal technique (faible) — corrigé
`avertissements.collecter` journalise désormais le type d'erreur seul.

### S6 — Scripts en ligne des gabarits du socle (faible) — corrigé
`data-soumission-auto` + délégation dans `static/js/socle.js`. Test :
`test_gabarits_du_socle_sans_script_en_ligne`.

### S7 — `lancer` face à un port occupé (information) — corrigé
Sonde `/sante/` (sans session, sans base, sans cookie : `{"application": "ortho-gestion",
"etat": "ok"}`), interrogée sans mandataire ; si le port répond autre chose : message clair
proposant `ORTHO_PORT`, code de sortie 3, aucune fenêtre. La route `/sante/` n'a
volontairement pas de nom (voir §6). Tests : `tests/socle/test_lancer.py` (serveurs factices).

### S8 — Connexion de l'administration Django (faible) — corrigé
Une session ouverte (compte non administrateur) atteignait `/admin/login/`, dont le
formulaire authentifie sans passer par S1. Le middleware y répond désormais 403 ; la seule
connexion est celle du socle. Test : `test_connexion_de_l_administration_django_fermee`.

## 3. Constats à corriger hors du socle

### R1 — Avis de réception servi comme page active (moyen)
`apps/relances/forms.py:64-77` ne contrôle que la taille ; `services.enregistrer_avis_reception`
range le fichier sous le nom fourni par le navigateur ; `views.document` (l. 644-646) sert
`mimetypes.guess_type(nom)` en `inline`. Scénario : un fichier « AR.html » ou « AR.svg »
(pièce jointe piégée reçue par e-mail, glissée par erreur) est ouvert depuis la fiche de mise
en demeure : son contenu s'exécute dans l'origine `127.0.0.1:8765`, qui voit tous les
dossiers. Atténuation actuelle (S2) : les scripts en ligne sont refusés et seuls ceux de
`/static/` sont permis ; un SVG est servi en `sandbox`. Le risque résiduel est un formulaire
ou un lien trompeur dans la page.
Correctif : dans `AvisReceptionForm.clean_fichier`, réutiliser
`apps.ordonnances.forms.type_de_fichier` (signature PDF, JPEG, PNG, WebP) et refuser le reste ;
ranger avec l'extension déduite de la signature (`nom = f"Avis de reception{extension}"`) ;
dans `views.document`, servir le type déduit de la signature des premiers octets (comme
`ordonnances.views._servir`) et `attachment` si elle n'est pas reconnue.

### R2 — Destination de sauvegarde réseau (moyen)
**Décision D96 du 15/11/2026 :** l'utilisateur envoie la sauvegarde, chiffrée par son mot de
passe, dans un dossier Google Drive. Le point reste vrai pour un chemin de partage réseau.

`DestinationForm.clean_chemin` accepte `\\serveur\partage\…` (absolu sous Windows). Brief §10 :
une sauvegarde externalisée est une activité d'hébergement ; la destination doit être un
support que l'orthophoniste détient. De plus `chemin.is_dir()` sur un chemin UNC déclenche une
authentification SMB vers ce serveur (empreinte NTLM du compte Windows).
Correctif : refuser tout chemin dont `Path(brut).drive` commence par `\\` (ou `//`) AVANT
`is_dir()`, ainsi que les lecteurs réseau mappés (`ctypes.windll.kernel32.GetDriveTypeW(
"E:\\") == 4`, DRIVE_REMOTE) ; message : « Choisissez un dossier d'un disque branché sur ce
poste. »

### R3 — Fichiers en clair dans `%TEMP%` (moyen)
- `apps/sauvegarde/service.py:152` : copie complète de la base + zip en clair dans
  `tempfile.mkdtemp()` (dossier temporaire de Windows) ; idem l. 309 à la restauration.
- `apps/documents/pdf.py:112` : `document.html` (données de patients) et le PDF produit.
- `apps/relances/views.py:725` : dossier de recouvrement (factures, lettres).
Ils sont supprimés en fin de traitement (`finally`, `rmtree(ignore_errors=True)`), mais un
arrêt brutal, un antivirus qui garde le fichier ouvert ou une erreur de suppression laissent
des données de santé hors du dossier des données, hors des sauvegardes et hors de l'export
patient. Correctif : créer ces dossiers sous `settings.DATA_DIR / "tmp"` (paramètre `dir=`),
même disque que la base (chiffré, ACL de l'utilisateur), et purger ce dossier au démarrage
(une fonction de plus dans `ENTRETIEN_FONCTIONS`, ou dans `lancer`). Pour
`sauvegarde/service.py` (sans Django), passer le dossier en argument.

### R4 — Administration Django des autres applications (moyen)
Restent modifiables par `/admin/` (super-utilisateur) : `Nomenclature`, `GrilleTarifaire`,
`TarifActe` (y compris d'une grille déjà validée : contourne « un changement de tarif ne
modifie jamais un acte passé » et la validation manuelle), `Visite`, `Acte` (champs non
listés en lecture seule), `NoteSeance` (texte confidentiel affiché et modifiable),
`ParametresOrdonnances`, `Ordonnance`, `DemandeMedecin`, `ParametresFacturation`
(format de numérotation), `ParametresPaiements`, `ParametresRelances`. Aucune suppression
n'est possible (bien vu), mais ces modifications ne passent ni par les règles ni par le
journal d'audit. Correctif : une classe de base `LectureSeuleAdmin` (ajout, modification,
suppression refusés) pour chacun de ces `ModelAdmin`, et retirer `NoteSeance` de
l'administration. Voir aussi R16.

### R5 — Règle de permission sur le dossier des données (moyen)
Aucun `.claude/settings.json` versionné ; `settings.local.json` (ignoré par git) n'a pas de
règle `deny`. Correctif (fichier versionné `.claude/settings.json`) :
`{"permissions": {"deny": ["Read(//C:/Users/*/AppData/Local/OrthoGestion/**)",
"Edit(//C:/Users/*/AppData/Local/OrthoGestion/**)", "Bash(*OrthoGestion*)"]}}` — et la même
chose pour toute valeur réelle d'`ORTHO_DATA_DIR`.

### R6 — Phrase secrète des sauvegardes sans réauthentification (faible)
`sauvegarde.views.definir_phrase` remplace la phrase par la seule session ouverte. Une
personne devant un poste déverrouillé peut fixer une phrase qu'elle connaît, puis emporter le
support externe. Correctif : champ « mot de passe du compte » dans `PhraseForm`, vérifié par
`request.user.check_password` (et compté par `apps.socle.temporisation.noter_echec`).

### R7 — GET qui écrivent (faible)
`ordonnances.views.demande` (GET) ouvre la tâche d'appel et prépare l'envoi
(`_ouvrir_tache_appel_si_besoin`, DÉCISION PROVISOIRE l. 802) ; `liste`, `liste_demandes`,
`demande` modifient `Tache.url_cible` (`_relier_taches`). Le cookie de session
`SameSite=Strict` empêche un autre site de les provoquer ; le risque est surtout fonctionnel
(préchargement, rechargement). Correctif : poser `url_cible` à la création de la tâche dans
les services ; ouvrir la tâche d'appel par un POST (bouton « Préparer l'appel »).

### R8 — CSV de preuves non neutralisé (faible)
`relances/dossier.py` écrit `adresse` (texte saisi : adresse postale) et `identifiant_externe`
(rendu par le prestataire) sans neutraliser `=`, `+`, `-`, `@`. Correctif : réutiliser
`apps.paiements.vues_donnees._cellule` (à déplacer dans un module commun) sur chaque valeur.

### R9 — Exécutables résolus par leur nom (faible)
`["explorer.exe", "/select,", …]` et `["powershell.exe", …]` : `CreateProcess` cherche aussi
dans le dossier courant, qui peut être le dépôt sur le Drive partagé. Correctif :
`Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"` et
`… / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"` (déjà fait dans
`apps/socle/demarrage.py`).

### R10 — Réglages (faible) — voir §5.

### R11 — Gestionnaires en ligne restants (faible)
Remplacer `onchange="this.form.submit()"` par `data-soumission-auto` dans les trois gabarits
cités ; retirer ensuite `GESTIONNAIRES_EN_LIGNE` de `apps/socle/securite.py`.

### R12 — Dépendances (information)
`requirements.txt` : `Django>=5.2.8,<5.3` (borné, bien) ; `waitress>=3.0`, `whitenoise>=6.7`,
`cryptography>=44`, `keyring>=25`, `openpyxl>=3.1`, `pytest`, `pytest-django`, `playwright` :
bornes basses seulement. Versions installées le 13/11 : Django 5.2.19, waitress 3.0.2,
whitenoise 6.12.0, cryptography 50.0.2, keyring 25.7.0, openpyxl 3.1.5, playwright 1.65.1.
Correctif : figer un fichier `requirements.lock` (`pip freeze`, avec `--require-hashes` à
terme) et réserver `requirements.txt` aux bornes ; vérifier les avis de sécurité de Django et
de `cryptography` à chaque mise à jour (veille mensuelle, comme la NGAP). Aucune analyse de
vulnérabilités n'a pu être faite (pas de réseau).

### R13 — Lecture de classeur (information)
`openpyxl.load_workbook` sans `defusedxml` (non installé) : le XML d'un classeur piégé peut
consommer de la mémoire ; l'import est une commande lancée sur un fichier choisi. Python 3.14
embarque un expat protégé contre l'expansion d'entités. Décision : installer `defusedxml`
(openpyxl l'utilise de lui-même) ou l'accepter.

### R14 — Restauration (information)
**Depuis le 15/11/2026 (D96)** ce point ne concerne plus que la relecture des anciennes
sauvegardes `.orthosav`. Le nouveau format (ZIP AES-256, norme WinZip) dérive sa clé par
PBKDF2 à 1000 tours, imposé par la norme : seule la longueur du mot de passe protège.

L'en-tête accepte `log2 N ≤ 20` et `r ≤ 16` : jusqu'à 2 Gio de mémoire pour scrypt sur un
fichier forgé. L'archive étant authentifiée (AES-GCM, clé dérivée de la phrase), seul le
détenteur de la phrase peut fabriquer une archive acceptée : la « bombe zip » n'est pas
exploitable par un tiers. Durcissement possible : `log2 N ≤ 18`, `r ≤ 8` ; arrêter la copie
d'une entrée dès que `taille > attendu["taille"]`.

### R15 — Session et navigateur (information)
`SESSION_EXPIRE_AT_BROWSER_CLOSE = True` : un cookie de session ; Edge (profil dédié de
`lancer`) peut rester en arrière-plan après fermeture de la fenêtre et garder ce cookie. Le
verrouillage après inactivité (serveur et `socle.js`) borne l'exposition. Durcissement :
`SESSION_COOKIE_AGE` court (§5) et, dans `lancer.commande_fenetre`, désactiver le mode
arrière-plan du profil dédié (à essayer sur le poste).

## 4. Administration Django : recommandation

Qui peut entrer : `/admin/` passe par `VerrouillageMiddleware` (session ouverte et non
verrouillée exigées), puis exige `is_staff` ; seul le premier compte (super-utilisateur) et les
comptes créés « administrateur » l'ont. Ce qu'on y fait : après S3 et R4, consultation seule.

Recommandation : **la garder en lecture seule pour le dépannage** (voir une entrée de journal,
un envoi, une tâche), une fois R4 appliqué. Si R4 n'est pas appliqué, **la retirer** :
supprimer `path("admin/", admin.site.urls)` de `config/urls.py` (et
`django.contrib.admin` de `INSTALLED_APPS`) — je ne l'ai pas fait, ce fichier n'est pas dans
mon périmètre. `/admin/password_change/` reste ouvert : il change le mot de passe sans
journal d'audit ; l'écran « Changer mon mot de passe » doit être le seul chemin (à retirer avec
l'administration, ou à rediriger).

## 5. Réglages à ajouter à `config/settings.py`

```python
# Session et CSRF
SESSION_COOKIE_AGE = 12 * 3600          # DÉCISION À PRENDRE : une journée de travail
CSRF_COOKIE_HTTPONLY = True             # le jeton est lu dans la page, pas dans le cookie
CSRF_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_NAME = "ortho_session"   # facultatif

# Temporisation des mots de passe faux (lus par apps/socle/temporisation.py, ces valeurs
# sont les défauts actuels)
CONNEXION_PREMIER_DELAI_S = 30
CONNEXION_DELAI_MAX_S = 15 * 60
CONNEXION_OUBLI_HEURES = 24

# Téléversements : jamais dans %TEMP% (R3)
FICHIERS_TEMPORAIRES_DIR = DATA_DIR / "tmp"
FILE_UPLOAD_TEMP_DIR = FICHIERS_TEMPORAIRES_DIR
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2000

# Journal technique : fichier tournant dans DATA_DIR / "journaux" (aujourd'hui console
# seulement : rien n'est gardé quand l'application est lancée sans fenêtre), et un filtre
# qui retire les traces d'exception de django.request (une erreur 500 peut citer une valeur).
```
`SecurityMiddleware` pose déjà `nosniff` et `Referrer-Policy: same-origin` par défaut ; le
socle les force aussi. `DEBUG` s'active par `ORTHO_DEBUG=1` : jamais sur le poste réel (pages
d'erreur avec les valeurs).

## 6. Ce qui a été vérifié et trouvé sain

- **Contrôle d'accès** : `VerrouillageMiddleware` couvre toute URL hors `static/`,
  `favicon.ico`, connexion, premier compte et `/sante/` ; vérifié par un test qui parcourt
  TOUS les motifs d'URL (plus de 150, administration comprise), en GET et POST, sans session (302
  vers la connexion, 401 en HTMX) et session verrouillée (302 vers « Verrouillé », 401 en
  HTMX) — téléchargements de PDF, scans, exports et fragments HTMX compris. `/sante/` ne lit
  ni session ni base. Aucune distinction de droits entre « Orthophoniste » et
  « Gestionnaire » : les deux voient tout, y compris les notes de séance. Le brief ne demande
  pas de restriction ; si une est voulue, c'est une décision métier (à porter dans
  `docs/QUESTIONS.md`).
- **Session** : `HttpOnly`, `SameSite=Strict`, cookie de session (expire à la fermeture),
  identifiant renouvelé à la connexion (`login`), au déverrouillage (`cycle_key`) et au
  changement de mot de passe (`update_session_auth_hash`) ; un changement de mot de passe ou
  une désactivation ferment les autres sessions (testé) ; `ALLOWED_HOSTS` limité à
  `127.0.0.1`/`localhost` (pas de rebinding DNS) ; écoute refusée hors boucle locale (testé).
- **Redirections** : tous les `next`/`retour` passent par `socle.middleware.url_sure`
  (hôte, schéma, chemin commençant par « / ») ; aucune autre redirection construite depuis la
  requête.
- **CSRF** : aucun `csrf_exempt` ; toutes les actions sont en POST (`require_POST` ou
  branche POST explicite) avec jeton (formulaire, `hx-headers`, `X-CSRFToken` des `fetch`) ;
  seules exceptions de GET qui écrivent : R7.
- **Injection SQL** : aucun `raw`, `extra` ni `cursor.execute` sur la base Django ; l'annuaire
  (`apps/referentiels/annuaire.py`) utilise `sqlite3` avec des requêtes paramétrées (`?`), les
  seules parties formatées étant des listes de colonnes constantes et des marqueurs `?`.
- **Commandes système** : `subprocess` toujours avec une liste d'arguments, jamais
  `shell=True` ; navigateur des PDF lancé par chemin absolu, réseau neutralisé
  (`--host-resolver-rules`, mandataire inexistant, boucle locale non exemptée) ; script
  PowerShell du disque constant (seule une lettre de lecteur validée y entre) ; R9 seul reste.
- **Gabarits** : aucun `autoescape off` ; `|safe` seulement sur des aides de validateurs de
  mot de passe ; `mark_safe` seulement sur des rendus de gabarits échappés ou des constantes
  (SVG des pictogrammes) ; `format_html` employé avec des arguments ; `srcdoc` de l'aperçu de
  facture passé par `force_escape` et `sandbox` sans `allow-scripts`. Noms de patients,
  libellés de relevé, notes, noms de fichiers : tous rendus échappés.
- **CSV** : export des encaissements neutralisé (`_cellule`) ; reste R8.
- **En-têtes d'e-mail** : `email.message.EmailMessage` (politique par défaut) refuse tout
  retour à la ligne dans un en-tête (simulation et `connecteurs/smtp.py`) ; TLS vérifié, TLS 1.2
  minimum, pas de repli en clair hors boucle locale dans `smtp.py` (relu en cours d'écriture).
- **Téléversements** : ordonnances et pièces des demandes : taille (20 Mo) et signature des
  premiers octets, le nom et le type annoncés ne font pas foi ; scans servis avec le type de la
  signature, `nosniff`, `no-store`, `attachment` si inconnu. Relevé bancaire : taille bornée,
  contenu analysé comme texte. Reste R1.
- **Traversée de chemin** : `documents.models.chemin_sous_documents` refuse absolu, lecteur,
  `..` et toute sortie après résolution ; `stockage.ranger` assainit chaque segment (noms
  réservés Windows, caractères interdits, « .. » réduit) et revérifie ; tout fichier servi
  passe par `stockage.ouvrir` (chemin + empreinte SHA-256) ; `soins2000.chemin_image`
  revérifie l'appartenance à `DOCUMENTS_DIR` ; la restauration refuse `..`, `\`, `:`, chemins
  absolus et vérifie après résolution ; l'export patient travaille dans `DATA_DIR`. Aucun
  chemin fourni par la requête n'atteint le disque, sauf la destination de sauvegarde (R2).
- **Secrets** : `SECRET_KEY` générée dans `DATA_DIR` (hors dépôt) ; phrase de sauvegarde et
  mot de passe SMTP dans le gestionnaire d'identifiants (`keyring`), jamais réaffichés
  (`render_value=False`), `sensitive_post_parameters` ; aucune clé, aucun jeton dans le dépôt ;
  le seul IBAN présent est l'exemple public `FR76 3000 6000 0112 3456 7890 189` (données
  fictives des tests et de la démonstration).
- **Journaux** : les 81 appels `logger.*` d'`apps/` et `connecteurs/` passés en revue (ceux
  qui ne formatent pas seulement des identifiants relus un à un) : identifiants numériques,
  codes et types d'erreur seulement, sauf S5 (corrigé) ; les appels `tracer(` passés en revue
  par recherche des paramètres libres (`motif`, `note`, `nom`, `libelle`, `adresse`…) :
  codes seulement (les `motif` de relance et d'envoi sont des codes fixés par le code).
- **Chiffrement des sauvegardes** (`apps/sauvegarde/chiffrement.py`, `service.py`) :
  scrypt (N = 2^17, r = 8, p = 1, sel aléatoire de 16 octets) → clé AES-256 propre au
  fichier ; AES-256-GCM par blocs de 1 Mio, nonce = préfixe aléatoire (7) + compteur (4) +
  drapeau de dernier bloc (construction STREAM) : troncature, permutation ou ajout de blocs
  détectés ; en-tête en données associées ; vérificateur HMAC de la phrase avant tout
  déchiffrement ; `compare_digest` ; bornes des paramètres lues ; écriture atomique et
  relecture complète avant renommage ; aucune ancienne sauvegarde effacée ; phrase jamais
  journalisée (seulement « définie / absente »). Restes : R3, R14 ; la phrase reste en
  mémoire Python le temps de la sauvegarde (inévitable en Python, sans effet sur disque).

## 7. Ce que je n'ai pas pu vérifier

- Le comportement de Chrome sur le poste réel (Surface Pro 10 ; `lancer` cherche désormais
  Chrome avant Edge) : vérifié avec le Chrome des tests d'interface (Playwright), pas sur le
  poste ; Edge n'a pas été essayé sous ces en-têtes.
- Le chiffrement réel du disque, les ACL du dossier des données et du dossier « Démarrage » :
  non examinés (aucune lecture du poste réel).
- L'absence de vulnérabilités connues dans les versions installées (pas de réseau).
- L'audit exhaustif ligne à ligne des 34 700 lignes : les sorties (fichiers servis, envois,
  journaux, CSV, sous-processus, SQL, gabarits, redirections) ont été relues entièrement ;
  la logique métier interne des services seulement par recherche ciblée.
- Les fichiers en cours d'écriture par les autres agents (`apps/documents/views.py`,
  `messagerie.py`, `connecteurs/smtp.py`, `brouillon.py`) : relus partiellement.

## 8. Flux ajoutés après l'audit

### Dictée à la voix (décision D105, 22/11/2026)

Un micro est posé à côté de chaque champ de texte libre (`static/js/dictee.js`). Ce qui est
dicté contient des données de santé et des noms : le réglage « Dictée à la voix »
(Paramètres du cabinet, champ `ParametresCabinet.mode_dictee`) dit où la voix est reconnue.

| Mode | Ce qui sort du poste | État par défaut |
| --- | --- | --- |
| Sur la tablette (`appareil`) | **Rien de ce qui est dicté.** Chrome reconnaît la voix sur l'appareil (`processLocally`). Une seule fois, au premier toucher du micro, Chrome télécharge depuis Google la reconnaissance du français (`SpeechRecognition.install`) : un téléchargement, sans envoi du son ni du texte | **Allumé** |
| En ligne (`en_ligne`) | **Le son de tout ce qui est dicté**, envoyé par Chrome au service de reconnaissance de Google, qui renvoie le texte | Éteint : seulement si l'utilisateur le choisit lui-même |
| Éteinte (`eteinte`) | Rien : aucun micro affiché | — |

Garde-fous :
- En mode « sur la tablette », si ce Chrome ne sait pas reconnaître le français sur
  l'appareil (méthode `available` absente, réglage `processLocally` absent ou ignoré,
  réponse `unavailable`, téléchargement refusé, erreur `service-not-allowed` ou
  `language-not-supported`), le micro affiche un message et **ne lance aucune
  reconnaissance** : jamais de bascule silencieuse vers le service en ligne (vérifié par
  `tests/interface/test_dictee.py`, qui compte les reconnaissances créées).
- Le mode « en ligne » ne s'allume que par un choix exprès dans les Paramètres, avec le
  texte « Le son de ce que vous dictez est envoyé au service de reconnaissance de Chrome,
  chez Google ». Chaque changement de mode est tracé au journal d'audit
  (`reglage_dictee`, ancien et nouveau mode : des codes, aucune donnée saisie).
- Le script ne fait lui-même aucun appel réseau et ne journalise rien : le texte reconnu
  reste dans le champ et suit le chemin normal d'enregistrement (édition en ligne).
- Micro : Chrome demande l'autorisation au premier usage, pour l'origine 127.0.0.1 de
  l'application. Aucun en-tête `Permissions-Policy` n'est posé : `microphone` et
  `on-device-speech-recognition` valent pour la page elle-même (défaut `self`) ; aucun cadre
  d'une autre origine ne peut s'afficher (`frame-src 'self'`).
- Le mode « en ligne » ferait de Google un destinataire de données de santé : à n'allumer
  qu'après une décision de l'utilisateur, en connaissance de cause (comme le modèle d'IA
  payant, brief §17).

Point ouvert : quand la dictée sur la tablette n'est pas disponible, le message propose la
dictée de Windows (touche Windows + H). Cette dictée est hors de l'application, et la
saisie vocale de Windows s'appuie, à notre connaissance, sur une reconnaissance en ligne
de Microsoft (non vérifié sur la Surface, sans réseau ici) : le son sortirait alors du
poste, vers Microsoft. À trancher (garder la suggestion, la retirer, ou l'assortir d'un
avertissement).

### Modèle payant de l'assistant (décision D108, 22/11/2026)

L'assistant peut lire avec un modèle payant (Claude, d'Anthropic) en plus du modèle de la
maison. Réglage « Qui lit pour l'assistant » (écran Plus → Assistant, champ
`ParametresIA.fournisseur`) :

| Choix | Ce qui sort du poste | État par défaut |
| --- | --- | --- |
| Modèle de la maison (`maison`) | **Rien** : le modèle tourne sur un ordinateur du réseau de la maison (`connecteurs/ia.py`, adresses privées seulement) | **Choisi** |
| Modèle payant (`payant`) | **Tout ce que l'assistant lit** : consigne, texte (e-mails, notes dictées, messages vocaux transcrits) et images (photos d'ordonnances, de l'agenda), envoyés à Anthropic (`https://api.anthropic.com`), hors de France, avec la clé du compte | Éteint : seulement si l'utilisateur le choisit |
| Maison d'abord (`maison_puis_payant`) | La même chose, pour les demandes que l'ordinateur de la maison ne traite pas (hors de ses heures, ou injoignable) | Éteint |

Garde-fous :
- Le connecteur (`connecteurs/ia_claude.py`) passe par la bibliothèque officielle
  `anthropic`, importée seulement au premier appel ; tant qu'elle n'est pas installée,
  l'écran dit « Le modèle payant n'est pas encore installé sur ce poste. ». L'adresse du
  service est passée explicitement (une variable d'environnement ne peut pas la détourner).
- **Où vit la clé (décision D120, 22/11/2026).** Elle se colle sur l'écran Plus → Assistant
  (champ masqué comme un mot de passe, sans saisie automatique ni micro, bouton
  « Enregistrer la clé ») et part dans le **gestionnaire d'identifiants de Windows** (le
  « coffre », service `OrthoGestion`, nom `assistant-anthropic`), par le même mécanisme que
  la phrase de la sauvegarde et le mot de passe de la messagerie (`apps/sauvegarde/coffre.py`,
  bibliothèque `keyring`) : Windows la chiffre pour la session de l'utilisateur
  (`apps/assistant/cle.py`). Seul un contrôle de forme est fait (non vide, sans espace ni
  retour à la ligne, de 20 à 500 caractères) ; elle n'est pas vérifiée par un appel (payant).
- Elle n'est plus jamais affichée, ni en entier ni en partie : l'écran dit « Clé enregistrée
  le … » ou « Aucune clé », et propose « Remplacer » et « Retirer la clé ». Elle n'est jamais
  dans la base (seule la date de l'enregistrement y est, `ParametresIA.cle_enregistree_le`),
  ni dans la session (la réponse est une redirection, les messages ne la citent pas), une
  adresse, un journal, le journal d'audit (qui note seulement le geste :
  `ia_cle_enregistree`, `ia_cle_retiree`, `ia_cle_fichier_range`), une sauvegarde ou le
  paquet d'installation. Les vues sont marquées `sensitive_post_parameters` /
  `sensitive_variables` (rapports d'erreur de Django) et `never_cache` (en plus du
  `Cache-Control: no-store` de toutes les pages). En test, le vrai coffre n'est jamais
  utilisé (coffre en mémoire sous `ASSISTANT_CLIENT_REEL_INTERDIT`).
- Ordre de lecture à l'usage : le coffre d'abord ; sinon, ancienne façon gardée pour un
  essai, le fichier `<dossier des données>/secrets/anthropic.key` ou le fichier désigné par
  la variable `ORTHO_FICHIER_CLE_ANTHROPIC`. Un fichier trouvé dans le dossier `secrets`
  (clé en clair sur le disque, moins sûre) fait apparaître le bouton « Ranger cette clé dans
  le coffre et effacer le fichier » : geste explicite, jamais automatique ; le fichier n'est
  effacé qu'après relecture de la clé dans le coffre. Le fichier désigné par la variable
  n'est jamais touché. Le dossier `secrets` n'est plus créé d'office. La sauvegarde
  n'emporte que la base, `documents/` et `journaux/` : le dossier `secrets/` n'y est jamais
  (vérifié par `tests/sauvegarde/test_secrets_exclus.py`) ; le paquet d'installation écarte
  tout dossier `secrets` et tout fichier `*.key`.
- Rien de ce qui est envoyé ou reçu n'est journalisé : les messages d'erreur sont des
  phrases fixes (jamais le message du service), les journaux de la bibliothèque et de sa
  couche réseau sont ramenés au niveau « avertissement ». Le journal d'audit garde le
  changement de fournisseur (`ia_fournisseur`, ancien et nouveau code) et les essais
  (`ia_essai_payant`) ; la table `ConsommationIA` garde, par appel payant, la date, la
  compétence, le modèle et le nombre de jetons, sans contenu.
- Le bouton « Tester la connexion » n'appelle jamais le modèle payant ; l'essai réel se fait
  par `manage.py assistant_essai_payant --reel` (une question sans aucune donnée, et avec
  `--image` une fausse ordonnance fabriquée sur place).
- Essai sur de vraies ordonnances (décision D131) : `manage.py assistant_essai_dossier "<dossier>" --sortie "<dossier>" [--limite N] [--reel]` lit le dossier en lecture seule, ne crée rien dans le logiciel, et n'envoie rien sans `--reel` (même question que « Lire l'ordonnance », `apps.ordonnances.ia.requete_lecture`).
  Écran, journaux et journal d'audit (`ia_essai_dossier`) : des compteurs seulement, jamais un nom de fichier, une valeur lue ni un message d'erreur brut ; le détail va dans `essai-ordonnances-AAAAMMJJ-HHMMSS.html`, fichier autonome du dossier de sortie, pour l'utilisateur seul.
  Avec `--reel`, refus si la sortie est dans le projet, le dossier des données, le dossier source ou un dossier synchronisé (Drive, OneDrive, Dropbox…), ou si la source est dans le projet ; ce fichier contient des données de santé : à supprimer après relecture.
- En test, aucun client réel ne peut être obtenu (`ASSISTANT_SIMULE`,
  `ASSISTANT_CLIENT_REEL_INTERDIT`) ; les tests utilisent un faux module `anthropic`.
- Le principe ne change pas : l'assistant propose, l'utilisateur vérifie et valide.

Pour l'éteindre : choisir « Modèle de la maison » (écran Assistant), ou « Retirer la clé »
(et effacer le fichier de clé s'il y en a un). Point ouvert : Anthropic devient destinataire de données de santé ; le contrat et la
conservation des données chez Anthropic (durée, lieu) restent à vérifier avant un usage réel
(brief §10, §17 « Modèle payant »).
