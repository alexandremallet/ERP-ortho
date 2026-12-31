# Questions du matin

**Comment répondre.** Écris ta réponse sous chaque question, sur une ligne qui commence par
`RÉPONSE :`. Un mot suffit souvent (« a », « b », « oui », « non »). Si une question n'est
pas claire, écris simplement `RÉPONSE : je ne comprends pas` et je la reformule.

**Ce que tu n'as pas besoin de faire.** Répondre à tout. Chaque question indique ce que
l'application fait « en attendant » : rien n'est bloqué par une question sans réponse.

Tes réponses du 13, du 14, du 15, du 22 et du 23/11 sont rangées en bas, dans « Traitées », avec
ce que j'en ai fait. Les fichiers d'origine avec tes réponses sont gardés dans `docs/archives/`.

---

## Questions en attente

### 50 — L'essai sur de vraies ordonnances est fait : à toi de relire

Tu as écrit « regarde n'importe quel dossier, vas-y ». J'ai donc lancé moi-même la commande
sur tout le dossier `Patients`, **sans regarder dedans** : je n'ai vu que des nombres. Rien
n'a été modifié dans le dossier.

**Ce que disent les nombres**

- Le dossier contient 2 162 fichiers : 245 photos, 919 PDF, et 343 fichiers que le logiciel
  n'a pas pu ouvrir (sans doute des raccourcis Google Docs, qui ne sont pas de vrais
  fichiers).
- Dix photos (les dix premières par ordre alphabétique) sont parties au modèle payant. Les
  dix ont été lues, sans erreur, en 10 secondes en moyenne.
- Sur ces dix : date de l'ordonnance trouvée 8 fois, nom du médecin 9 fois, nom du patient
  8 fois, prénom du patient 6 fois, texte de la prescription 8 fois, signature vue 9 fois.
  Le modèle a jugé 3 photos « peu lisibles ».
- **La date de naissance du patient n'a été trouvée sur aucune des dix.** Soit elle n'est
  pas écrite sur ces ordonnances, soit le modèle ne la voit pas : toi seul peux le dire.

**Ce que je ne sais pas** : si ce qui a été lu est *juste*. Je ne sais même pas si ces dix
photos sont bien des ordonnances. C'est le fichier ci-dessous qui le montre.

**Ce que j'attends de toi.** Ouvre `C:\EssaisAssistant\essai-ordonnances-20261123-205740.html`
(double-clic). Pour chaque photo, tu vois l'image et, à côté, ce que le modèle a lu.
Dis-moi ensuite, sans me donner de nom :

1. Ces dix photos sont-elles bien des ordonnances ?
2. Qu'est-ce qui est faux le plus souvent (la date ? le médecin ? l'écriture à la main ?) ?
3. La date de naissance est-elle écrite sur ces ordonnances ?

**Ce fichier contient de vraies données de santé : supprime-le après relecture.**

Si tu préfères que je regarde moi-même les photos et les résultats pour juger, écris-le en
toutes lettres (« tu peux ouvrir le fichier de résultats »). Je ne le fais pas sans cela :
c'est une exception à la règle du projet « aucune donnée réelle sous les yeux de l'assistant
de développement ».

RÉPONSE (24/11 21h23) : j'ai rempli une partie du fichier certain vignette ne s'affichaient pas
tu peux repasser aussi tu peux ouvrir le fichier de résultats en plus

### 51 — Modèle payant pour tout : c'est réglé ; il reste la clé à coller sur la Surface

Tu as répondu « b ». Après la prochaine mise à jour, la Surface passera d'elle-même sur le
modèle payant. Mais elle n'a pas encore de clé : tant que la clé n'est pas collée,
l'assistant ne lit rien et l'accueil affiche « Pour que l'assistant travaille, collez la clé
dans Plus → Assistant ».

**À faire une fois, sur la Surface :** Plus → Assistant → coller la clé → Enregistrer.

