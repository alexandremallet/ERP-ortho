# Installer Gestion orthophonique sur la Surface

Ce mode d'emploi s'adresse à quelqu'un qui n'est pas informaticien. Les phrases sont
courtes ; chaque mot technique est expliqué la première fois, entre parenthèses.

En bref : sur l'ordinateur où le logiciel est développé, on prépare un **paquet** (un
dossier qui contient tout le logiciel). On copie ce dossier sur la Surface. Sur la
Surface, on double-clique sur **Installer.cmd**. C'est tout.

---

## 1. Avant de commencer

Il faut trois choses sur la Surface.

**La Surface elle-même**, allumée, branchée sur le secteur (l'installation dure environ
cinq minutes), avec votre session Windows ouverte.

**Python 3.12 ou plus récent.** Python est le langage dans lequel le logiciel est écrit ;
la Surface en a besoin pour le faire tourner.

- Pour vérifier s'il est là : touche Windows, tapez `cmd`, ouvrez « Invite de
  commandes ». Dans la fenêtre noire, tapez `py --version` puis Entrée. Si vous lisez
  « Python 3.12 » (ou 3.13, 3.14…), c'est bon. Sinon, installez-le.
- Pour l'installer : dans Chrome, ouvrez **https://www.python.org/downloads/windows/**.
  Cliquez sur la dernière version, puis sur « Windows installer (64-bit) ». Lancez le
  fichier téléchargé. **Cochez la case « Add python.exe to PATH »** en bas de la
  première fenêtre, puis cliquez sur « Install Now ».
- N'utilisez pas la version du Microsoft Store : elle range les fichiers dans un dossier
  caché de Windows, ce qui gênerait les sauvegardes. L'installateur la refuse.

**Google Chrome.** Le logiciel s'affiche dans une fenêtre Chrome et s'en sert pour
fabriquer les PDF (les factures, les courriers).

- Pour vérifier : cherchez « Chrome » avec la touche Windows. S'il apparaît, c'est bon.
- Pour l'installer : ouvrez **https://www.google.com/chrome** dans Edge et suivez
  l'écran.

Pas besoin de droits d'administrateur (le compte qui a tous les pouvoirs sur
l'ordinateur) : tout s'installe dans votre propre session.

---

## 2. Préparer le paquet sur ce poste

Sur l'ordinateur de développement, dans le dossier du projet, ouvrez un terminal (une
fenêtre où l'on tape des commandes) et tapez :

```
.venv\Scripts\python.exe deploiement\preparer_paquet.py --avec-roues
```

- `--avec-roues` met dans le paquet les **bibliothèques** (les briques toutes faites
  dont le logiciel a besoin), déjà téléchargées. La Surface n'aura alors pas besoin
  d'Internet pour installer. Sans cette option, le paquet est plus petit, mais la
  Surface devra être connectée à Internet pendant l'installation.
- Pour voir ce qui serait mis dans le paquet sans rien écrire : ajoutez `--dry-run`.

Le paquet apparaît dans `sorties\paquet-installation\OrthoGestion-AAAAMMJJ` (la date du
jour). Le script affiche ce qu'il a **écarté** : il refuse d'embarquer tout ce qui
ressemble à des données de patients ou à un secret (base de données, documents Word,
tableurs, clés, mots de passe). Le modèle `crbo.docx`, qui porte les coordonnées réelles
du cabinet, est toujours écarté ; c'est normal.

Le paquet contient :

- `Installer.cmd`, `Mettre-a-jour.cmd`, `Desinstaller.cmd` : les fichiers sur lesquels on
  double-clique ;
- `LISEZ-MOI.txt` (dix lignes), `MODE-D-EMPLOI.txt` (ce document), `VERSION.txt` (date,
  version, nombre de fichiers) ;
- `application` : le logiciel ; `roues` : les bibliothèques (avec `--avec-roues`).

---

## 3. L'apporter sur la Surface

Deux façons au choix.

