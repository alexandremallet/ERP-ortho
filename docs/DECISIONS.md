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
