# Questions du matin

Réponds sous chaque question par une ligne `RÉPONSE : …`. À la prochaine session,
j'applique la décision et je déplace la question dans « Traitées ».

## En attente

### Q1 — Architecture appliquée sans validation préalable
- **Contexte.** Le brief §1 demande un plan validé avant le premier code ; tu m'as demandé
  de démarrer tout de suite. J'ai appliqué la proposition du brief §11 telle quelle.
- **Ce qui est fait.** Django 5.2 LTS, SQLite, HTMX embarqué, waitress sur `127.0.0.1`,
  règles de gestion dans un module pur `regles/`. Détail : `docs/ARCHITECTURE.md`.
- **Recommandation.** Valider tel quel. Rien n'est irréversible à ce stade.
- **Fichiers.** `docs/ARCHITECTURE.md`, `config/settings.py`, `requirements.txt`.

- Réponse : Oui go on valide

### Q1 bis — Le brief parle d'une Surface Pro 13 pouces, tu m'as demandé une Surface Pro 4
- **Contexte.** Le brief §3 décrit « Surface Pro, écran tactile 13 pouces, 2880 × 1920 ».
  Le 13/11 tu m'as demandé une interface pour une **Surface Pro 4** (12,3 pouces,
  2736 × 1824, Windows 10). Les deux sont au format 3:2 ; à l'échelle 200 % la page fait
  environ 1368 × 912 px sur la Surface Pro 4 contre 1440 × 960.
- **Ce qui est fait.** Le nouvel habillage (`static/css/theme.css`) est conçu et vérifié à
  1368 × 912 en paysage et 912 × 1368 en portrait.
- **À faire de ton côté.** Corriger le matériel dans le doc du brief (§3), que je ne modifie
  jamais à la main.
  
  Réponse : voici le modele MS Surface Pro 10 5G U7 32/512Go platine référence constructeur :EP2-14826

### Q2 — `CLAUDE.md` importe le brief, alors que le brief dit de ne pas l'importer
- **Contexte.** Le brief §1 dit : « Cite donc le brief par son chemin, sans l'importer »
  et vise moins de 200 lignes. `CLAUDE.md` contient `@docs/BRIEF.md` : 75 Ko chargés à
  chaque session et dans chaque sous-agent.
- **Options.** (a) Garder l'import. (b) Remplacer `@docs/BRIEF.md` par un simple renvoi
  `docs/BRIEF.md` et ajouter les commandes de test et de lancement.
- **Recommandation.** (b). Je n'ai pas touché à `CLAUDE.md` ; je peux proposer le texte.

Réponse : Actualise le brief sans souci tout est synchro

### Q3 — Fichiers `.claude/` hérités du projet « Papier Peint »
- **Contexte.** `.claude/commands/sync-brief.md` pointe vers l'artifact « Brief Catalogue
  Papier Peint » et réécrirait `CLAUDE.md` avec le brief de l'autre projet si on lançait
  `/sync-brief`. `.claude/settings.local.json` ne contient que des autorisations de
  l'autre projet. Le modèle de travail de nuit parle de « plateformes de vente » et de
  « Prochaines étapes » qui n'existent pas ici.
- **Recommandation.** Supprimer `sync-brief.md` (la procédure de `CLAUDE.md` suffit) et
  repartir d'un `settings.local.json` vide. Je n'ai rien supprimé : ces fichiers ne sont
  pas de moi.
  
  Réponse : je developpe ces 2 projets en parrallele donc il faut creer sa propre syncrho et son propre envirronement indépendant de l'autre