**Par Google Drive.** Copiez le dossier `OrthoGestion-AAAAMMJJ` dans un dossier de votre
Google Drive. Sur la Surface, attendez qu'il apparaisse dans Google Drive, puis
**copiez-le sur le bureau** de la Surface (clic droit, Copier ; sur le bureau, clic
droit, Coller). Travailler depuis le bureau évite les lenteurs de Drive.

**Par clé USB.** Copiez le dossier sur la clé. Branchez la clé sur la Surface et copiez
le dossier sur le bureau.

Le paquet ne contient aucune donnée de patient : il peut passer par Drive ou par une
clé sans risque.

---

## 4. Installer

1. Ouvrez le dossier `OrthoGestion-AAAAMMJJ` sur le bureau de la Surface.
2. Double-cliquez sur **Installer.cmd**.
3. Si une fenêtre bleue « Windows a protégé votre ordinateur » apparaît : cliquez sur
   « Informations complémentaires », puis « Exécuter quand même ». Windows affiche cet
   avertissement pour tout fichier qu'il ne connaît pas.
4. Une fenêtre noire s'ouvre et affiche huit étapes, chacune avec « OK » en vert quand
   elle est réussie :
   - **Étape 1** : vérification de Windows (quelques secondes) ;
   - **Étape 2** : recherche de Python (quelques secondes) ;
   - **Étape 3** : recherche de Google Chrome (immédiat) ;
   - **Étape 4** : copie du logiciel sur la Surface (quelques secondes) ;
   - **Étape 5** : installation des bibliothèques (une à trois minutes ; jusqu'à
     cinq minutes si elles viennent d'Internet) ;
   - **Étape 6** : préparation de la base de données (le fichier où le logiciel range
     tout ce que vous saisissez) et chargement des tarifs (environ trente secondes) ;
   - **Étape 7** : vérification que le logiciel peut démarrer (quelques secondes) ;
   - **Étape 8** : création de deux icônes sur le bureau, « Gestion orthophonique »
     (pour ouvrir le logiciel) et « Relancer Gestion orthophonique » (s'il est
     bloqué, voir chapitre 8), et de l'ouverture automatique au démarrage de Windows.
5. À la fin, un récapitulatif dit où sont vos données et propose d'ouvrir le logiciel :
   tapez `O` puis Entrée.

Compter cinq minutes en tout. Si une étape échoue, la fenêtre l'explique en français et
s'arrête proprement ; vos données ne sont jamais touchées.

Rien n'est changé dans les réglages de Windows : l'installateur s'autorise à tourner
pour cette fois seulement.

---

## 5. Premier lancement

Double-cliquez sur l'icône **Gestion orthophonique** du bureau. Une fenêtre s'ouvre
après quelques secondes. Faites ensuite, dans cet ordre :

1. **Renseigner le cabinet** : menu **Paramètres**. Nom, adresse, identifiants
   professionnels, coordonnées bancaires (pour les factures). Chaque champ s'enregistre
   dès que vous le quittez.
2. **Vérifier les tarifs** : menu **Visites**, onglet **Tarifs et nomenclature**.
   Les tarifs de la grille officielle y sont déjà chargés (30 actes). Ouvrez la grille,
   vérifiez quelques montants (par exemple le bilan à 88,37 €), puis cliquez sur
   « Valider cette grille ». Tant qu'elle n'est pas validée, le logiciel affiche
   « non validée ».
3. **Configurer la sauvegarde** : menu **Sauvegarde**.
   - **Le dossier** : si Google Drive est installé sur la Surface, l'écran propose un
     bouton « Utiliser G:\Mon Drive\Sauvegardes OrthoGestion » : un clic suffit (le
     dossier est créé dans votre Drive). Sinon, indiquez le chemin d'un dossier qui
     existe déjà (un dossier de Google Drive, ou une clé USB) puis « Enregistrer ce
     dossier ».
   - **Le mot de passe** : il sert à chiffrer, c'est-à-dire rendre illisible sans lui,
     chaque sauvegarde. Le plus sûr : cliquez sur « Générer un mot de passe fort ». Le
     logiciel fabrique, sur la Surface, un mot de passe de 64 caractères et l'affiche
     **une seule fois** : cliquez sur « Copier », collez-le tout de suite dans votre
     gestionnaire de mots de passe (KeePass) et enregistrez KeePass, puis cochez « Je
     l'ai enregistré dans mon gestionnaire de mots de passe » et « Utiliser ce mot de
     passe pour les sauvegardes ». Vous pouvez aussi le choisir vous-même (au moins 16
     caractères ; lettres sans accent, chiffres, espaces et signes du clavier comme
     `! ? - _ # @`). **Sans ce mot de passe, personne (pas même vous) ne peut relire une
     sauvegarde** : gardez-en une copie hors de la Surface (base KeePass copiée sur un
     autre appareil, ou papier en lieu sûr), sinon une panne de la Surface emporterait
     aussi le mot de passe. Le
     logiciel le garde dans le coffre de Windows pour la sauvegarde automatique ; il
     n'est écrit dans aucun fichier.
   - Cliquez ensuite sur « Sauvegarder maintenant ». Le logiciel fait ensuite une
     sauvegarde chaque jour, tant que le dossier est accessible (Google Drive ouvert, ou
     clé branchée). Aucune ancienne sauvegarde n'est effacée.
4. **Régler la messagerie Gmail** : menu **Messagerie (réglage des e-mails)**. Gmail
   refuse votre mot de passe habituel pour un logiciel ; il faut un **mot de passe
   d'application** (un code de 16 lettres que Google fabrique pour un seul logiciel) :
   - dans Chrome, ouvrez votre compte Google, rubrique **Sécurité** ;
   - activez la **validation en deux étapes** si ce n'est pas déjà fait ;
   - cherchez « Mots de passe des applications », créez-en un nommé « Gestion
     orthophonique », copiez les 16 lettres ;
   - collez-les dans l'écran Messagerie du logiciel, puis « Tester la connexion » et
     « M'envoyer un message d'essai ».
   Le mot de passe est rangé dans le coffre de Windows (le gestionnaire d'identifiants),
   jamais dans un fichier.

   **À savoir** : par sécurité, le logiciel installé reste pour l'instant en
   « simulation » (aucun e-mail ne part vraiment ; l'écran Messagerie affiche « Garde-fou
   global actif »). L'interrupteur qui autorise les vrais envois sur la Surface sera
   ajouté dans une prochaine version ; d'ici là, aucun e-mail ne part depuis la Surface.

---

## 6. Tous les jours

- Le logiciel s'ouvre tout seul quand vous allumez la Surface. Sinon, double-cliquez
  sur l'icône **Gestion orthophonique** du bureau.
- La fenêtre s'ouvre agrandie : elle occupe l'écran, mais la barre des tâches de
  Windows reste visible en bas.
- Fermer la fenêtre ne l'arrête pas complètement : il continue de tourner discrètement
  pour finir les envois en attente. C'est voulu. Il s'arrête quand vous éteignez la
  Surface.
- **Le logiciel est bloqué, s'assombrit, ou ne s'ouvre plus ?** Double-cliquez sur
  l'icône **Relancer Gestion orthophonique** du bureau. Attendez quelques secondes. Le
  logiciel se ferme, redémarre et rouvre sa fenêtre. Un message dit « Le logiciel a été
  relancé. ». Vos données ne risquent rien. Il ne faut jamais réinstaller pour cela.
- La sauvegarde se fait d'elle-même chaque jour si Google Drive est ouvert (ou si la
  clé de sauvegarde est branchée). L'écran Sauvegarde indique la date de la dernière.

---

## 7. Mettre à jour

**Le logiciel se met à jour tout seul** (versions du 31/12/2026 et suivantes). Il cherche les
nouvelles versions à l'ouverture, puis tous les quarts d'heure tant qu'il tourne. Quand une
version est prête, un bandeau le dit :

- « Installer maintenant » : le logiciel se ferme, une fenêtre montre l'avancement, puis il
  se rouvre. Comptez une minute environ, un peu plus si les bibliothèques changent ;
- sans rien faire : la version s'installe à la prochaine ouverture du logiciel.

La base est copiée avant chaque installation. Si quelque chose échoue, l'ancienne version
est remise et rouverte, et un bandeau le signale ; cette version n'est pas retentée d'office.
Sans Internet, le logiciel s'ouvre normalement.

**Dépôt GitHub privé.** Il faut une clé d'accès en lecture seule, à enregistrer une fois dans
**Plus → Mise à jour du logiciel**. Sur github.com, avec le compte propriétaire du dépôt :
Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new
token ; « Only select repositories » : `ERP-ortho` ; permission « Contents : Read-only ».
La clé est rangée dans le coffre de Windows. Quand elle expire, l'écran le dit : il faut en
créer une nouvelle.

### À la main (première fois, ou sans Internet)

Quand une nouvelle version est prête :

1. Préparez un nouveau paquet sur ce poste (chapitre 2) et apportez-le sur la Surface
   (chapitre 3).
2. Dans le **nouveau** dossier, double-cliquez sur **Mettre-a-jour.cmd**.
3. La fenêtre vous demande de fermer le logiciel. S'il tourne encore en arrière-plan,
   elle propose de l'arrêter : tapez `O` (pensez d'abord à finir la saisie en cours).
