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
| Chiffrement des sauvegardes | ZIP chiffré AES-256 (norme WinZip AE-2), écrit avec `cryptography` ; ancien format `.orthosav` (AES-256-GCM, scrypt) encore relu | D96 : un logiciel courant (7-Zip) doit pouvoir l'ouvrir avec le mot de passe |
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

## Assistant IA (décision de l'utilisateur du 14/11/2026)

« De l'IA partout, pour que le travail de l'utilisateur soit uniquement de la
vérification. » Un modèle de langage (Gemma, servi par LM Studio, API compatible OpenAI)
tourne sur un ordinateur du réseau de la maison. **L'assistant propose, l'utilisateur
vérifie** : le socle n'écrit jamais une donnée métier ; il enregistre des propositions,
appliquées seulement quand l'utilisateur les accepte. Rien n'est envoyé, facturé ni
marqué « vérifié » par l'assistant.

| Brique | Rôle |
| --- | --- |
| `connecteurs/ia.py` | `ClientIALocal` (http.client : ni redirection ni proxy), `ClientIASimule`, `verifier_adresse`, `valider_schema` |
| `apps/assistant/models.py` | `ParametresIA` (éteint par défaut), `DemandeIA` (la file), `Proposition` |
| `apps/assistant/registre.py` | `Competence`, `ProjetProposition`, `enregistrer`, `competence` |
| `apps/assistant/services.py` | `demander`, `traiter`, `traiter_file`, `accepter`, `ignorer`, `tout_accepter`, `perimer`, `relancer_tout`, `alleger_demandes_anciennes`… |
| `apps/assistant/a_verifier.py` | écran « À vérifier » : propositions ouvertes regroupées par objet, état de la file (lecture seule) |
| `apps/assistant/travailleur.py` | fil unique, démarré par `manage.py lancer`, une demande à la fois |
| `apps/assistant/images.py` | `reduire` : image ramenée à 800 px de côté par Chrome sans interface |
| `apps/assistant/essais.py` | `reponses_simulees`, `allumer` : outils de test des autres applications |

**Garde-fous.** Adresse du serveur : `http`/`https`, sans identifiants, hôte de
bouclage, privé (10/8, 172.16/12, 192.168/16, fc00::/7) ou de lien local ; un nom est
résolu et toutes ses adresses doivent l'être ; le contrôle est refait à chaque
connexion. Jamais d'appel au modèle pendant une requête web (seule exception : la liste
des modèles du bouton « Tester la connexion », délai 5 s) ; jamais de transaction ouverte
pendant l'appel. Journal d'audit et journaux techniques : code de compétence, durée,
identifiants — jamais le texte envoyé ou reçu. Tests : `ASSISTANT_SIMULE` et
`ASSISTANT_CLIENT_REEL_INTERDIT` dans `config/settings_test.py`.

**Lenteur mesurée** (0,15 s par jeton lu, 0,5 s par jeton écrit ; une image : 1 à 5 min).
Délai par défaut 600 s ; injoignable → nouvel essai après 1, 5 puis 15 min, sans limite ;
réponse invalide → `essais_max` essais puis échec ; demande « en cours » depuis plus de
10 min (ou délai + 5 min) remise en file par l'entretien. Les compétences qui lisent une
image appellent `images.reduire` dans leur `preparer`.