### Q4 — Dépôt git et environnement Python sur le Drive partagé
- **Contexte.** Le projet est dans `G:\Drive partagés\…`. Git et le `.venv` y fonctionnent
  mais lentement (l'installation des dépendances a pris plusieurs minutes), et Google
  Drive synchronise `.git` et `.venv` fichier par fichier.
- **Ce qui est fait.** La base SQLite et les documents sont hors du Drive
  (`%LOCALAPPDATA%\OrthoGestion`), comme l'exige le brief §10.
- **Options.** (a) Rester sur le Drive. (b) Déplacer le dépôt sur un disque local et
  pousser vers un dépôt distant privé pour la sauvegarde du code.
- **Recommandation.** (b), au moins pour `.venv`.

Réponse : Oui (b) mais attention je suis novice, je ne maitrise rien de cette technologie et la je developpe sur un envirronement de test et ensuite je devrais déployer le logiciel vers la surface

### Q5 — Edge absent de ce poste de développement
- **Contexte.** Le brief §11 prévoit de produire les PDF avec Edge. Ce poste (SRV1) n'a
  que Chrome. Le code cherche Edge puis Chrome ; l'essai PDF de cette nuit est fait avec Chrome.
- **À faire de ton côté.** Rejouer l'essai sur la Surface (`manage.py essai_pdf`).

Réponse : On fait avec Chrome partout

### Q6 — Quel acte porte le déplacement quand les circuits diffèrent ?
- **Contexte.** Le brief §7 dit :  «un seul déplacement par visite, porté de préférence par un
  acte dont l'ordonnance mentionne à domicile ». Il ne dit pas quoi faire si cet acte est
  en attente (circuit E) alors qu'un autre acte de la visite est déjà facturable : le
  déplacement reste alors bloqué avec l'acte en attente.
- **Options.** (a) Ne regarder que la mention « à domicile » (fait cette nuit). (b) À mention
  égale, préférer un acte facturable (C, D, A, B) à un acte en attente. (c) Préférer un acte
  pris en charge par l'Assurance Maladie à un acte facturé au payeur.
- **Recommandation.** (b). Fichiers : `regles/deplacement.py`, `apps/actes/services.py`.

Réponse : il ne faut jamais choisir un acte qui est dans le circuit E pour facturer les élements, creer une case a cocher "facturer les IK/IFA sur ce patient" 

### Q7 — Peut-on encore corriger la saisie d'un acte déjà facturé ?
- **Contexte.** Une facture émise est figée (brief §7). L'acte porte un champ `fige_le` : il
  n'est plus recalculé, mais rien n'empêche encore de modifier sa saisie.
- **Recommandation.** Bloquer la modification d'un acte figé ; toute correction passe par un
  avoir puis une nouvelle facture. Je l'appliquerai au lot 3 sauf avis contraire.
			
  Réponse : Donne plus de précision stp

### Q8 — En-têtes réels des exports CSV du Google Sheet
- **Contexte.** L'import initial (lot 1) doit lire les onglets Établissements, Contacts et
  Patients. Je n'ai que les noms de champs du schéma draw.io (`Nom_Affichage`, `Nom_Simple`,
  `Adresse_CP`, `Medecin_Traitant`…). L'import accepte ces noms et des synonymes.
- **À fournir.** La première ligne de chaque onglet (sans données), ou un export aux noms
  remplacés (brief §14, pièces à joindre).
  
  Réponse : je n'ai pas de donnée pour l'instant c'est un developpement from scratch, j'ai juste des données brute

### Q8 bis — Import : trois règles à trancher
- **Identifiant d'origine.** Aucun champ ne garde l'`ID` du Google Sheet : les références
  par ID entre onglets ne se résolvent que si les onglets sont importés ensemble.
  Recommandation : importer les trois onglets en une fois (suffisant pour un import
  initial) ; sinon j'ajoute un champ `identifiant_origine`.
- **Homonyme sans date de naissance.** Un patient sans date de naissance, homonyme d'un
  patient qui en a une, est créé avec un avertissement. Faut-il le traiter comme doublon ?
- **Format ADELI.** Le contrôle exige 9 chiffres ; s'il existe des numéros avec lettres,
  ils seraient vidés à l'import (et signalés).
- Fichier : `apps/referentiels/importation.py`.

Réponse : Tout doit fonctionner de maniere autonome sans gsheet sans rien

### Q8 ter — Trois gardes d'interface ajoutées aux écrans des référentiels
- Un lieu qui a encore des patients actifs ne peut pas être archivé.
- Le premier payeur lié à un patient devient son payeur par défaut.
- Changer le lieu de vie d'un patient retire son entité de facturation (elle appartenait à
  l'ancien lieu).
- **Recommandation.** Garder les trois. Fichier : `apps/referentiels/views.py`.

