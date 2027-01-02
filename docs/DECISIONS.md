# Décisions de l'utilisateur

Ce registre consigne les décisions prises par l'utilisateur en réponse aux questions
(`QUESTIONS_MATIN.md`). **Elles priment sur `docs/BRIEF.md` là où elles le contredisent**,
tant que le document du brief n'a pas été mis à jour. Chaque ligne cite la réponse d'origine
(archivée dans `docs/archives/`) et dit où la règle vit dans le code.

## 13/11/2026

### Cadre

| N° | Décision | Où |
| --- | --- | --- |
| D1 | Architecture validée (Django, SQLite, HTMX, règles pures). | `docs/ARCHITECTURE.md` |
| D2 | Matériel cible : Microsoft Surface Pro 10 5G (13 pouces, 2880 × 1920). | `static/css/theme.css` |
| D3 | Chrome partout : fenêtre de l'application et production des PDF ; Edge en repli. | `apps/documents/navigateur.py`, `apps/socle/management/commands/lancer.py` |
| D4 | Ce projet a son propre environnement Claude, indépendant du projet « papier peint ». | `.claude/` |
| D5 | Le logiciel fonctionne seul, sans tableur ni Google Sheet ; les imports sont facultatifs. | `apps/referentiels/importation.py`, `apps/facturation/reprise.py` |
| D6 | Pas de mot de passe ni de connexion pour l'instant (réactivable dans les paramètres). | `apps/socle/middleware.py`, `ParametresCabinet.mot_de_passe_exige` |
| D7 | Interface sombre. | `static/css/theme.css` |
| D8 | L'utilisateur n'est ni du métier ni développeur : questions et écrans en langage simple. | `QUESTIONS_MATIN.md` |

### Actes et déplacement

| N° | Décision | Où |
| --- | --- | --- |
| D10 | Le déplacement (IF + IK) n'est jamais porté par un acte en attente (circuit E). | `regles/deplacement.py` |
| D11 | Une case « Facturer les IK/IF sur ce patient » permet de choisir à la main l'acte porteur. | `apps/actes` |
| D12 | Sur un site à plusieurs entités (EHPAD, SMR), le rattachement du patient est demandé par une fenêtre qui force le choix. | `apps/actes`, `apps/referentiels` |

### Ordonnances et médecins

| N° | Décision | Où |
| --- | --- | --- |
| D20 | Une ordonnance corrigée datée après le bilan est acceptée (« je mets une date postérieure »). Le cas « en attente de la CPAM » ne doit plus apparaître. | `ParametresOrdonnances.regularisation_posterieure_acceptee` = vrai par défaut |
| D21 | Un acte ne part jamais vers l'Assurance Maladie tant que son ordonnance n'est pas conforme. | `regles/circuits.py` (déjà le cas) |
| D22 | Chaque médecin a son ordre de préférence des moyens de contact, modifiable ; par défaut : e-mail, Apicrypt, MSSanté, courrier. | `apps/referentiels` (fiche contact), `apps/ordonnances` |
| D23 | Le compte rendu de bilan suit cet ordre, sans avertissement ni confirmation supplémentaire pour l'e-mail. | `apps/bilans` |
| D24 | Une ordonnance importée est rattachée d'office à la demande de bilan du même patient. | `apps/actes/demandes.py`, `apps/ordonnances` |

### Facturation

| N° | Décision | Où |
| --- | --- | --- |
| D30 | Jamais d'avoir. Une facture fausse est annulée (son numéro reste, jamais réutilisé) puis refaite. | `apps/facturation` |
| D31 | Une facture par patient, payeur et jour d'acte. | `ParametresFacturation.regroupement_jours` = 0 |
| D32 | Pas de colonnes « part Sécurité sociale », « part mutuelle », « passage Vitale » sur la facture d'établissement. | `apps/facturation/etablissements.py` |
| D33 | Annonce de visite dans un lieu en dotation globale : ni carte Vitale ni payeur demandés. | `apps/actes/demandes.py` |

### Relances

| N° | Décision | Où |
| --- | --- | --- |
| D40 | Dix jours calendaires au moins entre deux relances. | `ParametresRelances.ecart_minimal_jours` = 10 |
| D41 | Aucun envoi le dimanche. | `regles/relances.py` (`jours_sans_envoi`) |
| D42 | Sous le montant minimal : pas de mise en demeure payante ni d'abandon proposé ; on continue par des moyens gratuits. | `regles/relances.py` (`canaux_gratuits`) |
| D43 | Les relances continuent sans fin, tant que l'utilisateur n'a pas décidé d'arrêter ; plus d'arrêt pour prescription. | `regles/relances.py` (`RAPPEL`) |
| D44 | Payeur sans e-mail : l'écran fait chercher ses coordonnées, ou choisir le courrier sciemment. | `apps/relances` |
| D45 | Après un décès, les relances vont au notaire chargé de la succession. | `apps/relances`, rôle « notaire » |
| D46 | La mise en demeure est datée du jour où l'utilisateur appuie sur « Envoyer ». | `apps/relances/services.py` |
| D47 | Les e-mails réels partent par Gmail (mot de passe d'application à créer par l'utilisateur). | `connecteurs/smtp.py`, écran Messagerie |