**Brancher une compétence** (dans le `ready()` de l'application métier) :

```python
from apps.assistant.images import reduire
from apps.assistant.registre import Competence, ProjetProposition, enregistrer
from connecteurs.ia import RequeteIA

SCHEMA = {"type": "object", "properties": {"date": {"type": "string"}},
          "required": ["date"], "additionalProperties": False}

def preparer(demande):                      # lit la base au moment du traitement
    ordonnance = demande.objet()
    image = reduire(ordonnance.lire_image(), "image/jpeg")
    return RequeteIA(systeme="Lis la date.", utilisateur="Date ?", images=(image,),
                     schema=SCHEMA, max_jetons=60)

def interpreter(demande, reponse):          # ne touche pas à la base
    return [ProjetProposition("date", "Date de l'ordonnance", reponse.donnees["date"],
                              explication="lue en haut à droite")]

def accepter(proposition, utilisateur, valeur):   # services du métier ; ValidationError permise
    services_ordonnances.fixer_date(proposition.objet(), valeur, utilisateur)

enregistrer(Competence("ordonnances.date", "Lire la date", preparer, interpreter,
                       accepter=accepter, exemple=lambda d: {"date": "2026-03-12"}))
```

Dans un gabarit : `{% load assistant %}{% bouton_assistant ordonnance "ordonnances.date" %}`
et `{% propositions ordonnance %}`. Les deux ne rendent rien si l'assistant est éteint.
Avec une entrée (texte collé), la vue métier appelle `services.demander(code, objet=…,
entree={…}, utilisateur=request.user, cle=…)`.

Champs facultatifs de `Competence`, pour l'écran « À vérifier » et l'écran de réglages :
`titre_objet(objet) -> str` (sinon le libellé de la compétence), `url_objet(objet) -> str`
(adresse de l'application commençant par « / » ; sinon pas de lien « Ouvrir »),
`presentation` (`"standard"` : l'écran affiche et fait accepter les propositions ;
`"propre"` : l'application a sa présentation, l'écran n'affiche que titre, nombre et
« Ouvrir »), `description` (une phrase pour le tableau « Ce que l'assistant sait faire »).

**Écran « À vérifier »** (`/assistant/a-verifier/`, `assistant:a_verifier`) : toutes les
propositions ouvertes, regroupées par objet, les plus anciennes d'abord (50 groupes au
plus) ; chaque geste répond par le groupe (jeton « groupe », titre recalculé, jamais dans
l'adresse) ; un groupe vide est rendu masqué. En haut : demandes en cours, bandeau
« injoignable » avec « Réessayer maintenant » (`services.relancer_tout`), nouvelles
propositions arrivées, demandes en échec (« Réessayer », « Abandonner »). Un objet
introuvable n'est jamais une erreur : titre de repli et « Ne plus afficher » (propositions
périmées). Balises : `{% pastille_assistant %}` (lien du menu avec le nombre d'objets ;
rafraîchi par `assistant-change` et toutes les 30 s par `assistant:compte`, une requête de
comptage) et `{% resume_assistant %}` (bloc de la page d'accueil).

**Compléments.** `{% propositions objet competences="code.a,code.b" %}`,
`services.tout_accepter(…, competences=…)` et `services.propositions_de(…, competences=…)` :
filtre par codes, ou par préfixe terminé par un point (`"bilans.dictee."`).
`services.perimer(objet, competences=None, utilisateur=None)` : propositions ouvertes
« périmées », demandes en file ou en cours annulées (un résultat en cours est écarté à
son arrivée), journal sans contenu. Correction avant acceptation selon la valeur
proposée : date (`AAAA-MM-JJ` → sélecteur de date), oui/non (deux boutons, rendu en
booléen), texte long (plus de 80 caractères ou plusieurs lignes → zone de texte), texte
court ; une valeur composée (liste, dictionnaire) ne se corrige pas ici.

**Erreur définitive.** `apps.assistant.registre.ErreurDefinitive` (sous-classe de
`connecteurs.ia.ErreurIA`), levée par `preparer` ou `interpreter` : la demande passe tout
de suite « en échec » avec ce message simple (affiché à l'écran : jamais de donnée), sans
appel au modèle s'il n'a pas eu lieu et sans nouvel essai (journal : motif `definitive`).
Exemple : « L'assistant ne sait lire que les photos. » pour un PDF.

**Information seulement.** `ProjetProposition(…, information=True)` (champ
`Proposition.information`) : se marque « Vu » (statut « ignorée »,
`services.marquer_vu`), sans « Accepter » ni « Corriger » ; `accepter` la refuse,
`tout_accepter` l'ignore sans la compter en erreur ; style d'avertissement. Exemple :
« Le nom lu sur l'ordonnance ne correspond pas au patient du dossier ».

**Actions de l'application dans le bloc.** `{% propositions objet actions="app/_x.html" %}` :
gabarit inclus à côté de « Tout accepter » quand il y a des propositions, avec `objet`,
`jeton`, `id_bloc` et `propositions` dans son contexte ; le chemin voyage dans le jeton
signé et suit le bloc après chaque geste.

**Un seul rechargement à la fois (règle trouvée à l'usage).** Après une acceptation, UNE
seule zone de la page écoute `assistant-change` (avec `hx-trigger="assistant-change
from:body delay:400ms"`) ; les autres fragments à mettre à jour suivent « hors bande »
(`hx-swap-oob`) dans la même réponse. Des rechargements simultanés donnaient des 401 et
404 aléatoires sur le serveur de test (connexion SQLite unique partagée entre les fils).
La pastille du menu écoute avec `delay:1500ms` (après la zone de la page) ; l'écran « À
vérifier » ne fait écouter que la pastille (son état se redemande toutes les 10 s
seulement pendant que l'assistant travaille) ; le bloc d'accueil ne se recharge pas.

**Conservation.** `ParametresIA.conservation_jours` (30 par défaut, au moins 1).
L'entretien `alleger_demandes_anciennes` vide `entree` et `resultat` des demandes
terminées, annulées ou en échec depuis plus longtemps, sauf si une de leurs propositions
attend encore une décision ; les lignes et les propositions restent.

**Événement `assistant-change`.** Quand un résultat arrive, qu'une demande est mise en
file ou qu'une proposition est acceptée, la réponse porte l'en-tête
`HX-Trigger-After-Swap: assistant-change` (après le remplacement du fragment, pour qu'un
bloc ne se redemande pas lui-même en boucle). Une zone de la page hôte se recharge avec
`hx-get="…" hx-trigger="assistant-change from:body"`.

### Compétences branchées (14/11/2026)

| Code | Application | Ce que l'assistant prépare | Garde-fou vérifié par le code |
| --- | --- | --- | --- |
| `ordonnances.lecture` | `apps/ordonnances/ia.py` | Lit la photo de l'ordonnance : date, signature, « à domicile », zone ALD, texte, prescripteur | Dates et noms normalisés ; alerte si le nom lu n'est pas celui du dossier ; ne lance jamais le contrôle ; image à 1100 px |
| `bilans.dictee.<bloc>` | `apps/bilans/ia.py` | Coche les rubriques du compte rendu depuis les notes dictées, une demande par bloc | Chaque case cite les notes mot pour mot, sinon elle est écartée ; bloc non envoyé si les notes n'en parlent pas |
| `bilans.redaction` | `apps/bilans/ia.py` | Propose commentaires, conclusion, projet thérapeutique | Textes modifiables, acceptés un par un ; rien sur un bilan finalisé |
| `actes.demande_email` | `apps/actes/ia.py` | Une demande de bilan par patient nommé dans un e-mail collé | Le nom du patient doit figurer dans l'e-mail ; lieu, demandeur et motif gardés seulement s'ils y sont écrits |
| `actes.agenda_photo` | `apps/actes/ia.py` | Les visites lues sur une photo de l'agenda | Validation ligne par ligne ; cochée d'office seulement si le lieu correspond exactement et la date est complète |
| `paiements.ligne_releve` | `apps/paiements/ia.py` | La facture payée par un virement que les règles n'ont pas reconnu | Choix parmi 8 candidats fournis par le logiciel ; citation du libellé exigée ; montant différent → répartition à la main |
| `referentiels.contact_texte` | `apps/referentiels/ia.py` | Les champs d'une fiche contact depuis un texte collé | Chaque valeur doit figurer dans le texte collé et passer les contrôles de forme |
| `socle.question` | `apps/socle/ia.py` | L'écran où aller pour une question posée dans la recherche | Destination parmi une liste fermée ; le modèle ne répond jamais lui-même sur les données |
| `documents.reformuler` | `apps/documents/reformulation.py` | Un modèle de message réécrit (plus courtois, plus ferme, plus court) | Variables et nombres identiques, longueur bornée, aucun mot médical ajouté ; rien n'est enregistré sans « Enregistrer » |

Leçon des essais réels sur le modèle de l'utilisateur (Gemma 4 local, données fictives) :
quand le texte ne dit rien, le modèle remplit quand même et déduit. Toute compétence doit
donc borner ses réponses (`enum`), exiger une citation vérifiable de la source, et accepter
la réponse « rien ». Le serveur écrit de 1,5 à 7 mots par seconde : une lecture d'image
prend environ trois minutes, d'où la file d'attente en arrière-plan.

### Ajouts du 15/11/2026 (décisions D74 à D96)

L'assistant est « masqué » (D74) : il travaille sur ce qui arrive et dépose le résultat ; les
aides que l'utilisateur déclenche lui-même sont masquées tant que le réglage
`ParametresIA.aides_a_la_demande` est éteint (balise `{% aides_a_la_demande as aides %}`).

| Sujet | Où | Ce qu'il faut savoir |
| --- | --- | --- |
| Boîte de réception | `connecteurs/boite_reception.py`, `apps/assistant/boite.py` | `BoiteReceptionSimulee` lit des `.eml` dans `<données>/boite-reception-simulee/` ; `BoiteReceptionImap` est en lecture seule et n'est rendue par le registre que garde-fou coupé ET fournisseur déclaré (aucun aujourd'hui). Relève par `relever_si_du` (entretien, toutes les 2 heures), idempotente par identifiant de message. |
| Transcription | `connecteurs/transcription.py` | Simulée seulement ; hors simulation `TranscriptionIndisponible` → tâche « Écouter le message vocal ». Le modèle local refuse l'audio (essai du 15/11). |
| Demande reçue | `apps/actes/ia.py` (`actes.demande_recue`) | Lit établissement, téléphone, demandeur, nombre de bilans. Les demandes d'un message de la boîte sont créées sans geste (« patient à identifier »), reliées au message (`assistant.DemandeRecue`) et annulables. |
| Fiches à relire | `apps/referentiels/fiches_proposees.py` | Genres `contact`, `patient`, `lieu`. Jamais créées par « Tout accepter » : relecture, homonymes, « C'est cette personne » (D79). |
| Valeurs « à choisir » | `apps/assistant` | Une proposition `{"choix": [[code, libellé], …]}` affiche un bouton par réponse (zone ALD sans information, D80). |
| Plage horaire | `apps/assistant/plage.py` | Hors de la plage (18 h – 20 h par défaut), le modèle n'est pas appelé : ni essai, ni erreur (D76). |
| Conservation | `apps/assistant/services.py::alleger_demandes_anciennes` | Après 30 jours, ce que l'assistant a lu est écrit dans `journaux/archives/assistant-AAAA-MM.jsonl.zip`, puis retiré de la base (D78). |
| Journaux | `apps/socle/journaux.py` | Fichier journalier `journaux/technique-AAAA-MM-JJ.log`, consolidation mensuelle, modèle `Incident`, rapport de problème sans nom ni contenu. |
| Jour de visite | `apps/actes/jour_j.py`, `journee.py`, `lecture_bilan_vide.py` | `Visite.demi_journee` ; e-mail « Proposition de passage » ; bloc « Aujourd'hui » ; bilans vides ; `actes.lecture_bilan_vide` lit l'ordonnance scannée d'un bilan vide et dépose les fiches à relire ; plus de bouton « Bilan fait » (D88). |
| Envoi du compte rendu | `apps/bilans/vues_envoi.py` | Cases par destinataire et par moyen sous le bilan ; un seul écran d'aperçu confirme tous les envois (D83). Formulaire en version 3 (toux directe / secondaire, D84). |
| Déplacement | `regles/deplacement.py` | `choisir_acte_porteur(…, dotation_globale=…)`, `ChoixPorteur.attend_ordonnance` (D90). |
| Sauvegarde | `apps/sauvegarde/zip_aes.py` | ZIP WinZip AE-2 ; entrée chiffrée `sauvegarde.zip` + `LISEZ-MOI.txt` en clair ; ancien format encore relu (D96). |

## Commandes

```
.venv\Scripts\python.exe -m pytest                 # toute la suite
.venv\Scripts\python.exe manage.py migrate         # crée ou met à jour la base
.venv\Scripts\python.exe manage.py lancer          # démarre l'application sur 127.0.0.1
.venv\Scripts\python.exe manage.py donnees_fictives  # jeu de données de démonstration
.venv\Scripts\python.exe manage.py sauvegarder     # sauvegarde chiffrée
.venv\Scripts\python.exe manage.py restaurer <fichier> --vers <dossier>
.venv\Scripts\python.exe manage.py assistant_traiter [--limite N]  # vide la file de l'assistant
```