- **a.** Je colle la clé d'essai (celle de `anthropic-tests.key`) pour commencer.
- **b.** Je crée une clé réservée à ce logiciel sur le site d'Anthropic et je colle celle-là.

**Ma recommandation : b**, dès que tu passes aux vraies données : une clé à part permet de
voir ce que coûte ce logiciel seul et de la couper sans gêner ton autre projet.

Un rappel, une seule fois : avec ce réglage, ce que l'assistant lit (ordonnances, e-mails,
relevés) part chez Anthropic. Le document de départ demandait « un contrat adapté aux données
de santé » pour ce cas ; c'est à toi et à ta femme de voir si celui d'Anthropic vous convient.

RÉPONSE (24/11 21h23) : a. our l'instant

### 52 — Le compte rendu sur deux pages (pour votre femme)

C'est fait : mêmes tailles que ton modèle (texte en 10 points), une case par ligne, deux
pages. Regarde `sorties\reponses-2311-soir\crbo-typique.pdf` et `crbo-tres-rempli.pdf`.

Si un bilan très rempli dépasse deux pages, le texte est réduit juste ce qu'il faut, jamais
en dessous de 8 points. S'il dépasse encore, le logiciel demande de raccourcir un commentaire.

- **52.1** **a.** Ces deux pages conviennent. **b.** Voici ce qui ne va pas : …
- **52.2** Le logiciel exige maintenant « dysphagie » ou « presbyphagie » avant de terminer
  le compte rendu. **Exemple :** ta femme fait un bilan et conclut que M. EXEMPLE avale
  normalement. Aujourd'hui, elle ne peut pas terminer ce compte rendu : aucune des deux cases
  ne convient. Faut-il une troisième case ?
  **a.** Non, ce cas n'arrive pas. **b.** Oui : ajoute « Pas de trouble de la déglutition ».

**En attendant :** a et a.

RÉPONSE :

### 53 — L'ordonnance photographiée sans faire le bilan (ancienne 38.2, avec un exemple)

**Exemple.** Mardi, EHPAD Les Tilleuls, 3 bilans prévus. Le logiciel a préparé 3 cartes
« bilan vide », sans nom. Sur place, depuis l'une de ces cartes, ta femme photographie une
ordonnance. Puis, pour une raison ou une autre (le patient dort, on l'appelle ailleurs),
elle **ne remplit pas** le bilan dans le logiciel. Le soir, l'assistant lit la photo et
reconnaît M. EXEMPLE.

Que doit dire le logiciel pour M. EXEMPLE ?

- **a.** « Bilan fait mardi » : l'acte est compté et part vers la facturation. Si le bilan
  n'a pas eu lieu, il faut penser à l'annuler d'un toucher. (C'est ce qu'il fait aujourd'hui.)
- **b.** « Ordonnance reçue, bilan à faire » : rien n'est compté ni facturé tant que le
  compte rendu n'a pas été commencé dans le logiciel.

**Ma recommandation : b**, puisque tu m'écris que « le bilan s'effectue toujours sur le
logiciel » : un bilan pas rempli est un bilan pas fait. **En attendant : a.**

RÉPONSE :

### 54 — Deux choses que j'ai décidées seul (ancienne 48, plus simplement)

Tu n'as **rien à faire** si elles te conviennent : écris « ok ». Sinon écris le numéro qui
ne va pas.

1. **Un message vocal arrive.** Exemple : Mme EXEMPLE, infirmière de l'EHPAD Les Tilleuls,
   laisse un message depuis le 04 00 00 00 00. Le logiciel ajoute ce numéro à la fiche de
   l'EHPAD **et** à la fiche de Mme EXEMPLE, sans te demander.
2. **Un numéro est écrit dans un e-mail.** Exemple : M. EXEMPLE signe son e-mail avec son
   06. Le logiciel te demande une fois « Ajouter ce numéro à la fiche de M. EXEMPLE ? ».
   Rien n'est écrit si tu réponds non.

RÉPONSE :

### 55 — Le brief pour chercher le meilleur modèle : il me manque deux renseignements