### Pièces fournies

| N° | Pièce | Remarque |
| --- | --- | --- |
| D50 | Modèle de compte rendu : `templates/bilans/crbo.docx`. | Hors git : il porte les coordonnées réelles du cabinet. Référence de mise en page seulement. |

## 14/11/2026

Réponses d'origine : `docs/archives/QUESTIONS_MATIN-2026-11-14-avec-reponses.md`, et le
message de l'utilisateur du 14/11 (« je veux de l'IA partout »).

### Assistant IA

| N° | Décision | Où |
| --- | --- | --- |
| D60 | « Je veux de l'IA partout, pour que le travail de l'utilisateur soit uniquement de la vérification. » L'assistant prépare, l'utilisateur vérifie et valide. | `apps/assistant`, compétences dans chaque application |
| D61 | Modèle : Gemma 4, sur un ordinateur du réseau de la maison (`http://192.168.1.134:1234`, API compatible OpenAI). Lève le point du brief §14 « lecture d'images par un service d'IA » : oui, mais seulement par ce modèle local ; aucune adresse d'Internet n'est acceptée. | `connecteurs/ia.py`, `ParametresIA` |
| D62 | Une sauvegarde est faite avant cette phase. | repère git `avant-ia-2026-11-14`, `C:\Temp\ortho-sauvegardes\` |

### Factures, relances, envois

| N° | Décision | Où |
| --- | --- | --- |
| D63 | Confirmation de D30 : une facture fausse est marquée annulée puis refaite sous le numéro suivant. | `apps/facturation` |
| D64 | Rappel tous les 30 jours après la dernière étape. | `ParametresRelances.rappel_periode_jours` = 30 |
| D65 | « Petite somme » : moins de 20 €. | `ParametresRelances` (seuil) |
| D66 | Payeur sans e-mail ni portable : une tâche « Trouver le téléphone ou l'e-mail de Mme X » ; ensuite, même pour une petite somme, un courrier payant part si la case est cochée exprès. | `apps/relances`, `apps/referentiels/coordonnees.py` |
| D67 | Après un décès : le notaire reçoit une « déclaration de créance à la succession », par e-mail et par courrier ; ensuite mêmes règles que pour un payeur (relances, mise en demeure, petites sommes, absence d'e-mail). | `apps/relances` |
| D68 | Pas d'envoi le dimanche pour tout ce qui part vers une famille ou un établissement (factures et relances). Les courriers aux médecins et les comptes rendus ne sont pas concernés. | `apps/documents/envois.py`, `apps/facturation`, `apps/relances` |

### Actes

| N° | Décision | Où |
| --- | --- | --- |
| D69 | Pas d'accès direct : l'option est masquée partout (réglage désactivé par défaut). | `apps/actes` |
| D70 | Reprise du tableur : on part de zéro ; l'outil est gardé pour plus tard (« je le ferai à la fin »). | `apps/facturation/reprise.py`, non proposé à l'écran |

### Cadre

| N° | Décision | Où |
| --- | --- | --- |
| D71 | Les décisions sont ajoutées à la fin du document du brief, dans une section datée ; le reste du texte ne change pas. | doc Claude du brief |
| D72 | Surface : Chrome est installé ; Python sera installé par l'utilisateur en suivant le mode d'emploi ; le logiciel est apporté par Google Drive ; il s'ouvre au démarrage de Windows ; toutes les copies d'avant mise à jour sont gardées. | `deploiement/`, `docs/INSTALLATION.md` |
| D73 | Propositions d'amélioration A à G acceptées : « ? » d'explication, écran « Ma journée », assistant de mise en route, tableau de bord, recherche unique, bouton clair / sombre, éditeur des messages avec aperçu. | voir `NUIT_JOURNAL.md` |

### En suspens à la demande de l'utilisateur

Vrais e-mails sur la Surface (question 11), pièces à fournir (12), déplacement sans mention
« à domicile » (13), signature sur le compte rendu (14). Rien ne change en attendant.

### À faire préciser

Courrier au médecin pour un patient à domicile (réponse : « il faut changer, "je ne suis
pas en mesure de réaliser" » — sens à confirmer) ; sauvegarde « tout en clair » (la
sauvegarde part sur un support externe, qui n'est pas le disque chiffré de la Surface : à
confirmer) ; deux indemnités de déplacement (« je ne comprends pas » : à reformuler).

### Restent ouverts (13/11, pour mémoire)

Voir `QUESTIONS_MATIN.md` : correction d'une facture fausse (confirmation de D30), acte
facturé, accès direct, courrier au médecin pour un patient à domicile, reprise du tableur,
rythme des rappels, message au notaire, étendue du « pas de dimanche », mise à jour du
document du brief, installation sur la Surface.

## 15/11/2026

Réponses archivées dans `docs/archives/QUESTIONS_MATIN-2026-11-15-avec-reponses.md`.

### Assistant

| N° | Décision | Où |
| --- | --- | --- |
| D74 | L'assistant est **masqué** : l'utilisateur ne l'appelle pas. Il travaille seul sur ce qui arrive (boîte mail relevée toutes les 2 heures, ordonnance scannée) et dépose le résultat sur le tableau de bord : demandes, fiches à relire, tâches. | `apps/assistant`, `apps/socle/tableau_de_bord.py` |
| D75 | Scénario cible : un message vocal reçu en MP3 par e-mail est transcrit ; les demandes de bilan sont créées (« 3 bilans à l'EHPAD X ») ; la fiche de l'établissement est créée avec le numéro de l'appelant et une tâche « compléter la fiche » ; l'utilisateur choisit le jour et la demi-journée ; un e-mail propose le rendez-vous et invite à envoyer les ordonnances ; le jour J, les bilans vides sont prêts, on en ajoute un vite ; l'ordonnance scannée crée le patient, l'acte et le médecin, après relecture. | `apps/assistant/boite.py`, `apps/actes` |
| D76 | L'ordinateur de l'assistant est allumé de 18 h à 20 h : hors de cette plage, les demandes attendent sans alerte. | `ParametresIA` |
| D77 | Si le modèle local est trop lent : passer à un modèle payant bon marché (type Haiku). **Non branché** le 15/11 : question 28 posée (les données quitteraient la maison ; il faut une clé, une bibliothèque à installer et un essai payant). | — |
| D78 | Les journaux sont gardés sans limite et regroupés tous les 30 jours ; un rapport se crée en cas de problème majeur ; les ordonnances font partie de la sauvegarde. | `apps/socle/journaux.py`, `apps/sauvegarde` |
| D79 | Une fiche lue par l'assistant (contact, médecin, patient) n'est créée qu'après relecture par l'utilisateur, qui voit les homonymes déjà présents ; elle est ensuite rattachée à l'établissement et au patient. | `apps/referentiels/fiches_proposees.py` |
| D80 | Ordonnance sans mention ALD : on prend la fiche du patient (ALD oui → « ALD », non → « Hors ALD »). Sans information nulle part, l'utilisateur choisit : ALD, hors ALD ou inconnu. Jamais « sans mention ». Prime sur la règle 3 du contrôle des ordonnances (brief §7). | `apps/ordonnances/ia.py` |
| D81 | Photo d'agenda : 25 lignes par photo, par demi-page si besoin. | `apps/actes/ia.py` |

### Bilan

| N° | Décision | Où |
| --- | --- | --- |
| D82 | Le bilan se remplit en cochant sur la tablette pendant la séance ; l'en-tête est pré-rempli et modifiable. La dictée n'est pas le mode normal. | `apps/bilans` |
| D83 | Sous le bilan, des cases « envoyer le compte rendu » : médecin par e-mail, médecin par courrier, IDEC… Grisées sans coordonnées ; on ajoute la coordonnée sans quitter le bilan ; un destinataire « personnalisé » devient un contact du patient. | `apps/bilans` |
| D84 | Toux directe et toux secondaire se cochent séparément, pour les solides et pour les liquides. | `apps/bilans` |
| D85 | La phrase « Défaut de motricité bucco-faciale impactant… » reste telle quelle. | — |
| D86 | L'image de la signature se dépose dans les paramètres et s'imprime sur chaque compte rendu ; elle reste dans le dossier des données. | `apps/bilans` |
| D87 | La mise en forme du compte rendu suit les documents de `templates/IMPORTS` ; les améliorations sont proposées, pas appliquées. (Dossier vide le 15/11 : en attente.) | — |

### Journée de visite

| N° | Décision | Où |
| --- | --- | --- |
| D88 | « Bilan fait » n'est pas un bouton : cela découle du bilan rempli dans le logiciel. La carte Vitale se note à tout moment. Le type de bilan se choisit à chaque ajout. | `apps/actes/journee.py`, `apps/actes/jour_j.py` |

### Ordonnances et déplacement

| N° | Décision | Où |
| --- | --- | --- |
| D89 | Courrier au médecin quand le bilan n'est pas encore fait : « Je vais réaliser à domicile dans les prochains jours les bilans orthophoniques ci-dessous. Pour qu'ils puissent être pris en charge, pourriez-vous établir une ordonnance de régularisation… » Le texte du bilan déjà fait ne change pas. | `apps/ordonnances` |
| D90 | Mention « à domicile » absente de toutes les ordonnances d'une visite. Lieu en dotation globale : jamais demandée. EHPAD hors dotation globale : les autres actes sont facturés ; celui dont on demande l'ordonnance attend, et le déplacement est facturé avec lui au retour de l'ordonnance. Domicile : la demande est systématique ; la carte Vitale est lue, la télétransmission attend. **Remplace D10 dans ce cas précis.** | `regles/deplacement.py` |

### Relances et envois

| N° | Décision | Où |
| --- | --- | --- |
| D91 | Notaire : la déclaration de créance part d'abord par e-mail seul ; sans réponse sous 7 jours, par courrier (une page). Les relances reprennent de zéro pour le notaire, à un rythme rapide, avec une nouvelle mise en demeure même si la famille en avait reçu une. | `apps/relances` |
| D92 | L'annonce d'une visite à un établissement ne part pas le dimanche : elle attend le lundi. | `apps/documents/envois.py` |
| D93 | L'objet de la lettre au notaire porte la référence « NOM Prénom – n° de facture ». | `apps/relances` |
| D94 | L'alerte « mots médicaux » de l'écran des messages est retirée. | `apps/documents` |
| D95 | Tableau de bord : l'âge d'une facture se compte depuis son envoi ; une facture faite mais pas envoyée compte dans « En attente de paiement ». | `apps/socle/tableau_de_bord.py` |

### Sauvegarde

| N° | Décision | Où |
| --- | --- | --- |
| D96 | La sauvegarde est chiffrée par un mot de passe choisi par l'utilisateur, dans un format qu'un logiciel courant et indépendant sait ouvrir (ZIP chiffré AES-256, lisible par 7-Zip). Elle part dans un dossier Google Drive. | `apps/sauvegarde` |

### Lus comme « a »

Les réponses 18.1 et 21.2 portent le mot « aériennes » (sans doute une saisie
automatique) : lues comme « a » — le texte de la lettre au notaire est gardé, et l'intitulé
est jugé conforme quand le texte attendu s'y retrouve.

## 22/11/2026 — retours des premiers tests sur la Surface

Dictés par l'utilisateur après les premiers essais réels (pas de `QUESTIONS_MATIN.md` cette
fois : le texte d'origine est sa dictée du 22/11). Les lignes marquées « lecture » sont mon
interprétation d'une phrase ambiguë, à confirmer.

### Poste et fenêtre

| N° | Décision | Où |
| --- | --- | --- |
| D97 | Photo d'ordonnance : la caméra par défaut est celle du dos de la tablette, pas celle du selfie ; un bouton permet d'en changer, le choix est retenu. | `static/js/ordonnances.js` |
| D98 | En cas de blocage, l'utilisateur relance le logiciel lui-même, proprement, sans réinstaller : l'icône habituelle se répare seule, et une icône « Relancer Gestion orthophonique » force un redémarrage propre. Aucune donnée n'est touchée. | `apps/socle/management/commands`, `apps/socle/demarrage.py`, `deploiement/` |
| D99 | La fenêtre s'ouvre agrandie (barre des tâches visible), jamais en plein écran. | `apps/socle/management/commands/lancer.py` |

### Messages et contacts

| N° | Décision | Où |
| --- | --- | --- |
| D100 | Textes des messages sur trois niveaux : modèle par défaut, modèle personnalisé pour un établissement, modèle personnalisé pour un contact. Le plus précis l'emporte. | `apps/documents/modeles_messages.py` |
| D101 | Partout où l'on cherche un patient, un prescripteur ou un contact, un « + » à côté de la recherche permet de créer la fiche sans quitter l'écran ; même chose partout dans le bilan. (« à l'aveuglé » dans la dictée : lu « à la volée ».) | `apps/referentiels`, gabarits des écrans de recherche |

### Actes

| N° | Décision | Où |
| --- | --- | --- |
| D102 | Établissement en facture par patient ou en facture mensuelle (il paie lui-même) : la zone ALD ne bloque plus rien et le prescripteur n'est plus obligatoire. Rien ne change pour les autres lieux. **Écart avec le brief §6.4 et §7**, voulu. | `apps/actes`, `regles/circuits.py` |
| D103 | Un bouton « Débuter le bilan » sur l'écran de l'acte. | `templates/actes` |

### Bilan

| N° | Décision | Où |
| --- | --- | --- |
| D104 | Diagnostic : dysphagie OU presbyphagie (un seul des deux, l'autre n'apparaît pas sur le compte rendu), puis cinq degrés : légère, légère à modérée, modérée, modérée à sévère, sévère. (Lecture : les cinq degrés valent pour les deux troubles.) **Complète l'annexe B du brief.** | `apps/bilans/schema.py` |
| D105 | Un micro sur chaque champ texte pour dicter. Par défaut la reconnaissance se fait sur la tablette ; la reconnaissance en ligne de Chrome (le son part chez Google) est une option éteinte, que l'utilisateur peut allumer dans les paramètres. (Le choix « sur la tablette par défaut » est le mien, d'après le brief §10 : à confirmer.) | `static/js/dictee.js`, `apps/socle` |
| D106 | Fiche-patient refaite : on n'imprime plus tous les pictogrammes en entourant les bons, seulement ceux retenus, sur une page plus belle. **Remplace le brief §6.9 et l'annexe C sur ce point.** | `apps/bilans/fiche.py` |
| D107 | Le compte rendu de bilan tient sur une page et suit exactement le modèle Google Doc (`templates/bilans/crbo.docx` en est l'export). Remplace D87 (dossier `templates/IMPORTS` resté vide). | `templates/bilans/pdf/crbo.html` |

## 22/11/2026 — réponses aux questions du matin

Réponses archivées dans `docs/archives/QUESTIONS_MATIN-2026-11-22-avec-reponses.md`.

| N° | Décision | Où |
| --- | --- | --- |
| D108 | Modèle payant (question 28) : accepté. La clé se dépose dans un dossier « secrets » local, hors du dépôt et hors de Google Drive ; en attendant, une clé d'essai fournie par l'utilisateur sert aux tests, avec des données fictives seulement. Le modèle de la maison (Gemma) reste possible, et le modèle peut changer : le fournisseur est un réglage. **Écart avec le brief §10** (les données lues par l'assistant sortent du poste quand le modèle payant est choisi), décidé par l'utilisateur. | `connecteurs/ia.py`, `apps/assistant` |
| D109 | Message vocal d'un EHPAD connu (36.1) : le numéro de l'appelant reste noté sur la demande ; s'il diffère d'un numéro déjà présent sur la fiche de l'établissement, il y est ajouté comme second numéro. (Lecture : fiche sans aucun numéro, rien n'est recopié, réponse « a ».) | `apps/assistant/boite.py`, `apps/referentiels` |
| D110 | Les e-mails que le logiciel ne sait pas classer s'affichent un par un sur l'accueil (36.2). | `apps/socle`, `apps/assistant` |
| D111 | L'assistant lit tous les e-mails, y compris celui d'un inconnu sans pièce jointe (36.3). | `apps/assistant/boite.py` |
| D112 | Un problème enregistré est signalé sur l'accueil (37.1). | `apps/socle` |
| D113 | Mot de passe de la sauvegarde (34) : le logiciel en fabrique un long et complexe, sur le poste, à ranger dans KeePass ; 16 caractères au moins pour un mot de passe tapé à la main. | `apps/sauvegarde` |
| D114 | Courrier au médecin quand le bilan n'est pas encore fait (32) : « une ordonnance de régularisation ». | `apps/ordonnances` |
| D115 | Visite à domicile de plusieurs patients sans mention « à domicile » (33) : la mention est demandée pour chacun, pas pour un seul. Complète D90. | `regles/deplacement.py` |
| D116 | Bloc « Envoyer le compte rendu » (35) : une case devenue disponible reste à cocher à la main ; cocher l'IDEC écrit « copie remise à l'équipe soignante » ; la date du bilan se change directement sur le compte rendu. | `apps/bilans` |
| D117 | L'EHPAD envoie l'ordonnance en répondant à l'e-mail (29) ; le réglage Gmail attend (11). | — |
| D118 | Transcription de la voix (27) : l'utilisateur veut la qualité de la dictée de l'application Claude, presque en temps réel, et accepte de payer. Ce service n'est pas ouvert aux logiciels tiers : un fournisseur reste à choisir. | — |
| D119 | L'assistant (l'IA) pré-remplit ou propose ; l'utilisateur valide toujours (39). | `apps/assistant` |

## 22/11/2026 au soir — réponses aux questions 39 à 46

Réponses archivées dans `docs/archives/QUESTIONS_MATIN-2026-11-22-soir-avec-reponses.md`.

| N° | Décision | Où |
| --- | --- | --- |
| D120 | La clé du modèle payant se saisit dans le logiciel et elle est rangée chiffrée (coffre de Windows). On reste pour l'instant sur la clé d'essai. | `apps/assistant` |
| D121 | Le modèle de la maison est toujours présent, mais il ne travaille « à fond » que de 18 h à 20 h et de 23 h à 6 h : de 8 h à 18 h la tablette sert. Deux plages horaires au lieu d'une. Remplace D76 sur ce point. | `apps/assistant/plage.py` |
| D122 | Les aides que l'on déclenche soi-même (coller un e-mail, photo d'agenda, reformuler) sont montrées (39.2). Revient sur D74 pour ces boutons ; l'interrupteur reste. | `ParametresIA.aides_a_la_demande` |
| D123 | Au relevé bancaire, les virements non reconnus partent d'office chez l'assistant, qui propose ; l'utilisateur valide (39.3 : « oui tant que tu proposes »). | `apps/paiements` |
| D124 | Une fiche peut porter plusieurs numéros de téléphone (plusieurs fixes, par exemple). Dans la fenêtre du « + », un 06 ou 07 va dans le portable, un autre dans le fixe (46.2). | `apps/referentiels` |
| D125 | Un numéro appris est ajouté à la fiche « si tu peux » (46.3) : le numéro de l'appelant d'un message vocal, d'office ; un numéro lu par l'assistant dans un e-mail, après validation (D119). Remplace la lecture restrictive de D109. | `apps/assistant/boite.py` |
| D126 | Visite à domicile de plusieurs patients : chaque ordonnance doit porter la mention « à domicile » (46.6). Remplace le comportement de D115 où le retour d'une seule suffisait. | `regles/deplacement.py` |
| D127 | La date du bilan n'est pas bornée : une date future est acceptée (46.4 : « on n'empêche rien »). | `apps/bilans/services.py` |
| D128 | Dictée : on commence par le micro gratuit de Chrome, « sur la tablette » par défaut (41 : d ; 46.1 : oui). Pas de service payant de transcription pour l'instant. | `static/js/dictee.js` |
| D129 | Notaire : on garde l'e-mail seul, puis le courrier après 7 jours (42 : a). Pas de lettre recommandée d'office. | `apps/relances` |
| D130 | Un brief de recherche du meilleur modèle d'IA, à confier à un outil spécialisé, est écrit. | `docs/BRIEF_RECHERCHE_MODELE_IA.md` |

### Laissé ouvert à sa demande

- 46.5 : pour un établissement qui paie lui-même, « ordonnance absente » n'est plus signalée en gris et le médecin traitant le reste. Il a répondu « laisse ce point ouvert » : rien de changé, la question reste posée.

### Données réelles du dossier Patients (confirmation du 23/11/2026)

| N° | Décision | Où |
| --- | --- | --- |
| D131 | L'utilisateur a proposé d'utiliser les données réelles du dossier `Patients` pour essayer le modèle payant (réponse 40.1). Interrogé sur la façon de faire, il a choisi l'essai « sans que l'assistant de développement voie les données » : le logiciel lit lui-même, en lecture seule, les photos d'un dossier désigné, les envoie au modèle payant, n'affiche que des compteurs et écrit le détail dans un fichier hors du projet, que lui seul relit. C'est lui qui lance la commande. **Les règles de `CLAUDE.md` et du brief §1 et §10 restent en vigueur pour tout le reste** : aucune donnée réelle dans le code, les tests, les journaux, les commits ni les messages ; le dossier `Patients` n'est pas ouvert par l'assistant de développement. | `manage.py assistant_essai_dossier` |

Essai réel du modèle payant, fait le 23/11/2026 avec la clé d'essai et des données fictives seulement : question simple en 2,5 s, fausse ordonnance en 2,3 s (`manage.py assistant_essai_payant --reel --image`).

## 23/11/2026 — réponses aux questions 31, 38, 40, 43 à 48

Réponses écrites par l'utilisateur dans `QUESTIONS_MATIN.md` le 23/11/2026 (14 h 28 à 20 h 37).
Fichier d'origine gardé dans `docs/archives/QUESTIONS_MATIN-2026-11-23-avec-reponses.md`.

| N° | Décision | Où |
| --- | --- | --- |
| D132 | Le modèle payant lit **pour tout** (40 : b). Le modèle de la maison n'est plus le réglage par défaut ; il reste disponible dans Plus → Assistant. Ce que l'assistant lit part donc chez Anthropic ; l'assistant propose, l'utilisateur valide toujours. Remplace le défaut de D108 ; confirme la décision laissée « à confirmer » au brief §17. | `ParametresIA.fournisseur`, migration `assistant/0008` |
| D133 | Le compte rendu tient sur **deux pages**, aux tailles du modèle Google Doc (43.1 : « deux pages »). La version compacte sur une page (D107) est abandonnée. | `templates/bilans/pdf/crbo.html` |
| D134 | Diagnostic : le logiciel **exige le choix du trouble** (dysphagie ou presbyphagie), sans valeur déduite. La presbyphagie n'a pas de degré ; la dysphagie en a cinq (43.2). Précise D104. | `apps/bilans/schema.py` |
| D135 | ALD : « quand je coche ALD ou quoi que ce soit, cela synchronise tout » (31 : b). Un choix fait à la main sur une ordonnance s'écrit aussi sur la fiche du patient, et l'inverse ; plus de question au médecin dans ce cas. Si la fiche disait le contraire, le logiciel demande confirmation avant d'écraser (choix de mise en œuvre, à changer d'un mot). Remplace la décision provisoire « l'ordonnance et la fiche sont deux choses différentes ». | `apps/ordonnances/services.py` |
| D136 | À chaque ajout d'un bilan, on choisit « premier bilan » ou « renouvellement » (38.1 : b). Les bilans préparés d'office gardent « premier bilan », modifiable d'un toucher. | `apps/actes` |
| D137 | La carte Vitale se note avant comme après le bilan (38.3 : « passée après mais aussi avant ») ; lu aussi pour l'attestation de droits, qui se note aux mêmes moments. | `apps/actes` |
| D138 | Établissement qui paie lui-même : « ordonnance absente » est **de nouveau signalée** en gris (46 : b). C'est un signalement, pas un blocage ; l'ALD et le prescripteur restent facultatifs (D102). Clôt le point laissé ouvert le 22/11. | `apps/actes` |
| D139 | Essai sur de vraies ordonnances : « regarde n'importe quel dossier, vas-y » (47). L'utilisateur délègue le **lancement** de la commande de D131 à l'assistant de développement, sur le dossier de son choix. Lu au plus étroit : le protocole de D131 est inchangé (lecture seule, compteurs seulement à l'écran, détail dans un fichier hors du projet que lui seul relit) ; l'assistant de développement ne liste pas le dossier et n'ouvre ni les ordonnances ni le fichier de résultat. | `manage.py assistant_essai_dossier` |

Sans changement, confirmé : la fiche-patient convient (44 : a) ; une visite facture toujours un déplacement (45 : a).

Renvoyé à l'utilisateur, reformulé avec un exemple : 38.2 (ordonnance scannée d'un bilan vide) et 48 (quatre choix du 22/11 au soir).

## 31/12/2026 — mise à jour automatique

| N° | Décision | Où |
| --- | --- | --- |
| D140 | Le logiciel installé se met à jour « simplement et automatiquement le plus possible ». Un changement sur `main` est testé sous Windows par GitHub puis publié ; le logiciel télécharge la version, contrôle son empreinte et l'installe à l'ouverture ou par le bouton du bandeau. Jamais pendant une saisie, jamais deux essais d'office de la même version, jamais de retour en arrière. Le logiciel lit GitHub et n'y envoie aucune donnée. | `apps/socle/mise_a_jour.py`, `.github/workflows/publier.yml` |

## 01/01/2027 — refonte de l'interface (branche `refonte-interface`)

Demande de l'utilisateur : « il faut tout recoder l'interface, elle est trop confuse et mal
organisée » ; « l'utilisatrice veut toujours une hiérarchie établissement / patient / acte » ;
deux pages de notes manuscrites de l'utilisatrice.

| N° | Décision | Où |
| --- | --- | --- |
| D141 | L'interface suit la hiérarchie Établissement › Patient › Acte. Entrée : la liste des établissements (`/dossiers/`), aussi après la connexion. Fil d'Ariane sur les fiches, l'acte et le compte rendu. Le volet « Dossiers » (arborescence) n'est plus affiché ; la barre de gauche passe de onze entrées à cinq, le reste est rangé par thème dans « Plus ». | `templates/base.html`, `templates/socle/_fil.html`, `apps/referentiels/views.py` |
| D142 | Fiches en onglets : établissement (Patients, Contacts, Fiche et facturation), patient (Actes, Fiche, Contacts). Un patient se crée depuis son établissement. | `templates/referentiels/lieu.html`, `patient.html`, `static/js/onglets.js` |
| D143 | « Démarrer l'acte » depuis la fiche du patient : une page (carte Vitale, type de consultation, prescripteur, ALD, ordonnance, déplacement), puis « OK » crée l'acte par `enregistrer_acte` et ouvre la trame du compte rendu. « Finaliser » s'appelle « Terminer » ; le PDF se télécharge depuis le bloc d'envoi. | `apps/actes/demarrer.py`, `templates/bilans/` |
| D144 | Contacts d'un établissement : type et e-mail modifiables sur place ; l'e-mail se saisit en rattachant un contact existant ; « Fonction sur place » n'est plus demandée (la colonne reste en base, les valeurs existantes s'affichent). Types ajoutés : directeur, directeur adjoint, médecin coordonnateur, hôtesse repas (CHU). | `apps/referentiels/models.py`, migration `0005` |
| D145 | Fiche du patient : médecin traitant limité aux médecins rattachés à son établissement (tous les médecins pour un patient à domicile) ; ALD non proposée quand l'établissement paie lui-même ; « date de l'ALD » et « mesure de protection » retirées de l'écran (colonnes et valeurs gardées) ; décès par Oui / Non. | `apps/referentiels/forms.py`, `views.py` |

### Décisions provisoires de la refonte

- Décès « Oui » : la date du jour est notée et reste corrigeable, parce que le courrier au
  notaire cite la date du décès (`OBJET_DECLARATION`).
- « Mesure de protection » retirée de l'écran : une mesure déjà saisie continue d'orienter
  factures et relances vers le représentant légal, mais on ne peut plus en saisir de nouvelle.
- Le type « médecin coordonnateur » n'entre pas dans les listes de médecins (prescripteur,
  médecin traitant), réservées au type « médecin ».
- Les écrans Ma journée, Visites, Demandes, Facturation, Revue, Ordonnances et Soins 2000 ne
  sont pas réécrits : seuls leur accès et la barre ont changé.

### Suite du 01/01/2027 (demandes de l'utilisateur sur la liste des patients)

| N° | Décision | Où |
| --- | --- | --- |
| D146 | Suppression définitive d'un patient, demandée par l'utilisateur, depuis la liste de l'établissement et sa fiche : page de confirmation, puis effacement. Exception à « on archive, on ne supprime jamais », limitée au patient qui n'a produit aucune pièce (acte, facture, créance, ordonnance, document, relance) ; sinon refus et proposition d'archiver. Les liens avec ses contacts partent avec lui ; une demande de visite en attente est annulée et détachée. Le journal garde la suppression, sans nom. | `apps/referentiels/views.py` (`obstacles_suppression`, `supprimer_definitivement`) |
| D147 | « Créer et programmer la visite » : après la création d'un patient, un écran demande le jour, le moment et le canal de la demande ; il crée la demande de bilan et la rattache à la visite de ce jour (`creer_demande` puis `planifier`). Aussi depuis la liste et la fiche du patient. Retour à l'établissement, où la visite programmée est listée. | `apps/actes/programmer.py` |
| D148 | Liste des patients d'un établissement rangée par état : à voir (jamais vu, ou demande ouverte), bilan à terminer ou à envoyer, bilan réalisé et envoyé, autres patients suivis, archivés. Archiver et désarchiver depuis la liste. | `apps/referentiels/views.py` (`_patients_du_lieu`) |

Décision provisoire : un patient qui a déjà un acte ou une facture, même de test, ne se
supprime pas. Pour repartir d'une base vide après les essais, il faudra une remise à zéro
de la base, pas cette fonction.

| N° | Décision | Où |
| --- | --- | --- |
| D149 | L'annonce d'une visite peut partir à tout contact de l'établissement ayant un e-mail : IDEC, infirmière, secrétariat, médecin coordonnateur, direction, diététicienne, hôtesse repas, autre. Restent exclus les médecins, aidants, tuteurs et notaires : l'e-mail nomme les patients. | `apps/actes/demandes.py` (`TYPES_ANNONCE`) |
| D150 | La facture se relit et s'envoie en bas du bilan, sans changer de page : aperçu de la facture et du message, case de relecture, un seul bouton qui émet et envoie. Afficher la page n'écrit rien. Facture mensuelle d'établissement : toujours depuis l'écran Établissements. | `apps/bilans/vues_suite.py`, `message_previsionnel` |
| D151 | La demande d'ordonnance (à établir ou à corriger) se prépare et s'envoie en bas du bilan, quel que soit le payeur. Quand la facture n'attend pas l'ordonnance, la demande reste ouverte jusqu'à la réception de celle-ci (`hors_attente`). Un seul courrier par médecin, comme avant. | `preparer_demande_de_l_acte` |
| D152 | Aucun champ de la trame de bilan n'est obligatoire pour terminer (remplace l'exigence de D134). Ce qui est vide est rappelé. Le trouble n'est toujours jamais déduit. | `manquants_entete` |
| D153 | Un bilan rédigé et envoyé avant le logiciel se note « déjà fait et envoyé » : aucun PDF, aucun envoi, tâches closes, facturable. « Rouvrir » revient en arrière. | `noter_fait_hors_logiciel` |
| D154 | Un patient s'archive automatiquement quand son dernier acte est un bilan, que chaque bilan est envoyé ou téléchargé, que toutes les sommes de ses actes sont soldées (payeur, établissement et part CPAM) et que rien n'est en cours (visite, ordonnance demandée, feuille de soins). Un paiement annulé le défait ; un désarchivage à la main tient jusqu'au prochain acte. | `apps/facturation/archivage.py` |
| D155 | Factures d'établissement : par établissement, « joindre les ordonnances » (exigées avant l'envoi, réunies en un PDF joint) et « papier seulement » (pas d'e-mail). Facture et ordonnances se téléchargent en un seul PDF ; « imprimée et remise » vaut envoi. Bibliothèques ajoutées : pypdf, Pillow. | `apps/facturation/justificatifs.py` |
| D156 | Factures d'établissement (par patient et mensuelle) : présentation des deux modèles fournis le 02/01/2027. Une ligne par acte, cotation complète (acte + IF + IK) et un seul montant. Ajouts au modèle : numéro sur toutes, échéance, adresse du cabinet, rappel du numéro. Logo, banque et signature viennent des réglages du poste, jamais du dépôt. | `facture_etablissement.html`, `apps/facturation/logo.py` |
| D157 | Service du patient (facultatif), saisi à la création ou sur sa fiche, imprimé après le nom sur les factures d'établissement. | `Patient.service` |
| D158 | La distance d'un établissement est la distance réelle aller-retour ; le logiciel déduit l'abattement. Corriger la distance recalcule les actes pas encore facturés ; les factures émises ne bougent pas. | `apps/actes/signals.py` |
