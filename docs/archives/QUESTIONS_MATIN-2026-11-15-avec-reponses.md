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

Réponse : bilan fait :  J'ai réalisé à domicile les
  bilans orthophoniques ci-dessous. Pour qu'ils puissent être pris en charge, pourriez-vous
  établir une ordonnance de régularisation… »
  
  Bilan pas fait :  Je vais réaliser à domicile dans les prochains jours les
  bilans orthophoniques ci-dessous. Pour qu'ils puissent être pris en charge, pourriez-vous
  établir une ordonnance de régularisation… »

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

La sauvegarde doit etre chiffré mais je dois pouvoir la déchiffrer avec un logiciel simple et agnostique , je veux un password je mettrais un truc complexe
La sauvegarde part sur google Drive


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

15.1 : on laisse comme ca 
15.2 : Il faut mettre les 6 combinaisons, il faut pouvoir cocher toux direct et toux secondaire pour les liquides et solides

### 17 — L'écran « Ma journée » : trois détails (pour votre femme)

Le nouvel écran « Ma journée » montre les patients à voir, avec trois gros boutons par
patient : « Carte Vitale lue », « Ordonnance photographiée », « Bilan fait ».

- **17.1** On touche « Bilan fait » par erreur, puis on le retouche pour l'enlever. Le
  bilan doit-il devenir **a.** « annulé » (il n'y avait pas de bilan à faire), ou
  **b.** « manqué » (le patient n'était pas là) ?
- **17.2** Aujourd'hui, pour un patient pas encore vu, il faut toucher « Bilan fait » avant
  de pouvoir toucher « Carte Vitale lue ». Or on lit souvent la carte en arrivant.
  **a.** Je veux pouvoir toucher la carte d'abord. **b.** C'est bien comme ça.
- **17.3** « + Ajouter un patient à cette visite » prépare le même type de bilan que le
  dernier saisi dans ce lieu (en pratique : le bilan de déglutition). **a.** C'est bien.
  **b.** Je veux choisir à chaque fois.

**Mes recommandations :** 17.1 **a**, 17.2 **a**, 17.3 **a**. **En attendant :** a, b, a.

réponse : 17.1 nul et non avenu car le bilan se genere sur le logiciel
17.2 non on doit etre souple
17.3 b

### 18 — Le notaire après un décès : quatre précisions

C'est en place comme tu l'as demandé : le notaire reçoit d'abord une « déclaration de
créance à la succession » (une lettre qui liste toutes les factures dues du patient), par
e-mail et par courrier, puis les relances habituelles. Il reste quatre détails.

- **18.1 Le texte de la lettre.** Je l'ai rédigé moi-même, sobrement. As-tu un modèle (de
  ton notaire, d'un syndicat) ? **a.** Non, garde ton texte. **b.** Oui : dis-moi où il est.
  (Le texte se modifie aussi dans l'onglet **Réglages relances**.)
- **18.2 Où reprend-on les relances ?** Exemple : la famille avait déjà reçu la première
  relance en avril ; le patient décède ; la déclaration part au notaire le 1er juin.
  **a.** On continue où on en était : le notaire reçoit la relance suivante 45 jours après
  la déclaration. **b.** On recommence tout au début pour le notaire.
- **18.3 Si la famille avait déjà reçu la lettre recommandée** (la « mise en demeure »)
  avant le décès, en envoie-t-on une nouvelle au notaire ? **a.** Non, seulement des
  rappels. **b.** Oui.
- **18.4 Dans l'enveloppe.** Le courrier postal contient une page : la lettre avec le
  tableau des factures. Les factures elles-mêmes ne sont jointes qu'à l'e-mail. **a.** C'est
  bien. **b.** Joins aussi les factures au courrier (plus de pages, donc plus cher).

**En attendant :** a partout.

Réponse : d'abord par email uniquement. si dans les 7 jours, l'IA ne voit pas sur les mails de retour alors courrier, 
18.1 aériennes
18.2 non on reprend from scratch avec le notaire mais rapidement
18.3 Oui
18.4 a 

### 19 — Annoncer une visite à un EHPAD un dimanche

Tu as décidé : ni facture ni relance le dimanche. Il existe un autre e-mail vers les
établissements : celui qui **annonce une visite** (« je passerai mardi voir Mme X et M. Y,
merci de préparer les cartes Vitale »).

**Exemple.** Dimanche soir, vous préparez l'annonce de la visite de mardi.

- **a.** Elle part quand même le dimanche (ce n'est ni une facture ni une relance).
- **b.** Elle attend lundi matin.

**En attendant :** a.

Réponse : b

### 20 — L'assistant : ce qu'il fait, et ce que j'ai besoin de savoir

L'assistant (ton modèle Gemma) est branché. Il prépare, vous vérifiez. Il s'allume dans
**Plus → Assistant** (il est éteint tant que tu ne l'allumes pas). Tout ce qu'il a préparé
se retrouve dans un seul écran : **À vérifier**.

Ce qu'il sait faire aujourd'hui : lire une ordonnance photographiée ; remplir le compte
rendu à partir de notes dictées ; préparer les demandes de bilan à partir d'un e-mail
collé ; lire une photo de l'agenda ; proposer la facture d'une ligne du relevé bancaire ;
remplir une fiche contact à partir d'un texte collé.

**À savoir.** Ton modèle est lent : une ordonnance prend environ 3 minutes, un compte rendu
entier de 4 à 12 minutes. Ce n'est pas gênant : il travaille pendant que vous faites autre
chose, et l'écran n'attend jamais. Hors de la maison (tablette en 5G), il ne peut pas
joindre ton ordinateur : les demandes attendent le retour, tout le reste marche à la main.

- **20.1 Combien de temps garder ce qu'il a lu ?** Les textes qu'il a lus (un e-mail collé,
  tes notes dictées restent, elles, dans le compte rendu) et ses réponses brutes sont
  effacés au bout de 30 jours. Tes décisions (accepté, corrigé, ignoré) sont gardées.
  **a.** 30 jours, c'est bien. **b.** Plus court : combien ? **c.** Plus long : combien ?
- **20.2 L'ordinateur de l'assistant** est-il allumé en permanence ? S'il est souvent
  éteint, je peux faire afficher un rappel « allumez l'ordinateur de l'assistant ».
  **a.** Toujours allumé. **b.** Souvent éteint : affiche le rappel.

**En attendant :** 30 jours ; pas de rappel.

Non non, l'assistant ne dois pas etre appelé par le user, il est masqué : je m'explique : le user recoit un message sur la boite vocale pour une demande de bilan pour 3 patients dans un ephad XXX. Ce message vocale est transmis en MP3 dans une piece jointe email.
L'IA parcours la boite mail toutes les 2H, extrait ce vocal et le transcrit. puis comprend qu'il y a 3 demandes de bilans, elle ajoute sur le tableau de bord " demande 3 bilans àl Ehpad XXX, elle creer la fiche de l'ehpad cherche les renseignement, ajoute le numero de téléphone qui a laissé le message.
Ajoute les taches "remplir la fiche éhpad XXX ( email, contact, X, Y, Z)". 
L'utilisateur selectionne le jour et la plage horaire (matin ou aprem ) ou il va se rendre l'ehpad et le logicel envoit un email avec cette proposition de RDV, puis propose si l'ehpad le souhaite d'entrer l'ordonnance via un lien. rédige un email je le modiefierai apres
Le jour J, dans le tableau de bord, il y a noté : Ephad XXX puis des bilans vide on été créé a partir du modele puisque la demande en mentionnait 3, comme il est possible q'uun 4eme s'ajoute on doit pouvoir en creer un rapidos.
L'utilisateur clique sur le bilan 1 : scan l'ordo si elle n'a pas été envoyée l'IA lit l'ordon et creer la fiche patient, la fiche acte, la fiche medecin si besoin et rapproche tout.
L'utilisateur fait son bilan 

L'ordinateur est allumé entre 18H et 20H

Si le modele est lent on passe sur un modele payant mais qui fonctionne pas cher genre haiku

On garde des logs sans cesse, on les consolide juste tout les 30 jours, je dois creer un journal en cas de probleme majeur. tu dois developper un systeme de gestion de logs. et conserver les ordonnance en backup aussi
### 21 — L'assistant et l'ordonnance (pour votre femme)

L'assistant lit la photo et pré-coche le contrôle ; elle vérifie à côté de l'image, puis
touche « Tout accepter et contrôler ».

- **21.1 Ordonnance simple, sans les deux zones ALD.** Exemple : une ordonnance ordinaire
  « Bilan de la déglutition », sans mention ALD. L'assistant propose alors « Hors ALD ».
  **a.** D'accord. **b.** Non : dans ce cas il ne doit rien proposer.
- **21.2 L'intitulé est-il le bon ?** L'assistant dit « intitulé conforme » si le texte
  attendu se retrouve dans l'ordonnance, même avec des mots en plus. Exemple : « Bilan des
  fonctions oro-myo-faciales et de l'oralité, à domicile » est accepté ; « Bilan de la
  déglutition » ne l'est pas. **a.** C'est la bonne façon de juger. **b.** Non : explique.
- **21.3 Médecin inconnu du logiciel.** L'assistant propose de créer sa fiche (nom, prénom,
  numéro RPPS lus sur l'ordonnance). **a.** D'accord. **b.** Non, je crée les médecins
  moi-même.

**En attendant :** a partout.

21.1 : Il doit vérifier dans la base si le patient est en ALD, si concordance on met ALD ou Hors ALD ( jamais sans mention ) si pas d'infos dans la base ni ordonnance, on demande à l'utilisateur de choisir ' ALD, hors ALD ou inconnu)
21.2 : aériennes
21.3 : Sa fiche est créé mais doit etre validée par le user end demandant une relecture et en proposant les autres Mme DUPONT présente dans la base de contact sa fiche est ensuite créée et rattachée a l'établissement et au patient
### 22 — L'assistant et le compte rendu (pour votre femme)

Elle dicte ses notes (touches Windows + H) ; l'assistant coche les cases du compte rendu.
Chaque case proposée cite ses notes, et une case qu'il ne peut pas justifier par ses notes
n'est jamais proposée.

- **22.1 Une case déjà cochée à la main et des notes qui disent autre chose.** Exemple :
  elle a touché « Droite » pour la posture, ses notes disent « penchée ». **a.** L'assistant
  propose de remplacer (c'est le cas aujourd'hui, et il l'écrit). **b.** Il propose
  d'ajouter (« Droite » et « Penchée »).
- **22.2 Les défauts du diagnostic.** Exemple de notes : « la mastication est ralentie… je
  retiens un défaut de protection des voies aériennes ». L'assistant propose les deux
  défauts : « protection des voies aériennes » (elle l'a nommé) et « mastication » (il le
  déduit de « mastication ralentie »). **a.** C'est bien, elle décochera si besoin. **b.** Il
  ne doit proposer que les défauts qu'elle nomme elle-même.
- **22.3 Les textes** (commentaires, conclusion, projet thérapeutique) sont proposés par
  l'assistant et s'acceptent un par un, parce qu'ils partent tels quels chez le médecin.
  Faut-il qu'il propose aussi le texte « Observations générales » ? **a.** Non. **b.** Oui.

**En attendant :** a, a, a.

Non il faut une interface pour faire le bilan , avec sa tablette l'utilisateur coche les cases pendant la scéance, les élements d'entete sont peuplés automatiquement en amont et modifiable. 
EN dessous du bilan : des cases a cocher : Envoi du CRBO vers le medecin en mail, medecin en courrier, IDEC ... permet de selectionner le mode d'envoi et les destinataires, ils sont grisés si non renseignés dans la base. Par contre on doit pouvoir ajouter un contact facilement pour qu'une case grisée passe en disponible sans quitter le bilan, il faut aussi un champs "personalisé" en cas d'envoi exceptionnel et cela rentre le contact en lien avec le patient

Regard les documents dans G:\Shared drives\Orthophonie\ERP\templates\IMPORTS, l'utilisateur a tout mis ici, il faut conserver ces mis en forme pour le CRBO tu peux proposer des améliorations mais ne les met pas en oeuvre,

### 23 — L'assistant et les e-mails de demande de bilan

On colle l'e-mail d'un EHPAD ; l'assistant prépare une demande par patient nommé dans
l'e-mail. Rien n'est créé avant ton geste.

- **23.1 La personne qui écrit n'est pas dans le logiciel.** Exemple : « Mme Dupont,
  infirmière coordinatrice ». **a.** Son nom est seulement noté sur la demande (aujourd'hui).
  **b.** Sa fiche est créée d'office.
- **23.2 Le patient n'est pas dans le logiciel.** **a.** La demande est créée « patient à
  identifier », sans créer de fiche (aujourd'hui). **b.** La fiche du patient est créée tout
  de suite avec le nom lu.
- **23.3 Une page d'agenda très remplie.** L'assistant lit au plus 25 lignes par photo
  (au-delà, ton modèle mettrait plus de dix minutes et échouerait). **a.** D'accord, je
  photographie par demi-page si besoin. **b.** C'est trop peu : dis-moi combien de lignes a
  une page.

**En attendant :** a partout.

Réponse : Sa fiche est créé mais doit etre validée par le user end demandant une relecture et en proposant les autres Mme DUPONT présente dans la base de contact sa fiche est ensuite créée et rattachée a l'établissement et au patient
23.2 : idem pour le patient
23.3 : J'ai max 30 lignes sur mon agenda  mais sur une semaine complete, ok pour prendre des 1/2 page sans souci

### 24 — Le tableau de bord de l'accueil

L'accueil montre maintenant les chiffres du mois : facturé, encaissé, en attente.

- **24.1 L'âge d'une facture impayée** se compte depuis **a.** la date de la facture
  (aujourd'hui), ou **b.** le jour de son envoi ?
- **24.2 Une facture faite mais pas encore envoyée** : **a.** elle ne compte pas dans « En
  attente de paiement » (aujourd'hui), ou **b.** elle compte ?

**En attendant :** a et a.

réponse : b et b

### 25 — Les textes des messages et la recherche

Deux nouveautés : l'écran **Plus → Messages** (le texte de chaque e-mail ou courrier à
gauche, l'aperçu à droite avec un patient inventé, et l'assistant qui peut le rendre « plus
courtois », « plus ferme » ou « plus court ») ; et la **recherche** en haut de chaque écran
(un nom de patient, un numéro de facture, un médecin, un écran — ou une question posée à
l'assistant, qui t'emmène au bon écran).

- **25.1 La lettre au notaire** (déclaration de créance) a pour objet « Succession de
  EXEMPLE Paul… — déclaration de créance », sans le numéro de facture. **a.** J'ajoute la
  référence « NOM Prénom – n° de facture », comme dans les autres messages. **b.** Laisse
  ainsi (la lettre liste déjà les factures).
- **25.2 Mots médicaux dans les messages aux familles.** L'écran prévient si un message
  destiné à une famille ou à un EHPAD contient un mot comme « déglutition », « dysphagie »
  ou « diagnostic » (une famille ne doit pas recevoir d'information de santé par e-mail
  ordinaire). **a.** Garde cette alerte. **b.** Elle me gêne : retire-la.
- **25.3 Entrée dans la recherche.** Tu tapes « dupont » puis Entrée. **a.** La liste
  complète des résultats s'ouvre (aujourd'hui). **b.** La première fiche trouvée s'ouvre
  directement.

**Mes recommandations :** 25.1 **a**, 25.2 **a**, 25.3 **a**. **En attendant :** b, a, a.

Réponse : ** 25.1 **a**, 25.2 **b**, 25.3 **a**.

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

Réponse : Si ehpad en dotation globale, pas besoin. Si ehpad en dotation partielle, je facture 2 et je met le troisieme en attente d'avoir le retour d'ordonnnance puis je facture les kilometre. POur le domicile la demande est systematique et je facture en dégradé ( je passe la carte vitale mais je ne teletransmet pas de suite) 

### 14 — La signature sur le compte rendu de bilan

Le modèle Word que tu m'as donné porte une signature manuscrite (une image). Je ne l'ai pas
copiée : c'est une donnée personnelle, elle ne doit pas se retrouver dans le code.

- **a.** Je veux pouvoir déposer l'image de la signature dans les paramètres du logiciel
  (elle reste sur la Surface) : elle s'imprimera sur chaque compte rendu.
- **b.** Non : le compte rendu est imprimé et signé à la main.
- **c.** Le nom tapé suffit, sans signature.

**En attendant :** c, avec un espace laissé au-dessus du nom pour signer à la main.
Réponse : a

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