Réponse : OK

### Q8 quater — Module « Demandes » (brief §6.2) : fait cette nuit, trois points à valider
- **Contexte.** Le §12 ne rattachait ce module à aucun lot ; je l'ai traité après le lot 5.
- **Dotation globale.** Dans un lieu en dotation globale, l'e-mail d'annonce ne demande ni
  carte Vitale ni coordonnées du payeur, puisque l'établissement paie. D'accord ?
 Réponse : Oui tout a fait
  
- **Rapprochement ordonnance ↔ demande.** Une ordonnance importée depuis l'écran des
  ordonnances (et non depuis la demande) n'est pas rattachée d'office à la demande du même
  patient. Faut-il le faire automatiquement ?
 Réponse : oui
  
- **Textes de l'annonce.** Rédigés par moi, modifiables dans les paramètres.
- Fichiers : `apps/actes/demandes.py`, `templates/actes/annonce_visite.html`.


### Q8 quinquies — Ordonnances : une incohérence du brief et deux règles manquantes
- **Incohérence.** Le courrier demande une ordonnance de régularisation datée du jour où le
  médecin la rédige, donc après l'acte. Tant que la CPAM n'a pas dit qu'elle l'accepte
  (brief §14, première question), cette ordonnance est classée « datée après l'acte » et
  l'acte reste en attente. Le paramètre `regularisation_posterieure_acceptee` est à « non »
  par prudence. **C'est la question à poser à la CPAM en priorité.**
  Réponse : Lorsque l'ordonnance n'est pas conforme je n'envoit pas la facturation via soins 2000, lorsque je recois la nouvelle ordo, je met une date postérieure.
    
- **Ce que fait l'application en attendant** (corrigé cette nuit) : l'acte reçoit une tâche
  « en attente de la décision de la CPAM », et la facture totale au payeur t'est proposée
  dès la réception de l'ordonnance — toujours sur ta confirmation. Le jour où tu passes le
  paramètre à « oui », les ordonnances déjà reçues sont recontrôlées d'elles-mêmes et les
  actes se débloquent.
  Réponse : Voir réponse précédente ce cas ne doit plus apparaitre
  
- **À confirmer.** Proposer la facture totale dès la réception de l'ordonnance de
  régularisation (fait), ou seulement après le second délai ?
    Réponse : Voir réponse précédente ce cas ne doit plus apparaitre
  
- **Acte déjà basculé vers le payeur.** Si tu cliques « Contrôler » sur son ordonnance avant
  que la facture soit émise, l'acte repart vers l'Assurance Maladie. Faut-il l'empêcher ?
  
  Réponse : L'acte ne part jamais vers l'assurance maladie si l'ordo n'est pas conforme.
  
- **Défauts de date.** Une ordonnance datée après l'acte ou le jour même ne se corrige qu'en
  l'antidatant : le courrier ne le demande donc jamais. Un patient qui n'a que ce défaut ne
  figure pas dans le courrier.

  
- **Patient à domicile.** Le courrier commence par « À la demande de [établissement] » :
  que faut-il écrire quand la demande vient d'un aidant ?
  
  Réponse : De quel courrier parle tu ? si c'est pour la facturation d'un patient à domicile, on écrit juste "vous trouverez ci joint la facture ...."
  
- **ALD lue sur l'ordonnance.** Si l'on décide de reprendre l'ALD de l'ordonnance quand la
  fiche dit « inconnue », faut-il aussi mettre à jour la fiche patient ?
  Réopnse : Non
  
- **Accès direct et ALD inconnue.** Un acte en accès direct dont l'ALD est « à préciser »
  n'entre dans aucune demande (il n'y a pas d'ordonnance à demander). Faut-il poser la
  question ALD au médecin traitant ?
  Réponse : C'est quoi un acte en acces direct ?
  
- **Canaux vers le médecin.** Seuls Apicrypt et l'e-mail sont proposés pour l'instant ; un
  canal préféré « courrier » ou « MSSanté » retombe sur cet ordre. Faut-il envoyer la
  demande par courrier postal (Pingen) quand c'est le canal préféré ?
  Réponse : Oui pour chaque medecin je doit rentrer l'ordre de préférence de l'envoi des communications, par défaut, c'est e-mail, Apicrypt, mssanté, puis courrier, mais je dois pouvoir le changer
  
