<!-- synchronisé depuis la révision 52 le 2026-11-15 -->
# Brief Claude Code — Logiciel de gestion d'activité orthophonique (domicile & EHPAD)

Nov 12, 2026 · @Alexandre MALLET

Ce brief demande à Claude Code de construire, lot par lot, une application web locale pour Windows qui réduit le temps administratif d'une orthophoniste libérale exerçant uniquement à domicile et en EHPAD. Il fixe le métier, les règles et les limites ; l'architecture reste à proposer et à valider avant le premier code.

## 1. Mission et mode de travail

Tu construis un outil de gestion mono-poste : référentiels, actes, factures, suivi des paiements, relances, ordonnances, comptes rendus. Il complète Soins 2000 sans le remplacer. Les deux priorités sont, dans l'ordre, la facturation avec le suivi des paiements, puis les ordonnances non conformes. L'aide à la saisie dans Soins 2000 passe après.

**Avant d'écrire du code**

1. Lis ce brief en entier, puis pose tes questions en une seule série. La section 14 liste celles déjà identifiées.
2. Propose l'architecture, le modèle de données et le découpage en mode plan. Attends la validation.
3. Avance un lot à la fois (section 12). Un lot est fini quand sa vérification passe et que tu en montres la preuve : sortie des tests, capture d'écran, PDF produit.
4. Si un point métier reste flou, pose la question plutôt que de supposer.

**Règles sans exception**

- Aucune donnée réelle de patient et aucun secret dans le dépôt, les tests, les journaux ou tes messages. Tu travailles sur des données fictives ; la base réelle reste hors du dépôt.
- Les données restent sur le poste. Chaque flux sortant figure en section 9, se désactive, et tourne en mode simulation pendant le développement.
- Tu ne modifies jamais une ordonnance scannée. Tu ne génères ni feuille de soins électronique ni télétransmission : cela reste dans Soins 2000. Aucun message ne demande à un médecin de dater une ordonnance d'un autre jour que celui où il la rédige.
- Tout envoi (e-mail, Apicrypt, courrier, SMS) et toute facture numérotée passent par un aperçu et une confirmation. Les relances se valident par lot, destinataires choisis.
- Tarifs, indemnités et délais sont des paramètres datés, jamais des constantes dans le code.
- Le code porteur de la carte CPS n'est jamais demandé, stocké ni journalisé par l'application.

**Installation du brief dans le dépôt**

