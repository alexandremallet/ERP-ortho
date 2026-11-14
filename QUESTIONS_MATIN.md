# Questions du matin

**Comment répondre.** Écris ta réponse sous chaque question, sur une ligne qui commence par
`RÉPONSE :`. Un mot suffit souvent (« a », « b », « oui », « non »). Si une question n'est
pas claire, écris simplement `RÉPONSE : je ne comprends pas` et je la reformule.

**Ce que tu n'as pas besoin de faire.** Répondre à tout. Chaque question indique ce que
l'application fait « en attendant » : rien n'est bloqué par une question sans réponse.

Tes réponses du 13/11/2026 sont rangées en bas, dans « Traitées », avec ce que j'en ai fait.
Le fichier d'origine avec tes réponses est gardé dans `docs/archives/`.

---

## Questions en attente

### 1 — Une facture est fausse : que fait-on ?

Tu as répondu « jamais d'avoir ». D'accord. Mais il arrive qu'une facture déjà envoyée soit
fausse, et il faut bien une façon de la corriger.

*Un « avoir », c'est un document qui annule une facture. Tu n'en veux pas : je l'ai retiré.*

**Exemple.** Facture n° 2026-0012 de 88,37 € envoyée à la fille de Mme Martin. Deux jours
plus tard on s'aperçoit que le payeur est en fait son fils.

- **a.** On marque la facture « annulée » (elle garde son numéro, qui ne resservira jamais),
  puis on en refait une nouvelle, n° 2026-0013, pour le fils. Aucun document d'annulation
  n'est envoyé.
- **b.** On modifie directement la facture n° 2026-0012. Plus simple, mais la facture
  envoyée à la fille et celle gardée dans le logiciel ne seraient plus les mêmes.

**Ma recommandation : a.** C'est ce que je mets en place en attendant.

Réponse  : (a)

### 2 — Peut-on corriger un acte une fois qu'il est facturé ?

Tu m'as demandé plus de précision : la voici.

Un « acte », c'est une ligne de travail de l'orthophoniste : « bilan de Mme Martin le
2 mars ». Quand la facture de cet acte est partie, le montant est figé sur la facture.

**Exemple.** Le bilan de Mme Martin est facturé 35,35 €. Ensuite quelqu'un coche « carte
Vitale absente » sur l'acte : le bon montant deviendrait 88,37 €.

- **a.** L'application refuse la modification et dit : « acte déjà facturé : annulez
  d'abord la facture ». On annule la facture, on corrige l'acte, on refait la facture.
- **b.** L'application accepte la modification sans toucher à la facture. Risque : l'acte
  affiche 88,37 € et la facture envoyée 35,35 €, sans que personne ne le remarque.

**Ma recommandation : a.** C'est en place en attendant.

### 3 — Votre femme travaille-t-elle parfois sans ordonnance du médecin ?

Tu m'as demandé ce qu'est un « acte en accès direct ».

Normalement, pour que l'Assurance Maladie rembourse un bilan, il faut une ordonnance du
médecin. Depuis 2023, un orthophoniste peut, dans certains EHPAD avec lesquels il a signé
une convention, faire un bilan **sans ordonnance** : c'est « l'accès direct ». En échange
il doit envoyer son compte rendu au médecin traitant.

- **a.** Non, elle demande toujours une ordonnance. → Je cache cette option partout : un
  écran en moins à comprendre.
- **b.** Oui, cela arrive. → Je garde l'option, et il me faudra savoir dans quels
  établissements.
- **c.** Je ne sais pas, je lui demande.

**En attendant :** l'option existe mais n'est jamais choisie d'office.

Non pas d'acces direct

### 4 — Le courrier au médecin, pour un patient qui vit chez lui

Il y a eu un malentendu : je ne parlais pas de la facture.

Quand une ordonnance est incomplète (pas de signature, mauvais intitulé…), l'application
prépare un courrier **au médecin** pour lui demander de la corriger. Pour un patient en
EHPAD, ce courrier commence par : « À la demande de la Résidence Les Tilleuls, j'ai réalisé
les bilans ci-dessous… ».

Pour un patient **à domicile**, il n'y a pas d'établissement. Que faut-il écrire ?