4. Elle fait une **copie de sécurité** de la base, datée, dans le dossier
   `avant-mise-a-jour` de vos données. Si la sauvegarde sur support externe est réglée
   et le support branché, elle en fait une aussi.
5. Elle remplace le logiciel, met à jour les bibliothèques si besoin, applique les
   évolutions de la base, puis relance le logiciel.

Compter deux à cinq minutes. **Si quelque chose échoue en route**, la fenêtre remet
d'elle-même l'ancienne version et le dit clairement : le logiciel fonctionne alors comme
avant. Aucune donnée n'est supprimée.

Double-cliquer de nouveau sur Installer.cmd alors que le logiciel est déjà installé
propose aussi la mise à jour.

---

## 8. En cas de problème

À chaque installation, mise à jour ou désinstallation, un **compte rendu** (fichier
journal) est écrit dans `%LOCALAPPDATA%\OrthoGestion\journaux` ; la fenêtre affiche son
chemin exact. C'est ce fichier qu'il faut m'envoyer. Il ne contient aucune donnée de
patient.

**« Python n'est pas installé » ou « version trop ancienne ».**
Installez Python comme au chapitre 1 (case « Add python.exe to PATH » cochée), puis
relancez Installer.cmd. À m'envoyer si cela persiste : le résultat de `py --version`.

