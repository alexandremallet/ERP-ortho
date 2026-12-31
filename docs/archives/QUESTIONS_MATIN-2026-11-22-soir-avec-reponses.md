# Questions du matin

**Comment répondre.** Écris ta réponse sous chaque question, sur une ligne qui commence par
`RÉPONSE :`. Un mot suffit souvent (« a », « b », « oui », « non »). Si une question n'est
pas claire, écris simplement `RÉPONSE : je ne comprends pas` et je la reformule.

**Ce que tu n'as pas besoin de faire.** Répondre à tout. Chaque question indique ce que
l'application fait « en attendant » : rien n'est bloqué par une question sans réponse.

Tes réponses du 13, du 14, du 15 et du 22/11 sont rangées en bas, dans « Traitées », avec ce que
j'en ai fait. Les fichiers d'origine avec tes réponses sont gardés dans `docs/archives/`.

---

## Questions en attente

Les trois premières débloquent quelque chose ; les autres sont des choix que j'ai faits pour
avancer et que tu peux changer d'un mot.

### 40 — Le modèle payant : un geste de ta part, puis un essai à quelques centimes

Tout est construit (réglage dans **Plus → Assistant**, dossier pour la clé, suivi du coût),
mais rien n'est allumé : le logiciel reste sur le modèle de la maison tant que tu n'as pas
choisi autre chose. Il manque une « bibliothèque » (un morceau de programme fourni par
Anthropic) que le système ne me laisse pas installer moi-même.

