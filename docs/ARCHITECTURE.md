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

### Ajouts du 22/11/2026 (retours des premiers tests, décisions D97 à D119)

| Sujet | Où | Ce qu'il faut savoir |
| --- | --- | --- |
| Relance après blocage | `apps/socle/management/commands/_processus.py`, `lancer.py`, `relancer.py`, `apps/socle/demarrage.py`, `deploiement/` | Fichier témoin `<données>/demarrage/serveur.json` (processus, date de création, port, jeton), vérifié contre la ligne de commande réelle avant tout arrêt. `lancer` répare seul un serveur qui ne répond plus ; `manage.py relancer` arrête, ferme les fenêtres Chrome du profil dédié (jamais le Chrome personnel) et redémarre. Seconde icône « Relancer Gestion orthophonique » (D98). Fenêtre ouverte avec `--start-maximized` (D99). |
| Pages d'erreur | `templates/400.html`, `403.html`, `403_csrf.html`, `404.html`, `500.html`, `static/erreurs/` | Pages autonomes (ni `base.html`, ni base de données), avec « Revenir à l'accueil » : la fenêtre applicative n'a pas de bouton retour. |
| Capture d'ordonnance | `static/js/ordonnances.js`, `templates/ordonnances/scan_grand.html` | Caméra arrière choisie par son libellé, bouton « Changer de caméra », choix retenu (D97). Un fichier lâché hors de la zone de dépôt va dans la capture au lieu d'ouvrir le lecteur PDF de Chrome ; « Ouvrir en grand » est une page du logiciel. |
| Textes personnalisés | `apps/documents/personnalisation.py`, modèle `TextePersonnalise`, `Envoi.texte_personnalise` | Trois niveaux : défaut, établissement, contact ; champ par champ ; le plus précis l'emporte à l'envoi (`personnaliser(parametres, codes, contact=…, lieu=…)` rend une copie non enregistrable). Mêmes garde-fous que le défaut (D100). |
| Ajout rapide « + » | `apps/referentiels/creation.py` (`creer_fiche`), `ajout_rapide.py`, balise `{% ajout_rapide %}`, `static/js/ajout_rapide.js` | Une seule règle de création pour la page « Nouveau… » et la fenêtre ; homonymes, entité (D12) et action liée dans la même transaction. Cinq modes de reprise : `select`, `radios`, `bouton`, `aller`, `rafraichir` (D101). |
| Lieu qui paie lui-même | `regles/circuits.py` (`ald_et_prescripteur_exiges`, `zone_ald_exigee`), `regles/ordonnances.py` (`FaitsOrdonnance.ald_exigee`) | Facture par patient ou mensuelle : zone ALD et prescripteur facultatifs, aucune question ALD au médecin, plus de signalement en gris (D102). Le médecin traitant reste signalé. |
| Déplacement à domicile | `regles/deplacement.py` | `choisir_acte_porteur(…, domicile=…)`, `mentions_exigees_a_domicile`, `ChoixPorteur.porteur_a_la_mention`, `mention_demandee_pour` : à domicile, la mention est exigée sur l'ordonnance de CHAQUE acte tant qu'elle ne la porte pas ; le porteur reste unique, de préférence un acte dont l'ordonnance a la mention (D115, D126). |
| Écran de l'acte | `templates/actes/_acte_bilan.html`, `_acte_resultats.html` | Bouton « Débuter le bilan » / « Ouvrir le bilan » (D103) ; ligne « Total de l'acte (avec le déplacement) » remise à jour avec la case. |
| Édition en ligne | `apps/socle/edition.py`, `static/js/socle.js` | Chaque contrôle porte `class="controle-champ"` et la classe `htmx-request` est nettoyée après chaque échange : sans cela un champ pouvait rester sur « Enregistrement… ». |
| Diagnostic du bilan | `apps/bilans/schema.py` (version 4), migration `bilans/0006` | Rubrique « Trouble » (dysphagie ou presbyphagie) puis cinq degrés ; le compte rendu n'écrit que le trouble retenu (D104). |
| Compte rendu sur une page | `templates/bilans/pdf/crbo.html`, `apps/bilans/static/bilans/crbo_une_page.js` | Structure du modèle Google Doc « CRBO-Template » ; texte à 8,5 pt, réduit par pas jusqu'à 7,5 pt si la page déborde ; au-delà, deux pages et alerte à l'écran (D107). |
| Fiche-patient | `apps/bilans/fiche.py`, `templates/bilans/pdf/fiche_patient.html`, `static/bilans/pictos/` | Seules les consignes retenues, une carte par rubrique, cinq groupes, interdits barrés ; 38 pictogrammes SVG ; une image déposée dans `<données>/pictos/<code>.svg` ou `.png` remplace la nôtre (D106). |
| Date du bilan | `apps/bilans/services.py` (`modifier_date`) | Champ de l'en-tête du compte rendu ; passe par `enregistrer_acte` (une seule date, celle de l'acte) (D116). |
| Dictée | `static/js/dictee.js`, `ParametresCabinet.mode_dictee` | Micro sur chaque champ de texte libre ; modes `appareil` (défaut, `processLocally`), `en_ligne` (le son part au service de Chrome), `eteinte` ; jamais de bascule silencieuse vers le mode en ligne (D105). |
| Boîte mail et accueil | `apps/assistant/boite.py`, `journaux.problemes_a_voir` | Messages à trier un par un, lecture de tous les e-mails, bandeau « N problèmes à voir » (D110 à D112). |
| Numéros de téléphone | `apps/referentiels/telephones.py`, modèle `NumeroTelephone` | Les champs existants restent le numéro principal ; « Autres numéros » illimités sur un contact ou un lieu, archivés et jamais supprimés ; comparaison sur les chiffres ; reconnaissance par n'importe quel numéro. Numéro de l'appelant d'un message vocal ajouté d'office ; numéro lu dans un e-mail : proposition `referentiels.numero_appris` à valider (D124, D125). |
| Modèle payant | `connecteurs/ia_claude.py`, `apps/assistant/cle.py`, `ParametresIA.fournisseur`, `ConsommationIA` | `ClientIAClaude` (bibliothèque `anthropic`, import tardif, sorties structurées revalidées par `valider_schema`), `ClientIARepli` (maison d'abord). Clé dans le coffre de Windows, saisie à l'écran, jamais réaffichée. Deux plages horaires pour le modèle de la maison (18 h – 20 h, 23 h – 6 h) ; le payant répond à toute heure. Essai : `manage.py assistant_essai_payant --reel` (D108, D120, D121). |
| Sauvegarde | `apps/sauvegarde/mot_de_passe.py` | Mot de passe de 64 caractères fabriqué sur le poste, affiché une fois, enregistré après confirmation ; 16 caractères au moins à la main (D113). |

### Ajouts du 23/11/2026 (décisions D132 à D139)

Ces lignes remplacent, là où elles les contredisent, celles du tableau du 22/11 (« Lieu qui paie lui-même », « Diagnostic du bilan », « Compte rendu sur une page », « Modèle payant »).

| Sujet | Où | Ce qu'il faut savoir |
| --- | --- | --- |
| Modèle payant par défaut | `ParametresIA.fournisseur`, migration `assistant/0008`, `services.attente_payant`, `payant_disponible` | Le payant lit pour tout (D132). Sans clé ou sans bibliothèque : l'assistant reste allumé, les demandes sont mises en file et attendent sans compter d'erreur ; accueil, « À vérifier » et Plus → Assistant le disent et mènent au champ de la clé. Les plages horaires ne servent qu'au modèle de la maison. |
| Compte rendu sur deux pages | `templates/bilans/pdf/crbo.html`, `apps/bilans/static/bilans/crbo_deux_pages.js` | Tailles du modèle (Arial 10 pt, marges 5 mm, une case par ligne). Le script place lui-même le saut de page (blocs insécables, titres collés à la suite). Réduction seulement au-delà de deux pages, plancher 8 pt ; au-delà, alerte à l'écran et finalisation refusée (le serveur compte les pages du PDF) (D133). |
| Diagnostic exigé | `apps/bilans/schema.py` (version 5), migration `bilans/0007` | Trouble exigé pour finaliser, donc pour envoyer ; jamais déduit d'un degré. Presbyphagie sans degré (le degré coché est effacé) ; dysphagie : cinq degrés, degré exigé. Saisie, aperçu et fiche-patient non bloqués (D134). |
| ALD synchronisée | `apps/ordonnances/ald_fiche.py`, `signals.py`, `Ordonnance.zone_ald_suit_fiche` (migration `ordonnances/0006`) | Zone choisie à la main ou proposition acceptée : la fiche du patient est écrite si elle disait « inconnue » ; si elle disait le contraire, confirmation (`ordonnances:ald_fiche`). Changer l'ALD de la fiche recontrôle les ordonnances non figées et retire la question ALD des courriers non envoyés. Une zone posée faute de mention sur le papier suit ensuite la fiche (D135). |
| Type de bilan à l'ajout | `apps/actes/jour_j.py`, `journee.py`, `Demande.type_bilan_prevu`, migration `actes/0006` | « Premier bilan » ou « Renouvellement » exigé à chaque ajout à la main, sans valeur pré-cochée ; « premier bilan » d'office pour les bilans préparés par le logiciel, modifiable d'un toucher sur la carte (D136). |
| Attestation avant le bilan | `Demande.attestation_droits_lue`, `actes:journee_attestation` | Se note sur la carte dès le bilan vide, reportée sur l'acte à « Commencer le bilan » (D137). |
| Lieu qui paie lui-même | `apps/actes/forms.py` | « Ordonnance absente » de nouveau signalée en gris ; simple signalement : circuits A et B inchangés, ALD et prescripteur toujours facultatifs (D138, revient sur un point de D102). |
| Essai sur un dossier réel | `manage.py assistant_essai_dossier` | Lecture seule, compteurs seulement à l'écran et dans les journaux, détail dans un fichier hors du projet (D131, D139). |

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