- **a.** « J'ai réalisé à domicile les bilans orthophoniques ci-dessous… »
- **b.** « J'ai réalisé les bilans orthophoniques ci-dessous… » (sans « à domicile »)
- **c.** « À la demande de l'entourage de mes patients, j'ai réalisé les bilans… »
- **d.** Autre formule : écris-la.

**En attendant :** a. La phrase se modifie toi-même dans l'écran **Ordonnances →
Paramètres**.

Réponse : il faut changer, "je ne suis pas en mesure de réaliser"

### 5 — Faut-il récupérer les anciennes factures du tableur ?

Tu m'as demandé ce qu'est une « facture reprise ».

Le document de départ du projet décrit un tableur « Comptes Factures Cab Ortho », avec une
ligne par facture et une couleur par ligne (rouge = à relancer, orange = relance faite,
vert = payée). J'ai écrit un outil qui lit ce tableur et recrée dans l'application les
factures **pas encore payées**, pour pouvoir continuer à les relancer : ce sont les
« factures reprises ».

Tu as écrit que tout part de zéro, sans tableur.

- **a.** On part de zéro. Les anciennes factures impayées restent suivies dans le tableur
  jusqu'à leur paiement. → Je cache cet outil.
- **b.** On récupère les factures impayées du tableur, une seule fois, au démarrage. → Il
  faudra m'en donner une copie avec des noms inventés pour vérifier que je le lis bien.

**En attendant :** l'outil existe mais rien ne l'utilise.

On part de zero pour l'instant mais garde ca sous le coude car je le ferais a la fin

### 6 — Tous les combien de jours relancer quelqu'un qui ne paie pas ?

Tu as décidé : on relance indéfiniment, par des moyens gratuits, jusqu'à ce que tu décides
d'arrêter. Il me manque le rythme.

**Exemple.** M. Durand doit 35,35 €. Il a reçu la facture, puis les relances prévues à 30,
45 et 60 jours. Il ne paie toujours pas.

- **a.** Un e-mail de rappel tous les 30 jours.
- **b.** Tous les 15 jours.
- **c.** Tous les 60 jours.

**Ma recommandation : a.** C'est ce que je mets en place en attendant. Tu pourras arrêter
les rappels d'une facture d'un clic (« Arrêter les relances »).

Réponse : a

### 6 bis — En dessous de quel montant parle-t-on d'une « petite somme » ?

Tu as décidé que les petites sommes se relancent seulement par des moyens gratuits (e-mail,
appel), jamais par courrier payant. Il me faut la limite.

Pour repère : une lettre recommandée avec avis de réception coûte environ 10 € TTC, un
courrier simple environ 1,50 €.

**Exemple.** Si la limite est de 25 € : une facture de 20,80 € impayée ne recevra jamais de
courrier ni de recommandé, seulement des e-mails. Une facture de 88,37 € suivra tout le
parcours, recommandé compris.

- **a.** 25 €
- **b.** 50 €
- **c.** Un autre montant : écris-le.
- **d.** Aucune limite : jamais de courrier payant, quel que soit le montant.

**En attendant :** 25 €.

Réponse : 20€

### 6 ter — Petite somme, et la personne n'a pas d'e-mail : fait-on quand même un courrier ?

Les deux règles que tu as fixées se croisent ici : « petite somme = jamais de courrier
payant » et « sans e-mail, on peut exceptionnellement envoyer un courrier ».

**Exemple.** Mme Petit doit 20 €. On ne connaît ni son e-mail ni son portable, seulement
son adresse postale.

- **a.** Non, jamais de courrier pour une petite somme. Il reste l'appel téléphonique, ou
  demander son e-mail à l'établissement.
- **b.** Oui, si je coche exprès la case « Envoyer exceptionnellement par courrier
  (payant) ».

**En attendant :** a. Sous la limite, la case « courrier » ne fait rien ; l'écran propose
de saisir un e-mail ou un numéro de portable.

Réponse : il faut mettre dans les taches du user " trouver le tel ou le mail de madame XXX"
Puis ensuite faire le (b)

### 7 — Après un décès : que doit recevoir le notaire ?

Tu as décidé : après le décès d'un patient, les relances partent vers le notaire.

**Ce que je mets en place en attendant.** Quand une date de décès est saisie sur la fiche
d'un patient, les relances de ses factures s'arrêtent, et une tâche apparaît : « renseigner
le notaire chargé de la succession ». Une fois le notaire saisi (nom, adresse ou e-mail), les
relances reprennent, adressées à lui.