- **40.1 L'installer.** Dans la fenêtre où tu me parles, tape, le point d'exclamation compris :
  `! .venv/Scripts/python.exe -m pip install anthropic`
  (avec des barres obliques normales : celles de Windows, `\`, sont supprimées par ce terminal)
  Je ferai ensuite l'essai réel avec ta clé de test, sur une fausse ordonnance au nom de
  « PATIENT FICTIF » : quelques centimes au plus.
- **40.2 Où déposer la clé définitive.** Sur la Surface : dans le dossier
  `%LOCALAPPDATA%\OrthoGestion\secrets`, un fichier nommé `anthropic.key` qui ne contient que
  la clé. Ce dossier est sur la tablette seulement : il ne part ni dans Google Drive, ni dans
  la sauvegarde, ni dans le paquet d'installation. Le logiciel le crée tout seul avec un
  mode d'emploi de trois lignes quand tu choisis le modèle payant.
- **40.3 Lequel des trois réglages ?**
  **a.** Modèle de la maison seulement (aujourd'hui).
  **b.** Modèle payant pour tout : lecture en quelques secondes, à toute heure, même en visite.
  **c.** Maison d'abord, payant quand l'ordinateur de la maison ne répond pas.
  Avec b et c, ce que l'assistant lit (photos d'ordonnances, e-mails) part chez Anthropic.
  Ta phrase « Gemma peut être branché H24… mais effectivement pour la tablette » me fait
  pencher pour **c**. **En attendant : a.**
- **40.4 Les heures du modèle de la maison.** Tu écris qu'il peut être branché 24 h sur 24.
  **a.** Je laisse 18 h – 20 h (aujourd'hui). **b.** Je passe à « toute la journée ».
  (Cela se règle aussi dans **Plus → Assistant**.)

RÉPONSE (22/11 19h32) : 40.1 : Regarde dans G:\Drive partagés\Orthophonie\Patients tu vas truver des données réelle pour t'entrainer j'ai installé ce qu'il fallait, par contre fait bien attention de ne rien modifier ce sont des données de producitioN

Ok on reste d'abord sur la clé temporaire, trouve un moyen pour que je rentre la clé dans le logiciel puis qu'elle soit stockée chiffrée

Le modele local est présent sans cesse, mais l'utilisateur travail sur la tablette de 8H à 18H alors que de 18H a 20H le modele peut tourner à fond sans perturber personne, de 23H a 6H aussi si besoin

### 41 — La dictée et les messages vocaux : quel service ?

Tu veux la qualité de la dictée de l'application Claude. J'ai regardé comment elle marche :
Anthropic envoie le son à un prestataire de transcription qu'il ne nomme pas, et ce service
n'est ouvert qu'à ses propres applications. Un autre logiciel, même avec ta clé, n'y a pas
droit. Il faut donc un autre service.

**Ce qui est déjà en place, gratuit** : un micro sur chaque champ de texte. Il a deux
réglages (dans **Paramètres → Dictée à la voix**) :
- « Sur la tablette » (réglage actuel) : Chrome reconnaît la voix sans rien envoyer. Je n'ai
  pas pu vérifier que Chrome propose le français dans ce mode : c'est le premier essai à
  faire sur la Surface.
- « En ligne » : le son part au service de reconnaissance de Chrome, chez Google, et le texte
  s'écrit au fur et à mesure.

**Si cela ne suffit pas, un service payant.** D'après des comparatifs lus en ligne (prix à
vérifier sur le site de chacun avant de s'engager), la dictée en direct coûte entre 0,3 et
1,7 centime de dollar la minute, soit environ 1 dollar au plus pour une heure de dictée :
- **a.** Mistral « Voxtral » (société française) : environ 0,6 centime la minute.
- **b.** Deepgram ou AssemblyAI (sociétés américaines) : environ 0,3 à 0,5 centime la minute.
- **c.** OpenAI : environ 0,6 à 1,7 centime la minute.
- **d.** On reste sur le micro gratuit de Chrome.

Le même service transcrirait aussi les messages vocaux reçus par e-mail (ta question 27).
Avec a, b ou c, le son, avec les noms des patients, sort de la tablette.

**Ma recommandation :** essaie d'abord le micro gratuit sur la Surface, en mode « En ligne »
si le mode « Sur la tablette » ne connaît pas le français. Si la qualité ne te va pas, **a** :
il me faudra une clé Mistral, déposée dans le même dossier `secrets`. Je n'ai essayé aucun de
ces services et je n'ai pas vérifié que Voxtral en direct comprend le français.
**En attendant :** d, et les messages vocaux gardent la tâche « Écouter le message ».

RÉPONSE (22/11 19h36) : On commence par d

### 42 — Le notaire : ce qui « fait foi », et un choix

Tu demandes s'il existe un moyen peu cher d'« arrêter le compteur » quand un patient est
décédé. Ce que j'ai trouvé (articles d'avocats, pas un avis juridique ; à faire confirmer par
ta protection juridique ou par le notaire lui-même) :

- **Rien d'amiable n'arrête le compteur de façon sûre.** Ni un e-mail, ni une lettre
  recommandée, ni la déclaration de créance au notaire, d'après la plupart des sources lues
  (deux se contredisent sur la lettre au notaire). Ce qui l'arrête à coup sûr : une action
  en justice, ou une reconnaissance écrite de la dette par celui qui doit.
- **En revanche la lettre recommandée avec avis de réception prouve** que le notaire savait,
  à telle date, que la succession te devait telle somme. S'il clôt la succession en
  t'oubliant, c'est cette pièce que tu produis. Un e-mail simple prouve beaucoup moins.
- Elle coûte environ 8,32 € hors taxes par Pingen.

Aujourd'hui le logiciel envoie un e-mail seul, puis un courrier simple après 7 jours sans
réponse.

- **a.** Garde ainsi.
- **b.** Dès que le décès est noté : e-mail **et** lettre recommandée avec avis de réception
  le même jour, quand la somme due dépasse un seuil (je propose 30 €) ; en dessous, e-mail
  seul.
- **c.** Comme b, sans seuil.

**Ma recommandation : b.** **En attendant : a.** (Les deux précisions de la question 30
restent comme elles étaient : rythme 10, 20, 30, 40 jours ; les relances continuent après la
réponse du notaire.)

RÉPONSE (22/11 19h37) : a

### 43 — Le compte rendu sur une page (pour votre femme)

Ton modèle Google Doc, à ses propres tailles (texte en 10–11 points), fait **deux pages**.
« Une page » et « exactement le modèle » ne vont donc pas ensemble à la lettre. J'ai gardé
tous les blocs du modèle dans le même ordre et réduit : texte en 8,5 points (jusqu'à 7,5 si
le bilan est très rempli), cases du repas écrites à la suite au lieu d'une par ligne, défauts
du diagnostic sur deux colonnes. Regarde `sorties\retours-2211\crbo-typique.pdf` et
`crbo-tres-rempli.pdf`.

- **43.1** **a.** Cette version compacte convient. **b.** Le texte est trop petit : je préfère
  deux pages. **c.** Autre : dis-moi quoi changer.
- **43.2** Le diagnostic s'écrit « Dysphagie légère à modérée » ou « Presbyphagie modérée »,
  jamais les deux. Si elle coche un degré sans choisir le trouble, j'écris « Dysphagie… ».
  **a.** D'accord. **b.** Non : le logiciel doit exiger le choix du trouble.

**En attendant :** a et a.

RÉPONSE :

### 44 — La fiche-patient et ses dessins (pour votre femme)

La fiche n'imprime plus que les consignes retenues, une carte par consigne, regroupées par
moment du repas ; les interdits sont barrés. Regarde `sorties\retours-2211\fiche-10.pdf` et
`fiche-complete.pdf`. Les 38 dessins sont les miens, faute des siens
(`fiche-pictogrammes.pdf` les montre tous). Si elle dépose sa propre image pour une
consigne, elle remplace la mienne sans que j'intervienne.

- **a.** La page convient. **b.** Voici ce qui ne va pas : …

Les dessins que je trouve les moins réussis : tête fléchie, protocole de Frazier, tour
d'assiette, en autonomie, un médicament à la fois, aliments friables.

RÉPONSE :

### 45 — Le déplacement d'une visite à un seul patient

Sur l'acte, la case « Facturer le déplacement » choisit **quel patient** porte le
déplacement de la visite. Quand la visite n'a qu'un patient, la décocher ne change rien :
la règle actuelle facture toujours un déplacement par visite (l'écran le dit maintenant).

- **a.** Garde ainsi. **b.** Je veux pouvoir ne facturer aucun déplacement pour une visite.

**En attendant :** a.

RÉPONSE :

### 46 — Six petits choix à confirmer (un mot suffit : « ok », ou le numéro à changer)

1. **Micro : « sur la tablette » par défaut.** Le mode « en ligne » (son envoyé chez Google)
   est éteint tant que tu ne l'allumes pas.
2. **Fenêtre du « + » : un seul champ « Téléphone ».** Un numéro en 06 ou 07 va dans le
   portable de la fiche, un autre dans le fixe.
3. **Second numéro d'un EHPAD** : ajouté seulement après un message vocal, pas pour un numéro
   lu dans un e-mail. Et si la fiche n'a encore aucun numéro, rien n'y est recopié (c'était
   ta réponse « a »).
4. **Date du bilan** : une date après aujourd'hui est refusée sur le compte rendu.
5. **Établissement qui paie lui-même** : en plus de l'ALD et du prescripteur, je ne signale
   plus en gris « ordonnance absente ». Le médecin traitant, lui, reste signalé : c'est lui
   qui reçoit le compte rendu.
6. **Visite à domicile d'un couple** : la mention « à domicile » est demandée aux deux
   médecins ; dès qu'une ordonnance revient avec la mention, l'autre n'est plus attendue.

RÉPONSE (22/11 19h42) : 1.OUI
2. OUi mais il peut y avoir plusieurs numero de fixe par exemple
3. si tu peux en ajouter
4. non on n'empeche rien
5. Laisse ce point ouvert
6. il faut que les 2 ordo aient la mention

### 39 — L'assistant (reformulée)

« L'assistant », c'est bien l'IA : le modèle (Gemma à la maison, ou le modèle payant) qui lit
les ordonnances scannées et les e-mails. Ta règle est tenue partout : il pré-remplit ou
propose, et **rien n'est créé, envoyé ni facturé sans que tu valides**. Le modèle peut
changer : c'est un réglage.

- **39.1** Ses heures se règlent à l'heure pleine (18 h, 20 h). **a.** D'accord.
  **b.** À la demi-heure.
- **39.2** Les boutons pour lui demander quelque chose soi-même (coller un e-mail,
  photographier l'agenda, reformuler un message) sont cachés, comme tu l'as voulu. Tant que
  Gmail n'est pas branché, « coller un e-mail » est le seul moyen de lui faire lire un vrai
  e-mail. **a.** Laisse-les cachés. **b.** Montre-les en attendant Gmail.
- **39.3** Au relevé bancaire, un virement que le logiciel ne reconnaît pas pourrait partir
  tout seul chez l'IA, qui **proposerait** la facture correspondante ; tu validerais comme
  d'habitude. **a.** Oui. **b.** Non.

**En attendant :** a, a, b.

RÉPONSE (22/11 19h43) : Montre les voir
oui tant que tu propose
Ecrit moi un brief pour que je fasse rechercher par une IA spécialisée le meilleur modele pour toutes les features que je t'ai demandé en rapport avec elle

### 31 — ALD choisie à la main sur une ordonnance

Quand ni l'ordonnance ni la fiche du patient ne disent rien, le logiciel te demande :
« ALD », « Hors ALD » ou « Inconnu ».

**Exemple.** Tu touches « ALD » pour l'ordonnance de Mme EXEMPLE. Sa fiche, elle, dit
toujours « ALD : inconnue » : le courrier au médecin lui pose donc quand même la question.

- **a.** Garde ainsi : l'ordonnance et la fiche du patient sont deux choses différentes.
- **b.** Quand je choisis « ALD » ou « Hors ALD », écris-le aussi sur la fiche du patient :
  plus de question au médecin.

**En attendant :** a.

RÉPONSE :

### 38 — Le jour de la visite (pour votre femme)

Le jour J, l'accueil affiche « Aujourd'hui : EHPAD X, 3 bilans ». Dans « Ma journée », chaque
bilan a sa carte ; il n'y a plus de bouton « Bilan fait » : le bilan est fait quand il est
rempli.

- **38.1** Quand on ajoute un bilan, on choisit son type (déglutition…). Faut-il choisir
  aussi « premier bilan » ou « renouvellement » ? **a.** Non : « premier bilan » d'office,
  on corrige sur l'acte si besoin (aujourd'hui). **b.** Oui, à chaque fois.
- **38.2** Elle scanne l'ordonnance d'un « bilan vide » sur place, et l'assistant reconnaît
  le patient le soir. Le bilan est alors noté « fait » à la date de la visite ; si le
  patient était absent, on l'annule d'un toucher. **a.** D'accord. **b.** Non : rien n'est
  noté « fait » tant qu'elle n'a pas ouvert le bilan elle-même.
- **38.3** La carte Vitale se note avant le bilan. L'attestation de droits (le papier, quand
  il n'y a pas la carte) ne se note qu'une fois le bilan commencé. **a.** D'accord.
  **b.** Je veux la noter avant, elle aussi.

**En attendant :** a partout.

RÉPONSE :

---

## À essayer sur la Surface (ce poste ne peut pas le vérifier)

Après la mise à jour (double-clic sur **Mettre-a-jour.cmd** du nouveau paquet) :

1. **Fenêtre** : elle s'ouvre agrandie, et la barre des tâches de Windows reste visible.
2. **Icône « Relancer Gestion orthophonique »** : elle est sur le bureau ; un double-clic
   ferme et rouvre le logiciel en quelques secondes.
3. **Photo d'ordonnance** : le message doit dire « Caméra utilisée : … Rear » (celle du dos).
   Si ce n'est pas le cas, note-moi les noms affichés par « Changer de caméra ».
4. **PDF** : refais le geste qui avait tout obscurci (choisir un PDF, puis enregistrer). Je
   n'ai pas réussi à reproduire le blocage par « Choisir un fichier » ; j'ai trouvé et
   corrigé deux façons d'arriver sur un écran gris sans sortie (un PDF lâché à côté de la
   zone, et « Ouvrir en grand »). Si l'écran s'obscurcit encore : ne ferme pas tout de
   suite, prends-le en photo avec ton téléphone.
5. **Micro** : touche-le dans un champ du bilan et dis-moi ce que Chrome répond.

---

## En suspens, à ta demande

### 11 — Gmail (tu as répondu « plus tard » le 22/11)

Aucun e-mail réel n'est lu ni envoyé tant que ce réglage n'est pas fait ensemble.

### 12 — En attente de ta part

- **Les images de la fiche-patient** : la fiche utilise maintenant mes dessins. Ceux de ta
  femme, si elle en a, les remplaceront un par un (voir question 44).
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
- **« Inconnu » pour l'ALD d'une ordonnance** est enregistré comme « Hors ALD » sur
  l'ordonnance ; la fiche du patient reste « inconnue », donc la question part au médecin.
- **Courrier au notaire après 7 jours** : c'est une nouvelle lettre, datée du jour, avec les
  sommes encore dues ce jour-là.
- **Boîte mail** : 15 Mo par pièce jointe au plus ; à la première relève, les 7 derniers
  jours ; un message sans nombre de bilans donne une seule demande.
- **Signature** : image PNG ou JPEG, 2 Mo au plus.
- **Demi-journée d'une visite** : si on choisit deux fois, le dernier choix l'emporte.
- **Heures de l'assistant** : à l'heure pleine.

---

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