- **Ordonnance reçue avant la visite.** J'ai ajouté le champ « acte prévu » sur
  l'ordonnance : sans lui, rien n'indique quel intitulé demander au médecin.
- Fichiers : `regles/ordonnances.py`, `regles/demandes_medecin.py`, `apps/ordonnances/`.


### Q8 sexies — Facturation : cinq choix à confirmer
- **Numérotation.** La séquence continue d'une année sur l'autre ; l'année n'est qu'un
  préfixe (`2026-0001`, puis `2027-0002`). Format et numéro de départ restent à fixer pour
  continuer ta série actuelle (brief §14). Les avoirs ont leur propre série (`AV-…`).
  Réponse : Pas d'avoir
  
- **Avoir.** Toujours total (jamais partiel), et refusé sur une facture déjà payée (il
  faudrait rembourser : c'est un trop-perçu).
  Réponse : Jamais d'avoir
  
- **Attestation obtenue après une facture totale.** La bascule vers l'Assurance Maladie
  (avoir puis nouvelle facturation) est proposée, jamais automatique. Si l'acte quitte le
  circuit F autrement (carte Vitale saisie après coup), la demande d'attestation reste
  « demandée » : faut-il un statut « sans objet » ?
- **Regroupement.** Par défaut une facture par patient, payeur et jour d'acte ; la période
  de regroupement est un paramètre.
  Réponse : Oui
  
- **Textes des e-mails de facture.** Rédigés par moi en attendant tes messages actuels.
- Fichiers : `apps/facturation/services.py`, `numerotation.py`, `messages.py`.


### Q8 septies — Factures d'établissement : quatre points
- **Rattachement EHPAD / SMR** (question du brief §14). Sur un site à plusieurs entités, un
  patient sans entité de facturation est signalé « à rattacher » et reste hors facture
  tant que sa fiche ne le dit pas. Est-ce le bon fonctionnement ?
  Réponse : Oui, il faut demander le choix en mode popup il ne faut laisser de coté le sujet mais forcer le choix du user 
  
- **Colonnes de l'ancien modèle.** « Part Sécurité sociale », « part mutuelle » et « passage
  Vitale » ne sont pas reprises sur la facture d'établissement (brief §14). À garder ?
  Réponse : ce n'est pas mettre mais uniquement pour les dotations globales
  
- **Série de numéros.** La même que pour les factures des patients.
- **Virement d'une facture mensuelle.** Corrigé cette nuit : un virement du montant de la
  facture qui cite son numéro, le patient, le payeur ou l'établissement est proposé pour la
  facture entière. Point de vigilance : un nom d'entité trop générique (« EHPAD ») peut
  faire proposer la facture d'un autre site de même montant ; tu valides toujours.
  Réponse : Ok je ferais attention
  
- Fichiers : `apps/facturation/etablissements.py`, `regles/rapprochement.py`.


### Q8 decies — Reprise du classeur de suivi : quatre points
- **Relancer une facture reprise par e-mail.** Une facture reprise n'a pas de PDF dans le
  logiciel ; les relances 1 et 2 (par e-mail, facture jointe) ne peuvent donc pas partir.
  Options : (a) joindre le PDF d'origine à la main sur la facture reprise ; (b) envoyer
  l'e-mail sans pièce jointe ; (c) produire un récapitulatif. Recommandation : (a), sinon (b).

  
- **Type des factures du classeur.** Ticket modérateur ou montant total ? Le classeur ne le
  dit pas ; la tâche « feuille de soins » ne s'ouvre donc pas au paiement d'une facture reprise.
    
- **Rose pâle et gris clair** (question du brief §14) : reprises avec leurs relances
  suspendues et une tâche « statut à préciser ».
- **« PAYE SS » ou une date dans la colonne « payée »** : la ligne n'est pas reprise, même
  si elle est rouge ou orange. À confirmer.
- **En-têtes du vrai classeur** : lus par synonymes ; à vérifier au premier essai en
  `--dry-run` (`manage.py reprendre_classeur FICHIER --dry-run`).
- Fichier : `apps/facturation/reprise.py`. Preuves : `sorties/lot4-classeur-fictif.xlsx`,
  `sorties/lot4-rapport-reprise.txt`.
  
  Réponse : C'est quoi une facture reprise ?

### Q8 nonies — Compte rendu de bilan : ce que j'ai dû poser provisoirement
- **E-mail ordinaire pour un CRBO.** Le brief §10 vise Apicrypt ou MSSanté, sinon le
  courrier. L'e-mail ordinaire est proposé en dernier, avec un avertissement et une case de
  confirmation à cocher deux fois ; dans ce cas ni l'objet ni le corps ne nomment le
  patient. Faut-il l'interdire tout à fait ?
  Réponse : Non arrete d'etre trop extreme dans le respect des loies, l'ordre est celui determiné dans la fiche medecin, par défaut : voir Q8 quinquies
  
 
- **Listes absentes du brief.** Sévérité de la dysphagie : légère / modérée / sévère.
  Trois textures : normale / hachée / mixée. À remplacer par tes libellés.

  
- **« Transport laryngé »** (défauts retenus, annexe B) : recopié tel quel ; à vérifier, ce
  pourrait être « transport lingual ».
- **Correspondance bilan → fiche-patient.** Les douze rubriques de la fiche sont réparties
  entre les dix stratégies du bilan (autres boissons = aides à la boisson ; manœuvres =
  commentaires spécifiques ; autres stratégies = aides au repas, autonomie, plaisir
  alimentaire). À valider par l'orthophoniste.
- **Pièces attendues.** Le modèle de CRBO (la mise en page actuelle est sobre, pas encore
  fidèle au modèle) et les images des pictogrammes (vignettes provisoires en attendant).
- Fichiers : `apps/bilans/schema.py`, `apps/bilans/fiche.py`.

  Réponse : le template a reproduire est G:\Drive partagés\Orthophonie\ERP\templates\bilans\crbo.docx

Réponse : En suspens conserve cette question en attente

### Q8 octies — Soins 2000 : deux cas que l'annexe A ne décrit pas
- **Accès direct.** Sans ordonnance ni prescripteur, que saisir aux étapes 4, 5, 6 et 8 ?
  La fiche affiche « Accès direct : sans ordonnance » en attendant.
- **Attestation de droits sans carte Vitale.** Les étapes 1 à 3 supposent une lecture de
  carte ; la fiche n'affiche que la consigne SCOR de l'étape 14. Quelle est la saisie réelle ?
- Fichier : `apps/soins2000/fiche.py`.

Réponse : On passe juste la carte vitale pour facturer en dégradé plus tard quand on aura l'ordonnance

### Q9 — Relances : rattrapage et cas limites
- **Payeur sans e-mail aux relances 1 et 2.** Le calendrier ne prévoit que l'e-mail (et le
  SMS) : la relance est signalée et le courrier postal proposé, envoyé seulement si tu le
  choisis. Faut-il un repli automatique sur le courrier ?
  
  Réponse : Il faut que l'utilisateur cherche les coordonées email et SMS d'une personne ou choisisse sciament le courrier
  