**« Google Chrome n'est pas installé ».**
Installez Chrome (chapitre 1), puis relancez Installer.cmd.

**L'installation s'arrête à l'étape 5 (bibliothèques).**
Le paquet n'a pas les bibliothèques et la Surface n'a pas Internet. Connectez la Surface
(Wi-Fi ou 5G) et relancez, ou préparez un paquet avec `--avec-roues`. À m'envoyer : le
fichier journal.

**Le logiciel est bloqué, l'écran s'assombrit, ou il ne s'ouvre plus.**
1. Double-cliquez sur l'icône **Relancer Gestion orthophonique** du bureau.
2. Un petit message dit « Relance en cours ». Attendez : cela prend de quelques
   secondes à une demi-minute.
3. La fenêtre se rouvre, agrandie. Un message dit « Le logiciel a été relancé. ».
   Cliquez sur OK.

La relance arrête l'ancien logiciel bloqué et ferme ses fenêtres. Elle ne touche pas à
vos autres fenêtres Chrome. Vos données ne risquent rien : la saisie déjà enregistrée
reste là. Seul un champ en cours de frappe au moment du blocage peut être à refaire.
Ne réinstallez pas le logiciel pour cela : ce n'est jamais nécessaire.

Le double-clic sur l'icône normale **Gestion orthophonique** répare aussi tout seul un
logiciel bloqué : il le relance au lieu d'afficher une erreur. L'icône « Relancer »
fait la même chose, en plus sûr, et dit à la fin si cela a marché.