Enregistre ce document sous `docs/BRIEF.md`. Garde `CLAUDE.md` court : les règles ci-dessus, les commandes de test et de lancement, un renvoi vers les sections du brief. La [documentation de Claude Code](https://code.claude.com/docs/en/memory.md) vise moins de 200 lignes par fichier `CLAUDE.md` et précise qu'un fichier importé par `@` se charge à chaque session. Cite donc le brief par son chemin, sans l'importer. Le déroulé « explorer, planifier, coder » suit ses [bonnes pratiques](https://code.claude.com/docs/en/best-practices.md).

## 2. Contexte et objectifs

L'objectif est de boucler l'administratif d'une journée de visites sans ressaisie et sans oubli.

**L'activité**

- Orthophoniste libérale conventionnée, sans cabinet : elle se déplace au domicile des patients, en EHPAD et dans d'autres structures (ESAD, SSIAD, SMR, cliniques). Une centaine d'établissements sont déjà référencés.
- Elle réalise surtout des bilans, le plus souvent de déglutition, à la demande d'une infirmière coordinatrice ou d'un aidant. Les rééducations sont rares.
- Chaque bilan produit un compte rendu (CRBO) envoyé au médecin, une ou plusieurs fiches de guidance pour les aidants, et une facturation dont le circuit dépend du lieu et des pièces disponibles.

**Deux priorités, dans cet ordre**

1. Facturer et se faire payer. Selon les pièces présentes le jour de l'acte, il faut ne rien facturer, facturer le ticket modérateur ou facturer la totalité. Ensuite viennent l'envoi, le suivi hebdomadaire sur un tableur, le rapprochement avec le relevé bancaire et les relances à la main.
2. Faire corriger les ordonnances non conformes. L'erreur se découvre souvent sur place ; la correction se demande aujourd'hui par téléphone au secrétariat du médecin.

**Résultats attendus**

| Résultat | Comment on le constate |
| --- | --- |
| Chaque acte part dans le bon circuit de facturation | Aucune facture pour un acte en ALD avec carte Vitale ; ticket modérateur ou montant total facturé selon les pièces |
| Le suivi hebdomadaire tient en une séance | Relevé importé, rapprochements proposés, relances dues prêtes à valider ; le tableur n'est plus tenu |
| Aucun impayé n'est oublié | Chaque créance a un statut, une ancienneté et une prochaine action |
| Chaque paiement se rattache à son patient | La référence « NOM Prénom du patient » figure sur chaque facture, message et courrier |
| Une demande de correction d'ordonnance part en un clic | Courrier pré-rempli avec l'intitulé de l'acte, envoyé par e-mail ou Apicrypt, sinon tâche d'appel |
| Une information saisie une fois n'est jamais ressaisie | Patient, payeur, prescripteur, lieu et kilomètres arrivent pré-remplis partout |

## 3. Utilisateurs, matériel et contraintes d'usage

L'application tourne sur un seul poste, pour deux personnes qui ne l'utilisent jamais en même temps.

| Rôle | Ce qu'il fait dans l'application |
| --- | --- |
| Orthophoniste | Saisit demandes, visites, actes et bilans sur le terrain ; photographie ordonnances et agenda ; valide les envois |
| Gestionnaire (son conjoint) | Paramètre, importe les données, émet les factures, tient la revue hebdomadaire des paiements et des relances, saisit dans Soins 2000 le soir, maintient le logiciel |

**Matériel**

- Surface Pro, processeur Intel Core i7, Windows, connexion 5G.
- Écran tactile 13 pouces, 2880 × 1920, format 3:2.
- Caméra intégrée pour les photos ; lecteur de cartes bi-fente (Vitale et CPS) utilisé par Soins 2000.

**Contraintes d'usage**

- Application web locale servie sur `localhost`, base SQLite, interface en français. Les données ne quittent pas la machine.
- Productivité, réactivité et fiabilité priment sur l'esthétique. Chaque écran s'utilise au doigt.
- La saisie fonctionne sans réseau. Les envois attendent le retour de la connexion.
- L'agenda papier reste la référence. L'application n'impose aucun planning ; une photo de l'agenda sert à créer les visites après validation.
- Écran en maître-détail, un tiers et deux tiers. À gauche, l'arborescence Établissement > Patient > Historique, rétractable. À droite, la tâche en cours.
- Édition en ligne sans bouton « modifier », champs importants vides signalés en gris, sauvegarde automatique à la perte de focus avec confirmation visuelle.
- On archive, on ne supprime jamais.

## 4. Glossaire métier

Ces termes ont un sens précis dans le code et dans l'interface. Les montants viennent de la [grille NGAP 2026 de la FNO](https://fno.fr/wp-content/uploads/2026/03/AffichesNGAP-RegimeGeneral-2026.pdf) et servent d'exemples : l'application les lit dans ses paramètres.

| Terme | Sens dans ce projet |
| --- | --- |
| CRBO | Compte rendu de bilan orthophonique, adressé au médecin prescripteur ou traitant |
| NGAP | Nomenclature générale des actes professionnels : la liste des actes et de leurs coefficients |
| AMO | Lettre-clé des actes d'orthophonie. Tarif d'un acte = coefficient × valeur de l'AMO, soit 2,60 € en métropole au 23 février 2026. En assurance, AMO désigne aussi l'assurance maladie obligatoire : dans le code, écrire `lettre_cle_amo` et `part_obligatoire`, jamais `amo` seul |
| Bilan initial, bilan de renouvellement | Le renouvellement a son propre coefficient, 30 % plus bas : 33,99 devient 23,79 pour le bilan des fonctions oro-myo-faciales et de l'oralité |
| Part CPAM, part obligatoire | Ce que verse l'Assurance Maladie : 60 % du tarif, 100 % pour un soin en rapport avec une ALD |
| Ticket modérateur, « part mutuelle » | Le reste du tarif hors ALD, soit 40 %, facturé au payeur, qui se fait rembourser par sa complémentaire. La grille FNO le donne acte par acte |
| IF | Indemnité forfaitaire de déplacement : IFD 2,50 € ; IFN 4 € pour les actes AMO 15,6 et 15,7 ; IFS 4 € jusqu'au 35e jour après une hospitalisation |
| IK | Indemnité kilométrique : 0,38 € par km en plaine. Soins 2000 déduit 4 km de l'aller-retour avant de compter |
| ALD | Affection de longue durée. Un soin en rapport, prescrit dans la partie ALD de l'ordonnance, est pris en charge à 100 % |
| Dotation globale | L'établissement finance lui-même les soins des libéraux : l'acte lui est facturé, pas à l'Assurance Maladie |
| SMR | Soins médicaux et de réadaptation. Peut partager un site avec un EHPAD, avec une facturation séparée |
| Soins 2000 | Logiciel agréé SESAM-Vitale utilisé pour les feuilles de soins électroniques et la télétransmission |
| FSE, SCOR | Feuille de soins électronique ; envoi de l'ordonnance numérisée comme pièce justificative |
| Carte Vitale, attestation de droits | Justifient les droits du patient ; l'une ou l'autre permet de facturer l'Assurance Maladie. Sans elles, l'acte est facturé en totalité au payeur |
| CPS | Carte du professionnel de santé, protégée par un code porteur |
| RPPS, ADELI | Identifiants nationaux des professionnels de santé ; l'un des deux identifie le prescripteur |
| Accès direct | Bilan et soins réalisés sans prescription, possible dans certains lieux d'exercice (section 6, ordonnances) |
| MSSanté | Messagerie sécurisée de santé, prévue pour échanger des données de santé entre professionnels |
| Apicrypt | Messagerie sécurisée de santé utilisée par de nombreux médecins ; sa version 2 échange avec les messageries MSSanté |
| Pingen | Service d'envoi de courrier postal par API, recommandé avec avis de réception compris |
| IDEC | Infirmière coordinatrice d'un EHPAD, à l'origine de la plupart des demandes |
| Payeur | Destinataire de la facture d'un patient : le patient, un aidant, le référent familial ou un représentant légal |
| Mesure de protection | Tutelle, curatelle ou habilitation familiale : facture et mise en demeure vont alors au représentant légal |
| Créance | Somme attendue de la CPAM, d'un payeur ou d'un établissement pour un ou plusieurs actes, facturée ou non |
| Rapprochement bancaire | Rattachement d'une ligne du relevé de compte aux créances qu'elle solde |
| Remise de chèques | Dépôt groupé de chèques, qui n'apparaît qu'en une ligne sur le relevé |
| Mise en demeure | Dernière relance amiable, en recommandé avec avis de réception, avant une action en justice |
| Feuille de soins papier | Formulaire remis au payeur pour qu'il se fasse rembourser |
| Fiche-patient déglutition | Feuille A4 de pictogrammes où les consignes retenues sont entourées, laissée aux aidants |

Deux écarts à lever : la demande parle d'« IFA », que la grille ne connaît pas ; la feuille de calcul existante calcule avec un AMO à 2,50 €.

## 5. Parcours actuel et outils existants

Aujourd'hui le parcours tient en neuf étapes, sur des outils sans lien entre eux.

1. **Demande.** Une IDEC, par e-mail ou sur le répondeur, ou un aidant demande un bilan, souvent de déglutition. L'e-mail de l'EHPAD joint souvent l'ordonnance, parfois déjà non conforme.
2. **Regroupement.** L'orthophoniste regroupe les bilans par établissement, fixe un jour de visite dans son agenda papier et en informe l'EHPAD par e-mail.
3. **Visite.** Elle réalise les bilans et photographie chaque ordonnance avec un outil Windows maison. C'est souvent là qu'elle découvre la non-conformité. Si la carte Vitale est disponible, elle la lit dans Soins 2000.
4. **Compte rendu.** Un Apps Script crée un Google Doc pré-rempli à partir du modèle. Elle le complète, puis l'envoie au médecin par e-mail, ou par courrier via Pingen.
5. **Guidance.** Elle imprime une ou plusieurs fiches-patient et entoure à la main les consignes retenues.
6. **Facturation.** Carte Vitale ou attestation et ALD : pas de facture, elle suit le paiement de la CPAM. Carte Vitale ou attestation hors ALD : facture du ticket modérateur. Ni l'une ni l'autre : facture du montant total. EHPAD en dotation globale : facture à l'établissement. Les factures partent par e-mail.
7. **Suivi des paiements.** Chaque semaine, elle met à jour un tableur, le rapproche du relevé bancaire et relance par e-mail le payeur, le tuteur ou le secrétariat de l'EHPAD.
8. **Ordonnances.** Elle appelle le secrétariat du médecin pour obtenir une ordonnance corrigée ; sans réponse, l'acte est facturé à la famille.
9. **Rééducation.** Rare ; les séances sont facturées dans Soins 2000.

| Outil existant | Ce qu'il fait | Devenir |
| --- | --- | --- |
| Classeur « Comptes Factures Cab Ortho » | Onglet SUIVI FACTURES : une ligne par facture, statut porté par la couleur de ligne. Onglet COMPTES : encaissements par mois et par payeur, en gras s'ils sont attendus | Remplacé par le suivi des paiements ; factures en cours importées (annexe F) |
| Apps Script « Générateur CRBO » | Crée le dossier de l'établissement et un Google Doc pré-rempli : patient, date, naissance, type de bilan | Remplacé par un formulaire local et un PDF, sauf décision contraire (section 14) |
| Script d'envoi du CRBO | Envoie le compte rendu | Non fourni, à joindre ; remplacé par le module d'envois |
| Outil Windows de photo d'ordonnance | Photo, choix de l'établissement et du patient, rangement du fichier | Fonction reprise dans l'application ; code à joindre |
| Google Sheet « Logiciel ERP Ortho » | Prototype : établissements, contacts, patients, actes, nomenclature, modèle de facture | Source de l'import initial et référence du modèle de facture |
| Schéma draw.io | Modèle de données envisagé | Base de la section 8 |
| Soins 2000 | Lecture Vitale, FSE, SCOR, télétransmission | Conservé ; l'aide à la saisie vient en dernier |
| Pingen | Courrier postal | Appelé par API, recommandé compris |
| Apicrypt | Messagerie sécurisée vers les médecins | Voie d'envoi des demandes de correction (section 9) |
| Messagerie | E-mails aux EHPAD, médecins et familles | Messages préparés par l'application |
| Agenda papier | Planning | Conservé |
| Formulaire PDF de feuille de soins | Rempli à la main | Rempli par l'application |

## 6. Périmètre fonctionnel cible

L'application couvre onze modules ; chacun alimente la liste « à faire » du module 6.11. Les deux priorités se trouvent dans les modules 6.5 à 6.7, puis 6.3.

### 6.1 Référentiels

- **Lieu.** Établissement ou domicile individuel. Type (EHPAD, ESAD, SSIAD, SMR, clinique, hôpital, domicile, autre), coordonnées, e-mail de facturation, distance aller-retour en km depuis l'adresse professionnelle.
- **Facturation du lieu.** Mode : facture par patient, facture mensuelle multi-patients, ou Assurance Maladie. Un site peut porter plusieurs entités facturées séparément, par exemple EHPAD et SMR.
- **Contact.** Médecin, IDEC, infirmière, aidant, tuteur ou curateur, secrétariat, diététicienne. Rattaché à zéro, un ou plusieurs lieux. Coordonnées : e-mail, adresse Apicrypt, adresse MSSanté, téléphones portable et fixe, téléphone du secrétariat, adresse postale structurée, RPPS, ADELI, canal préféré.
- **Patient.** Identité, date de naissance, lieu de vie, médecin traitant, prescripteur habituel, ALD (oui, non ou inconnue) et date, mutuelle, mesure de protection, date de décès, statut actif ou archivé. Le numéro de sécurité sociale est facultatif et validé sur 15 chiffres.
- **Contacts du patient.** Chaque contact lié porte un rôle : payeur, aidant, référent familial, représentant légal, secrétariat d'EHPAD, autre. Un seul payeur par défaut ; tous peuvent recevoir une relance.
- **Coordonnées manquantes.** Un payeur sans e-mail ni adresse, ou un médecin sans e-mail ni Apicrypt, crée une tâche pour les obtenir (module 6.11).
- **Import initial** des onglets du Google Sheet au format CSV, avec dédoublonnage et rapport des lignes écartées.

### 6.2 Demandes et visites

- Saisie rapide d'une demande : demandeur, patient, lieu, motif, date, canal. L'ordonnance jointe à l'e-mail de l'EHPAD s'importe dès ce moment, par glisser-déposer.
- Vue des bilans en attente par lieu. Choisir un jour crée une **visite** (une date, un lieu) et prépare l'e-mail d'annonce à l'établissement.
- L'e-mail d'annonce liste les patients et les pièces à préparer : carte Vitale ou attestation, coordonnées du payeur, ordonnance avec le libellé exact à recopier. C'est la prévention des ordonnances non conformes et des factures totales.
- Photo de l'agenda papier : l'application propose des visites lues sur la photo. Rien n'est créé sans validation ligne par ligne.

### 6.3 Ordonnances

- **Capture.** Photo par la caméra, ou import d'une pièce jointe reçue par e-mail. Rotation et recadrage, rattachement au patient et au prescripteur. Le fichier est rangé dans le dossier du patient et exporté en image bien orientée pour l'import SCOR de Soins 2000.
- **Contrôle dès réception.** Une ordonnance reçue avant la visite se contrôle aussitôt, pour gagner les jours d'attente du médecin. Toutes les non-conformités trouvées sont listées ensemble ; points contrôlés, détaillés en section 7 :
  - signature du prescripteur, obligatoire ;
  - date de l'ordonnance, antérieure à l'acte ;
  - identification du prescripteur et du patient, libellé de la prescription ;
  - concordance ALD entre l'ordonnance et la fiche patient ;
  - mention « à domicile », exigée seulement pour l'acte qui porte le déplacement de la visite.
- **Un seul courrier par médecin.** Le médecin ne reçoit jamais une demande par non-conformité. Le courrier liste tous les points à corriger pour tous ses patients en attente, et y ajoute la demande de numéro ADELI si sa fiche n'en a pas.
- **Contenu du courrier.** L'application lit la cotation saisie sur le bilan, par exemple AMO 33,99, et reprend l'intitulé officiel de l'acte dans la nomenclature. Pour chaque patient, le courrier demande une nouvelle ordonnance portant cet intitulé et les mentions manquantes, ou pose la question ALD. Photo de l'ordonnance actuelle jointe, référence patient citée (annexe G).
- **Date de la nouvelle ordonnance.** Le courrier demande une ordonnance de régularisation, datée du jour où le médecin la rédige. Il précise que l'acte a déjà été réalisé le \[date de l'acte\], à la demande de l'établissement, dans l'intérêt immédiat et unique du patient, et cite la date de l'ordonnance initiale s'il y en a une. Aucun courrier ne demande de dater l'ordonnance d'avant l'acte.
- **Point de vigilance sur la date.** La date de rédaction est obligatoire, et une falsification peut engager la responsabilité civile, pénale et disciplinaire du médecin ([egora](https://www.egora.fr/gestion-du-cabinet/juridique/un-medecin-peut-il-antidater-une-ordonnance)). En 2024, la cour d'appel d'Amiens a écarté des prescriptions rectifiées après les soins et confirmé l'indu réclamé à un kinésithérapeute ([cabinet Labrugère](https://www.labrugere-avocat-lyon.fr/veille/le-formalisme-attache-a-une-ordonnance-medicale/)). La FNO indique toutefois que certaines CPAM acceptent une régularisation a posteriori ([FNO](https://fno.fr/les-demandes-dindus-de-la-cpam/)). L'usage d'une ordonnance postérieure à l'acte se règle donc avec la CPAM (section 14) ; d'ici là, l'acte reste en attente.
- **Libellé paramétrable.** La NGAP prévoit les libellés « Bilan orthophonique avec rééducation si nécessaire » et « Bilan orthophonique d'investigation » ([FNO](https://fno.fr/la-nomenclature-generale-des-actes-professionnels-ngap/)). Le libellé demandé se règle : intitulé de l'acte, libellé NGAP, ou les deux (section 14).
- **Envoi.** Par le canal choisi sur la fiche du médecin ; à défaut, Apicrypt si son adresse est connue, puis e-mail. Sans l'un ni l'autre, l'application cherche une adresse dans l'Annuaire Santé, puis crée une tâche d'appel au secrétariat (module 6.11). L'adresse obtenue pendant l'appel déclenche l'envoi, après validation.
- **Numéro ADELI manquant.** Même sans correction en cours, une fiche médecin sans numéro ADELI déclenche une demande par e-mail, Apicrypt ou courrier, suivie comme une demande de correction.
- **Suivi.** Statuts : à envoyer, envoyée, relancée, ordonnance reçue, sans réponse. Relance du médecin après un délai paramétrable ; au-delà d'un second délai, l'application propose de facturer le payeur en totalité.
- **Réception.** L'ordonnance corrigée s'importe comme une capture, repasse le contrôle et débloque la facturation de l'acte. La réponse sur l'ALD met à jour la fiche patient.
- **Accès direct.** Chaque acte porte une base de prise en charge : ordonnance ou accès direct. Depuis le 26 juillet 2023, un orthophoniste peut exercer sans prescription dans un établissement médico-social, à condition d'adresser bilan et compte rendu au médecin traitant et de les verser au DMP ([circulaire de l'Assurance Maladie](https://circulaires.ameli.fr/sites/default/files/directives/cir/2023/CIR-19-2023.pdf)). La [FAQ de la FNO](https://fno.fr/wp-content/uploads/2024/11/20240124_FAQ-Acces-direct.pdf) répond oui pour un libéral conventionné avec l'établissement, pour les seuls patients de la structure. En accès direct, l'envoi du CRBO au médecin traitant et le dépôt au DMP deviennent des tâches obligatoires. Usage à confirmer avec la CPAM (section 14).
- La lecture automatique de l'ordonnance pour pré-cocher le contrôle est une option du lot 9, soumise à décision (sections 10 et 14).

### 6.4 Actes et séances

- Saisie d'un acte : patient, date, visite, type (bilan initial, bilan de renouvellement, séance), code de nomenclature, prescripteur, base de prise en charge, ALD en rapport.
- Pièces présentes le jour de l'acte : carte Vitale, attestation de droits, ordonnance. Elles décident du circuit de facturation (section 7).
- Statut de réalisation : réalisé, annulé, manqué.
- Notes de séance dans une entité séparée, confidentielle, jamais reprise sur une facture ou un message.
- Calcul automatique du montant, de la part CPAM, du ticket modérateur et du déplacement ; création des créances et des tâches qui en découlent.

### 6.5 Facturation des patients

- **Selon le circuit de l'acte** (section 7) :
  - circuit C, carte Vitale ou attestation et soin en rapport avec l'ALD : aucune facture ; une créance CPAM de 100 % est suivie jusqu'au paiement ;
  - circuit D, carte Vitale ou attestation hors ALD : créance CPAM pour la part obligatoire, et facture du ticket modérateur au payeur ;
  - circuit F, ni carte Vitale ni attestation, ALD ou non : facture du montant total au payeur.
- **Montants.** Tarif, part CPAM et ticket modérateur viennent de la table de nomenclature en vigueur à la date de l'acte. Exemple : bilan à 88,37 €, dont 53,02 € de part CPAM et 35,35 € de ticket modérateur ([grille FNO](https://fno.fr/wp-content/uploads/2026/03/AffichesNGAP-RegimeGeneral-2026.pdf)).
- **Contenu de la facture.** Patient et date de naissance, payeur, date et intitulé de chaque acte, cotation, prescripteur, tarif, part CPAM, montant dû, échéance, référence à indiquer. Moyens de paiement : virement avec IBAN, chèque à l'ordre de l'orthophoniste, lien de paiement en option. Pied de page repris des paramètres du cabinet.
- **Regroupement.** Une facture par patient et par payeur ; plusieurs actes du même patient peuvent s'y regrouper sur une période paramétrable.
- **Envoi.** Par e-mail au payeur, PDF joint, référence dans l'objet. Sans e-mail : courrier Pingen. Sans aucune coordonnée : tâche « obtenir les coordonnées du payeur » auprès de l'établissement.
- **Attestation de droits.** Sur le circuit F, une demande d'attestation est suivie en parallèle : demandée, relancée, obtenue, non obtenue. Si elle arrive avant le paiement, l'application propose de basculer l'acte vers C ou D, avec un avoir sur la facture totale (règle à confirmer, section 14).
- **Feuille de soins papier.** Après paiement d'une facture totale, elle est remplie et envoyée au payeur. Statut : à faire, envoyée, pas besoin.
- Une fois envoyée, chaque facture entre dans le suivi des paiements (module 6.6).

### 6.6 Suivi des paiements et rapprochement bancaire

- **Créances.** Chaque acte crée ses créances selon son circuit : CPAM, payeur ou établissement. Chacune a un montant, une échéance, une ancienneté et une prochaine action.
- **Revue hebdomadaire.** Un écran guide la séance de la semaine, dans cet ordre :
  1. importer le relevé bancaire, export CSV ou OFX ;
  2. valider les rapprochements proposés, traiter les autres à la main ;
  3. saisir les chèques reçus et les grouper par remise ;
  4. valider les relances dues (module 6.7) ;
  5. traiter les tâches d'appel.
- **Rapprochement.** Règles en section 7. Rien n'est rapproché sans validation.
- **Paiements CPAM.** Un virement de la CPAM regroupe plusieurs actes : l'application propose la combinaison de créances CPAM ouvertes dont la somme égale le montant. Une créance CPAM encore ouverte après un délai paramétrable crée une tâche de vérification dans Soins 2000.
- **Vues.** Créances ouvertes par payeur et par ancienneté. Encaissements par mois et par payeur, qui remplacent l'onglet COMPTES, avec export CSV pour la comptabilité.
- **Reprise de l'existant.** Les factures en cours de l'onglet SUIVI FACTURES s'importent avec leur statut, lu dans la couleur de ligne (annexe F).

### 6.7 Relances et recouvrement

- **Calendrier.** Étapes, délais et canaux sont en section 7 ; tous sont des paramètres.
- **Destinataires.** À chaque relance, l'orthophoniste choisit parmi les contacts du patient : payeur, aidant, représentant légal, secrétariat d'EHPAD, autre. Le payeur est coché par défaut.
- **Canaux.** E-mail par défaut ; SMS en option si un portable est connu ; courrier simple et recommandé via Pingen ; tâche d'appel avec le numéro portable ou fixe.
- **Contenu.** Chaque message rappelle la référence « NOM Prénom du patient – n° de facture », le montant, la date de la facture et les moyens de paiement, facture jointe. Aucune donnée clinique.
- **Mise en demeure.** Lettre recommandée avec avis de réception via Pingen, après validation explicite, avec les mentions de la section 7. L'avis de réception est rattaché au dossier.
- **Arrêts.** Un paiement rapproché, une contestation, un décès ou une bascule vers l'Assurance Maladie arrêtent les relances de la facture.
- **Fin de procédure.** Après le délai de la mise en demeure, une tâche demande une décision : abandon de créance ou action en justice. L'application exporte alors le dossier complet : facture, relances, preuves d'envoi.

### 6.8 Factures d'établissement

- Sélection des actes à facturer par lieu et par période.
- Facture par patient (une facture, un patient, N actes) ou facture mensuelle multi-patients (une facture, N patients, N actes), selon le paramétrage du lieu. Une facture par entité quand le site en porte plusieurs.
- Lignes : date, résident, type de prestation, cotation NGAP, montant de l'acte, IF, IK, total de la ligne. Total général. Nom de l'établissement, numéro de facture, pied de page repris des paramètres du cabinet.
- PDF, envoi à l'e-mail de facturation, suivi : émise, envoyée, payée, relancée. Les relances suivent le calendrier de la section 7.
- Une facture émise ne se modifie plus ; elle se corrige par un avoir.

### 6.9 CRBO et fiche de guidance

- Formulaire structuré du bilan de déglutition, calqué sur le modèle actuel : rubriques à choix et commentaires libres (annexe B). Il se remplit au doigt.
- La cotation saisie sur le bilan alimente l'acte et le courrier de correction d'ordonnance.
- Les données communes à tous les bilans (titre, observations générales, conclusion, projet thérapeutique) sont séparées des données propres au type de bilan. Seul le type « déglutition » est à livrer ; d'autres suivront.
- Un renouvellement part d'une copie du bilan précédent.
- PDF fidèle au modèle : en-tête, bloc destinataire, mention de confidentialité, signature.
- Envoi au médecin par son canal préféré, copie possible à l'équipe soignante, journal des envois avec le statut du courrier.
- Fiche-patient déglutition générée depuis les stratégies d'adaptation du bilan : les pictogrammes retenus sont entourés sur le modèle (annexe C), avec le nom du patient et la date. Impression A4.

### 6.10 Préparation de Soins 2000

Priorité basse : ce module vient après la facturation, les paiements et les ordonnances.

- Pour chaque acte du circuit Assurance Maladie, une **fiche de saisie** présente les valeurs dans l'ordre des écrans de Soins 2000 (annexe A), chacune avec un bouton « copier », et ouvre le dossier contenant l'image de l'ordonnance.
- Statuts : carte lue sans ordonnance, prêt à facturer, facturé, payé, rejeté.
- La « liste du soir » regroupe tous les actes à passer dans Soins 2000 et ce qui manque à chacun.
- L'automatisation de la saisie par pilotage de l'interface relève du lot 9. Elle exige une validation humaine avant chaque facturation et s'arrête dès qu'un écran diffère de l'attendu.

### 6.11 Tableau de bord et tâches

- La liste « à faire » se construit par règles : ordonnance manquante ou à corriger, demande au médecin sans réponse, numéro ADELI manquant, coordonnées manquantes d'un médecin ou d'un payeur, CRBO à rédiger ou à envoyer, dépôt au DMP à faire, acte à facturer, revue hebdomadaire à faire, relance due, mise en demeure à décider, fiche Soins 2000 à saisir, version de la NGAP à vérifier, champ obligatoire vide.
- **Tâche d'appel.** Elle affiche le contact, le numéro, le motif et les patients concernés, avec les champs à remplir pendant l'appel : e-mail, adresse Apicrypt, numéro ADELI, note.
- **Médecins à appeler.** Une vue liste les médecins sans e-mail ni Apicrypt, triés par nombre de demandes en attente, pour les appeler en une séance.
- Tâches libres ajoutées à la main.
- Chaque tâche ouvre l'écran où elle se règle.

## 7. Règles de gestion

Le circuit de facturation d'un acte se déduit de quatre faits : le mode de facturation du lieu, la présence de la carte Vitale ou de l'attestation, l'état de la base de prise en charge, la concordance ALD entre l'ordonnance et la fiche patient.

&#91;embedded content: Circuit de facturation · 4 questions, 6 circuits\]

Un acte en attente (E) repasse le contrôle dès que l'ordonnance arrive ; il bascule vers une facture totale au payeur (F) si le délai est dépassé.

| Circuit | Conditions | Payeur | Ce que produit l'application |
| --- | --- | --- | --- |
| A. Établissement, par patient | Lieu en dotation globale, facturation unitaire | Établissement | Facture par patient |
| B. Établissement, mensuel | Lieu en dotation globale, facturation mensuelle | Établissement | Une facture par mois et par entité (EHPAD, SMR) |
| C. Assurance Maladie, ALD | Hors dotation, Vitale ou attestation, ordonnance conforme ou accès direct, soin en rapport avec l'ALD | Assurance Maladie à 100 % | Aucune facture ; créance CPAM suivie ; fiche de saisie Soins 2000 |
| D. Assurance Maladie, hors ALD | Comme C, sans ALD | Assurance Maladie pour la part obligatoire, payeur pour le ticket modérateur | Créance CPAM suivie ; facture du ticket modérateur au payeur |
| E. En attente | Hors dotation, Vitale ou attestation, ordonnance absente ou non conforme, ou ALD à préciser | Indéterminé | Courrier au médecin ; bascule ensuite vers C, D ou F |
| F. Payeur, montant total | Ni Vitale ni attestation, ALD ou non ; ou ordonnance non obtenue après le délai | Payeur | Facture du montant total, demande d'attestation, relances, feuille de soins après paiement |

**Déplacement**

1. Un seul déplacement est facturable par visite, c'est-à-dire par date et par lieu, quel que soit le nombre de patients vus.
2. Il est porté par un seul acte de la visite, de préférence un acte dont l'ordonnance mentionne « à domicile » (règle 4 du contrôle des ordonnances ci-dessous).
3. IK = max(0, km aller-retour du lieu − abattement) × tarif kilométrique. L'abattement vaut 4 km en plaine. Exemple : 30 km aller-retour donnent 26 × 0,38 = 9,88 €.
4. L'indemnité forfaitaire dépend de l'acte : IFD par défaut, IFN ou IFS quand leurs conditions sont remplies.
5. Sur une facture mensuelle, le déplacement apparaît une fois par date de visite.

**Contrôle des ordonnances**

1. Signature du prescripteur absente : non conforme.
2. Ordonnance datée après l'acte : elle ne couvre l'acte que si la CPAM accepte la régularisation (section 14). Le cas d'une ordonnance datée du jour même de l'acte est aussi à trancher.
3. ALD : l'ordonnance est « ALD » si l'acte figure dans la partie ALD d'une ordonnance bizone, ou si elle porte la mention ALD ; sinon « hors ALD ». La fiche patient dit oui, non ou inconnue. Hors des deux cas concordants du tableau ci-dessous, le courrier pose la question et l'acte reste en attente.
4. « À domicile » : exigée seulement pour l'acte qui porte le déplacement. Si un déplacement est déjà porté par un acte du même lieu le même jour, la règle ne s'applique pas aux autres actes. L'application place le déplacement de préférence sur un acte dont l'ordonnance porte la mention ; elle ne la demande que si aucun acte de la visite ne l'a.
5. Un seul courrier par médecin et par envoi : tous ses patients en attente, tous leurs points, et la demande de numéro ADELI s'il manque.

| Ordonnance | Fiche patient : ALD oui | ALD non | ALD inconnue |
| --- | --- | --- | --- |
| ALD | Concordant | Précision demandée | Précision demandée |
| Hors ALD | Précision demandée | Concordant | Précision demandée |

**Tarifs et parts**

1. Montant d'un acte = coefficient × valeur de l'AMO en vigueur à la date de l'acte, arrondi au centime. Exemple au 1er mars 2026 : 33,99 × 2,60 = 88,37 €.
2. La nomenclature stocke pour chaque bilan son coefficient initial et son coefficient de renouvellement. Exemple : 23,79 × 2,60 = 61,85 €.
3. Pour chaque acte, la table reprend aussi la part CPAM et le ticket modérateur publiés par la [grille FNO](https://fno.fr/wp-content/uploads/2026/03/AffichesNGAP-RegimeGeneral-2026.pdf) : 88,37 € = 53,02 € + 35,35 €. Une ligne dont les deux parts ne font pas le tarif est refusée.
4. La grille ne répartit ni l'IFD ni les IK entre part CPAM et ticket modérateur. Le taux de part obligatoire des indemnités est un paramètre, 60 % proposé, à confirmer (section 14).
5. Valeur de l'AMO, parts, indemnités et tarif kilométrique portent une date de début de validité. Un changement de tarif ne modifie jamais un acte passé.
6. Veille : chaque mois, une tâche invite à vérifier la version de la NGAP et la grille FNO ; l'application signale si leur page source a changé. La FNO cite la version consolidée du 1er septembre 2026 publiée par ameli ([FNO](https://fno.fr/la-nomenclature-generale-des-actes-professionnels-ngap/)). La mise à jour des tarifs se valide à la main.

**Factures**

1. Numérotation chronologique continue, sans trou ni réutilisation. Format, séries éventuelles et numéro de départ sont des paramètres.
2. Une facture émise est figée : PDF archivé avec son empreinte. Toute correction passe par un avoir.
3. Aucune note de séance ni donnée clinique sur une facture, un e-mail ou un SMS destiné à un établissement ou à une famille.

**Calendrier de relance des factures**

Rythme proposé, aligné sur l'échéance de 30 jours du modèle de facture actuel et sur la pratique de relancer au bout d'un mois.

| Jour après envoi | Étape | Canal | Destinataires |
| --- | --- | --- | --- |
| J0 | Envoi de la facture, échéance à J+30 | E-mail, sinon courrier simple | Payeur |
| J+30 | Relance 1, ton courtois | E-mail ; SMS si portable connu et option active | Payeur |
| J+45 | Relance 2, ton ferme | E-mail et SMS | Payeur et un second contact au choix |
| J+60 | Relance 3 | Courrier simple via Pingen, et tâche d'appel | Payeur et contacts choisis |
| J+75 | Mise en demeure, délai de 15 jours | Recommandé avec avis de réception via Pingen, copie par e-mail | Payeur ou représentant légal |
| J+90 | Fin de la procédure amiable | Tâche de décision | Orthophoniste |

**Règles de relance**

1. Les relances dues sont proposées dans la revue hebdomadaire, juste après l'import du relevé, jamais avant : un virement de la semaine annule la relance.
2. Un paiement rapproché arrête toutes les étapes à venir de la facture. Un paiement partiel ne relance que le solde.
3. Une contestation suspend les relances et crée une tâche. Un décès enregistré suspend les relances et crée une tâche de décision.
4. Patient sous mesure de protection : facture, relances et mise en demeure vont au représentant légal.
5. Sous un montant paramétrable, la procédure s'arrête à la relance 3 et propose l'abandon de créance : un recommandé avec avis de réception coûte 8,32 € HT chez [Pingen](https://www.pingen.fr/fr/recommande/).
6. La mise en demeure porte la date, les coordonnées du créancier et du débiteur, la mention « mise en demeure », le résumé de la créance, la demande de paiement, un délai précis et la signature ([Legalstart](https://www.legalstart.fr/fiches-pratiques/recouvrement/mise-en-demeure/)).
7. Une alerte précède la prescription de la créance. Legalstart l'indique à deux ans pour une facture adressée à un particulier ; durée à confirmer pour des soins.

**Référence de paiement**

1. Chaque facture, e-mail, SMS et courrier porte la référence « NOM Prénom du patient – n° de facture ».
2. Elle figure dans l'objet des e-mails et dans les instructions de virement, avec la demande explicite de la recopier.
3. Les établissements sont invités à indiquer le numéro de facture.

**Rapprochement**

1. Correspondance directe : même montant qu'une créance ouverte, et libellé contenant le nom du patient, celui du payeur ou le numéro de facture. Proposée en tête, validée d'un clic.
2. Virement CPAM : proposition de la combinaison de créances CPAM ouvertes dont la somme égale le montant, les plus anciennes d'abord.
3. Remise de chèques : la ligne du relevé se rapproche de la somme des chèques de la remise.
4. Paiement partiel ou trop-perçu : répartition manuelle ; le solde reste ouvert ou devient un trop-perçu à traiter.
5. Une ligne sans correspondance reste dans une file « à expliquer ».

**Données**

1. Aucune suppression : patients, lieux et contacts s'archivent et gardent leur historique.
2. Chaque envoi, émission de facture, paiement et changement de statut est journalisé avec sa date.

## 8. Modèle de données

Le schéma draw.io reste la base ; il lui manque la visite, les créances, les paiements, les relances et le suivi des envois.

| Entité | Rôle et champs clés | Origine |
| --- | --- | --- |
| Lieu (ex-Etablissement) | Nom d'affichage, nom simple, type, téléphone, adresse, e-mail, e-mail de facturation, mode de facturation, km aller-retour | Schéma, étendu aux domiciles |
| EntiteFacturation | Destinataire de facture d'un lieu : EHPAD, SMR | Ajout |
| Contact | Nom, prénom, type, adresse structurée, e-mail, adresse Apicrypt, adresse MSSanté, téléphones portable et fixe, téléphone du secrétariat, canal préféré, RPPS, ADELI | Schéma, étendu |
| ContactLieu | Liaison plusieurs-à-plusieurs entre contacts et lieux | Schéma (lien n-n) |
| ContactPatient | Patient, contact, rôle (payeur, aidant, référent familial, représentant légal, secrétariat d'EHPAD, autre), payeur par défaut | Ajout |
| Patient | Nom, prénom, naissance, lieu de vie, médecin traitant, prescripteur, ALD (oui, non, inconnue) et date, mutuelle, mesure de protection, décès, statut | Schéma, étendu |
| Demande | Demandeur, patient, lieu, motif, date, canal, statut | Ajout |
| Visite | Date, lieu ; porte le déplacement et l'acte qui le facture | Ajout |
| Ordonnance | Date, prescripteur, patient, fichier, indication, signature présente, zone ALD (ALD, hors ALD), mention « à domicile », numéro de prescription numérique, verdict et motifs | Schéma, étendu |
| DemandeMedecin | Courrier unique à un médecin : patients et ordonnances concernés, motifs par patient, libellé demandé, question ALD, demande d'ADELI, canal, envoi, relances, réponses, tâche d'appel liée | Ajout |
| Acte | Date, patient, visite, type, code de nomenclature, prescripteur, base de prise en charge, ordonnance, pièces présentes (Vitale, attestation), ALD en rapport, réalisation, circuit, montants calculés | Schéma, étendu |
| DemandeAttestation | Acte, payeur, statut : demandée, relancée, obtenue, non obtenue | Ajout |
| NoteSeance | Texte confidentiel lié à un acte | Cahier des charges initial |
| Nomenclature | Code, libellé officiel, type, coefficient, coefficient de renouvellement | Schéma (table AMO) |
| Tarif | Par date d'effet : valeur de l'AMO, tarif, part CPAM et ticket modérateur par acte, indemnités, tarif kilométrique, abattement, taux de part obligatoire des indemnités | Schéma (« applicable jusqu'à »), généralisé |
| VersionNGAP | Date de la version, source, empreinte de la page, date de vérification | Ajout |
| Bilan (ex-Data\_medicale) | Acte, type de bilan, titre, observations générales, conclusion, projet thérapeutique | Schéma |
| BilanDeglutition | Rubriques de l'annexe B, liées un à un à un bilan | Schéma (table Deglutition) |
| Document | Fichier stocké : type, chemin, empreinte, patient | Ajout |
| Creance | Débiteur (CPAM, payeur, établissement), actes, facture éventuelle, montant, échéance, statut | Ajout |
| Facture, LigneFacture, Avoir | Numéro, type (ticket modérateur, total, établissement), destinataire, référence de paiement, échéance, lignes, totaux, statut, statut de la feuille de soins | Ajout |
| Paiement, Allocation | Date, montant, mode (virement, chèque, CPAM, carte), payeur ; répartition sur une ou plusieurs créances | Ajout |
| RemiseCheques | Date, chèques inclus, total | Ajout |
| ReleveBancaire, LigneReleve | Fichier importé et période ; date, libellé, montant, statut de rapprochement | Ajout |
| Relance | Facture, étape, canal, destinataires, date prévue, date d'envoi, preuve (numéro de suivi, avis de réception) | Ajout |
| Envoi | Document, destinataire, canal, date, statut, identifiant externe | Ajout |
| Tache | Type (appel, coordonnées manquantes, ADELI, revue hebdomadaire, relance, veille NGAP…), objet lié, échéance, statut, champs saisis | Ajout |
| Journal | Trace horodatée des actions sensibles | Ajout |
| Parametres | Identité et identifiants professionnels, adresse, coordonnées bancaires, modèles de messages, calendrier de relance, délais, seuils | Ajout |

- Les booléens du schéma (Passage\_Vitale, Facturation\_IK, Facturation\_IF, Bilan) deviennent des champs calculés ou des statuts.
- Propose le stockage des rubriques à choix du bilan, colonnes typées ou JSON validé par un schéma, et justifie ton choix.
- Une créance ne se supprime pas : elle se solde, s'annule par un avoir ou s'abandonne avec un motif.
- Les données du cabinet (coordonnées bancaires, identifiants, adresse) se saisissent dans Parametres et ne figurent jamais dans le code.

## 9. Intégrations externes

Onze services sont concernés. Chacun se branche derrière une interface, avec une implémentation de simulation utilisée par défaut en développement et dans les tests.

| Service | Usage | Mode d'intégration | Ce qui sort du poste |
| --- | --- | --- | --- |
| Soins 2000 (Logisur'M) | Facturation à l'Assurance Maladie | Ni API ni import documentés sur le [site de l'éditeur](https://www.soins2000.com/). Fiche de saisie et dossier d'images ; pilotage de l'interface au lot 9 | Rien |
| Pingen | Courrier postal : factures, relances, mises en demeure, CRBO, demandes aux médecins | API REST v2, authentification OAuth 2 par identifiants client, environnement de test séparé ([SDK officiel](https://github.com/pingencom/pingen2-sdk-php)). Lettre recommandée dès 6,82 € HT, avec avis de réception dès 8,32 € HT ([Pingen](https://www.pingen.fr/fr/recommande/)) | PDF et adresse du destinataire |
| Messagerie | E-mails aux payeurs, établissements et médecins | Envoi depuis le compte existant après aperçu ; à défaut, brouillon créé dans la messagerie | Message et pièces jointes |
| Apicrypt | Demandes aux médecins et CRBO, vers les médecins équipés | Compte Apicrypt de l'orthophoniste. L'APICEM fournit des kits de développement aux éditeurs, sur demande ([Apicrypt](https://apicrypt.org/index.php?page=2&sspage=18)) ; son outil Apitunnel est aussi à évaluer. D'ici là : courrier et message préparés, envoi depuis APImail, envoi noté d'un clic | Message chiffré |
| MSSanté (Mailiz) | Échanges avec les médecins | Un logiciel s'y connecte par l'API LPS, avec authentification Pro Santé Connect ([Mailiz](https://mailiz.mssante.fr/ensavoirplus)). Étude au lot 9 | Rien d'automatique |
| Annuaire Santé | Retrouver le RPPS, la structure d'exercice et l'adresse MSSanté d'un médecin | Fichiers en libre accès de l'Agence du numérique en santé, téléchargés puis interrogés en local : [professionnels RPPS](https://www.data.gouv.fr/datasets/69025e6c73d1f9b79ca3c365), [boîtes MSSanté](https://www.data.gouv.fr/datasets/6902546dfc27585fa038d104). Un médecin Apicrypt ouvert à MSSanté y figure sous la forme prenom.nom@interop-mssante.apicrypt.org ([FAQ Apicrypt, 2018](https://www.apicrypt.org/files/communication/FAQ_APICRYPT_V2_oct18_BD.pdf)) | Rien |
| Lien de paiement | Paiement en ligne par les familles | Interface « prestataire de paiement ». Une application locale ne reçoit pas de notification entrante : l'état du paiement se lit par interrogation périodique | Montant, référence de facture, e-mail du payeur |
| SMS | Avis et relances, en option | Prestataire à choisir ; texte sans donnée de santé | Numéro et texte |
| Relevé bancaire | Rapprochement hebdomadaire | Import d'un export CSV ou OFX de la banque, format fixé sur un relevé anonymisé ; agrégateur bancaire en option | Rien |
| Grille FNO et NGAP | Veille des tarifs et des parts | Lecture mensuelle des pages publiques, comparaison d'empreinte | Rien |
| Google Agenda | Publication des visites, en option | API, à sens unique, libellé sans nom de patient | Date, lieu |

Pour le lien de paiement, Stripe prélève 1,5 % + 0,25 € par carte européenne standard, sans abonnement, liens de paiement inclus ([tarifs Stripe](https://stripe.com/fr/pricing)). Sur un bilan à 88,37 €, cela fait 1,58 € ; un virement ne coûte rien. Le choix du prestataire reste ouvert (section 14).

## 10. Sécurité, confidentialité et conformité

Les données de santé restent sur le poste de l'orthophoniste, et rien n'en sort sans qu'elle l'ait vu.

**Pourquoi le local.** La certification HDS vise celui qui héberge des données de santé pour le compte d'un tiers. Qui conserve ses propres données sur son propre matériel n'est pas un hébergeur au sens de l'article L. 1111-8 du code de la santé publique, mais reste tenu de les sécuriser ([guide HDS](https://donneespersonnelles.fr/hebergement-donnees-sante-hds)). Une sauvegarde externalisée, elle, est une activité d'hébergement. D'où : base et documents en local, sauvegardes chiffrées sur un support que l'orthophoniste détient.

**Mesures à livrer**

- Serveur à l'écoute sur `127.0.0.1` uniquement.
- Mot de passe à l'ouverture et verrouillage après inactivité.
- Vérification au démarrage que le disque est chiffré ; avertissement sinon.
- Sauvegarde quotidienne chiffrée vers un support externe choisi, avec une procédure de restauration testée.
- Secrets (clés d'API, mot de passe de messagerie) dans le gestionnaire d'identifiants de Windows, jamais dans un fichier du dépôt.
- Journaux techniques sans nom de patient ni contenu de document.
- Journal d'audit des envois, factures, paiements et exports.
- Export complet des données d'un patient, pour répondre à une demande d'accès.

**Développement**

- Jeux de données fictifs générés par script ; aucun export réel dans le dépôt, même temporaire.
- Le dossier des données réelles est hors du dépôt et interdit de lecture à Claude Code par une règle de permission.
- Les pièces jointes au projet (modèles, exemples d'ordonnances, factures) sont anonymisées avant d'entrer dans le dépôt.

**Points de vigilance sur l'existant**

- Les comptes rendus sont aujourd'hui rédigés dans Google Docs. La certification HDS de Google vaut pour Google Cloud et Google Workspace utilisés par des entreprises ([Google](https://cloud.google.com/security/compliance/hds?hl=fr)) ; un compte grand public n'est pas mentionné dans ce périmètre. Le formulaire local règle la question.
- Un compte rendu envoyé par e-mail ordinaire circule hors messagerie sécurisée. Canal cible pour les médecins : Apicrypt ou MSSanté, sinon courrier.
- Pingen et le prestataire de paiement deviennent des sous-traitants : contrat et garanties à vérifier avant d'y faire passer des comptes rendus.
- Lire une photo d'agenda ou d'ordonnance avec un service d'IA externe enverrait des données de santé hors du poste. Cette lecture est désactivée par défaut et soumise à décision (section 14).

## 11. Architecture et choix techniques proposés

Proposition de départ, à challenger dans ton plan : une application Django sur SQLite, rendue côté serveur, lancée sur le poste.

&#91;embedded content: Architecture locale · 6 briques sur le poste, 7 services externes\]

Aucun flux automatique ne relie l'application à Soins 2000 : la fiche de saisie et les images passent par l'utilisatrice.

| Sujet | Proposition | Raison |
| --- | --- | --- |
| Langage et cadre | Python, Django | Application de gestion riche en formulaires : ORM, migrations, administration et validation fournis. Même langage pour piloter plus tard l'interface de Soins 2000 |
| Base | SQLite, un seul fichier | Rien à installer, sauvegarde par copie |
| Interface | Gabarits serveur, HTMX pour l'édition en ligne et la sauvegarde à la perte de focus | Réactif sans chaîne de build JavaScript |
| PDF | HTML et CSS convertis par le navigateur Edge du poste, lancé sans interface | Rendu fidèle sans dépendance lourde ; à valider par un essai au lot 0 |
| Feuille de soins papier | Remplissage des champs du formulaire PDF existant | Réutilise le formulaire déjà en usage |
| Fichiers | Arborescence locale Lieu / Patient / type de document ; chemin et empreinte en base | Lisible hors application, simple à sauvegarder |
| Tâches planifiées | Au démarrage, puis à intervalle régulier tant que l'application tourne | Pas de serveur permanent : relances et états de paiement se rattrapent à l'ouverture |
| Lancement | Démarrage à l'ouverture de session, fenêtre applicative du navigateur | Se comporte comme un logiciel installé |
| Connecteurs | Une interface par service, une implémentation de simulation, une implémentation réelle | Tests sans réseau, aucun envoi accidentel |
| Règles de facturation | Module pur, sans accès à la base ni au réseau | Testable par tables de cas |
| Tests | pytest, données fictives, un scénario de bout en bout par lot | Chaque lot se vérifie seul |

Si tu recommandes une autre pile, dis ce qu'elle apporte et ce qu'elle coûte sur Windows.

## 12. Lotissement et critères d'acceptation

Dix lots, livrés dans cet ordre ; la facturation et le suivi des paiements passent en premier, les ordonnances ensuite.

| Lot | Contenu | Vérification de fin de lot |
| --- | --- | --- |
| 0. Socle | Questions, plan validé, squelette, données fictives, mot de passe, sauvegarde chiffrée, essai de génération PDF | L'application démarre sur Windows ; une sauvegarde se restaure ; un PDF d'essai sort |
| 1. Référentiels | Lieux, contacts et rôles autour du patient, mesures de protection, écran maître-détail, import CSV | L'import d'un export fictif de même forme que le Google Sheet, doublons compris, produit un rapport et aucun doublon ; une modification en ligne survit au rechargement |
| 2. Actes et tarifs | Visites, actes, pièces présentes, nomenclature datée avec ses parts, calcul du déplacement et du circuit | Bilan 33,99 au 01/03/2026 = 88,37 €, dont 53,02 € de part CPAM et 35,35 € de ticket modérateur ; renouvellement 23,79 = 61,85 € ; trois bilans le même jour dans un lieu à 30 km aller-retour = 277,49 €, un seul IFD et un seul IK ; chaque ligne du tableau des circuits donne le bon circuit |
| 3. Facturation des patients | Factures du ticket modérateur et du montant total, numérotation, avoirs, PDF, envoi par e-mail, demande d'attestation, feuille de soins | Bilan 33,99 hors ALD avec Vitale : facture de 35,35 € ; sans Vitale : 88,37 € ; ALD avec Vitale : aucune facture et une créance CPAM de 88,37 € ; référence patient dans l'objet et le corps ; numéros sans trou |
| 4. Paiements et relances | Créances, revue hebdomadaire, import du relevé, rapprochements, chèques, relances, Pingen en simulation puis en test, mise en demeure, reprise du classeur de suivi | Sur un relevé fictif, chaque virement nominatif trouve sa facture et un virement CPAM groupé sa combinaison ; avec une horloge simulée, les relances suivent le calendrier et s'arrêtent au paiement ; un classeur fictif de même forme est repris avec ses statuts |
| 5. Ordonnances | Capture, contrôle, courrier unique par médecin, envoi par e-mail ou Apicrypt, demande d'ADELI, tâche d'appel, suivi, bascule | Trois patients d'un même médecin, avec signature, « à domicile » et ALD en défaut, produisent un seul courrier listant chaque point et la demande de régularisation, sans date imposée ; si un autre acte du lieu porte déjà le déplacement ce jour-là, « à domicile » n'est pas demandé ; sans e-mail ni Apicrypt, une tâche d'appel apparaît, et l'adresse saisie pendant l'appel déclenche l'envoi après validation |
| 6. Établissements | Facture par patient, facture mensuelle multi-entités, avoirs, suivi | Un mois fictif sur un site EHPAD et SMR produit deux factures aux totaux exacts |
| 7. CRBO et guidance | Formulaire de déglutition, PDF, envoi, fiche-patient | Le PDF reprend toutes les rubriques de l'annexe B ; la fiche entoure exactement les consignes choisies |
| 8. Soins 2000 | Fiche de saisie, liste du soir, statuts | La fiche d'un acte ALD à domicile contient chaque valeur de l'annexe A, dans l'ordre |
| 9. Options | Photo d'agenda, lien de paiement, SMS, agrégateur bancaire, intégration Apicrypt directe, MSSanté, pilotage de Soins 2000, lecture automatique d'ordonnance | Une vérification par option, définie au moment de la lancer |

## 13. Hors périmètre

L'application ne remplace ni Soins 2000, ni l'agenda papier, ni l'expert-comptable.

- Lecture de carte Vitale ou CPS, feuilles de soins électroniques, télétransmission : dans Soins 2000.
- Dépôt au DMP : fait hors de l'application, qui en suit seulement la réalisation.
- Comptabilité, déclarations fiscales et sociales : l'application exporte les encaissements, sans tenir de comptabilité.
- Facture électronique au format de la réforme : les actes de soins exonérés de TVA n'ont pas à être émis sous cette forme ([MACSF](https://www.macsf.fr/actualites/liberaux/comptabilite/facturation-electronique-profession-liberale-que-faire)). Un PDF suffit.
- Application mobile, accès simultané de plusieurs utilisateurs, plusieurs cabinets, synchronisation dans le cloud.
- Planning numérique, prise de rendez-vous en ligne, contrôle des chevauchements.
- Dossier médical au-delà du CRBO et des notes de séance.
- Recouvrement judiciaire (injonction de payer, commissaire de justice) : l'application s'arrête à la mise en demeure et à l'export du dossier.

## 14. Décisions à prendre et points à préciser

Vingt-six points restent ouverts ; les onze premiers changent l'architecture, l'ordre des lots ou le cadre légal.

**Décisions de cadrage**

- [ ] Ordonnance obtenue après l'acte : votre CPAM accepte-t-elle une régularisation a posteriori, et sous quelle forme ? Sinon : facture totale au payeur, accès direct ou abandon ? Une ordonnance datée du jour même de l'acte est-elle acceptée ?
- [ ] Accès direct : l'orthophoniste peut-elle l'utiliser pour les résidents de ses EHPAD, et sous quelle convention ? À confirmer avec la CPAM et la FNO. Si oui, une grande part des ordonnances à corriger disparaît.
- [ ] Apicrypt : votre femme a-t-elle un compte Apicrypt V2 ? Voie d'intégration à demander à l'APICEM : kit éditeur ou Apitunnel.
- [ ] Canaux vers les médecins : Apicrypt avant l'e-mail, comme proposé, ou l'inverse ?
- [ ] CRBO : formulaire local et PDF (recommandé), ou maintien de Google Docs et de l'Apps Script ?
- [ ] Lecture d'images par un service d'IA externe, pour l'agenda et les ordonnances : oui, non, ou seulement sous un contrat adapté aux données de santé ?
- [ ] Lien de paiement : aucun, Stripe, ou un autre prestataire à comparer ?
- [ ] SMS dans les relances : oui ou non, et avec quel prestataire ?
- [ ] Le gestionnaire doit-il accéder aux données depuis un second poste ?
- [ ] Soins 2000 : demander à Logisur'M s'il existe un import de patients ou de prescripteurs, et un export des paiements reçus pour le rapprochement CPAM.
- [ ] Banque : format d'export du relevé, CSV ou OFX, à fixer sur un relevé anonymisé.

**Règles métier à confirmer**

- [ ] Libellé à demander au médecin : intitulé de l'acte, libellé NGAP « Bilan orthophonique avec rééducation si nécessaire », ou les deux ? À valider avec la CPAM.
- [ ] ALD inconnue dans la fiche : demander au médecin, ou reprendre ce que dit l'ordonnance ?
- [ ] « À domicile » absente de toutes les ordonnances d'une visite : demander la mention à un seul médecin, ou à chacun ?
- [ ] Indemnités de déplacement : réparties 60 % CPAM et 40 % ticket modérateur, comme les actes ?
- [ ] Facture du ticket modérateur : toujours au payeur, ou parfois directement à la mutuelle ?
- [ ] Attestation obtenue après une facture totale : bascule vers l'Assurance Maladie avec un avoir ?
- [ ] Calendrier de relance de la section 7 : à valider ; montant minimal pour une mise en demeure ; échéance de 30 jours pour tous les payeurs ?
- [ ] Délais d'attente du médecin : avant sa relance, puis avant la bascule vers une facture totale.
- [ ] « IFA » : s'agit-il de l'IFD, de l'IFN ou de l'IFS ? IF et IK se cumulent-ils dans tous les cas ?
- [ ] Sites à facture mensuelle : lesquels, quelles entités, et comment rattacher un patient à l'EHPAD ou au SMR ?
- [ ] Facture d'établissement : garder les colonnes « part Sécurité sociale », « part mutuelle » et « passage Vitale » du modèle actuel ?
- [ ] Numéro de facture : format et numéro de départ, pour continuer la série existante.
- [ ] Rééducations : faut-il suivre le nombre de séances réalisées par série ?
- [ ] Information préalable des familles sur les honoraires non remboursés : faut-il un document d'accord dès la demande ?
- [ ] Classeur actuel : que signifient les deux couleurs de ligne sans légende, rose pâle et gris clair (annexe F) ?

**Pièces à joindre au dépôt, anonymisées**

- [ ] Exports CSV des onglets Etablissements et Contacts ; version fictive pour les tests.
- [ ] Classeur de suivi des paiements, avec des noms fictifs.
- [ ] Un relevé bancaire exporté, libellés et montants rendus fictifs.
- [ ] Modèles de facture : établissement, famille, et une facture mensuelle multi-patients.
- [ ] Messages actuels : envoi de facture, relance, demande au médecin.
- [ ] Modèle de CRBO et images des pictogrammes de la fiche-patient en bonne définition.
- [ ] Formulaire PDF de feuille de soins.
- [ ] Code de l'outil Windows de photo d'ordonnance et script d'envoi du CRBO.
- [ ] Trois à cinq ordonnances, conformes et non conformes.
- [ ] Captures des écrans de Soins 2000 cités en annexe A, sans donnée réelle.
- [ ] Identifiants de test Pingen et Apicrypt, conservés hors dépôt.

## 15. Annexes

### A. Saisie d'un acte dans Soins 2000 : cas ALD, carte Vitale présente

La fiche de saisie du module 6.10 suit ces quatorze étapes et fournit la valeur de la colonne de droite.

| Étape | Geste dans Soins 2000 | Valeur fournie par la fiche |
| --- | --- | --- |
| 1 | Brancher le lecteur, carte CPS déjà en place ; insérer la carte Vitale | Aucune |
| 2 | « + ordo », puis « lire la carte Vitale » ; saisir le code porteur CPS ; OK | Aucune : le code n'est jamais stocké |
| 3 | Choisir le bénéficiaire si la carte en porte plusieurs ; accepter la création du patient s'il est inconnu | Nom, prénom, date de naissance |
| 4 | Onglet « Prescription », chevron « prescripteur » ; sélectionner le médecin par la flèche à gauche de son nom | Nom du prescripteur |
| 5 | S'il est absent : « + prescripteur », saisir nom, prénom, identification ADELI ou RPPS, « accès annuaire », puis le sélectionner | Nom, prénom, ADELI, RPPS |
| 6 | Champ « prescrite le » | Date de l'ordonnance |
| 7 | Champ « début des actes » | Date de l'acte |
| 8 | Sous-onglet « scanner », « importer/exporter », « importer une image » ; choisir le fichier ; « valider » | Chemin de l'image de l'ordonnance, déjà orientée |
| 9 | Encart « maladie » : cocher « (4) Soins conformes au protocole ALD » | ALD : oui ou non |
| 10 | Premier patient de la visite dont l'ordonnance mentionne « à domicile » : cocher « domicile » et « facturer déplacement » | Déplacement à facturer : oui ou non |
| 11 | « > pas d'IK » ; champ « Plaine total A/R » ; cliquer « facturation moins de 4 km » ; OK | Km aller-retour du lieu ; km facturés attendus |
| 12 | « + nomenclature » : choisir l'acte par la flèche à gauche de son libellé | Code AMO et libellé portés sur le CRBO |
| 13 | « planifier les séances » | Date de l'acte |
| 14 | « facturer » ; cocher « carte Vitale » si elle est dans le lecteur, sinon « SCOR -> le patient ne peut pas signer » ; OK | Carte présente : oui ou non ; montant attendu pour contrôle |

Sans ordonnance le jour de l'acte, la saisie s'arrête après l'étape 3 : l'acte reste en brouillon, lié à la carte Vitale. Les étapes 4 à 14 se font à réception de l'ordonnance.

### B. Rubriques du bilan de déglutition

Le formulaire reprend le modèle actuel, intitulé « Bilan des fonctions oro-myo-faciales et de l'oralité / déglutition ».

| Bloc | Rubrique | Choix proposés |
| --- | --- | --- |
| En-tête | Patient, naissance, type de bilan, date, cotation, indications, destinataire | Type : initial ou renouvellement |
| Observations générales | Installation | Allongé, assis au lit, assis au fauteuil, assis sur chaise |
| Observations générales | Posture | Droite, penchée, en extension, flexion, voûtée |
| Observations générales | Type d'alimentation | Texte libre |
| Observations générales | Mode d'alimentation | Orale, per os, SNG, gastrostomie ou jéjunostomie |
| Observations générales | Respiration | Normale, encombrements |
| Observations générales | Vigilance | Normale, somnolence |
| Observations générales | Paralysie faciale | Droite, gauche, totale, tiers inférieur, non observée |
| Observations générales | Dissociation auto-volontaire | Présence, non observée |
| Observations générales | Canule | Présence, absence |
| Observations générales | Toux volontaire | Efficace, non efficace, non obtenue |
| Observations générales | Toux réflexe | Présence, non observée, diminuée |
| Observations générales | Dentition | Correcte, édentement, absente, appareil dentaire haut et bas |
| Motricité bucco-faciale | Lèvres, mandibule, langue, joues | Par zone, perturbations : tonicité, amplitude, précision, vitesse |
| Commentaires spécifiques | Commentaire | Texte libre |
| Observations au repas | Mise en bouche, solides et liquides | Correcte ou altérée ; difficultés motrices d'un membre supérieur, difficultés d'ouverture ou de fermeture de bouche, trop grosses quantités, autre |
| Observations au repas | Mastication | Correcte ou altérée ; ralentie, asymétrique, peu efficace, absente, autre |
| Observations au repas | Déglutition, solides et liquides | Correcte ou altérée ; garde en bouche, effort pour avaler, déglutitions multiples, élévation laryngée absente, réduite ou ralentie, toux directe ou secondaire, hemmage ou voix mouillée, stases buccales, incontinence labiale, reflux nasal, retard de déclenchement pharyngé |
| Diagnostic orthophonique | Sévérité de la dysphagie et défauts retenus | Transport laryngé, vidange buccale, protection des voies aériennes, mastication, mécanisme d'expulsion, motricité bucco-faciale, déclenchement pharyngé, mise en bouche, installation ou posture, pathologie à risque de fausses routes, troubles cognitifs, antécédents de fausses routes ou de pneumopathies ; précision libre pour chacun |
| Stratégies d'adaptation | Texture, hydratation, pain, médicaments, potages, autres boissons, aliments à éviter, postures, manœuvres, autres stratégies | Choix alignés sur la fiche-patient, plus texte libre |
| Pied de page | Remise à l'équipe soignante, mention de confidentialité, signature | Texte fixe des paramètres |

### C. Rubriques de la fiche-patient déglutition

Une page A4 ; l'application entoure les pictogrammes retenus.

| Rubrique | Pictogrammes |
| --- | --- |
| Texture | Trois niveaux de texture, libellés à fournir |
| Aliments à éviter | Dispersibles sans sauce nappante, doubles textures, aliments friables |
| Aides spécifiques au repas | Petite cuillère, couverts ergonomiques, tour d'assiette |
| Potage | Normal, épaissi, au verre à paille avec couvercle |
| Commentaires spécifiques | Faire tousser volontairement après avoir bu, hygiène intra-buccale quotidienne stricte, Frazier Water Protocol |
| Autonomie | En autonomie, sous surveillance |
| Hydratation | Eau plate, eau gazeuse, eau gélifiée, tout liquide à épaissir |
| Aides spécifiques à la boisson | Paille coudée, verre avec couvercle et paille coudée intégrée, verre à échancrure nasale, verre canard |
| Médicaments | Écrasés ou pilés, entiers, sécables ou coupés, un par un dans la compote à la petite cuillère |
| Pain | Normal ou baguette, pain de mie, pas de pain, coupé en petits morceaux |
| Plaisir alimentaire | Demi-tasse de café ou autre boisson appréciée, petits morceaux mous |
| Posture | Tête fléchie, dos droit à 90°, têtière et tête droite |

### D. Comportement de l'Apps Script actuel

1. Formulaire : établissement (liste fixe plus ajouts mémorisés), date du rapport, type de bilan, nom du patient, date de naissance.
2. Sous un dossier racine du Drive, création du dossier de l'établissement, puis d'un sous-dossier « CRBO ».
3. Copie du modèle sous le nom « CRBO-Déglutition-\[patient\]-\[jj-mm-aa\] » et remplacement des champs patient, date, naissance, type.
4. Nom de l'établissement inscrit dans la description du fichier ; lien du document renvoyé.

Les identifiants du modèle et du dossier racine sont écrits dans le code : à passer en configuration si le script est conservé.

### E. Évolution à anticiper : l'ordonnance numérique

L'ordonnance numérique couvre les actes d'orthophonie et porte un QR code contenant un numéro unique de prescription ; un professionnel non équipé la traite comme une ordonnance papier ([Assurance Maladie](https://www.ameli.fr/medecin/exercice-liberal/regles-de-prescription-et-formalites/ordonnance-numerique)). L'application se limite à stocker ce numéro quand il figure sur l'ordonnance.

### F. Classeur de suivi actuel

Le classeur « Comptes Factures Cab Ortho » contient des données réelles : pendant le développement, n'en utiliser qu'une copie aux noms remplacés.

| Onglet | Structure | Devenir |
| --- | --- | --- |
| SUIVI FACTURES | Une ligne par facture : patient, résidence, montant, date, e-mail du payeur, attestation, facture envoyée, facture payée et date, feuille de soins envoyée | Factures non soldées importées avec leur statut |
| COMPTES | Une colonne par mois ; une cellule par encaissement, colorée selon le payeur, en gras si le paiement est attendu | Remplacé par la vue des encaissements |

| Couleur de ligne dans SUIVI FACTURES | Statut importé |
| --- | --- |
| Vert clair, #D9EAD3 | Terminé |
| Rouge, #FF0000 | À relancer au bout d'un mois |
| Orange, #FF9900 | Relance faite, en attente |
| Violet clair, #D9D2E9 | Décédé |
| Rose pâle, #F4CCCC, et gris clair, #F3F4F6 | Sans légende : à faire préciser (section 14) |

À prévoir à l'import : montants tantôt nombres, tantôt texte avec virgule ou « / » ; dates tantôt dates, tantôt texte ; e-mail du payeur absent sur 38 lignes sur 50 ; suffixe « 1 » ou « 2 » quand un patient a plusieurs factures ; valeurs libres comme « Relance faite (jj/mm) » ou « PAYE SS ».

### G. Contenu des messages

Les textes définitifs partiront des messages actuels (section 14) ; chaque message contient au moins ce qui suit.

| Message | Contenu obligatoire |
| --- | --- |
| Envoi de facture | Référence dans l'objet ; montant, échéance et moyens de paiement ; demande de recopier la référence ; facture jointe |
| Relances 1 et 2 | Référence, date et montant de la facture, moyens de paiement, facture jointe ; ton courtois, puis ferme |
| Relance 3, courrier | Les mêmes éléments, avec un numéro pour joindre l'orthophoniste |
| Mise en demeure | Mentions de la section 7, délai de 15 jours, suite envisagée |
| Demande au médecin | Un bloc par patient : identité, date de l'acte, défauts constatés, corrections demandées, photo de l'ordonnance actuelle ; question ALD et demande d'ADELI s'il y a lieu ; moyen de renvoi |

Exemple de demande au médecin, à adapter :

> Docteur,
>
> À la demande de \[établissement\], j'ai réalisé les bilans orthophoniques ci-dessous. Ces actes ont déjà été effectués, dans l'intérêt immédiat et unique de chaque patient. Pour qu'ils puissent être pris en charge, pourriez-vous établir pour chacun une ordonnance de régularisation, datée du jour où vous la rédigez ?
>
> - &#91;NOM Prénom\], né(e) le \[date\] : bilan réalisé le \[date de l'acte\], ordonnance du \[date initiale\]. À corriger : \[intitulé « … », mention « à domicile », signature, partie ALD\].
> - &#91;NOM Prénom\], né(e) le \[date\] : bilan réalisé le \[date de l'acte\]. Question : ce soin est-il en rapport avec une ALD ?
>
> &#91;Si besoin\] Pourriez-vous aussi me communiquer votre numéro ADELI ?
>
> Vous pouvez me répondre par \[canal\], en rappelant les noms des patients.
>
> Avec mes remerciements,
>
> &#91;signature\]

## Sources

Pages consultées les 11 et 12 novembre 2026.

- [FNO, affiches NGAP du régime général, tarifs au 23 février 2026](https://fno.fr/wp-content/uploads/2026/03/AffichesNGAP-RegimeGeneral-2026.pdf)
- [FNO, la NGAP : libellés de prescription et version en vigueur](https://fno.fr/la-nomenclature-generale-des-actes-professionnels-ngap/)
- [FNO, les demandes d'indus de la CPAM](https://fno.fr/les-demandes-dindus-de-la-cpam/)
- [Assurance Maladie, circulaire CIR-19/2023 sur l'avenant 20 des orthophonistes](https://circulaires.ameli.fr/sites/default/files/directives/cir/2023/CIR-19-2023.pdf)
- [FNO, FAQ sur l'accès direct, janvier 2024](https://fno.fr/wp-content/uploads/2024/11/20240124_FAQ-Acces-direct.pdf)
- [Assurance Maladie, ordonnance numérique](https://www.ameli.fr/medecin/exercice-liberal/regles-de-prescription-et-formalites/ordonnance-numerique)
- [egora, un médecin peut-il antidater une ordonnance ?](https://www.egora.fr/gestion-du-cabinet/juridique/un-medecin-peut-il-antidater-une-ordonnance)
- [Cabinet Labrugère, le formalisme attaché à une ordonnance médicale (cour d'appel d'Amiens, 2 avril 2024)](https://www.labrugere-avocat-lyon.fr/veille/le-formalisme-attache-a-une-ordonnance-medicale/)
- [Soins 2000, site de l'éditeur](https://www.soins2000.com/)
- [Pingen, SDK officiel de l'API v2](https://github.com/pingencom/pingen2-sdk-php)
- [Pingen, lettres recommandées en France](https://www.pingen.fr/fr/recommande/)
- [Apicrypt, logiciels compatibles et kits pour éditeurs](https://apicrypt.org/index.php?page=2&sspage=18)
- [Apicrypt, FAQ sur la version 2 et MSSanté, octobre 2018](https://www.apicrypt.org/files/communication/FAQ_APICRYPT_V2_oct18_BD.pdf)
- [Mailiz, interconnexion avec les logiciels](https://mailiz.mssante.fr/ensavoirplus)
- [Agence du numérique en santé, extraction RPPS en libre accès](https://www.data.gouv.fr/datasets/69025e6c73d1f9b79ca3c365)
- [Agence du numérique en santé, extraction des boîtes MSSanté](https://www.data.gouv.fr/datasets/6902546dfc27585fa038d104)
- [Stripe, tarifs France](https://stripe.com/fr/pricing)
- [Legalstart, la mise en demeure](https://www.legalstart.fr/fiches-pratiques/recouvrement/mise-en-demeure/)
- [donneespersonnelles.fr, guide de l'hébergement de données de santé](https://donneespersonnelles.fr/hebergement-donnees-sante-hds)
- [Google Cloud, certification HDS](https://cloud.google.com/security/compliance/hds?hl=fr)
- [MACSF, facturation électronique et professions libérales](https://www.macsf.fr/actualites/liberaux/comptabilite/facturation-electronique-profession-liberale-que-faire)
- [Village de la Justice, le point sur l'ordonnance électronique](https://www.village-justice.com/articles/point-sur-ordonnance-electronique,25746.html)
- [Claude Code, mémoire et fichiers CLAUDE.md](https://code.claude.com/docs/en/memory.md)
- [Claude Code, bonnes pratiques](https://code.claude.com/docs/en/best-practices.md)

## 16. Décisions du 13 et du 14 novembre 2026

Ces décisions de l'utilisateur priment sur les sections précédentes là où elles les contredisent. Le registre complet, avec l'emplacement de chaque règle dans le code, est dans `docs/DECISIONS.md`.

| Sujet | Décision | Section modifiée |
| --- | --- | --- |
| Assistant IA | De l'IA partout : l'assistant prépare, l'utilisateur vérifie et valide. Modèle Gemma 4 sur un ordinateur du réseau de la maison ; aucune adresse d'Internet n'est acceptée ; éteint par défaut | 6.3, 9, 10, 12 (lot 9), 14 |
| Navigateur | Chrome partout, pour l'écran et pour les PDF ; Edge en repli | 11 |
| Matériel | Surface Pro 10 5G, écran 13 pouces ; interface sombre | 3 |
| Mot de passe | Pas de mot de passe à l'ouverture pour l'instant ; réactivable dans les paramètres | 10 |
| Avoirs | Jamais d'avoir. Une facture fausse est annulée, son numéro n'est pas réutilisé, puis elle est refaite | 6.5, 6.8, 7 |
| Regroupement | Une facture par patient, par payeur et par jour d'acte | 6.5 |
| Facture d'établissement | Sans colonnes « part Sécurité sociale », « part mutuelle » ni « passage Vitale » | 6.8 |
| Déplacement | Jamais porté par un acte en attente ; une case permet de choisir le patient qui porte les IK et l'IF | 7 |
| Site à plusieurs entités | Le rattachement du patient à l'EHPAD ou au SMR est exigé par une fenêtre avant d'ajouter l'acte | 6.1, 6.8 |
| Accès direct | Non utilisé : l'option est masquée | 6.3, 6.4 |
| Ordonnance de régularisation | Une ordonnance corrigée datée après le bilan est acceptée ; une ordonnance non conforme n'envoie jamais l'acte vers l'Assurance Maladie | 6.3, 7 |
| Canaux vers les médecins | Un ordre de contact par médecin ; par défaut e-mail, Apicrypt, MSSanté, courrier | 6.3, 9 |
| Compte rendu | Envoyé selon l'ordre de contact du médecin, e-mail ordinaire compris, sans avertissement supplémentaire ; mise en page du modèle Word fourni | 6.9, 10 |
| Relances | Dix jours au moins entre deux relances ; rappel tous les 30 jours, sans fin, jusqu'au paiement ou à l'arrêt décidé par l'utilisateur ; plus d'arrêt pour prescription | 6.7, 7 |
| Petites sommes | Sous 20 €, moyens gratuits seulement (e-mail, appel) ; pas de mise en demeure | 7 |
| Payeur sans e-mail | Une tâche « trouver le téléphone ou l'e-mail » ; le courrier payant ne part que coché exprès | 6.5, 6.7 |
| Dimanche | Aucune facture ni relance envoyée le dimanche ; les courriers aux médecins et les comptes rendus ne sont pas concernés | 7 |
| Décès | Les relances vont au notaire : d'abord une déclaration de créance à la succession, par e-mail et par courrier, puis les mêmes règles que pour un payeur | 6.7, 7 |
| Mise en demeure | Datée du jour où l'utilisateur valide l'envoi | 7 |
| Messagerie | Les e-mails réels partiront par Gmail, avec un mot de passe d'application ; tout reste simulé d'ici là | 9 |
| Reprise du classeur | On part de zéro ; l'outil de reprise est gardé pour la fin | 6.6, annexe F |
| Installation | Installateur à double-clic sur la Surface, apporté par Google Drive ; ouverture au démarrage de Windows | 11 |
| Améliorations acceptées | Bulles d'explication des termes, écran « Ma journée », assistant de mise en route, tableau de bord du mois, recherche unique, bouton clair / sombre, éditeur des messages avec aperçu | 6.11 |

Restent en suspens à la demande de l'utilisateur : l'activation des vrais e-mails sur la Surface, les pièces à fournir (pictogrammes, libellés des textures, formulaire de feuille de soins), le déplacement quand aucune ordonnance ne mentionne « à domicile », la signature sur le compte rendu.

## 17. Décisions du 15 novembre 2026

Ces décisions de l'utilisateur priment sur les sections précédentes là où elles les contredisent. Le registre complet (D74 à D96) est dans `docs/DECISIONS.md`.

| Sujet | Décision | Section modifiée |
| --- | --- | --- |
| Assistant « masqué » | L'utilisateur n'appelle pas l'assistant : il travaille seul sur ce qui arrive (boîte mail relevée toutes les 2 heures, ordonnance scannée) et dépose demandes, fiches à relire et tâches sur le tableau de bord | 6.2, 6.11, 9, 10 |
| Message vocal | Un message vocal reçu en MP3 par e-mail est transcrit ; les demandes de bilan sont créées, la fiche de l'établissement aussi, avec le numéro de l'appelant et une tâche « compléter la fiche » | 6.1, 6.2 |
| Rendez-vous | L'utilisateur choisit le jour et la demi-journée ; un e-mail propose le passage et invite l'établissement à envoyer les ordonnances | 6.2 |
| Jour de visite | Les bilans vides sont prêts le jour J ; on en ajoute un en un geste ; l'ordonnance scannée crée le patient, l'acte et le médecin après relecture ; il n'y a pas de bouton « Bilan fait » | 6.2, 6.4 |
| Fiches lues par l'assistant | Un contact, un médecin ou un patient n'est créé qu'après relecture, avec la liste des homonymes ; il est ensuite rattaché à l'établissement et au patient | 6.1, 6.3 |
| ALD sur l'ordonnance | Sans mention sur l'ordonnance, la fiche du patient décide ; sans information nulle part, l'utilisateur choisit : ALD, hors ALD ou inconnu | 7 |
| Heures de l'assistant | L'ordinateur de l'assistant est allumé de 18 h à 20 h ; hors de cette plage, les demandes attendent | 9 |
| Modèle payant | Envisagé si le modèle local est trop lent ; non branché : la décision reste à confirmer, car des données de santé quitteraient le poste | 10, 14 |
| Journaux | Gardés sans limite, regroupés tous les 30 jours ; un rapport se crée en cas de problème | 10 |
| Sauvegarde | Chiffrée par un mot de passe, dans un format qu'un logiciel courant ouvre (ZIP chiffré AES-256) ; elle part dans un dossier Google Drive ; les ordonnances en font partie | 10 |
| Bilan | Il se remplit en cochant sur la tablette ; en-tête pré-rempli ; sous le bilan, des cases d'envoi par destinataire et par moyen, grisées sans coordonnées ; destinataire « personnalisé » | 6.9 |
| Toux | Toux directe et toux secondaire se cochent séparément, pour les solides et pour les liquides | annexe B |
| Signature | L'image de la signature se dépose dans les paramètres et s'imprime sur chaque compte rendu | 6.9 |
| Courrier au médecin | Bilan pas encore fait : « Je vais réaliser à domicile dans les prochains jours les bilans orthophoniques ci-dessous. » | 6.3, annexe G |
| Mention « à domicile » | Dotation globale : jamais demandée. Établissement hors dotation globale : les autres actes sont facturés, celui dont on attend l'ordonnance attend et porte le déplacement. Domicile : demande systématique, carte Vitale lue, télétransmission plus tard | 7 |
| Notaire | Déclaration de créance par e-mail seul ; courrier après 7 jours sans réponse ; relances reprises de zéro, à un rythme rapide, avec une nouvelle mise en demeure | 6.7, 7 |
| Annonce de visite | Elle ne part pas le dimanche | 7 |
| Tableau de bord | L'âge d'une facture se compte depuis son envoi ; une facture pas encore envoyée compte dans « En attente de paiement » | 6.11 |
| Messages | L'alerte « mots médicaux » de l'écran des messages est retirée | 6.7 |

Restent à trancher : le moteur de transcription des messages vocaux (le modèle local refuse l'audio), le modèle payant, le réglage Gmail pour lire la vraie boîte, les documents de mise en forme (dossier `templates/IMPORTS` vide le 15/11).