- **Après un décès.** Les relances sont suspendues et une décision est demandée (abandon ou
  action en justice). Faut-il prévoir une suite vers la succession ou le notaire ?
  
  Réponse : oui ca doit partir vers le notaire
  
- **Date de la mise en demeure.** La lettre est datée du jour où elle est préparée ; si elle
  est validée un autre jour, il faut la préparer de nouveau. Le délai de 15 jours court
  depuis cette date.
  
  Réponse : date ou l'utilisateur appui sur le bouton de l'envoi
  
- **Écart minimal entre deux relances.** Si la relance 1 part en retard (revue hebdomadaire
  à J+44), la relance 2 ne part pas le lendemain : j'impose un écart minimal, 7 jours par
  défaut. Valeur à confirmer.
  
  Réponse : Oui pour les délais prend 10 jours calendaires pas d'envoi le dimanche.
  
- **Mise en demeure sous le seuil.** Sous le montant minimal, l'application propose
  l'abandon. Faut-il pouvoir envoyer quand même la mise en demeure si tu refuses l'abandon ?
  Recommandation : oui, sur décision explicite.
  
  Réponse : Non on continue mais uniquement par des voies gratuites, indéfiniment, il faut prévoir l'envoi d'un email via gmail
  
- **Prescription.** Durée (2 ans ?) et préavis de l'alerte à confirmer (brief §7, règle 7).
- Fichier : `regles/relances.py`.

