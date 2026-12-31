<#
Gestion orthophonique : installation sur ce poste (Surface Pro, Windows 64 bits).

Lancé par Installer.cmd (double-clic), pour CE lancement seulement :
    powershell -NoProfile -ExecutionPolicy Bypass -File installer.ps1
Aucun réglage de Windows n'est modifié, aucun droit administrateur n'est demandé.

Ce que fait ce script, étape par étape :
  1. vérifie Windows 64 bits ;
  2. vérifie Python 3.12 ou plus (ne l'installe pas lui-même) ;
  3. vérifie Google Chrome ;
  4. copie l'application dans %LOCALAPPDATA%\OrthoGestion\application ;
  5. crée son environnement Python privé (%LOCALAPPDATA%\OrthoGestion\environnement) et
     y installe les bibliothèques, depuis le dossier « roues » du paquet (sans Internet),
     sinon depuis Internet ;
  6. prépare la base et charge les tarifs (seulement si aucune grille n'existe encore) ;
  7. vérifie que l'application démarre ;
  8. crée l'icône du bureau, l'icône « Relancer » (logiciel bloqué) et le lancement à
     l'ouverture de Windows.
Si le logiciel est déjà installé, il propose la mise à jour (mettre-a-jour.ps1). Les
données ne sont jamais touchées ni supprimées.

Paramètres pour les essais et les tests :
  -Destination      dossier qui reçoit « application » et « environnement »
  -DossierDonnees   dossier des données (base, documents) ; défaut %LOCALAPPDATA%\OrthoGestion
  -DossierBureau    dossier où poser l'icône ; défaut : le bureau
  -DossierDemarrage dossier « Démarrage » de Windows ; défaut : celui de l'utilisateur
  -Port             port local du logiciel (défaut 8765)
  -Paquet           dossier du paquet (défaut : déduit de l'emplacement de ce script)
  -SansRaccourcis   ne crée ni icône ni lancement automatique
  -Simulation       dit ce qu'il ferait, sans rien écrire
  -SansQuestion     répond tout seul (oui aux questions, pas de pause finale)
  -SansLancement    ne propose pas d'ouvrir le logiciel à la fin
#>
[CmdletBinding()]
param(
    [string]$Destination,
    [string]$DossierDonnees,
    [string]$DossierBureau,
    [string]$DossierDemarrage,
    [int]$Port,
    [string]$Paquet,
    [switch]$SansRaccourcis,
    [switch]$Simulation,
    [switch]$SansQuestion,
    [switch]$SansLancement
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'commun.ps1')
Initialiser-Console
$script:OrthoSansQuestion = [bool]$SansQuestion
$script:OrthoSimulation = [bool]$Simulation
$TOTAL = 8

try {
    $ch = Resoudre-Chemins -Paquet $Paquet -Destination $Destination -DossierDonnees $DossierDonnees `
        -DossierBureau $DossierBureau -DossierDemarrage $DossierDemarrage -Port $Port -Ici $PSScriptRoot
    Titre "Installation de $($script:NomLogiciel)"
    $version = Verifier-Paquet $ch
    Info ("Version à installer : " + $version)
    Info ("Dossier du logiciel : " + $ch.Destination)
    Info ("Dossier des données : " + $ch.Donnees)

    # Déjà installé : on propose la mise à jour, qui garde les données.
    if (Installation-Existe $ch) {
        Write-Host ''
        Dire "Le logiciel est déjà installé sur cet ordinateur." 'Yellow'
        Info "Vos données ne seront pas touchées."
        if ($script:OrthoSimulation) {
            Simule "proposer la mise à jour (fichier Mettre-a-jour.cmd), sans toucher aux données"
            Terminer 0
        }
        if (Demander-OuiNon 'Voulez-vous le mettre à jour avec cette version ?' $true) {
            $parametres = @{ Paquet = $ch.Paquet; Destination = $ch.Destination; DossierDonnees = $ch.Donnees;
                             DossierBureau = $ch.Bureau; DossierDemarrage = $ch.Demarrage; Port = $ch.Port }
            if ($SansRaccourcis) { $parametres['SansRaccourcis'] = $true }
            if ($SansQuestion) { $parametres['SansQuestion'] = $true }
            if ($SansLancement) { $parametres['SansLancement'] = $true }
            & (Join-Path $PSScriptRoot 'mettre-a-jour.ps1') @parametres
            exit $LASTEXITCODE
        }
        Info "Rien n'a été modifié."
        Terminer 0
    }

    Ouvrir-Journal $ch.Donnees 'installation'
    Noter ("Paquet : " + $ch.Paquet + " ; version " + $version)

    # --- 1. Windows -------------------------------------------------------------------
    Etape 1 $TOTAL 'Vérification de Windows'
    if (-not [Environment]::Is64BitOperatingSystem) {
        Echouer ("Ce logiciel demande un Windows 64 bits ; cet ordinateur a un Windows 32 bits. " +
                 "L'installation s'arrête ici, rien n'a été modifié.")
    }
    if ([Environment]::OSVersion.Version.Major -lt 10) {
        Echouer "Ce logiciel demande Windows 10 ou Windows 11. L'installation s'arrête ici."
    }
    Reussi 'Windows 64 bits.'

    # --- 2. Python --------------------------------------------------------------------
    Etape 2 $TOTAL 'Recherche de Python (le langage dans lequel le logiciel est écrit)'
    $python = Exiger-Python
    Reussi ("Python " + $python.Version + " trouvé.")
    Noter ("Python retenu : " + $python.Chemin)

    # --- 3. Chrome --------------------------------------------------------------------
    Etape 3 $TOTAL 'Recherche de Google Chrome (la fenêtre du logiciel et les PDF)'
    $chrome = Trouver-Chrome
    if (-not $chrome) {
        Echouer ("Google Chrome n'est pas installé : le logiciel s'affiche dans Chrome et " +
                 "s'en sert pour fabriquer les PDF. Installez-le depuis https://www.google.com/chrome " +
                 "(ouvrez cette adresse dans Edge), puis relancez ce fichier. Rien n'a été modifié.")
    }
    Reussi 'Google Chrome est installé.'
    Noter ("Chrome : " + $chrome)

    if (Test-Path -LiteralPath $ch.Base -PathType Leaf) {
        Info ("Des données existent déjà dans " + $ch.Donnees + " : elles seront gardées et reprises.")
    }

    # --- 4. Copie de l'application ----------------------------------------------------
    Etape 4 $TOTAL "Copie du logiciel sur cet ordinateur"
    if ($script:OrthoSimulation) {
        Simule ("copier " + $ch.Source + " vers " + $ch.Application)
    } else {
        [void](New-Item -ItemType Directory -Force -Path $ch.Destination)
        foreach ($restant in @($ch.Application, $ch.Environnement)) {
            if (Test-Path -LiteralPath $restant) {
                Info "Une installation inachevée a été trouvée : je la remplace (vos données ne sont pas concernées)."
                Supprimer-DossierLogiciel $ch $restant
            }
        }
        Copy-Item -LiteralPath $ch.Source -Destination $ch.Application -Recurse -Force
        if (-not (Test-Path -LiteralPath $ch.Manage -PathType Leaf)) {
            Echouer "La copie du logiciel a échoué (le disque est-il plein ?)."
        }
        Reussi ("Logiciel copié dans " + $ch.Application)
    }

    # --- 5. Bibliothèques -------------------------------------------------------------
    Etape 5 $TOTAL "Installation des bibliothèques (les briques dont le logiciel a besoin)"
    $exigences = Join-Path $ch.Source 'requirements.txt'
    $roues = @(Get-ChildItem -LiteralPath $ch.Roues -Filter '*.whl' -File -ErrorAction SilentlyContinue)
    if ($script:OrthoSimulation) {
        Simule ("créer l'environnement Python privé " + $ch.Environnement)
        if ($roues.Count -gt 0) {
            Simule ("installer les bibliothèques depuis le paquet (" + $roues.Count + " fichiers, sans Internet)")
        } else {
            Simule "télécharger les bibliothèques depuis Internet (le paquet n'en contient pas)"
        }
    } else {
        Info "Création de l'environnement Python privé du logiciel (environ une minute)..."
        $r = Executer $python.Chemin @('-m', 'venv', $ch.Environnement) "Création de l'environnement"
        if ($r.Code -ne 0 -or -not (Test-Path -LiteralPath $ch.PythonEnv)) {
            Echouer "Je n'ai pas pu créer l'environnement Python du logiciel."
        }
        $installe = $false
        if ($roues.Count -gt 0) {
            Info ("Installation depuis le paquet, sans Internet (" + $roues.Count + " fichiers)...")
            $r = Executer $ch.PythonEnv @('-m', 'pip', 'install', '--no-index', '--find-links', $ch.Roues,
                                          '--no-input', '--no-cache-dir', '-r', $exigences) 'Bibliothèques (paquet)'
            $installe = ($r.Code -eq 0)
            if (-not $installe) { Attention "Le paquet ne contient pas tout ce qu'il faut pour ce Python ; j'essaie par Internet." }
        }
        if (-not $installe) {
            Info "Téléchargement depuis Internet (quelques minutes selon la connexion)..."
            $r = Executer $ch.PythonEnv @('-m', 'pip', 'install', '--no-input', '-r', $exigences) 'Bibliothèques (Internet)'
            if ($r.Code -ne 0) {
                Echouer ("Je n'ai pas pu installer les bibliothèques. L'ordinateur est-il connecté à " +
                         "Internet ? Connectez-le puis relancez ce fichier. Vos données ne sont pas concernées.")
            }
        }
        Reussi 'Bibliothèques installées.'
    }

    # --- 6. Base et tarifs ------------------------------------------------------------
    Etape 6 $TOTAL 'Préparation de la base de données et des tarifs'
    $env:ORTHO_DATA_DIR = $ch.Donnees
    if ($ch.Port -ne $script:PortParDefaut) { $env:ORTHO_PORT = [string]$ch.Port }
    $aide = Join-Path (Join-Path $ch.Application 'deploiement') 'aide_installation.py'
    if ($script:OrthoSimulation) {
        Simule ("préparer la base " + $ch.Base + " (sans effacer ce qu'elle contient)")
        Simule "charger les tarifs de la grille FNO, s'il n'y en a encore aucun"
    } else {
        [void](New-Item -ItemType Directory -Force -Path $ch.Donnees)
        $r = Executer $ch.PythonEnv @($ch.Manage, 'migrate', '--noinput') 'Préparation de la base (migrate)'
        if ($r.Code -ne 0) { Echouer "La préparation de la base a échoué. Vos données éventuelles n'ont pas été effacées." }
        Reussi ("Base prête : " + $ch.Base)

        $r = Lancer-Aide $ch.PythonEnv $aide @('compter-lignes', '--base', $ch.Base, '--table', 'actes_grilletarifaire') 'Grilles déjà présentes'
        $grilles = 0
        try { $grilles = [int](($r.Sortie[-1] | ConvertFrom-Json).lignes) } catch { $grilles = 0 }
        if ($grilles -gt 0) {
            Info "Des tarifs existent déjà : je les laisse tels quels."
        } else {
            $r = Executer $ch.PythonEnv @($ch.Manage, 'charger_grille') 'Chargement des tarifs (charger_grille)'
            if ($r.Code -ne 0) { Echouer "Le chargement des tarifs a échoué." }
            $r = Lancer-Aide $ch.PythonEnv $aide @('compter-lignes', '--base', $ch.Base, '--table', 'actes_nomenclature') 'Actes chargés'
            $actes = '?'
            try { $actes = [string](($r.Sortie[-1] | ConvertFrom-Json).lignes) } catch { }
            Reussi ("Tarifs chargés : " + $actes + " actes. Ils restent à vérifier et valider dans le logiciel.")
        }
    }

    # --- 7. Vérification --------------------------------------------------------------
    Etape 7 $TOTAL 'Vérification que le logiciel peut démarrer'
    if ($script:OrthoSimulation) {
        Simule "lancer la vérification du logiciel (manage.py check)"
    } else {
        $r = Executer $ch.PythonEnv @($ch.Manage, 'check') 'Vérification (check)'
        if ($r.Code -ne 0) { Echouer "La vérification du logiciel a signalé un problème." }
        Reussi 'Le logiciel est prêt.'
    }

    # --- 8. Icône et démarrage automatique --------------------------------------------
    Etape 8 $TOTAL "Icône du bureau et ouverture automatique au démarrage de Windows"
    if ($SansRaccourcis) {
        Info "Aucune icône créée (option -SansRaccourcis)."
    } elseif ($script:OrthoSimulation) {
        Simule ("créer le lancement automatique dans " + $ch.Demarrage)
        Simule ("créer l'icône « " + $script:NomLogiciel + " » dans " + $ch.Bureau)
        Simule ("créer l'icône « Relancer " + $script:NomLogiciel + " » dans " + $ch.Bureau)
    } else {
        foreach ($dossier in @($ch.Bureau, $ch.Demarrage)) {
            if (-not (Test-Path -LiteralPath $dossier -PathType Container)) {
                Echouer ("Dossier introuvable pour l'icône : " + $dossier)
            }
        }
        $r = Executer $ch.PythonEnv @($ch.Manage, 'installer_demarrage', '--dossier-demarrage', $ch.Demarrage) 'Lancement automatique (installer_demarrage)'
        if ($r.Code -ne 0 -or -not (Test-Path -LiteralPath $ch.ScriptLancement)) {
            Echouer "Je n'ai pas pu créer le lancement automatique."
        }
        Reussi "Le logiciel s'ouvrira tout seul à chaque démarrage de Windows."
        [void](Lancer-Aide $ch.PythonEnv $aide @('creer-icone', '--chemin', $ch.Icone) 'Icône')
        if (Test-Path -LiteralPath $ch.RaccourciBureau) {
            if (-not (Raccourci-EstLeNotre $ch.RaccourciBureau)) {
                Echouer ("Un autre fichier porte déjà le nom de l'icône sur le bureau : " + $ch.RaccourciBureau +
                         ". Renommez-le, puis relancez ce fichier.")
            }
        }
        Creer-Raccourci -Chemin $ch.RaccourciBureau -Cible (Wscript) -Arguments ('"' + $ch.ScriptLancement + '"') `
            -DossierTravail $ch.Donnees -Icone $ch.Icone -Description ("Ouvre " + $script:NomLogiciel)
        Reussi ("Icône « " + $script:NomLogiciel + " » posée sur le bureau.")
        if (Poser-IconeRelance $ch) {
            Reussi ("Icône « Relancer " + $script:NomLogiciel + " » posée sur le bureau : elle sert si le logiciel est bloqué.")
        }
    }

    if (-not $script:OrthoSimulation) {
        Ecrire-Installation $ch $version $python.Chemin (-not $SansRaccourcis) $null
    }

    # --- Récapitulatif ----------------------------------------------------------------
    Write-Host ''
    Dire ('=' * 72) 'Green'
    if ($script:OrthoSimulation) {
        Dire "  Simulation terminée : rien n'a été écrit ni installé." 'Green'
    } else {
        Dire "  L'installation est terminée." 'Green'
    }
    Dire ('=' * 72) 'Green'
    Info ("Vos données (base, documents) : " + $ch.Donnees)
    Info ("Pour ouvrir le logiciel : double-cliquez sur l'icône « " + $script:NomLogiciel + " » du bureau.")
    Info "Il s'ouvre aussi tout seul quand vous allumez l'ordinateur."
    Info ("S'il est bloqué ou ne s'ouvre plus : double-cliquez sur « Relancer " + $script:NomLogiciel + " ».")
    Info "Première chose à faire : la sauvegarde. Dans le logiciel, menu Sauvegarde :"
    Info "choisissez le dossier (Google Drive, par exemple) et le mot de passe, puis « Sauvegarder maintenant »."
    Info "Le mode d'emploi complet est dans le paquet : MODE-D-EMPLOI.txt."
    if ($script:Journal) { Info ("Compte rendu de l'installation : " + $script:Journal) }

    if (-not $script:OrthoSimulation -and -not $SansLancement -and -not $script:OrthoSansQuestion) {
        Write-Host ''
        if (Demander-OuiNon 'Voulez-vous ouvrir le logiciel maintenant ?' $true) {
            Lancer-Logiciel $ch
        }
    }
    Terminer 0
} catch {
    Afficher-Echec $_
    Terminer 1
}
