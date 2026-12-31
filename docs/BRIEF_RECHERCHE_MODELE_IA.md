# Brief de recherche — quel modèle d'IA pour un logiciel de gestion d'orthophoniste ?

*À coller tel quel dans un outil de recherche approfondie. Rédigé le 22/11/2026. Les passages
entre crochets `[à compléter]` sont à remplir avant de lancer la recherche.*

## Ta mission

Tu es chargé de recommander le ou les modèles d'IA les mieux adaptés à un logiciel de gestion
utilisé par une orthophoniste libérale en France. Je veux une recommandation **par fonction**
(liste plus bas), pas un classement général, avec les prix et les limites **vérifiés à la date
de ta recherche** sur les pages officielles des fournisseurs. Ce domaine change tous les
mois : ne t'appuie pas sur ta mémoire, cite la page et la date pour chaque chiffre, et dis
clairement ce que tu n'as pas pu vérifier.

## Le contexte

- Logiciel local (Django, SQLite) sur une tablette Surface Pro 10 sous Windows, utilisée en
  visite à domicile et en EHPAD, souvent en 5G, parfois sans réseau.
- Deux utilisateurs, ni développeurs ni informaticiens. Tout est en **français**.
- Les contenus sont des **données de santé** de patients âgés : ordonnances, comptes rendus,
  e-mails d'EHPAD. Cadre : France, secret professionnel, RGPD. Les utilisateurs acceptent
  aujourd'hui un service payant en ligne ; ils veulent savoir précisément ce que chaque
  option implique (pays d'hébergement, conservation des données, entraînement sur les
  données, existence d'une offre « hébergeur de données de santé » ou d'un contrat adapté).
- Principe non négociable : **l'IA pré-remplit ou propose, un humain valide toujours.**
  Aucune écriture, aucun envoi, aucune facture sans validation.
- Volume : faible. [à compléter : nombre d'ordonnances par semaine, d'e-mails par jour, de
  minutes de dictée par jour.] À défaut, raisonne sur 20 ordonnances, 50 e-mails et
  60 minutes de dictée par semaine.

## Ce qui existe aujourd'hui

- **Modèle local** : Gemma 4 (26 milliards de paramètres, version quantifiée « QAT ») servi
  par LM Studio sur un ordinateur de la maison, par une API compatible OpenAI.
  Matériel : [à compléter : carte graphique et mémoire vidéo, mémoire vive, processeur].
  Disponible pour de gros travaux de 18 h à 20 h et de 23 h à 6 h.
- **Mesures sur ce modèle** (données fictives) : environ 0,15 s par jeton lu, 1,5 à 7 jetons
  écrits par seconde ; une photo d'ordonnance demande environ 3 minutes ; la lecture est
  juste sur une image de 1100 pixels de côté, fausse sur les petits caractères à 800 pixels ;
  les sorties JSON contraintes par un schéma fonctionnent ; il **n'accepte pas l'audio** ;
  quand le texte ne dit rien, il invente ou déduit, ce qui a obligé à exiger des listes de
  valeurs fermées et une citation mot pour mot vérifiée par le programme.
- **Modèle en ligne déjà branché, pas encore essayé** : Claude Haiku 5.5 par l'API
  d'Anthropic (sorties structurées par schéma JSON, images en entrée).
- **Dictée** : la reconnaissance vocale du navigateur Chrome (Web Speech API), en mode « sur
  l'appareil » ou « en ligne ».

## Les fonctions à couvrir

Pour chacune : entrée, sortie attendue, et ce qui compte le plus.