Deux précisions me manquent :

- **7.1** Le premier message au notaire est-il le même qu'une relance ordinaire, ou une
  lettre particulière (« déclaration de créance à la succession ») ? Si tu as un modèle,
  dis-moi où il est.
  Réponse : oui c'est une déclaration de créance à la successsion 
  
- **7.2** Au notaire, on écrit par e-mail, ou par courrier postal ? (Le courrier postal est
  payant.)
  Les 2
  
- **7.3** Si le notaire ne répond pas, lui envoie-t-on aussi la lettre recommandée (la
  « mise en demeure », la dernière relance avant le tribunal), ou seulement des rappels ?
  Meme regle que pour les patient

**En attendant :** le notaire reçoit un message sobre (« Maître, … », avec la facture, le
reste à payer et les moyens de paiement), par e-mail. Sans e-mail connu, rien ne part : le
logiciel demande de saisir son e-mail, ou de cocher exprès le courrier payant. Le texte du
message se modifie dans l'onglet **Réglages relances** (écran « Revue »).

Meme regle que précédament

### 8 — « Pas d'envoi le dimanche » : pour tout, ou seulement les relances ?

Tu as écrit « pas d'envoi le dimanche » en répondant sur les relances.

- **a.** Seulement les relances de factures impayées.
- **b.** Tout ce qui part vers une famille ou un établissement (factures, relances).
- **c.** Absolument tout, y compris les courriers aux médecins et les comptes rendus.

**Ma recommandation : b.** En attendant j'applique **a**.

Réponse : b

### 9 — Veux-tu que j'écrive tes décisions dans le document du projet ?

Le projet a un document de référence en ligne (le « brief »), que tu as rédigé avec Claude.
Jusqu'ici je n'y touche jamais : j'en garde seulement une copie.

Tes réponses d'hier changent plusieurs règles de ce document (plus d'avoir, relances sans
fin, ordre des moyens de contact par médecin, pas de mot de passe…). Tu as écrit :
« Actualise le brief sans souci ». Je veux être sûr d'avoir compris avant de modifier ton
document.

- **a.** Oui, ajoute à la fin du document une section « Décisions du 13/11/2026 ». Le reste
  du texte ne change pas.
- **b.** Oui, et réécris les passages concernés pour que tout le document soit à jour.
- **c.** Non, laisse le document tel quel.

**En attendant :** tes décisions sont consignées dans `docs/DECISIONS.md`, que je suis à
chaque session. Rien n'est perdu.

Réponse : a

### 10 — Installer le logiciel sur la Surface : c'est prêt, voici ce qu'il me faut

L'installateur est fait et essayé (dans un dossier d'essai de ce poste, pas encore sur la
vraie Surface). Le mode d'emploi pas à pas est dans `docs/INSTALLATION.md`. En résumé :

1. Ici, je fabrique un dossier « paquet » qui contient tout le logiciel.
2. Tu l'apportes sur la Surface (Google Drive ou clé USB).
3. Sur la Surface, tu double-cliques sur `Installer.cmd`. Il vérifie l'ordinateur, installe
   le logiciel, crée l'icône « Gestion orthophonique » sur le bureau. Environ deux minutes.
4. Plus tard, pour une nouvelle version : même chose avec `Mettre-a-jour.cmd`. Il fait
   d'abord une copie de sécurité de tes données, et remet l'ancienne version tout seul si
   quelque chose se passe mal.

Rien de tout cela ne touche à tes données, et rien ne demande les droits « administrateur ».

Questions :

- **10.1** La Surface a-t-elle **Google Chrome** ? (oui / non / je ne sais pas). S'il
  manque, l'installateur s'arrête et explique comment l'installer.
  Réponse : oui
