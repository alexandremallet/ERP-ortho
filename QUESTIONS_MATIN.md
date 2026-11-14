# Questions du matin

**Comment répondre.** Écris ta réponse sous chaque question, sur une ligne qui commence par
`RÉPONSE :`. Un mot suffit souvent (« a », « b », « oui », « non »). Si une question n'est
pas claire, écris simplement `RÉPONSE : je ne comprends pas` et je la reformule.

**Ce que tu n'as pas besoin de faire.** Répondre à tout. Chaque question indique ce que
l'application fait « en attendant » : rien n'est bloqué par une question sans réponse.

Tes réponses du 13/11 et du 14/11 sont rangées en bas, dans « Traitées », avec ce que j'en
ai fait. Les fichiers d'origine avec tes réponses sont gardés dans `docs/archives/`.

---

## Questions en attente

### 4 — Je n'ai pas compris ta réponse sur le courrier au médecin

Ta réponse : « il faut changer, "je ne suis pas en mesure de réaliser" ». Je ne suis pas sûr
de ce qu'il faut changer, alors je préfère te montrer plutôt que deviner.

Le logiciel écrit deux sortes de courriers au médecin quand une ordonnance n'est pas bonne :

- **Le bilan est déjà fait.** Le courrier dit aujourd'hui : « J'ai réalisé à domicile les
  bilans orthophoniques ci-dessous. Pour qu'ils puissent être pris en charge, pourriez-vous
  établir une ordonnance de régularisation… »
- **Le bilan n'est pas encore fait** (l'ordonnance est arrivée avant la visite et elle est
  incomplète). Le courrier demande alors une nouvelle ordonnance avant la visite.

Laquelle de ces lectures est la bonne ?

- **a.** Dans le second cas (bilan pas encore fait), écrire : « Je ne suis pas en mesure de
  réaliser le bilan tant que l'ordonnance n'est pas conforme. »
- **b.** Dans les deux cas, je veux une autre phrase : écris-la en entier.
- **c.** Laisse comme c'est.

**En attendant :** rien ne change. Les phrases se modifient dans l'écran
**Ordonnances → Paramètres**.

### 16 — Sauvegarde « tout en clair » : une précision avant de le faire

Tu as écrit : « Tout en clair, la Surface est chiffrée donc pas de souci ». Je veux être sûr
qu'on parle de la même chose.

- **Les données du logiciel sur la Surface** sont protégées par le chiffrement de la
  Surface. Là, tu as raison, il n'y a rien à ajouter.
- **La sauvegarde**, elle, part sur un support **externe** (une clé USB, un disque) : c'est
  son but, pour survivre à une panne ou à un vol de la Surface. Ce support-là n'est pas
  protégé par le chiffrement de la Surface. Aujourd'hui le logiciel chiffre donc le fichier
  de sauvegarde avec une « phrase secrète ».

**Exemple.** La clé USB de sauvegarde reste dans un sac, le sac est perdu. Sauvegarde
chiffrée : la personne qui trouve la clé ne peut rien lire. Sauvegarde en clair : elle peut
lire tous les dossiers des patients.

- **a.** Garder la sauvegarde chiffrée (une phrase secrète à retenir).
- **b.** Sauvegarde en clair, en connaissance de cause. → Je le fais, avec un interrupteur
  dans l'écran « Sauvegarde ».
- **c.** Chiffrée, mais sans phrase à retenir au quotidien : le logiciel garde la clé dans
  le coffre de Windows de la Surface. Elle est notée une fois sur papier à l'installation,
  pour le jour où la Surface serait perdue.

**Ma recommandation : c.** **En attendant :** a (rien ne change).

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

## En suspens, à ta demande

Tu m'as demandé de laisser ces quatre questions de côté. Elles restent ici pour mémoire ;
rien ne change en attendant.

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


### 12 — En attente de ta part (tu m'as demandé de garder ces points ouverts)

- **Les images de la fiche-patient** (les pictogrammes que l'orthophoniste entoure : paille,
  verre, textures…). En attendant, des vignettes provisoires.
- **Les libellés des trois textures** et de l'échelle de gravité des troubles de la
  déglutition. En attendant : « normale / hachée / mixée » et « légère / modérée / sévère ».
