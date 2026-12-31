# Journal de nuit

<!-- début reponses-2311-soir -->
## Réponses du 23/11/2026, appliquées le soir même

- **Fait** : tes réponses aux questions 47, 40, 43 à 46, 48, 31 et 38 (décisions D132 à D139 dans `docs/DECISIONS.md`). Modèle payant pour tout ; compte rendu sur deux pages aux tailles de ton modèle ; trouble exigé avant de terminer un compte rendu, presbyphagie sans degré ; ALD synchronisée entre l'ordonnance et la fiche du patient ; « premier bilan » ou « renouvellement » demandé à chaque ajout ; attestation de droits notable avant le bilan ; « ordonnance absente » de nouveau signalée pour un établissement qui paie lui-même, sans rien bloquer.
- **Essai sur de vraies ordonnances** : lancé par moi sur tout le dossier `Patients`, sans que je voie autre chose que des nombres. 2 162 fichiers, dont 245 photos et 919 PDF ; 343 fichiers impossibles à ouvrir. Dix photos envoyées, dix lues, 10 secondes en moyenne. La date de naissance du patient n'a été trouvée sur aucune. Je ne sais pas si ce qui a été lu est juste : le détail est dans `C:\EssaisAssistant\essai-ordonnances-20261123-205740.html`, que je n'ai pas ouvert (question 50).
- **Tests** : suite complète, 4 523 réussis, aucun échec.
- **Preuves** : `sorties\reponses-2311-soir\crbo-typique.pdf` et `crbo-tres-rempli.pdf` (deux pages chacun). Je n'ai pas pu les regarder moi-même sur ce poste : seul le nombre de pages est vérifié.
- **Rien n'est commité** : 198 fichiers modifiés et 138 nouveaux sur `nuit-2026-11-15`, dont onze migrations. Le paquet d'installation pour la Surface reste à refaire après ton accord.
- **À faire sur la Surface après la mise à jour** : coller la clé dans Plus → Assistant, sinon l'assistant attend (question 51).
- **Questions qui t'attendent** : 50 (relire l'essai), 51 (quelle clé), 52 (deux pages, bilan sans trouble), 53 (ordonnance sans bilan), 54 à 56 (choix à confirmer d'un « ok »).
<!-- fin reponses-2311-soir -->

---

<!-- début reponses-2311 -->
## Réponses du soir du 22/11, appliquées le 23/11/2026

- **Fait** : tes réponses aux questions 39 à 46 (décisions D120 à D131 dans `docs/DECISIONS.md`). Clé du modèle payant saisie dans le logiciel et rangée dans le coffre de Windows ; deux plages pour le modèle de la maison (18 h – 20 h, 23 h – 6 h) ; boutons de l'assistant affichés ; virements non reconnus confiés d'office à l'assistant, qui propose ; autant de numéros de téléphone que nécessaire par fiche ; à domicile, chaque ordonnance doit porter la mention ; date du bilan libre.
- **Essai réel du modèle payant** (clé d'essai, données fictives) : question simple en 2,5 s, fausse ordonnance lue en 2,3 s. La bibliothèque `anthropic` 2.12.0 est inscrite dans `requirements.txt` avec ses dépendances.
- **Vraies ordonnances** : je n'ai pas ouvert le dossier `Patients`. Tu as choisi l'essai « sans que je voie les données » : la commande `assistant_essai_dossier` est prête, vérifiée de bout en bout sur une fausse ordonnance ; c'est toi qui la lances (question 47).
- **Brief de recherche du meilleur modèle** : `docs/BRIEF_RECHERCHE_MODELE_IA.md`, deux passages à compléter.
- **Tests** : suite complète, 4 439 réussis, aucun échec.
- **Rien n'est commité.** Le paquet d'installation pour la Surface reste à refaire après ton accord.
- **Questions qui t'attendent** : 47 (lancer l'essai), 40 (quel réglage), puis 43 à 46, 48, 31 et 38.
<!-- fin reponses-2311 -->

---

<!-- début retours-2211 -->
## Retours des premiers tests — 22/11/2026

- **Fait** : tes 14 retours dictés après les essais sur la Surface, et tes réponses aux questions 26 à 39. Détail dans `QUESTIONS_MATIN.md` (« Traitées — 22/11 ») ; décisions D97 à D119 dans `docs/DECISIONS.md`.
- **Le plus visible** : icône « Relancer Gestion orthophonique » et icône habituelle qui se répare seule ; fenêtre agrandie ; caméra du dos ; « + » pour créer une fiche sans quitter l'écran ; micro sur chaque champ de texte ; compte rendu sur une page ; fiche-patient refaite avec 38 dessins ; diagnostic dysphagie ou presbyphagie sur cinq degrés ; textes des messages par établissement et par contact ; bouton « Débuter le bilan ».
- **Tests** : suite complète, 4 292 réussis. Une erreur, le test du minuteur de verrouillage déjà signalé le 15/11 : il échoue parfois dans la suite complète et passe seul (42 sur 42 relancé seul).
- **L'écran obscurci après un PDF** : je n'ai pas reproduit ton geste exact. Deux façons d'arriver sur un écran gris sans sortie ont été trouvées et corrigées (PDF lâché à côté de la zone, « Ouvrir en grand »), et les pages d'erreur ont maintenant un bouton « Revenir à l'accueil ». À refaire sur la Surface.
- **La relance ratée** : les deux causes que je soupçonnais (Chrome du logiciel resté figé, serveur qui ne répond plus) empêchent bien la relance quand on les provoque ici. Laquelle a joué chez toi, je ne peux pas le dire sans journal de cette séance.
- **Pas fait** : l'essai réel du modèle payant (le système m'a refusé l'installation de la bibliothèque `anthropic` : question 40) ; la transcription de qualité (le service de l'application Claude n'est pas ouvert aux autres logiciels : question 41) ; le nouveau paquet d'installation pour la Surface (à refaire après l'installation de la bibliothèque et ton accord pour commiter).
- **Non vérifiable sur ce poste** : la caméra du dos, la barre des tâches visible, le micro avec une vraie voix (et le français « sur la tablette »). Liste dans `QUESTIONS_MATIN.md`, « À essayer sur la Surface ».
- **Preuves** : `sorties\retours-2211\` (comptes rendus et fiches en PDF, captures d'écran).
- **Rien n'est commité** : 157 fichiers modifiés et 110 nouveaux sur `nuit-2026-11-15`, dont six migrations (assistant, bilans, documents, ordonnances, référentiels, socle).
- **Questions qui t'attendent** : 40 (modèle payant), 41 (dictée), 42 (notaire), puis 43 à 46, 39 reformulée, 31 et 38.
<!-- fin retours-2211 -->

---

<!-- début reveil-1511 -->
## Au réveil — 15/11/2026

- **Fait** : tes réponses du 15/11 sont appliquées. L'assistant est « masqué » : il relève la boîte mail (simulée pour l'instant), lit les messages, crée les demandes de bilan, la fiche de l'EHPAD et les tâches ; tu choisis le jour et la demi-journée ; le jour J, les bilans vides t'attendent dans « Ma journée ». Aussi : bilan avec cases d'envoi, toux directe / secondaire, signature, déplacement selon le lieu, notaire, sauvegarde en ZIP chiffré vers Google Drive, journaux gardés. 12 commits sur `nuit-2026-11-15`, rien n'est poussé.
- **Tests** : cinq suites complètes dans la nuit, une par groupe de livraisons. Trois échecs réels, tous des tests à mettre à jour (un libellé, un nombre de lignes, un envoi fait « un dimanche »), corrigés. Reste un test d'écran capricieux (le minuteur de verrouillage) : il échoue parfois dans la suite complète et passe seul.
- **Essai réel sur ton Gemma, données inventées** : un faux message vocal (texte de transcription simulé) a donné en moins de 3 minutes 3 demandes, la fiche « EHPAD du Grand Chêne » avec le numéro de l'appelant, et la tâche « Compléter la fiche ».
- **Trois choses que je n'ai pas pu faire** : reprendre la mise en forme de `templates/IMPORTS` (le dossier est vide) ; transcrire un vrai message vocal (ton Gemma refuse le son) ; brancher le modèle payant (pas d'appel payant la nuit, installation refusée, et c'est une décision à prendre à deux).
- **Sauvegarde** : le système m'a refusé l'installation d'une bibliothèque ; le ZIP chiffré est donc écrit avec ce qui était installé, et vérifié avec le vrai 7-Zip du poste.
- **Démonstration** : `http://127.0.0.1:8791` sur ce poste, jeu fictif. L'accueil montre « Aujourd'hui : EHPAD du Grand Chêne, après-midi, 3 bilans » et deux messages à relire.
- **Restant** : `docs/BRIEF.md` (révision 52) attend ton accord pour être commité ; Gmail à régler pour lire et envoyer pour de vrai ; paquet d'installation de la Surface à refaire ; anciens processus bloqués sur ce poste à fermer.
- **Décisions provisoires** : rythme du notaire (10, 20, 30, 40 jours) ; « Inconnu » pour l'ALD noté « Hors ALD » sur l'ordonnance ; heures de l'assistant à l'heure pleine ; bornes de la boîte mail. Toutes sont dans les questions.
- **Questions qui t'attendent** : 15 dans `QUESTIONS_MATIN.md`. Les plus utiles : 26 (dossier vide), 27 (transcription), 28 (modèle payant), 11 (Gmail).
<!-- fin reveil-1511 -->

---

<!-- début plan-1511 -->
## Plan de la nuit du 15/11/2026 — tes réponses, et l'assistant « masqué »

**État au départ** : brief inchangé (révision 51, toujours non commité : j'attends ton accord) ;
3421 tests verts au dernier contrôle ; branche `nuit-2026-11-15` ouverte depuis
`nuit-2026-11-14`. Tes réponses sont archivées dans
`docs/archives/QUESTIONS_MATIN-2026-11-15-avec-reponses.md`.

**Ce que tes réponses changent le plus** : l'assistant ne doit plus être « appelé ». Il
travaille seul sur ce qui arrive (la boîte mail relevée toutes les 2 heures, une ordonnance
scannée) et dépose le résultat sur le tableau de bord : demandes de bilan, fiches à relire,
tâches. Le bilan, lui, se remplit en cochant sur la tablette.

**Trois constats faits avant de coder**
- Le dossier `templates/IMPORTS` est **vide**, sur ce poste comme sur Google Drive : je ne
  peux pas reprendre de mise en forme ce soir (question posée).
- Ton Gemma **ne sait pas écouter** : il refuse l'audio (essai avec un faux message, voix de
  synthèse). La transcription d'un message vocal demande donc un autre moteur (question posée).
  Je construis toute la chaîne avec un moteur simulé.
- Le système m'a **refusé l'installation d'une bibliothèque** : la sauvegarde chiffrée sera
  donc un fichier ZIP protégé par mot de passe (chiffrement AES-256), écrit avec ce qui est
  déjà installé. Il s'ouvre avec 7-Zip, gratuit, sur n'importe quel ordinateur.

**Lots, dans l'ordre**
1. *Petites décisions* : annonce de visite pas le dimanche ; tableau de bord (âge depuis
   l'envoi, factures non envoyées comptées) ; lettre au notaire (référence dans l'objet,
   e-mail d'abord, courrier après 7 jours sans réponse, relances reprises de zéro plus vite,
   nouvelle mise en demeure) ; alerte « mots médicaux » retirée.
2. *Sauvegarde* : ZIP chiffré par mot de passe, vers un dossier Google Drive, ordonnances
   comprises. *Journaux* : gardés sans limite, regroupés tous les 30 jours, écran « Journal »
   et export d'un rapport en cas de problème.
3. *Fiches à relire* : un contact, un médecin ou un patient lu par l'assistant n'est créé
   qu'après ta relecture, avec la liste des homonymes ; puis rattaché à l'établissement et
   au patient. Ordonnance sans mention ALD : on prend la fiche du patient, sinon on te
   demande.
4. *Ordonnances et déplacement* : nouveau texte du courrier quand le bilan n'est pas encore
   fait ; règle du déplacement selon le lieu (dotation globale, EHPAD hors dotation,
   domicile).
5. *Bilan* : toux directe et toux secondaire séparées ; image de la signature ; bloc
   « Envoyer le compte rendu » sous le bilan (cases grisées, ajout d'un contact sans
   quitter, destinataire personnalisé) ; la dictée passe au second plan.
6. *Boîte mail et message vocal* : relève toutes les 2 heures (simulée tant que Gmail n'est
   pas branché), pièces jointes, transcription, demandes de bilan, fiche de l'EHPAD, tâches.
7. *Jour de visite* : choix du jour et de la demi-journée, e-mail de proposition de
   rendez-vous, bilans vides le jour J, ajout rapide, ordonnance scannée → patient, acte,
   médecin créés après relecture. « Ma journée » : plus de bouton « Bilan fait ».
8. *Assistant* : plage 18 h – 20 h, boutons « à la demande » relégués, modèle payant
   préparé mais éteint (question posée : c'est une décision qui te revient).

**Règles tenues toute la nuit** : données inventées seulement ; aucun envoi réel ; aucun
appel payant ; rien poussé ; un commit par tâche après la suite complète.

### Déroulé du 15/11

| Tâche | État | Vérification |
| --- | --- | --- |
| Réponses du 15/11 archivées, décisions D74 à D96, plan | Fait, commité | — |
| Sauvegarde : ZIP chiffré par mot de passe (AES-256), dossier Google Drive, ordonnances et journaux compris | Fait, commité | suite complète : 1 échec (un libellé que j'avais changé), corrigé et relancé ; le vrai 7-Zip du poste ouvre, teste et extrait la sauvegarde, et la refuse avec un mauvais mot de passe |
| Fiches lues par l'assistant : créées après relecture, avec les homonymes ; zone ALD prise dans la fiche du patient | Fait, commité | suite complète sur les trois livraisons empilées (celle-ci, relances, journaux) : 1 échec d'un test d'écran (trois tranches attendues, quatre maintenant), corrigé et relancé |
| Relances et envois : notaire par e-mail puis courrier après 7 jours, cycle propre au notaire, annonce de visite pas le dimanche, tableau de bord depuis l'envoi, alerte « mots médicaux » retirée | Fait, commité | même suite complète |
| Journaux : gardés sans limite, regroupés tous les 30 jours, écran Journal, rapport de problème sans aucun nom | Fait, commité | même suite complète |
| Bilan : cases d'envoi sous le bilan, toux directe et secondaire séparées, image de la signature, dictée reléguée | Fait, commité | suite complète sur les deux livraisons empilées (celle-ci et les ordonnances) : 1 échec, le test du minuteur de verrouillage, sensible à la charge de la machine ; relancé seul deux fois, il passe |
| Ordonnances : nouveau texte « je vais réaliser dans les prochains jours » ; déplacement selon le lieu (D90) ; Soins 2000 « ne pas télétransmettre » | Fait, commité | même suite complète |
| Boîte mail relevée toutes les 2 heures (boîte simulée), message vocal, demandes sur le tableau de bord | Fait, commité | suite complète : 1 erreur passagère d'un test d'écran du bilan, qui repasse seul |
| Jour de visite : demi-journée, e-mail de proposition, bilans vides le jour J, « Ma journée » sans bouton « Bilan fait » | Fait, commité | suite complète sur les trois dernières livraisons empilées : 1 échec, le test du minuteur (voir plus bas) ; tous les tests d'écran relancés ensemble passent |
| Assistant : plage 18 h – 20 h, ce qu'il a lu archivé au lieu d'être effacé, aides « à la demande » masquées (aussi dans les demandes, les visites et le relevé) | Fait, commité | même suite complète |
| Document du projet : section 17 « Décisions du 15 novembre » (révision 52) ; copie locale resynchronisée | Fait ; `docs/BRIEF.md` **non commité** (accord demandé par `CLAUDE.md`) | diff : sections 16 et 17 ajoutées en fin de document |
| Démonstration relancée sur le code final (port 8791) | Fait | 13 écrans vus en 1440 × 960 et 960 × 1440 : aucun débordement, aucune erreur de page |

**Essais réels du 15/11 (tout est fictif)**

- Ton Gemma et l'audio : refus net (« le contenu doit être du texte ou une image »), sur les deux
  façons d'envoyer un son, et il n'a pas de fonction de transcription. Fichier d'essai : une voix
  de synthèse de Windows lisant un message inventé.
- Message vocal → demandes, avec ton Gemma (18 h 59 – 19 h 12) : la transcription est simulée (un texte
  inventé tient lieu de ce que dirait le message), le reste est réel. En moins de 3 minutes par
  message : 3 demandes « patient à identifier » créées, fiche « EHPAD du Grand Chêne » créée avec le
  numéro de l'appelant, tâche « Compléter la fiche », fiche à relire pour la personne qui appelait.
  Un premier faux message nommait un EHPAD « … Fictifs » : comme tous les lieux du jeu de
  démonstration portent ce mot, le logiciel a demandé de choisir entre trois fiches « au nom
  proche » au lieu de créer — c'est la règle voulue, déclenchée ici par le jeu d'essai.
- Non essayé sur le vrai modèle : la lecture d'une ordonnance scannée sur un « bilan vide ».
- Sauvegarde : 200 Mo écrits en 4 secondes ; le vrai 7-Zip (version 22) l'ouvre avec le mot de
  passe. Les noms de fichiers ne sont pas lisibles dans le fichier.

**À savoir sur les tests** : nous sommes dimanche, et un test qui envoyait une annonce de visite
« maintenant » échouait à cause de la nouvelle règle « pas le dimanche ». Il utilise désormais un
lundi fixe.

**Fragilité connue des tests** : `test_minuteur_verrouille_l_ecran_apres_inactivite` (un test d'écran)
a échoué dans deux suites complètes sur cinq cette nuit, avec une erreur de base de données
dans le serveur de test ; relancé seul ou avec tous les tests d'écran, il passe à chaque fois.
À regarder : le serveur de test et le test partagent sans doute la même connexion à la base.
<!-- fin plan-1511 -->

---

## Au réveil — 14/11/2026

- **Fait** : l'assistant (ton modèle Gemma) est branché partout où il aide — ordonnance photographiée, compte rendu dicté, e-mail de demande, photo d'agenda, relevé bancaire, fiche contact, question dans la recherche, reformulation des messages — avec un écran unique **À vérifier**. Tes réponses du 14/11 sont appliquées (20 €, notaire, dimanche, pas d'accès direct). Les sept améliorations A à G sont livrées. 21 commits sur `nuit-2026-11-14`, rien n'est poussé.
- **Tests** : suite complète de contrôle sur l'état enregistré — 3421 réussis, 1 sauté, 1 échec attendu, aucun échec. Un dernier correctif d'une ligne (lien de l'écran « À vérifier ») a été vérifié sur les tests concernés (452 réussis).
- **Essais réels sur Gemma, données inventées** : sept compétences sur neuf essayées et justes après réglages ; la photo d'agenda et les textes proposés du compte rendu n'ont pas été essayés sur le vrai modèle.
- **Ce qu'il faut savoir** : ton modèle est lent (3 minutes par ordonnance, jusqu'à 15 pour un compte rendu) : il travaille en arrière-plan. Sans garde-fou il invente ; chaque proposition doit donc citer sa source, et le logiciel écarte le reste. Il est **éteint par défaut** : il s'allume dans Plus → Assistant.
- **Sauvegarde d'avant** : repère git `avant-ia-2026-11-14` et `C:\Temp\ortho-sauvegardes\ERP-avant-IA-2026-11-14.bundle`.
- **Démonstration** : `http://127.0.0.1:8791` sur ce poste, jeu fictif, assistant allumé ; il a traité sept demandes inventées et 34 propositions attendent dans « À vérifier ».
- **Restant** : `docs/BRIEF.md` resynchronisé (révision 51) attend ton accord pour être commité ; interrupteur des vrais e-mails sur la Surface (question 11) ; points de sécurité R1 à R16 ; bouton « Quitter ».
- **Décisions provisoires** : 25 lignes par photo d'agenda ; l'assistant remplace une case déjà cochée ; ordonnance sans zones → « Hors ALD » proposé ; conservation 30 jours. Toutes sont dans les questions.
- **Questions qui t'attendent** : 12 dans `QUESTIONS_MATIN.md` (4, 15 à 25), plus 4 en suspens à ta demande. Les plus utiles : 16 (sauvegarde en clair), 20 à 23 (assistant).

<!-- fin du résumé du 14/11 -->

---

## Plan de la session du 14/11/2026 — « de l'IA partout »

**Demande** : que le travail de l'utilisateur soit surtout de la vérification. Modèle local
Gemma 4 sur le réseau de la maison (`http://192.168.1.134:1234`). Sauvegarde avant de commencer.

**État au départ** : brief inchangé (révision 50) ; 2411 tests verts ; branche
`nuit-2026-11-14` ouverte. **Sauvegarde faite** : repère git `avant-ia-2026-11-14` et copie
complète vérifiée `C:\Temp\ortho-sauvegardes\ERP-avant-IA-2026-11-14.bundle`.

**Ce que j'ai mesuré sur Gemma (données fictives)** : il rend des réponses structurées, il lit
les images, mais il est lent (7 à 8 mots par seconde). Sans son « raisonnement », une réponse
prend de 1 à 30 secondes. Conséquence : l'assistant travaille en arrière-plan et dépose des
**propositions à vérifier** ; il ne bloque jamais l'écran.

**Principes (non négociables)**
- L'assistant propose, l'utilisateur vérifie : rien n'est envoyé, facturé ni enregistré comme
  « vérifié » sans un geste de sa part. Une ordonnance scannée n'est jamais modifiée.
- Les données ne vont que vers une adresse du réseau privé ou du poste ; une adresse
  d'Internet est refusée par le logiciel.
- Éteint par défaut ; s'allume dans un écran de réglages ; se coupe d'un clic. Sans le réseau
  de la maison (tablette en 5G), tout continue de marcher à la main et les demandes attendent.
- Tests : faux modèle seulement. Journal : type de demande et durée, jamais le contenu.

**Lots**
1. Socle de l'assistant (connecteur, file d'attente, propositions, écran de réglages) —
   en parallèle : décisions du 14/11 sur les relances et les envois ; accès direct masqué et
   écran « Ma journée ».
2. Compétences : lecture de l'ordonnance photographiée ; demande de bilan lue dans un e-mail
   collé ; photo de l'agenda ; compte rendu pré-rempli depuis des notes dictées.
3. Compétences : lignes du relevé bancaire à expliquer ; fiche contact depuis un texte collé ;
   barre « Demander à l'assistant » (recherche unique) ; aide à la rédaction des messages.
4. Propositions acceptées (A à G) restantes : « ? » d'explication, mise en route, tableau de
   bord, bouton clair / sombre.


### Déroulé du 14/11

| Tâche | État | Vérification |
| --- | --- | --- |
| Sauvegarde avant la phase | Fait | repère git `avant-ia-2026-11-14`, copie vérifiée dans `C:\Temp\ortho-sauvegardes\` |
| Réponses du 14/11 : registre des décisions (D60 à D73), questions reformulées | Fait, commité | — |
| Section « Décisions » ajoutée au document du projet (révision 51) ; copie locale resynchronisée | Fait ; `docs/BRIEF.md` **non commité** (accord demandé par `CLAUDE.md`) | diff : seule la section ajoutée |
| Accès direct masqué ; écran « Ma journée » | Fait, commité | suite complète sur copie isolée |
| Relances et envois : seuil 20 €, tâche « trouver le téléphone ou l'e-mail », déclaration de créance au notaire, rien le dimanche | Fait, commité | suite complète : 2473 réussis |
| Socle de l'assistant (connecteur, file d'attente, propositions, réglages, réduction d'image) | Fait, commité | 2624 réussis ; essai réel : 1,4 s, adresse d'Internet refusée |
| Accueil : tableau de bord du mois, mise en route, bouton clair / sombre, lexique | Fait, commité | 2880 réussis |
| Assistant : compte rendu pré-rempli depuis des notes dictées, textes proposés | Fait, commité | trois essais réels |
| Assistant : lecture de l'ordonnance photographiée | Fait, commité | 2961 réussis ; deux essais réels |
| Assistant : écran unique « À vérifier », pastille du menu, conservation limitée | Fait, commité | 3139 réussis |
| Assistant : demandes de bilan depuis un e-mail collé, photo de l'agenda | Fait, commité | deux essais réels de l'e-mail ; la photo d'agenda n'a pas été essayée sur le vrai modèle |
| Assistant : lignes du relevé bancaire, fiche contact depuis un texte collé | Fait, commité | 3232 réussis ; un essai réel de chaque |
| Recherche unique et question à l'assistant | Fait, commité | essai réel ; suite de contrôle : 3421 réussis |
| Messages : éditeur avec aperçu en direct, reformulation par l'assistant | Fait, commité | essai réel ; suite de contrôle : 3421 réussis |
| Bulles « ? » posées dans 38 écrans | Fait, commité | suite de contrôle : 3421 réussis |
| Démonstration relancée sur le code final, assistant allumé | Fait | sept demandes inventées traitées par Gemma en 17 minutes, 34 propositions à vérifier ; écrans vus en 1440 × 960 et 960 × 1440, aucun débordement |
| Lien « Ouvrir » des demandes lues dans un e-mail (menait à un fragment sans mise en forme) | Corrigé, commité | vu sur la démonstration ; 452 tests relancés |

**Essais réels sur Gemma (tout est fictif)**

- Lecture d'ordonnance, deux images inventées : à 800 px, la partie ALD d'une ordonnance à deux zones et un nom étaient mal lus ; à 1100 px tout est juste, en 3 minutes par ordonnance. Réglage retenu : 1100 px.
- Compte rendu dicté, notes inventées. Premier essai : quand les notes ne disaient rien d'une partie, le modèle cochait tout, et il déduisait. Correctif : chaque case doit citer les notes mot pour mot, et le logiciel écarte toute case dont la citation n'y figure pas. Troisième essai : 16 cases proposées, toutes justes et justifiées ; une déduction discutable (« défaut de mastication », question 22.2). Durée : de 3 min 30 à 15 minutes selon la charge du serveur.
- E-mail collé : deux demandes préparées, patiente connue reconnue (après correction du prénom répété dans le nom), inconnu « à identifier », rien pour un e-mail sans demande ; 1 à 2 min 30.
- Fiche contact depuis une signature d'e-mail : 11 champs justes en 46 s (un numéro rangé deux fois, corrigé).
- Ligne du relevé « VIR SEPA M ET MME INVENT ORTHO MAMIE » : bonne facture proposée en 16 s, signalée « à confirmer ».
- Question à l'assistant : bon écran en 15 à 18 s pour trois questions, « je ne sais pas » pour une question sans rapport.
- Reformulation « plus courtois » d'une relance : variables conservées, 42 s.
- Le serveur est lent et irrégulier (de 1,5 à 7 mots par seconde) : tout passe par une file d'attente en arrière-plan.

**Fragilité connue des tests** : deux tests de `tests/assistant` échouent s'ils sont lancés juste après `tests/facturation/test_factures.py` (un test « transactionnel » vide la base). Dans l'ordre normal de la suite, ils passent.

<!-- fin du déroulé du 14/11 -->
---

## Où on en est — 13/11/2026, fin de session

**En une phrase :** toutes tes décisions du 13/11 sont dans le logiciel, l'interface est
sombre et pensée pour la Surface, et l'installateur est prêt. Rien n'est poussé, rien de
réel n'est parti.

**Vérification :** suite complète lancée sur l'état final — 2411 tests réussis, 1 sauté,
1 échec attendu et connu (relance par e-mail d'une facture reprise du tableur). 75 commits
sur la branche `nuit-2026-11-12`.

**Ce qui a été livré depuis tes réponses**

- **Factures** : plus jamais d'avoir. Une facture fausse s'annule (motif obligatoire) et se
  refait sous le numéro suivant.
- **Relances** : 10 jours d'écart, jamais le dimanche, rappels sans fin tous les 30 jours,
  moyens gratuits seulement sous 25 €, bouton « Arrêter les relances » (et « Reprendre »),
  courrier payant seulement coché exprès, notaire après un décès, mise en demeure datée du
  jour où tu la valides.
- **Ordonnances** : une ordonnance corrigée datée après le bilan est acceptée ; le courrier
  au médecin suit l'ordre de contact de sa fiche (e-mail, Apicrypt, MSSanté, courrier) ;
  lettre PDF pour le courrier postal.
- **Compte rendu de bilan** : mise en page reprise de ton modèle Word (preuve :
  `sorties/crbo-fidele-au-modele.pdf`, entièrement fictif) ; envoi selon l'ordre du médecin,
  sans avertissement supplémentaire.
- **Déplacement** : jamais sur un acte en attente ; case « Facturer les IK/IF sur ce
  patient » ; choix de l'entité forcé sur un site EHPAD + SMR.
- **Socle** : pas de mot de passe par défaut (réactivable), thème sombre, barre d'icônes,
  mode portrait, menu vers « Envois » et « Messagerie ».
- **Installation** : `deploiement/` (Installer, Mettre à jour, Désinstaller en double-clic)
  et le mode d'emploi `docs/INSTALLATION.md`. Essayé pour de vrai dans un dossier d'essai
  de ce poste ; pas encore sur la Surface.

**La démonstration** tourne sur `http://127.0.0.1:8791` (sur ce poste), avec un jeu fictif
neuf construit sur le code final. Données dans `C:\Temp\ortho-demo-1311`. L'ancienne
démonstration claire tourne encore sur le port 8790.

**Ce que j'attends de toi** : `QUESTIONS_MATIN.md` — 15 questions courtes, chacune avec un
exemple et ce que le logiciel fait en attendant. Les plus utiles : 10 (installation sur la
Surface), 11 (vrais e-mails), 13 (déplacement sans mention « à domicile »).

**Limites connues, à ne pas oublier**

- Tous les envois sont **simulés**, ici comme sur la Surface après installation : le
  garde-fou ne se lève que par un geste volontaire, à préparer selon ta réponse à la
  question 11.1.
- Une ordonnance reçue en PDF ne peut pas être jointe en annexe de la lettre postale au
  médecin (seules les photos le sont) ; la lettre la cite.
- Le logiciel n'a pas de bouton « Quitter » : la mise à jour propose d'arrêter le
  programme elle-même.
- Une relance restée en attente du réseau pourrait partir un dimanche (cas rare, lié à la
  question 8).
- Sécurité : 16 points relevés dans `docs/SECURITE.md` (R1 à R16) restent ouverts hors du
  socle ; les versions des bibliothèques sont maintenant figées.
- Ergonomie tactile : quelques liens encore petits (fiche patient, onglets des paiements).

**Non fait, à ta main** : `.claude/settings.local.json` contient encore les autorisations
du projet papier peint (le système m'a refusé sa modification) ; processus `python.exe`
14716 et dossier `%LOCALAPPDATA%\OrthoGestion` (voir plus bas).

---

## Plan de la session du 13/11/2026 (« continuer le développement au global »)

**État au départ** : brief toujours en révision 50 ; aucune réponse écrite dans `QUESTIONS_MATIN.md` ; 57 commits, 1946 tests verts, dossier de travail propre ; application de démonstration lancée sur le port 8790.

**Ce qui peut avancer sans tes décisions**
1. **Tests dans un vrai navigateur.** Personne n'avait cliqué dans l'interface : Playwright pilote le Chrome installé (essai fait : connexion, modification en ligne enregistrée à la perte de focus et relue après rechargement). Couvrir les gestes de chaque module et corriger ce qui casse.
2. **Sécurité et socle.** Temporisation après des mots de passe faux (Q10), écran de gestion des comptes, démarrage à l'ouverture de session (brief §11), audit de sécurité de tout le code.
3. **Messagerie réelle.** Connecteur SMTP et mode « brouillon ouvert dans la messagerie » (brief §9), désactivés par défaut, secrets dans le gestionnaire d'identifiants de Windows ; vérifiés sur un faux serveur local, jamais sur un vrai.

**Toujours bloqué par tes décisions ou tes pièces** : lot 9, Pingen et Apicrypt réels, formulaire de feuille de soins, modèle de CRBO et pictogrammes.

---

## Plan de la nuit du 12/11/2026

**État des lieux au départ**
- Brief : doc en révision 50, identique à `docs/BRIEF.md` → aucune synchronisation.
- Code : aucun. Dossier sans dépôt git, `.venv` vide (Python 3.14.6), `docs/QUESTIONS.md` vide.
- `CLAUDE.md` n'a pas de section « Prochaines étapes » : je suis l'ordre des lots du brief §12.
- Le brief §1 demande questions + plan validé avant le premier code ; la consigne de ce soir
  est de démarrer tout de suite. J'applique donc l'architecture proposée au brief §11
  (résumée dans `docs/ARCHITECTURE.md`) et je range tout ce qui t'appartient dans
  `QUESTIONS_MATIN.md`.

**Ordre de travail** (ce qui débloque le plus d'abord)
1. Dépôt git, branche `nuit-2026-11-12`, squelette Django, dépendances. _(moi)_
2. En parallèle :
   - `regles/` — tarifs, déplacement, circuits de facturation, module pur (cœur du lot 2) ;
   - `apps/socle` — connexion, verrouillage, paramètres du cabinet, journal d'audit, gabarit maître-détail (lot 0) ;
   - `apps/sauvegarde` + `apps/documents` — sauvegarde chiffrée et restauration, essai PDF (lot 0).
3. Lot 1 — référentiels : modèles, écran maître-détail avec édition en ligne, import CSV dédoublonné.
4. Lot 2 — visites, actes, nomenclature et tarifs datés branchés sur `regles/`.
5. Lot 3 — factures (ticket modérateur, total), numérotation, avoirs, PDF, envoi simulé.
6. Si le temps le permet : règles pures du lot 4 (calendrier de relance, rapprochement).

**Règles que je m'applique**
- Aucune donnée réelle, aucun appel payant, aucun envoi réel : simulation partout.
- Un commit par tâche, toute la suite pytest verte avant chaque commit, pas de `git push`.
- Je ne modifie ni `CLAUDE.md` ni `docs/BRIEF.md`.

---

## Déroulé

| Étape | Tâche | Résultat |
| --- | --- | --- |
| 1 | Dépôt git, branche `nuit-2026-11-12`, squelette Django, `docs/ARCHITECTURE.md` | Commits `f60880e`, `3c7d5da` |
| 2 | Dépendances installées dans `.venv` (Django 5.2.19, waitress, whitenoise, cryptography, keyring, pytest) | Très lent sur le Drive, voir Q4 |
| 3 | HTMX 2.0.4 embarqué (`static/vendor/htmx.min.js`) ; grille FNO du 23/02/2026 transcrite dans `apps/actes/donnees/grille_fno_2026-02-23.json` (30 actes, tarif = coef × 2,60 et parts = tarif vérifiés ligne à ligne) | À commiter avec le lot 2 |
| 4 | `regles/` — tarifs, déplacement, circuits (module pur, sous-agent, relu) | Commit `3857357`, 255 tests verts : 88,37 € = 53,02 + 35,35 ; 61,85 € ; IK 9,88 € ; 277,49 € ; circuits A–F |
| 5 | `apps/referentiels/models.py` + migration (Lieu, EntiteFacturation, Contact, Patient, liaisons) _(moi)_ | Écrit, tests à lancer quand le socle est livré |
| 5 bis | Référentiels commités | Commit `51cf77f`, 31 tests verts |
| 6 | `apps/sauvegarde` + `apps/documents` (sous-agent, chiffrement relu ligne à ligne) | Commit `7df4b97`, 126 tests verts. Preuves : aller-retour sauvegarde → restauration identique ; `sorties/essai.pdf` (1 page A4, 60 481 octets, produit avec Chrome, Edge absent de ce poste) |
| 7 | `apps/socle` — premier compte, connexion, verrouillage, paramètres du cabinet, journal en ajout seul, tâches, gabarit maître-détail, édition en ligne, `manage.py lancer` sur 127.0.0.1 (sous-agent, middleware relu) | Commit `8cafeab`, 72 tests. Preuves : `sorties/lot0-accueil.png`, `sorties/lot0-parametres.png` |
| 8 | `apps/actes` — Nomenclature, GrilleTarifaire, TarifActe, Visite, Acte, NoteSeance, services, `charger_grille` (sous-agent, services relus) | Commit `d94e4a0`, 52 tests : critères du lot 2 vérifiés en base |
| 9 | Avertissements « disque non chiffré » et « sauvegarde en retard » branchés sur l'accueil _(moi)_ | Commit `97b9e7b` |
| 10 | Règles pures du lot 4 : `regles/relances.py`, `rapprochement.py`, `releves.py` (sous-agent) | Commit `1976c06`, 198 tests : relances à J+30/45/60/75/90, arrêt au paiement, virement CPAM groupé retrouvé, OFX et CSV lus |
| 11 | Interruption (limite d'utilisation du compte) puis reprise des trois sous-agents arrêtés | Rien de perdu |
| 12 | Documents, envois et connecteurs simulés — lot 3a (sous-agent, `expedier` relu) | Commit `e2ac68e`, 120 tests : rien ne part sans confirmation, attente du réseau, jamais deux envois, simulation seulement |
| 13 | Import CSV dédoublonné + jeu de données fictives — lot 1 (sous-agent ; essai de bout en bout refait par moi dans un dossier temporaire) | Commit `c851ecc`, 38 tests : 10 + 17 + 29 lignes lues, doublons reconnus, 2 lignes écartées avec leur motif, second import sans effet |
| 14 | Écrans maître-détail des référentiels + tâches « coordonnées manquantes » + « Médecins à appeler » — lot 1 (sous-agent, capture relue) | Commit `543b93c`, 54 tests. Preuves : `sorties/lot1-fiche-patient.png`, `lot1-fiche-lieu.png`, `lot1-fiche-medecins.png` |
| 15 | Corrections de modèle signalées par la revue : lien archivé exclu du destinataire des factures ; rattachement contact-lieu archivable _(moi)_ | Commit `1ef8a0a` |
| 16 | Règles pures du lot 5 : contrôle des ordonnances, courrier unique par médecin, suivi (sous-agent) | Commit `b1f340d`, 130 tests : un seul courrier pour trois patients, aucune date imposée (modèle verrouillé) |
| 17 | Écrans visites, actes, tarifs et veille mensuelle — lot 2 (sous-agent, capture relue) | Commit `b816c4f`, 54 tests. Preuves : `sorties/lot2-fiche-visite.png`, `lot2-fiche-visite-complete.png` (trois actes D, E, F ; 277,49 € ; un seul porteur) |
| 18 | Lien « Visites » et historique des actes sur la fiche patient _(moi)_ | Commit suivant, 3 tests |
| 19 | Factures, créances, numérotation, avoirs, PDF, envoi simulé — lot 3 (sous-agent, numérotation et émission relues) | Commit `b8e8828`, 69 tests. Preuve : `sorties/lot3-facture-fictive.pdf` (facture fictive de 40,30 € avec déplacement) |
| 20 | Ordonnances : capture, contrôle, demande unique par médecin, tâche d'appel, suivi, réception — lot 5 (sous-agent, préparation d'envoi relue) | Commit `e7f5dbb`, 48 tests : trois patients → une seule demande ; sans e-mail ni Apicrypt → tâche d'appel, puis envoi « à confirmer » dès l'adresse saisie |
| 21 | Relevés, paiements, rapprochement, chèques, soldes, synthèses — lot 4a (sous-agent) | Commit `8701a79`, 48 tests (le message de commit dit 77 par erreur) : sur un relevé OFX fictif, chaque virement nominatif trouve sa facture et le virement CPAM groupé sa combinaison ; rien n'est rapproché sans validation |
| 22 | Écrans de facturation : à facturer, aperçu, émission confirmée, envoi, avoir, attestations, créances, paramètres — lot 3c (sous-agent, capture relue) | Commit `4c579ea`, 29 tests. Preuves : `sorties/lot3-tableau-facturation.png`, `lot3-apercu-brouillon.png`, `lot3-apercu-envoi.png` |
| 23 | Correction : une facture redevient « envoyée » quand son rapprochement est annulé, feuille de soins sans objet _(moi)_ | Commit `a1d9860` |
| 24 | Écrans des ordonnances : capture (caméra, fichier, glisser-déposer), redressement pour Soins 2000, liste de contrôle, demandes aux médecins, fiche d'appel, suivi, réception — lot 5 (sous-agent, capture relue, vérifié par moi dans une copie isolée du dépôt) | Commit `0556b38`, 25 tests. Preuves : `sorties/lot5-controle-ordonnance.png`, `lot5-demande-medecin.png` (+ pages entières). Non vérifiable sans vrai navigateur : caméra, glisser-déposer, rotation et recadrage au doigt |
| 25 | Factures d'établissement par patient et mensuelles multi-entités — lot 6 (sous-agent, capture relue) | Commit `f09a2ac`, 38 tests. Critère : un mois fictif EHPAD + SMR → deux factures, 325,20 € et 189,12 € (somme 514,32 € = somme des parts établissement). Preuves : `sorties/lot6-facture-mensuelle-fictive.pdf`, `lot6-etablissements.png` |
| 26 | Relances et recouvrement : calendrier, lot, mise en demeure, arrêts, décisions, export du dossier, revue hebdomadaire — lot 4b (sous-agent) | Commit `e19aaa5`, 69 tests. Critère : étapes à J+30, J+45, J+60, J+75, fin à J+90 ; un paiement rapproché à J+50 annule la relance préparée. Preuve : `sorties/lot4-mise-en-demeure-fictive.pdf` |
| 27 | Relances des factures d'établissement (e-mail de facturation, sans contact) + annulation automatique d'un envoi (sous-agent) | Commit `90c4640`, 9 tests de plus |
| 28 | Fiche de saisie Soins 2000 en quatorze étapes, liste du soir, statuts — lot 8 (sous-agent, capture relue) | Commit `9b9edec`, 61 tests : chaque valeur de l'annexe A à la bonne étape ; le code CPS n'est ni demandé ni stocké. Preuves : `sorties/lot8-fiche-saisie.png`, `lot8-liste-du-soir.png` |
| 29 | Navigation sur une ligne (menu « Plus »), lien Soins 2000, test de paiements ajusté, liste des fonctions d'entretien périodique dans les réglages _(moi)_ | Commits `f9fffb3`, `0846712`, `ff0171d` |
| 30 | CRBO de déglutition : formulaire tactile, schéma versionné, PDF, envoi, fiche-patient — lot 7 (sous-agent, capture relue) | Commit `983e07e`, 141 tests : toutes les rubriques de l'annexe B dans le PDF ; pictogrammes entourés exactement ceux choisis. Preuves : `sorties/lot7-crbo-fictif.pdf`, `lot7-fiche-patient-fictive.pdf`, `lot7-formulaire-bilan.png` |
| 31 | `openpyxl` installé pour lire les couleurs du classeur de suivi _(moi)_ | Commit `13ebd73` |
| 32 | Seconde interruption (limite d'utilisation) puis reprise des trois sous-agents arrêtés | Rien de perdu |
| 33 | Suite complète sur une copie isolée du dépôt _(moi)_ | 1641 tests verts |
| 34 | Écrans de la revue hebdomadaire, des créances, des encaissements, des paiements et des réglages — lot 4c (sous-agent, capture relue) | Commit `d95a7bf`, 34 tests. Preuves : `sorties/lot4-revue-hebdomadaire.png`, `lot4-rapprochement.png`, `lot4-relances-a-valider.png` |
| 35 | Reprise du classeur de suivi sur un classeur fictif — lot 4d (sous-agent) | Commit `93cf989`, 57 tests : 30 lignes lues, 18 factures reprises, 5 terminées non reprises, 6 écartées avec leur motif. Preuves : `sorties/lot4-classeur-fictif.xlsx`, `lot4-rapport-reprise.txt` |
| 36 | Entretien périodique au démarrage puis toutes les 15 minutes, sauvegarde quotidienne automatique et son écran, export complet des données d'un patient (sous-agent) ; lien « Sauvegarde » dans le menu « Plus » _(moi)_ | Commit `06f2651`, 357 tests socle, sauvegarde et référentiels verts. `manage.py entretien` sur une base vide : 11 fonctions, aucune erreur |
| 37 | Module « Demandes » (brief §6.2) : saisie rapide, bilans en attente par lieu, visite créée en choisissant un jour, e-mail d'annonce listant les pièces à préparer (sous-agent, capture relue) ; test de couverture des URL adapté et signalement des demandes anciennes branché sur l'entretien _(moi)_ | Commit `1499da8`, 37 tests. Preuves : `sorties/demandes-en-attente.png`, `demandes-annonce-visite.png` |
| 38 | Scénario de bout en bout sur tous les lots, parcours de 529 adresses sans erreur, jeu de démonstration fictif `manage.py demonstration` (sous-agent) | Commit `53a2096`, 12 tests + 5 tests en attente pour les 5 défauts d'enchaînement trouvés |
| 39 | Trois défauts corrigés : lien « Créances et encaissements » dans le menu ; nom du payeur retiré des libellés de tâches ; jeu fictif indépendant de la date du jour _(moi)_ | Commit `654bbf9` |
| 40 | Annuaire Santé interrogé en local : import en flux des deux fichiers publics, recherche, proposition sur la fiche d'appel et la fiche contact, reprise champ par champ sur clic (sous-agent) | Commit `4e44a4a`, 303 tests référentiels, ordonnances et connecteurs verts. Aucun téléchargement fait : les deux fichiers se téléchargent à la main depuis data.gouv.fr (`manage.py importer_annuaire --help`) |
| 41 | Défaut n° 1 du scénario : proposition « facture entière » quand un virement règle une facture à plusieurs actes (sous-agent) | Commit `730197e`, 37 tests de plus |
| 42 | Défaut n° 2 du scénario : un acte dont l'ordonnance de régularisation est reçue garde une issue (tâche, proposition de facture totale sur confirmation) ; recontrôle automatique quand un paramètre de contrôle change (sous-agent) | Commit `d4e5977`, 8 tests de plus |
| 43 | Suite complète sur l'état final _(moi)_ | **1946 tests verts, 1 en attente** (Q8 decies) |

**À faire par toi** :
- un processus `python.exe` (PID 14716), resté bloqué après un test d'un sous-agent, tourne encore : le sous-agent n'a pas eu le droit de l'arrêter et je ne l'ai pas fait à sa place. Il s'arrête par le Gestionnaire des tâches ;
- le dossier `%LOCALAPPDATA%\OrthoGestion` existe depuis 11:58 avec une base vide et une clé de session, créées par un essai de développement : à supprimer avant le premier usage réel, pour repartir d'un dossier neuf.

**Pour essayer l'application** (données entièrement fictives, jamais le dossier par défaut) :
```
set ORTHO_DATA_DIR=C:\Temp\ortho-demo
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py demonstration
.venv\Scripts\python.exe manage.py lancer
```
La commande `demonstration` affiche une seule fois le mot de passe du compte « demonstration ».

**Lot 4 : terminé.**

**Lots 7 et 8 : terminés.** Le lot 7 attend trois pièces de ta part : le modèle de CRBO, les images des pictogrammes, les libellés des trois textures.

**Lot 6 : terminé.** **Lot 4 : données et services terminés**, écrans en cours ; reste la reprise du classeur de suivi (annexe F), qui demande une bibliothèque de lecture de tableur.

**À corriger par moi** : la barre de navigation passe sur deux lignes à 1440 px depuis l'ajout des liens Visites, Facturation et Ordonnances.

**Lot 5 : terminé côté code** — à essayer sur la Surface pour la caméra et le recadrage tactile ; l'issue du courrier dépend de la réponse de la CPAM (Q8 quinquies).

**Lot 3 : terminé** (il reste le remplissage du formulaire PDF de feuille de soins, qui attend le formulaire).

**Lot 2 : terminé.** **Lot 3 : critères vérifiés** (35,35 € ; 88,37 € ; ALD sans facture avec créance CPAM de 88,37 € ; référence dans l'objet et le corps ; numéros sans trou) — écrans en cours.

**Lot 1 : terminé** — import sans doublon avec rapport, édition en ligne qui survit au rechargement. Reste mineur : bouton « retirer un contact d'un lieu » (le champ existe désormais).

**Lot 0 : terminé** — l'application démarre, une sauvegarde se restaure, un PDF d'essai sort (à rejouer sur la Surface avec Edge).
**Lot 2 : couche calcul terminée** — reste l'écran de saisie des visites et des actes.