Réponse : indéfiniment tant que l'utilisateur n'a pas décider de stopper le process



### Q10 — Sécurité des comptes
- **Tentatives de mot de passe.** Les échecs sont journalisés mais rien ne limite le nombre
  d'essais. Recommandation : temporisation croissante après 5 échecs.
- **Second compte.** Le premier compte créé est administrateur ; le second se crée pour
  l'instant dans l'admin Django. Faut-il un écran dédié ?
- Fichiers : `apps/socle/views.py`, `apps/socle/middleware.py`.

Franchement pas besoin de mot de passe et de login pour l'instant 

## Décisions provisoires prises cette nuit

Toutes marquées `# DÉCISION PROVISOIRE` dans le code et faciles à changer.

- **P1 — Bascule E → F jamais automatique.** Le brief §6.3 dit que l'application
  « propose » de facturer le payeur après le second délai. Le circuit ne passe donc à F
  que si l'utilisatrice l'a validé (`bascule_payeur_decidee`). `regles/circuits.py`.
- **P2 — ALD en accès direct.** Sans ordonnance, il n'y a pas de zone ALD à comparer à la
  fiche. Provisoirement : fiche « oui » + soin déclaré en rapport → circuit C ; fiche
  « non » → D ; fiche « inconnue » → E (ALD à préciser). `regles/circuits.py`.
- **P3 — IFN et IFS possibles en même temps** (acte AMO 15,6/15,7 dans les 35 jours après
  une hospitalisation) : IFN retenue. Montants identiques aujourd'hui (4 €).
  `regles/deplacement.py`.
- **P4 — Indemnités de déplacement en circuit D** : 60 % CPAM, 40 % payeur, comme proposé
  au brief §7 (question déjà listée au §14). Paramètre `taux_part_obligatoire_indemnites`.
- **P5 — Clé de session Django** dans `%LOCALAPPDATA%\OrthoGestion\cle_session.txt`
  (hors dépôt), en attendant le gestionnaire d'identifiants de Windows. `config/settings.py`.
- **P6 — Codes de nomenclature.** La NGAP n'a pas de code d'acte et un même coefficient de
  renouvellement (23,79) sert à deux bilans : j'ai créé des codes internes lisibles
  (`BILAN_OMF_ORALITE`, `REEDUC_DYSPHAGIES`…). `apps/actes/donnees/grille_fno_2026-02-23.json`.
- **P7 — Grille tarifaire d'amorçage.** Transcrite depuis l'affiche FNO citée au brief ;
  à relire contre la source avant tout usage réel.
- **P8 — Une grille chargée mais pas encore validée s'applique quand même.** Sinon aucun
  acte ne se calculerait après le chargement. La validation manuelle (`validee_le`) reste à
  faire dans l'écran des paramètres ; un avertissement s'affichera tant qu'elle manque.
  `apps/actes/models.py`.
- **P9 — Acte saisi sans visite** : rattaché à la visite du jour au lieu de vie du patient.
  `apps/actes/services.py`.
- **P10 — Décompte de l'IFS** : le jour de sortie d'hospitalisation est J0, l'IFS court
  jusqu'à J+35 inclus. `regles/deplacement.py`.
- **P11 — Seul le tarif kilométrique de plaine est chargé** (montagne et « à pied, à ski »
  ignorés). `apps/actes/management/commands/charger_grille.py`.
- **P12 — Sauvegarde.** Phrase secrète d'au moins 12 caractères, gardée dans le gestionnaire
  d'identifiants de Windows ; aucune rotation (aucune ancienne sauvegarde supprimée) ; la
  commande refuse une destination absente plutôt que de la créer (support externe débranché).
  `apps/sauvegarde/`.

## Traitées

_(vide)_