| N° | Fonction | Entrée | Sortie | Ce qui compte |
| --- | --- | --- | --- | --- |
| 1 | Lire une ordonnance | Photo prise à la tablette ou PDF scanné ; texte imprimé, tampons, **écriture manuscrite de médecin** | JSON : date, signature présente, mention « à domicile », zone ALD, texte de la prescription, nom et identifiants du prescripteur, nom du patient | Exactitude sur le manuscrit et les petits caractères ; ne rien inventer ; dire « illisible » |
| 2 | Lire un e-mail de demande de bilan | Texte d'un e-mail d'EHPAD, parfois long et mal structuré | JSON : établissement, demandeur, téléphone, patients nommés, nombre de bilans, motif | Chaque valeur doit figurer dans le texte ; pas de déduction |
| 3 | Lire une photo d'agenda papier | Photo d'une page manuscrite | Liste de visites : date, lieu, demi-journée | Manuscrit ; associer à une liste de lieux fournie |
| 4 | Remplir une fiche contact | Texte collé (signature d'e-mail, carte de visite) | Champs de la fiche | Formats (téléphone, e-mail, RPPS) |
| 5 | Cocher un compte rendu depuis des notes | Notes dictées ou tapées | Cases d'un formulaire clinique (une centaine de choix fermés) | Chaque case justifiée par une citation des notes |
| 6 | Rédiger conclusion et projet thérapeutique | Formulaire rempli | Deux à quatre paragraphes en français professionnel | Qualité du français médical, sobriété, aucune invention |
| 7 | Rapprocher un virement | Libellé bancaire + 8 factures candidates | La facture correspondante ou « aucune » | Fiabilité ; accepter de ne pas répondre |
| 8 | Reformuler un message type | Modèle d'e-mail avec variables | Même message plus courtois, plus ferme ou plus court | Garder variables et montants à l'identique |
| 9 | Orienter une question | Question en langage courant | Un écran parmi une liste fermée | Rapidité |
| 10 | **Dictée en direct** | Voix en français, vocabulaire médical (déglutition, dysphagie, presbyphagie…), environnement bruyant d'EHPAD | Texte qui s'écrit au fur et à mesure dans un champ | Latence faible, ponctuation, termes médicaux, noms propres |
| 11 | **Transcrire un message vocal** | Fichier MP3 d'un répondeur, 30 s à 3 min, qualité téléphonique | Texte | Noms propres, numéros de téléphone |

## Les questions auxquelles répondre

1. **Fonctions 1 et 3 (manuscrit).** Quels modèles lisent le mieux une ordonnance manuscrite
   française photographiée ? Compare les modèles généralistes avec vision (en ligne et
   locaux) et les outils spécialisés en lecture de documents et de manuscrit. Existe-t-il des
   évaluations publiques sur l'écriture manuscrite médicale ou en français ? Faut-il une
   étape de lecture de texte avant le modèle de langage ?
2. **Local ou en ligne.** Sur le matériel indiqué, quel modèle local ferait mieux que
   Gemma 4 26B pour les fonctions 1 à 9, et à quelle vitesse réaliste ? Quel matériel
   faudrait-il pour descendre sous 20 secondes par ordonnance, et à quel prix ?
3. **En ligne.** Pour chaque fournisseur sérieux (Anthropic, Mistral, Google, OpenAI et tout
   autre pertinent) : modèle conseillé par fonction, prix par million de jetons, coût mensuel
   estimé pour le volume ci-dessus, latence, qualité des sorties JSON contraintes, limites de
   taille d'image.
4. **Données de santé.** Pour chaque option en ligne : pays de traitement, durée de
   conservation, option « zéro conservation », engagement de non-entraînement, certification
   « hébergeur de données de santé » (HDS) ou équivalent, contrat de sous-traitance RGPD
   disponible pour un très petit client. Lesquelles proposent un traitement dans l'Union
   européenne ?
5. **Voix (fonctions 10 et 11).** Compare les services de transcription en direct et en
   différé pour le français : précision sur le vocabulaire médical, latence, prix à la
   minute, possibilité de fournir une liste de mots propres au métier, hébergement. Inclure
   les solutions locales (famille Whisper et dérivés, autres) avec le matériel nécessaire
   pour du quasi temps réel sur une tablette ou sur l'ordinateur de la maison. La
   reconnaissance « sur l'appareil » de Chrome gère-t-elle le français, et avec quelle
   qualité ?
6. **Un seul fournisseur ou plusieurs ?** Y a-t-il un fournisseur qui couvre correctement
   texte, vision et voix, pour n'avoir qu'une clé et qu'un contrat ? Sinon, quelle
   combinaison minimale recommandes-tu ?
7. **Fiabilité.** Quels modèles hallucinent le moins sur de l'extraction stricte (répondre
   « absent » quand l'information manque) ? Cite des évaluations si elles existent.

## Ce que j'attends en retour

1. Un **tableau par fonction** : meilleur choix en ligne, meilleur choix local, solution de
   repli, avec prix, latence attendue et niveau de confiance.
2. Une **recommandation finale en trois scénarios** : (a) tout en local, (b) tout en ligne
   chez un seul fournisseur, (c) mixte ; avec le coût mensuel de chacun et ce que chacun fait
   sortir de la tablette.
3. Un **protocole d'essai** réalisable en une demi-journée avec des données fictives :
   10 ordonnances manuscrites inventées, 10 e-mails, 5 minutes de dictée, et les critères
   pour départager.
4. La **liste des sources** avec leur date, et la liste de ce que tu n'as pas pu vérifier.

Écris en français, pour un lecteur qui n'est pas informaticien : explique chaque terme
technique la première fois.