- **Le formulaire de feuille de soins** (le PDF que l'on remplit après un paiement).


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


### 14 — La signature sur le compte rendu de bilan

Le modèle Word que tu m'as donné porte une signature manuscrite (une image). Je ne l'ai pas
copiée : c'est une donnée personnelle, elle ne doit pas se retrouver dans le code.

- **a.** Je veux pouvoir déposer l'image de la signature dans les paramètres du logiciel
  (elle reste sur la Surface) : elle s'imprimera sur chaque compte rendu.
- **b.** Non : le compte rendu est imprimé et signé à la main.
- **c.** Le nom tapé suffit, sans signature.

**En attendant :** c, avec un espace laissé au-dessus du nom pour signer à la main.


---

## Décisions provisoires encore en vigueur

Ce sont des choix que j'ai faits pour avancer. Ils sont faciles à changer : dis-le-moi.

- **Rien ne bascule tout seul vers la famille.** Quand un médecin ne répond pas, le logiciel
  *propose* de facturer la famille en totalité ; c'est toi qui valides.
- **Deux indemnités de déplacement en même temps** (tu m'as dit ne pas comprendre : voici).
  Pour chaque visite, l'orthophoniste touche un petit forfait de déplacement. Il en existe
  trois sortes : le forfait ordinaire (2,50 €), et deux forfaits spéciaux de 4 € — l'un pour
  certains bilans, l'autre dans les 35 jours après une hospitalisation. Il arrive, rarement,
  qu'un patient remplisse les deux conditions spéciales à la fois. On ne peut en facturer
  qu'un : le logiciel en choisit un. Comme les deux valent 4 €, le montant est le même. Il
  n'y a rien à décider.
- **Déplacement quand une partie est remboursée** : 60 % à l'Assurance Maladie, 40 % à la
  famille, comme pour les actes.
- **Les tarifs** viennent de l'affiche 2026 de la fédération des orthophonistes ; ils sont à
  relire une fois avant le premier vrai usage (un écran le rappelle).
- **Sauvegarde** : chiffrée par une phrase secrète d'au moins 12 caractères (voir la
  question 16) ; aucune ancienne sauvegarde n'est effacée.
- **Un acte saisi sans visite** est rattaché au lieu de vie du patient.

---

## Traitées — tes réponses du 14/11/2026 et ce que j'en fais

| Sujet | Ta décision | État |
| --- | --- | --- |
| De l'IA partout | Modèle Gemma 4 de la maison ; ton travail doit être surtout de la vérification | En cours — voir `NUIT_JOURNAL.md` |
| Sauvegarde avant cette phase | Demandée | Fait : repère git `avant-ia-2026-11-14` et copie dans `C:\Temp\ortho-sauvegardes\` |
| Facture fausse (question 1) | a : on l'annule et on la refait | Déjà en place |
| Acte déjà facturé (question 2) | Pas de réponse | Reste comme recommandé : il faut d'abord annuler la facture |
| Accès direct (question 3) | « Non, pas d'accès direct » | En cours : l'option disparaît des écrans |
| Anciennes factures du tableur (question 5) | On part de zéro ; à refaire à la fin | L'outil est gardé, rien ne l'utilise |
| Rythme des rappels (question 6) | a : tous les 30 jours | Déjà en place |
| Petite somme (question 6 bis) | 20 € | En cours |
| Petite somme sans e-mail (question 6 ter) | Une tâche « trouver le tél ou le mail de Mme X », puis courrier coché exprès | En cours |
| Notaire (question 7) | Déclaration de créance à la succession, par e-mail et par courrier ; ensuite mêmes règles que pour un patient | En cours. Je rédige un texte sobre : tu pourras le modifier |
| Dimanche (question 8) | b : ni facture ni relance le dimanche | En cours |
| Document du projet (question 9) | a : ajouter une section de décisions à la fin | À faire en fin de session, avec les décisions d'aujourd'hui |
| Surface (question 10) | Chrome installé ; tu installes Python ; par Google Drive ; ouverture au démarrage ; toutes les copies gardées | Rien à changer : l'installateur fait déjà ainsi |
| A — « ? » d'explication | Oui | À faire |
| B — Écran « Ma journée » | Oui | En cours |
| C — Assistant de première mise en route | Oui | À faire |
| D — Tableau de bord du mois | Oui | À faire |
| E — Recherche unique | Oui | À faire, avec la barre « Demander à l'assistant » |
| F — Bouton clair / sombre | Oui | À faire |
| G — Texte des messages avec aperçu | Oui | À faire |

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