**Le message de la relance dit autre chose.**
- « un autre programme occupe sa place » : redémarrez la Surface, puis double-cliquez
  sur **Gestion orthophonique**. Si le message revient, envoyez-moi une photo du
  message.
- « ne s'arrête pas » ou « sa fenêtre ne s'ouvre pas » : redémarrez la Surface. Le
  logiciel se rouvre tout seul au démarrage.
- Un autre message, avec un code : redémarrez la Surface. Si le problème revient,
  envoyez-moi une photo du message.

**L'icône « Relancer » n'est pas sur le bureau.**
Elle arrive avec la version du 22/11/2026. Faites la mise à jour (chapitre 7) : elle
pose l'icône. En attendant, redémarrez la Surface.

**La mise à jour dit « J'ai remis l'ancienne version ».**
Rien n'est perdu : le logiciel fonctionne comme avant. Envoyez-moi le fichier journal
indiqué à l'écran ; je corrigerai le paquet.

Si une fenêtre affiche un message en rouge commençant par « ATTENTION », n'ouvrez pas le
logiciel et envoyez-moi le fichier journal : vos données sont intactes, et une copie de
sécurité existe dans `avant-mise-a-jour`.

---

## 9. Où sont mes données

Tout est dans `%LOCALAPPDATA%\OrthoGestion` (pour l'ouvrir : touche Windows + R, tapez
`%LOCALAPPDATA%\OrthoGestion`, Entrée). Ce dossier est **hors de Google Drive** : vos
données de santé ne partent pas dans le nuage.

| Élément | Ce que c'est |
| --- | --- |
| `ortho.sqlite3` | La base : patients, actes, factures, paiements… Ne jamais l'ouvrir ni la déplacer à la main. |
| `documents` | Ordonnances photographiées, factures, comptes rendus en PDF. |
| `avant-mise-a-jour` | Une copie de la base faite avant chaque mise à jour. |
| `journaux` | Les comptes rendus d'installation et de mise à jour. |
| `application`, `environnement` | Le logiciel lui-même (remplacé à chaque mise à jour). |

Les sauvegardes chiffrées sont dans le dossier choisi à l'écran Sauvegarde (par exemple
`G:\Mon Drive\Sauvegardes OrthoGestion`), une par jour, nommées
`ortho-sauvegarde-AAAAMMJJ-HHMMSS.zip` (année, mois, jour, heure). Chacune contient la
base, tous les documents (ordonnances scannées, factures, comptes rendus) et les
journaux. Le fichier est chiffré avant d'être déposé : sans le mot de passe, personne ne
peut le lire, même si quelqu'un accède à votre Google Drive.

### Rouvrir une sauvegarde à la main, sans le logiciel

Pour vérifier une sauvegarde ou récupérer un document, par exemple depuis un autre
ordinateur :

1. Installez **7-Zip**, gratuit (site `7-zip.org`). PeaZip, WinZip ou Keka (sur Mac)
   conviennent aussi. L'explorateur de Windows ne sait pas toujours ouvrir ces fichiers
   chiffrés.
2. Clic droit sur le fichier `ortho-sauvegarde-….zip` → **7-Zip** → **Ouvrir
   l'archive**. Deux éléments apparaissent : `LISEZ-MOI.txt` (ce mode d'emploi, lisible
   par tous, sans aucune donnée) et `sauvegarde.zip`.
3. Double-cliquez sur `sauvegarde.zip` : 7-Zip demande le **mot de passe**. Vous y
   trouvez `ortho.sqlite3` (la base), le dossier `documents` (les ordonnances sont
   rangées par établissement puis par patient), le dossier `journaux` et
   `manifeste.json` (la liste des fichiers avec leur empreinte).