Le texte à donner à l'outil de recherche est prêt : `docs\BRIEF_RECHERCHE_MODELE_IA.md`.
Il contient deux trous que je ne peux pas remplir à ta place.

1. **L'ordinateur de la maison qui fait tourner Gemma** : sa carte graphique et sa mémoire.
   Exemple de réponse : « carte RTX 4070 12 Go, 32 Go de mémoire ».
2. **Les quantités par semaine**, à peu près. Exemple de réponse : « 15 ordonnances,
   40 e-mails, 10 bilans, 1 relevé de banque ».

Écris-les ici, je complète le brief. Si cette recherche ne t'intéresse plus maintenant que
le modèle payant fait tout, écris « plus besoin ».

RÉPONSE :

### 56 — Trois petits choix faits en appliquant tes réponses (« ok », ou le numéro à changer)

1. **ALD synchronisée.** Tu touches « ALD » sur une ordonnance : la fiche du patient passe à
   « ALD : oui » et le médecin n'est plus interrogé. Mais si la fiche disait déjà le
   **contraire** (« ALD : non »), le logiciel te demande avant d'écraser : « Mettre la fiche
   à jour ? Oui / Non, poser la question au médecin ».
2. **Premier bilan ou renouvellement.** Le choix est demandé chaque fois que quelqu'un ajoute
   un bilan à la main. Les bilans que le logiciel prépare tout seul (à partir d'une demande
   reçue, ou d'une ordonnance lue par l'assistant) sont « premier bilan » d'office ; deux
   boutons sur la carte permettent de changer d'un toucher.
3. **Attestation de droits.** Tu as écrit « la carte Vitale est passée après mais aussi
   avant ». J'ai compris que les pièces se notent à tout moment : l'attestation se note donc
   maintenant avant le bilan, elle aussi, juste sous la carte Vitale.

RÉPONSE :

---

## À essayer sur la Surface (ce poste ne peut pas le vérifier)

Après la mise à jour (double-clic sur **Mettre-a-jour.cmd** du nouveau paquet) :

1. **Clé de l'assistant** : Plus → Assistant, coller la clé (voir question 51).
2. **Fenêtre** : elle s'ouvre agrandie, et la barre des tâches de Windows reste visible.
3. **Icône « Relancer Gestion orthophonique »** : elle est sur le bureau ; un double-clic
   ferme et rouvre le logiciel en quelques secondes.
4. **Photo d'ordonnance** : le message doit dire « Caméra utilisée : … Rear » (celle du dos).
   Si ce n'est pas le cas, note-moi les noms affichés par « Changer de caméra ».
5. **PDF** : refais le geste qui avait tout obscurci (choisir un PDF, puis enregistrer). Je
   n'ai pas réussi à reproduire le blocage par « Choisir un fichier » ; j'ai trouvé et
   corrigé deux façons d'arriver sur un écran gris sans sortie (un PDF lâché à côté de la
   zone, et « Ouvrir en grand »). Si l'écran s'obscurcit encore : ne ferme pas tout de
   suite, prends-le en photo avec ton téléphone.
6. **Micro** : touche-le dans un champ du bilan et dis-moi ce que Chrome répond.

---

## En suspens, à ta demande

### 11 — Gmail (tu as répondu « plus tard » le 22/11)

Aucun e-mail réel n'est lu ni envoyé tant que ce réglage n'est pas fait ensemble.

### 12 — En attente de ta part

- **Les images de la fiche-patient** : la fiche utilise mes dessins (tu as répondu que la page
  convient). Ceux de ta femme, si elle en a, les remplaceront un par un.