- **10.2** La Surface a-t-elle **Python** ? *(Python est le langage dans lequel le logiciel
  est écrit ; il doit être installé une fois, c'est gratuit.)* Probablement non.
  **a.** Je l'installe moi-même en suivant le mode d'emploi (cinq minutes, sur le site
  python.org). **b.** On le fait ensemble.
  Réponse : a
  
- **10.3** Comment apporter le logiciel sur la Surface ? **a.** par Google Drive (s'il est
  installé sur la Surface), **b.** par une clé USB, **c.** je ne sais pas, propose.
  Réponse : a
- **10.4** Le logiciel doit-il s'ouvrir tout seul à chaque démarrage de la Surface ?
Réponse : a
  **a.** Oui (c'est ce qui est prévu). **b.** Non, seulement quand je clique sur l'icône.
- **10.5** Avant chaque mise à jour, une copie de sécurité de la base est gardée sur la
  Surface. **a.** Je les garde toutes (c'est ce qui est en place ; chacune pèse peu).
  **b.** Seulement les cinq dernières.
  Réponse a

**Mes recommandations :** 10.3 **a**, 10.4 **a**, 10.5 **b**.

**Pour déplacer le projet hors de Google Drive** sur ce poste-ci (il y est lent), je
préfère toujours le faire avec toi, à un moment où rien d'autre ne tourne.

### 11 — Envoyer de vrais e-mails avec Gmail : une manipulation à faire par toi

Tu veux que les e-mails partent par Gmail. C'est prêt de mon côté, mais Gmail exige un
réglage que toi seul peux faire, car il touche à ton compte.

1. Sur le compte Gmail du cabinet : activer la « validation en deux étapes ».
2. Créer un « mot de passe d'application » (Gmail en fabrique un de 16 lettres, réservé au
   logiciel).
3. Dans le logiciel, écran **Plus → Messagerie** : saisir l'adresse Gmail et ce mot de
   passe, puis cliquer « Tester la connexion ».

Je ne verrai jamais ce mot de passe : il est rangé dans le coffre de Windows, pas dans le
logiciel. Dis-moi quand tu veux le faire, je te guide pas à pas.

**Et sur la Surface ?** Par sécurité, le logiciel installé démarre lui aussi en mode
« simulé » : il prépare les e-mails, les montre, mais rien ne part. Pour autoriser les vrais
envois, il faudra un geste volontaire de ta part (je le prépare selon ta réponse).

- **11.1** Quand veux-tu autoriser les vrais e-mails sur la Surface ?
  **a.** Dès l'installation. **b.** Après un essai fait ensemble (un e-mail envoyé à
  toi-même). **c.** Plus tard, je te le dirai.

**Ma recommandation : b.**

**En attendant :** tous les envois sont simulés, ici comme sur la Surface. Rien ne part.

Laisse cette question en suspens

### 12 — En attente de ta part (tu m'as demandé de garder ces points ouverts)

- **Les images de la fiche-patient** (les pictogrammes que l'orthophoniste entoure : paille,
  verre, textures…). En attendant, des vignettes provisoires.
- **Les libellés des trois textures** et de l'échelle de gravité des troubles de la
  déglutition. En attendant : « normale / hachée / mixée » et « légère / modérée / sévère ».
- **Le formulaire de feuille de soins** (le PDF que l'on remplit après un paiement).

Laisse cette question en suspens

### 13 — Le déplacement, quand aucune ordonnance ne dit « à domicile »

Un peu de contexte. À chaque visite, l'orthophoniste peut facturer **un seul** déplacement
(un forfait de 2,50 € plus les kilomètres), rattaché à **un seul** patient de la visite.
L'Assurance Maladie ne le paie en principe que si l'ordonnance de ce patient porte la
mention « à domicile ».

**Exemple.** Trois bilans le même jour à la Résidence Les Tilleuls (30 km aller-retour,
soit 12,38 € de déplacement). Les trois ordonnances sont bonnes, mais aucune ne dit
« à domicile ».

- **a.** On demande la mention au médecin d'un des trois patients. En attendant sa réponse,
  ce patient-là n'est pas facturé, et le déplacement est compté tout de suite sur un des
  deux autres. *(C'est ce que fait le logiciel aujourd'hui.)* Risque : l'Assurance Maladie
  peut refuser les 12,38 €, puisque l'ordonnance utilisée n'a pas la mention.
- **b.** On demande la mention, et le déplacement **attend** la réponse du médecin. Les
  trois bilans, eux, sont facturés tout de suite.
- **c.** On ne demande jamais cette mention : le déplacement est facturé tel quel, et aucun
  patient n'attend à cause d'elle.

**Ma recommandation : b**, si votre femme constate que la caisse regarde cette mention ;
**c** si en pratique elle ne la demande jamais. C'est elle qui le sait.

**En attendant :** a.

Laisse cette question en suspens

### 14 — La signature sur le compte rendu de bilan

Le modèle Word que tu m'as donné porte une signature manuscrite (une image). Je ne l'ai pas
copiée : c'est une donnée personnelle, elle ne doit pas se retrouver dans le code.

- **a.** Je veux pouvoir déposer l'image de la signature dans les paramètres du logiciel
  (elle reste sur la Surface) : elle s'imprimera sur chaque compte rendu.
- **b.** Non : le compte rendu est imprimé et signé à la main.
- **c.** Le nom tapé suffit, sans signature.

**En attendant :** c, avec un espace laissé au-dessus du nom pour signer à la main.

Laisse cette question en suspens

### 15 — Deux détails du compte rendu de bilan (pour votre femme)

Le compte rendu reprend maintenant la mise en page du modèle Word (voir
`sorties/crbo-fidele-au-modele.pdf`, entièrement fictif). Deux points à trancher :

- **15.1** Dans le diagnostic, le modèle contient la phrase « Défaut de motricité
  bucco-faciale impactant… », qui s'arrête là. **a.** On la laisse ainsi et on précise au
  cas par cas (une case de précision existe). **b.** On la complète : avec quels mots ?
- **15.2** Au repas, une difficulté cochée seulement pour les liquides s'imprime ainsi :
  « Toux : directe / secondaire (liquides) ». **a.** C'est clair. **b.** Je préfère deux
  listes séparées, une pour les solides et une pour les liquides.

**En attendant :** a et a.

---

## Mes propositions d'amélioration

Tu m'as invité à en faire. Réponds « oui », « non » ou « plus tard » sous chacune.

### A — Des petits « ? » qui expliquent les mots du métier

À côté de chaque terme technique (ALD, ticket modérateur, circuit, IK…), un « ? » que l'on
touche et qui affiche une explication en une phrase, avec un exemple. Utile pour toi, et
pour quiconque reprendrait la gestion.

oui

### B — Un écran « Ma journée » pour les visites

Aujourd'hui il faut passer par plusieurs écrans. Je propose un écran unique pour la journée
de visite : la liste des patients à voir, et pour chacun trois gros boutons — « carte Vitale
lue », « ordonnance photographiée », « bilan fait ». Pensé pour être utilisé debout, au doigt.

oui

### C — Un assistant de première mise en route

Au premier lancement, cinq écrans qui se suivent : coordonnées du cabinet, IBAN, tarifs,
sauvegarde, messagerie. Aujourd'hui ces réglages sont dispersés.

oui

### D — Un tableau de bord avec les chiffres du mois

Montant facturé, montant encaissé, montant en attente par ancienneté (moins de 30 jours,
30 à 60, plus de 60), et la liste des cinq plus gros impayés.

oui

### E — Une recherche unique, toujours visible

Une seule case en haut : on tape un nom de patient, un numéro de facture ou un nom de
médecin, et on arrive directement sur la bonne fiche.

oui

### F — Un bouton clair / sombre

L'interface est maintenant sombre, comme tu l'as demandé. Un bouton permettrait de repasser
en clair en plein soleil ou pour imprimer.

oui

### G — Modifier le texte des messages avec un aperçu en direct

Pour chaque message (envoi de facture, relance, courrier au médecin) : le texte à gauche,
l'aperçu à droite avec un patient d'exemple.

oui

---

## Décisions provisoires encore en vigueur

Ce sont des choix que j'ai faits pour avancer. Ils sont faciles à changer : dis-le-moi.

- **Rien ne bascule tout seul vers la famille.** Quand un médecin ne répond pas, le logiciel
  *propose* de facturer la famille en totalité ; c'est toi qui valides.
- **Deux indemnités de déplacement possibles en même temps** (cas rare) : le logiciel en
  retient une seule ; les deux valent 4 €.
  
  Réponse : Je ne comprend pas ?
- **Déplacement quand une partie est remboursée** : 60 % à l'Assurance Maladie, 40 % à la
  famille, comme pour les actes.
- **Les tarifs** viennent de l'affiche 2026 de la fédération des orthophonistes ; ils sont à
  relire une fois avant le premier vrai usage (un écran le rappelle).
- **Sauvegarde** : phrase secrète d'au moins 12 caractères ; aucune ancienne sauvegarde
  n'est effacée.
  Tout en clair, la surface est chiffrée donc pas de souci
  
- **Un acte saisi sans visite** est rattaché au lieu de vie du patient.

---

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