Un mauvais mot de passe donne « Mot de passe incorrect » (« Wrong password ») et rien
n'est extrait.

### Remettre une sauvegarde dans le logiciel (restauration)

La restauration n'écrase jamais des données : elle se fait dans un dossier vide, puis
on indique au logiciel d'utiliser ce dossier.

1. Fermez le logiciel.
2. Copiez le fichier `ortho-sauvegarde-….zip` voulu sur la Surface (depuis Google Drive
   ou la clé). Les anciennes sauvegardes en `.orthosav` se restaurent de la même façon.
3. Ouvrez une fenêtre de commande dans le dossier du logiciel
   (`%LOCALAPPDATA%\OrthoGestion\application`) et tapez :
   `..\environnement\Scripts\python.exe manage.py restaurer "CHEMIN\ortho-sauvegarde-….zip" --vers "%LOCALAPPDATA%\OrthoGestion-restauree"`
4. Saisissez le mot de passe quand il est demandé (rien ne s'affiche pendant la
   frappe : c'est normal). Le logiciel vérifie l'intégrité du fichier, l'empreinte de
   chaque document et la base, puis affiche « Restauration réussie et vérifiée » avec le
   nombre de documents et de journaux remis. Au moindre écart, rien n'est restauré et
   le message dit pourquoi (« Mot de passe incorrect », « fichier abîmé »…).
5. Envoyez-moi une photo de ce message : je ferai pointer le logiciel vers le dossier
   restauré (variable `ORTHO_DATA_DIR`). Vos données d'origine ne sont pas touchées.

---

## 10. Désinstaller

Double-cliquez sur **Desinstaller.cmd** (dans le paquet, ou dans
`%LOCALAPPDATA%\OrthoGestion\application\deploiement`). Confirmez avec `O`.

Le logiciel, son environnement, les deux icônes du bureau et l'ouverture automatique
sont retirés. **Vos données ne sont jamais supprimées** : la base, les documents, les copies
et les sauvegardes restent où elles sont, et la fenêtre rappelle où. Si vous réinstallez
plus tard, le logiciel les reprend telles quelles.

---

## Pour l'informaticien : publier une version

Tout changement poussé sur la branche `main` lance `.github/workflows/publier.yml` : tests
sous Windows, puis release GitHub avec le paquet. Tests en échec : rien n'est publié. Écrire
d'abord dans `docs/NOUVEAUTES.md` ce qui change pour l'utilisatrice. Pour annuler une version
défectueuse, pousser une correction : une release supprimée ne fait pas revenir en arrière
les postes déjà à jour. `ORTHO_SANS_MISE_A_JOUR=1` coupe la recherche sur un poste.

## Pour l'informaticien : options des scripts

Les scripts PowerShell (`application\deploiement\*.ps1`) acceptent, pour les essais :
`-Destination`, `-DossierDonnees`, `-DossierBureau`, `-DossierDemarrage`, `-Port`,
`-Paquet`, `-SansRaccourcis`, `-Simulation` (dit ce qu'il ferait sans rien écrire),
`-SansQuestion` (répond tout seul), `-SansLancement`.

L'icône « Relancer » lance `manage.py relancer` (script
`<données>\demarrage\relancer-ortho.vbs`) : arrêt de l'ancien serveur reconnu par son
fichier témoin `<données>\demarrage\serveur.json` (numéro, date de création et ligne de
commande vérifiés), propre puis forcé après `--delai-arret` secondes ; fermeture des
seules fenêtres Chrome du profil `<données>\navigateur` ; redémarrage en arrière-plan ;
fenêtre rouverte agrandie (`--start-maximized`). Codes de sortie : 3 port pris par un
autre programme, 4 fenêtre impossible, 5 arrêt impossible, 6 redémarrage impossible.

Les tests
(`.venv/Scripts/python.exe -m pytest tests/deploiement`) font une installation réelle
complète dans un dossier temporaire, sans réseau ni droits d'administrateur.