- **Les libellés des trois textures.** En attendant : « normale / hachée / mixée ».
- **Le formulaire de feuille de soins** (le PDF que l'on remplit après un paiement).

---

## Décisions provisoires encore en vigueur

Ce sont des choix que j'ai faits pour avancer. Ils sont faciles à changer : dis-le-moi.

- **Rien ne bascule tout seul vers la famille.** Quand un médecin ne répond pas, le logiciel
  *propose* de facturer la famille en totalité ; c'est toi qui valides.
- **Déplacement quand une partie est remboursée** : 60 % à l'Assurance Maladie, 40 % à la
  famille, comme pour les actes.
- **Les tarifs** viennent de l'affiche 2026 de la fédération des orthophonistes ; ils sont à
  relire une fois avant le premier vrai usage (un écran le rappelle).
- **Un acte saisi sans visite** est rattaché au lieu de vie du patient.
- **« Inconnu » pour l'ALD d'une ordonnance** : la fiche du patient reste « inconnue », donc
  la question part au médecin ; sa réponse met à jour la fiche et l'ordonnance.
- **Courrier au notaire après 7 jours** : c'est une nouvelle lettre, datée du jour, avec les
  sommes encore dues ce jour-là.
- **Boîte mail** : 15 Mo par pièce jointe au plus ; à la première relève, les 7 derniers
  jours ; un message sans nombre de bilans donne une seule demande.
- **Signature** : image PNG ou JPEG, 2 Mo au plus.
- **Demi-journée d'une visite** : si on choisit deux fois, le dernier choix l'emporte.
- **Heures du modèle de la maison** (18 h – 20 h et 23 h – 6 h) : elles ne servent plus tant
  que le modèle payant fait tout ; elles restent réglées pour le jour où tu y reviendrais.

---

## Traitées — tes réponses du 23/11/2026, et ce que j'en fais

| Question | Ta réponse | État |
| --- | --- | --- |
| 47 — Essai sur de vraies ordonnances | « Regarde n'importe quel dossier, vas-y » | Fait, sans que je voie les données : dix photos lues sur dix — voir question 50 |
| 40 — Réglage du modèle | b : le modèle payant pour tout | Fait — voir question 51 pour la clé |
| 43.1 — Compte rendu | Deux pages | Fait, aux tailles de ton modèle — voir question 52 |
| 43.2 — Diagnostic | Le logiciel exige le choix du trouble ; la presbyphagie n'a pas d'échelle, la dysphagie en a cinq | Fait : sans ce choix, le compte rendu ne peut être ni terminé ni envoyé ; « Presbyphagie » s'écrit sans degré — voir question 52 |
| 44 — Fiche-patient | a : la page convient | Rien à changer |
| 45 — Déplacement d'une visite à un seul patient | a : on garde | Rien à changer |
| 46 — Établissement qui paie lui-même | b : signale de nouveau « ordonnance absente » | Fait : signalée en gris, sans rien bloquer ; la facture de l'établissement part quand même |
| 48 — Quatre choix du soir | « Je n'ai pas compris » | Reformulée — voir questions 54 et 55 |
| 31 — ALD choisie à la main | b : « cela synchronise tout » | Fait dans les deux sens (ordonnance → fiche, fiche → ordonnances et courriers en préparation) — voir question 56 |
| 38.1 — Premier bilan ou renouvellement | b : à chaque fois | Fait — voir question 56 |
| 38.2 — Ordonnance d'un bilan vide | « Précise avec un exemple » | Reformulée — voir question 53 |
| 38.3 — Carte Vitale et attestation | « La carte Vitale est passée après mais aussi avant » | La carte se notait déjà à tout moment ; l'attestation aussi désormais — voir question 56 |

## Traitées — tes réponses du 22/11/2026 au soir, et ce que j'en fais

| Question | Ta réponse | État |
| --- | --- | --- |
| 40 — Modèle payant | Bibliothèque installée ; on reste sur la clé d'essai ; la clé doit se saisir dans le logiciel et être rangée chiffrée ; le modèle de la maison travaille de 18 h à 20 h et de 23 h à 6 h | Fait : essai réel réussi (2 à 3 secondes) ; clé dans le coffre de Windows ; deux plages horaires — voir question 40 pour le choix du réglage |
| 40 — Données réelles du dossier `Patients` | « Regarde… pour t'entraîner », puis ton choix : l'essai sans que je voie les données | Commande prête ; je n'ai pas ouvert le dossier — voir question 47 |
| 41 — Dictée | d : le micro gratuit de Chrome pour commencer | Rien à changer |
| 42 — Notaire | a : e-mail, puis courrier après 7 jours | Rien à changer |
| 46.1 — Micro « sur la tablette » par défaut | Oui | Rien à changer |
| 46.2 — Téléphone dans la fenêtre du « + » | Oui, mais plusieurs numéros possibles | Fait : « Autres numéros » sur les fiches de contact et de lieu, autant qu'il en faut |
| 46.3 — Numéros appris | « Si tu peux en ajouter » | Fait : numéro d'un message vocal ajouté d'office ; numéro lu dans un e-mail proposé — voir question 48 |
| 46.4 — Date du bilan dans le futur | « On n'empêche rien » | Fait |
| 46.5 — Établissement qui paie lui-même | « Laisse ce point ouvert » | Inchangé — voir question 46 |
| 46.6 — Couple à domicile | Les deux ordonnances doivent avoir la mention | Fait |
| 39.2 — Boutons de l'assistant | « Montre-les voir » | Fait : affichés ; l'interrupteur reste dans Plus → Assistant |
| 39.3 — Virements non reconnus | « Oui tant que tu proposes » | Fait : ils partent d'office chez l'assistant, qui propose ; tu valides |
| 39 — Brief pour chercher le meilleur modèle | Demandé | Fait — voir question 48 |

## Traitées — tes retours et tes réponses du 22/11/2026, et ce que j'en fais

**Tes retours des premiers tests sur la Surface**

| Sujet | Ta demande | État |
| --- | --- | --- |
| Caméra | Celle du dos de la tablette, pas celle du selfie | Fait ; bouton « Changer de caméra ». À vérifier sur la Surface |
| Écran obscurci après un PDF | Plus jamais d'écran sans sortie | Deux causes trouvées et corrigées ; ton geste exact n'a pas été reproduit — voir « À essayer sur la Surface » |
| Relance après blocage | Simple, sans réinstaller | Fait : l'icône habituelle se répare seule, et une icône « Relancer Gestion orthophonique » |
| Fenêtre | Agrandie, barre des tâches visible | Fait |
| Textes des messages | Par défaut, par établissement, par contact | Fait : Plus → Messages, « Pour qui est ce texte ? » |
| « + » à côté des recherches | Créer une fiche sans quitter l'écran, bilan compris | Fait sur 13 écrans — voir question 46 |
| Établissement qui paie lui-même | ALD non bloquante, prescripteur facultatif | Fait — voir question 46 |
| Montant du déplacement | Il ne s'actualisait pas | Fait : ligne « Total de l'acte (avec le déplacement) » — voir question 45 |
| « Débuter le bilan » | Un bouton sur l'acte | Fait |
| Diagnostic | Cinq degrés ; dysphagie ou presbyphagie | Fait — voir question 43 |
| Micro | Sur chaque champ texte | Fait — voir questions 41 et 46 |
| Fiche-patient | Plus belle, seulement les bons pictogrammes | Fait — voir question 44 |
| Compte rendu | Une page, comme le modèle Google Doc | Fait en version compacte — voir question 43 |

**Tes réponses aux questions**

| Question | Ta réponse | État |
| --- | --- | --- |
| 26 — Modèle du compte rendu | Le Google Doc « CRBO-Template » | Fait : c'est lui qui a servi de référence |
| 27 — Transcription | La qualité de la dictée de l'application Claude, en payant un peu | Ce service n'est pas ouvert aux autres logiciels — voir question 41 |
| 28 — Modèle payant | Oui ; clé dans un dossier secret local ; clé de test en attendant | Construit, pas encore essayé : il manque une installation — voir question 40 |
| 11 — Gmail | Plus tard | Rien de changé |
| 29 — Ordonnance de l'EHPAD | Réponse par e-mail | Rien à changer |
| 30 — Notaire | Une question en retour | Voir question 42 |
| 32 — Courrier, bilan pas encore fait | « une ordonnance de régularisation » | Fait |
| 33 — Couple à domicile | La mention est demandée pour les deux | Fait — voir question 46 |
| 34 — Mot de passe de la sauvegarde | Long et complexe, rangé dans KeePass | Fait : bouton « Générer un mot de passe fort » dans l'écran Sauvegarde (64 caractères, fabriqués sur la tablette, affichés une seule fois) ; 16 caractères au moins à la main |
| 35 — Envoyer le compte rendu | 1a, 2a, 3b | Fait : la date du bilan se change sur le compte rendu — voir question 46 |
| 36 — Boîte mail | Second numéro ; messages un par un ; lire tout | Fait — voir question 46 |
| 37 — Problèmes | Les signaler sur l'accueil | Fait : bandeau « N problèmes à voir » |
| 39 — L'assistant | « C'est quoi ? » ; il propose, tu valides | Reformulée — voir question 39 |

## Traitées — tes réponses du 15/11/2026 et ce que j'en fais

| Sujet | Ta décision | État |
| --- | --- | --- |
| Courrier au médecin (question 4) | Bilan fait : inchangé. Bilan pas fait : « Je vais réaliser à domicile dans les prochains jours… » | Fait — voir question 32 |
| Sauvegarde (question 16) | Chiffrée, par mot de passe, lisible avec un logiciel simple et indépendant ; elle part sur Google Drive | Fait : ZIP chiffré (AES-256), vérifié avec le vrai 7-Zip ; bouton « Utiliser Google Drive » — voir question 34 |
| Compte rendu, phrase « Défaut de motricité… » (15.1) | On laisse | Rien à changer |
| Toux (15.2) | Toux directe et toux secondaire, pour les solides et pour les liquides | Fait : deux cases distinctes, chacune « solides » et « liquides » |
| « Ma journée » (question 17) | Pas de bouton « Bilan fait » (le bilan se fait dans le logiciel) ; souplesse ; type de bilan choisi à chaque fois | Fait : l'état du bilan vient du compte rendu ; la carte Vitale se note à tout moment ; le type de bilan est demandé à chaque ajout — voir question 38 |
| Notaire (question 18) | E-mail seul d'abord, courrier après 7 jours sans réponse ; on reprend de zéro, vite ; nouvelle mise en demeure ; une page | Fait — voir question 30. J'ai lu « a » pour 18.1 (ta réponse était « aériennes ») : mon texte est gardé |
| Annonce de visite le dimanche (question 19) | b : elle attend lundi | Fait |
| L'assistant « masqué » (question 20) | Il travaille seul sur la boîte mail et les ordonnances ; message vocal → demandes, fiche de l'EHPAD, tâches ; jour et demi-journée ; e-mail de proposition ; bilans vides le jour J | Fait, avec une boîte mail simulée et sans vraie transcription — voir questions 27, 11, 29 et 38 |
| Ordinateur de l'assistant | Allumé de 18 h à 20 h | Fait : hors de ces heures, l'assistant attend sans rien signaler — voir question 39 |
| Modèle payant | « Si le modèle est lent » | Pas branché cette nuit — voir question 28 |
| Journaux | Gardés sans cesse, regroupés tous les 30 jours ; un journal en cas de problème | Fait : Plus → Journal — voir question 37 |
| Ordonnances dans la sauvegarde | Oui | Fait, et vérifié par un essai de restauration |
| ALD sur l'ordonnance (21.1) | La fiche du patient décide ; sinon tu choisis ; jamais « sans mention » | Fait — voir question 31 |
| Intitulé de l'ordonnance (21.2) | J'ai lu « a » (ta réponse était « aériennes ») | Rien à changer |
| Médecin, demandeur ou patient inconnu (21.3, 23.1, 23.2) | Fiche créée après ta relecture, avec les homonymes ; puis rattachée à l'établissement et au patient | Fait : écran « Fiche à relire », bouton « C'est cette personne » |
| Le bilan (question 22) | On coche sur la tablette pendant la séance ; en-tête pré-rempli ; cases d'envoi sous le bilan, grisées sans coordonnées ; ajout d'un contact sans quitter ; destinataire « personnalisé » | Fait — voir question 35. La dictée n'apparaît plus (elle se rallume dans les réglages des comptes rendus) |
| Mise en forme du compte rendu | Celle des documents de `templates/IMPORTS` | En attente : le dossier est vide — voir question 26 |
| Photo d'agenda (23.3) | Demi-pages, d'accord | Rien à changer (25 lignes par photo) |
| Tableau de bord (question 24) | b et b | Fait : l'âge compte depuis l'envoi ; une facture pas encore envoyée compte |
| Lettre au notaire, objet (25.1) | a | Fait : la référence est dans l'objet |
| Alerte « mots médicaux » (25.2) | b : retire-la | Fait |
| Recherche, touche Entrée (25.3) | a | Rien à changer |
| Déplacement sans « à domicile » (question 13) | Dotation globale : pas besoin. EHPAD hors dotation : on facture les autres, celui-là attend avec les kilomètres. Domicile : demande systématique, carte lue, pas de télétransmission tout de suite | Fait — voir question 33. Soins 2000 affiche « Ne pas télétransmettre : ordonnance attendue » |
| Signature (question 14) | a : image déposée dans les paramètres | Fait : Comptes rendus → Réglages |

## Traitées — tes réponses du 14/11/2026 et ce que j'en fais

| Sujet | Ta décision | État |
| --- | --- | --- |
| De l'IA partout | Modèle Gemma 4 de la maison ; ton travail doit être surtout de la vérification | Fait : neuf aides de l'assistant et l'écran « À vérifier » — voir les questions 20 à 23 |
| Sauvegarde avant cette phase | Demandée | Fait : repère git `avant-ia-2026-11-14` et copie dans `C:\Temp\ortho-sauvegardes\` |
| Facture fausse (question 1) | a : on l'annule et on la refait | Déjà en place |
| Acte déjà facturé (question 2) | Pas de réponse | Reste comme recommandé : il faut d'abord annuler la facture |
| Accès direct (question 3) | « Non, pas d'accès direct » | Fait : l'option a disparu des écrans (un réglage permet de la remettre) |
| Anciennes factures du tableur (question 5) | On part de zéro ; à refaire à la fin | L'outil est gardé, rien ne l'utilise |
| Rythme des rappels (question 6) | a : tous les 30 jours | Déjà en place |
| Petite somme (question 6 bis) | 20 € | Fait |
| Petite somme sans e-mail (question 6 ter) | Une tâche « trouver le tél ou le mail de Mme X », puis courrier coché exprès | Fait |
| Notaire (question 7) | Déclaration de créance à la succession, par e-mail et par courrier ; ensuite mêmes règles que pour un patient | Fait, avec un texte sobre que tu peux modifier — voir question 18 |
| Dimanche (question 8) | b : ni facture ni relance le dimanche | Fait — voir question 19 |
| Document du projet (question 9) | a : ajouter une section de décisions à la fin | Fait : section 16 ajoutée au document (révision 51) |
| Surface (question 10) | Chrome installé ; tu installes Python ; par Google Drive ; ouverture au démarrage ; toutes les copies gardées | Rien à changer : l'installateur fait déjà ainsi |
| A — « ? » d'explication | Oui | Fait : dans 38 écrans, plus la page « Lexique » |
| B — Écran « Ma journée » | Oui | Fait — voir question 17 |
| C — Assistant de première mise en route | Oui | Fait : Plus → Mise en route |
| D — Tableau de bord du mois | Oui | Fait : sur l'accueil — voir question 24 |
| E — Recherche unique | Oui | Fait : en haut de chaque écran, avec « Demander à l'assistant » |
| F — Bouton clair / sombre | Oui | Fait : bouton « Clair » en bas de la barre |
| G — Texte des messages avec aperçu | Oui | Fait : Plus → Messages — voir question 25 |

## Traitées — tes réponses du 13/11/2026 et ce que j'en fais

| Sujet | Ta décision | État |
| --- | --- | --- |
| Architecture du logiciel | Validée | Rien à changer |
| Matériel | Surface Pro 10 5G (réf. EP2-14826) : c'est bien l'écran 13 pouces du document de départ | Interface réglée pour cet écran |
| Fichiers de l'autre projet (papier peint) | Chaque projet a son propre environnement | Fait pour les commandes. Il reste un fichier de réglages (`.claude/settings.local.json`) que le système ne m'a pas laissé modifier : à nettoyer par toi |
| Projet hors de Google Drive | Oui, mais tu es novice | À faire ensemble ; l'installateur pour la Surface est prêt — voir question 10 |
| Navigateur | Chrome partout | Fait : Chrome d'abord, pour l'écran comme pour les PDF |
| Déplacement (IK / IF) | Jamais sur un acte en attente ; une case « Facturer les IK/IF sur ce patient » | Fait — voir question 13 |
| Import de tableurs | Le logiciel doit fonctionner seul, sans tableur | Fait : l'import reste un outil facultatif |
| Trois règles des fiches (archivage d'un lieu, premier payeur, entité) | OK | Rien à changer |
| Annonce de visite en EHPAD à dotation globale | Ne demande ni carte Vitale ni payeur | Déjà en place |
| Ordonnance reçue et demande de bilan | À rattacher automatiquement | Fait |
| Ordonnance corrigée datée après le bilan | Acceptée : « je mets une date postérieure » | Fait : c'est le réglage par défaut ; le cas « en attente de la CPAM » disparaît |
| Ordonnance non conforme | L'acte ne part jamais vers l'Assurance Maladie | Déjà en place |
| Moyens de contact d'un médecin | Un ordre par médecin, modifiable ; par défaut e-mail, Apicrypt, MSSanté, courrier | Fait : l'ordre se règle sur la fiche du médecin et dans les paramètres |
| Compte rendu par e-mail | Suit l'ordre du médecin, sans avertissement supplémentaire | Fait |
| Avoirs | Jamais | Fait : remplacés par « Annuler la facture » — voir question 1 |
| Une facture par patient, payeur et jour | Oui | Déjà en place |
| Patient d'un site EHPAD + SMR sans rattachement | Forcer le choix par une fenêtre | Fait |
| Colonnes « part Sécu / part mutuelle » sur la facture d'établissement | Ne pas les mettre | Déjà en place |
| Virement d'une facture mensuelle | « Je ferai attention » | Rien à changer |
| Modèle de compte rendu | `templates/bilans/crbo.docx` | Fait : mise en page reprise. Le fichier porte les coordonnées réelles du cabinet : il reste sur ce poste et n'est jamais copié ailleurs — voir questions 14 et 15 |
| Carte Vitale sans ordonnance | On lit la carte, on facture plus tard | Déjà en place |
| Payeur sans e-mail | Chercher ses coordonnées, ou choisir le courrier exprès | Fait : l'écran force ce choix — voir question 6 ter |
| Après un décès | Vers le notaire | Fait — voir question 7 |
| Date de la mise en demeure | Le jour où tu appuies sur « Envoyer » | Fait |
| Délai entre deux relances | 10 jours, jamais le dimanche | Fait — voir question 8 |
| Petites sommes | On continue, gratuitement, sans fin ; e-mail par Gmail | Fait (envois encore simulés) — voir questions 6, 6 bis et 11 |
| Prescription | Sans fin, jusqu'à ce que tu arrêtes | Fait : bouton « Arrêter les relances » |
| Mot de passe | Pas de mot de passe pour l'instant | Fait : désactivé par défaut, réactivable d'un clic dans les paramètres |
