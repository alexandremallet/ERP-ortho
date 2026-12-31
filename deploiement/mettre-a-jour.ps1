<#
Gestion orthophonique : mise à jour du logiciel déjà installé.

Lancé par Mettre-a-jour.cmd (double-clic), depuis le dossier du NOUVEAU paquet.
Pour CE lancement seulement : powershell -NoProfile -ExecutionPolicy Bypass -File ...

Étapes :
  1. vérifie le paquet et l'installation en place ;
  2. vérifie que le logiciel est fermé (son adresse /sante/ ne répond plus) ;
  3. copie de sécurité datée de la base dans <données>\avant-mise-a-jour\ (copie cohérente
     par l'API de sauvegarde de SQLite) ; en plus, si la sauvegarde chiffrée du logiciel
     est configurée, une sauvegarde sur le support externe ;
  4. remplace le code (l'ancien est gardé de côté pendant l'opération) ;
  5. met à jour les bibliothèques si la liste a changé ;
  6. vérifie le nouveau code puis applique les évolutions de la base (migrate) ;
  7. relance le logiciel.
En cas d'échec en cours de route : l'ancienne version du code (et de la base, si ses
évolutions avaient commencé) est remise, et c'est dit clairement. Aucune donnée n'est
jamais supprimée.

Paramètres : -Paquet, -Destination, -DossierDonnees, -DossierBureau, -DossierDemarrage,
-Port, -SansRaccourcis, -Simulation, -SansQuestion, -SansLancement (voir installer.ps1) ;
-Automatique (D140) : lancé par le logiciel lui-même ; attend sa fermeture, et le rouvre
même en cas d'échec (dans son ancienne version).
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
    [switch]$SansLancement,
    [switch]$Automatique
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'commun.ps1')
Initialiser-Console
$script:OrthoSansQuestion = [bool]$SansQuestion
$script:OrthoSimulation = [bool]$Simulation
$script:OrthoAutomatique = [bool]$Automatique
$TOTAL = 7

$etat = [pscustomobject]@{
    Horodatage        = (Get-Date -Format 'yyyyMMdd-HHmmss')
    CopieBase         = $null
    NouveauCode       = $null
    AncienCode        = $null
    CodeDeplace       = $false
    CodeRemplace      = $false
    AncienEnv         = $null
    EnvDeplace        = $false
    MigrationCommencee = $false
}

function Annuler-MiseAJour($Ch) {
    # Remet l'ancienne version. Rend $true si tout a été remis en place.
    $ok = $true
    Noter '--- Retour à l''ancienne version ---'
    if ($etat.MigrationCommencee -and $etat.CopieBase) {
        try {
            $r = Lancer-Aide $script:PythonBase $script:Aide @('remettre-base', '--copie', $etat.CopieBase,
                     '--base', $Ch.Base, '--mise-de-cote', $Ch.AvantMiseAJour) 'Remise de la base d''avant la mise à jour'
            if ($r.Code -ne 0) { $ok = $false }
        } catch { $ok = $false; Noter ([string]$_) }
    }
    if ($etat.EnvDeplace) {
        try {
            if (Test-Path -LiteralPath $Ch.Environnement) { Supprimer-DossierLogiciel $Ch $Ch.Environnement }
            [IO.Directory]::Move($etat.AncienEnv, $Ch.Environnement)
        } catch { $ok = $false; Noter ([string]$_) }
    }
    if ($etat.CodeDeplace) {
        try {
            if ($etat.CodeRemplace -and (Test-Path -LiteralPath $Ch.Application)) {
                Supprimer-DossierLogiciel $Ch $Ch.Application
            }
            [IO.Directory]::Move($etat.AncienCode, $Ch.Application)
        } catch { $ok = $false; Noter ([string]$_) }
    }
    if ($etat.NouveauCode -and (Test-Path -LiteralPath $etat.NouveauCode)) {
        try { Supprimer-DossierLogiciel $Ch $etat.NouveauCode } catch { Noter ([string]$_) }
    }
    return $ok
}

$ch = $null
try {
    $ch = Resoudre-Chemins -Paquet $Paquet -Destination $Destination -DossierDonnees $DossierDonnees `
        -DossierBureau $DossierBureau -DossierDemarrage $DossierDemarrage -Port $Port -Ici $PSScriptRoot
    Titre "Mise à jour de $($script:NomLogiciel)"
    if ($Automatique) {
        Dire "  Ne fermez pas cette fenêtre : le logiciel se rouvrira tout seul." 'Yellow'
    }

    # --- 1. Vérifications -------------------------------------------------------------
    Etape 1 $TOTAL 'Vérification du paquet et du logiciel installé'
    $version = Verifier-Paquet $ch
    if (-not (Installation-Existe $ch) -or -not (Test-Path -LiteralPath $ch.Manage -PathType Leaf)) {
        Echouer ("Le logiciel n'est pas installé dans " + $ch.Destination + ". Pour l'installer, " +
                 "double-cliquez sur Installer.cmd. Rien n'a été modifié.")
    }
    Ouvrir-Journal $ch.Donnees 'mise-a-jour'
    $ancienneVersion = Valeur $ch.Installation 'version'
    Info ("Version installée : " + $ancienneVersion)
    Info ("Nouvelle version : " + $version)
    Info ("Vos données : " + $ch.Donnees + " (elles ne seront pas supprimées)")
    if ($ancienneVersion -eq $version) {
        if (-not (Demander-OuiNon 'Cette version est déjà installée. La réinstaller quand même ?' $true)) {
            Info "Rien n'a été modifié."
            Terminer 0
        }
    }
    $python = Exiger-Python
    $script:PythonBase = $python.Chemin
    $script:Aide = Join-Path (Join-Path $ch.Source 'deploiement') 'aide_installation.py'
    Reussi ("Python " + $python.Version + ".")

    # --- 2. Logiciel fermé ------------------------------------------------------------
    Etape 2 $TOTAL 'Fermeture du logiciel'
    Exiger-ApplicationFermee $ch

    # --- 3. Copie de sécurité ---------------------------------------------------------
    Etape 3 $TOTAL 'Copie de sécurité de la base, avant tout changement'
    $env:ORTHO_DATA_DIR = $ch.Donnees
    if ($ch.Port -ne $script:PortParDefaut) { $env:ORTHO_PORT = [string]$ch.Port }
    if ($script:OrthoSimulation) {
        Simule ("copier la base dans " + $ch.AvantMiseAJour + " (copie datée, sans rien supprimer)")
    } else {
        $r = Lancer-Aide $script:PythonBase $script:Aide @('copier-base', '--base', $ch.Base, '--dossier', $ch.AvantMiseAJour) 'Copie de sécurité de la base'
        $reponse = $null
        try { $reponse = $r.Sortie[-1] | ConvertFrom-Json } catch { }
        if ($r.Code -ne 0 -or $null -eq $reponse) {
            Echouer "Je n'ai pas pu faire la copie de sécurité de la base : je m'arrête sans rien changer."
        }
        if ($reponse.copie) {
            $etat.CopieBase = [string]$reponse.copie
            Reussi ("Copie de sécurité : " + $etat.CopieBase)
        } else {
            Info "Pas encore de base : rien à copier."
        }
        # Sauvegarde chiffrée sur le support externe, si elle est configurée dans le logiciel.
        $r = Lancer-Aide $ch.PythonEnv $script:Aide @('sauvegarde-prete', '--application', $ch.Application, '--donnees', $ch.Donnees) 'Sauvegarde configurée ?'
        if ($r.Code -eq 0) {
            Info "Sauvegarde chiffrée sur votre support externe..."
            $s = Executer $ch.PythonEnv @($ch.Manage, 'sauvegarder') 'Sauvegarde chiffrée (sauvegarder)'
            if ($s.Code -eq 0) { Reussi 'Sauvegarde chiffrée faite sur le support externe.' }
            else { Attention "la sauvegarde sur le support externe n'a pas pu se faire (est-il branché ?). La copie de sécurité ci-dessus suffit pour la mise à jour." }
        }
    }

    # --- 4. Nouveau code --------------------------------------------------------------
    Etape 4 $TOTAL 'Installation de la nouvelle version du logiciel'
    if ($script:OrthoSimulation) {
        Simule ("mettre l'ancienne version de côté et copier " + $ch.Source + " vers " + $ch.Application)
    } else {
        $etat.NouveauCode = Join-Path $ch.Destination ('application.nouvelle-' + $etat.Horodatage)
        $etat.AncienCode = Join-Path $ch.Destination ('application.ancienne-' + $etat.Horodatage)
        Copy-Item -LiteralPath $ch.Source -Destination $etat.NouveauCode -Recurse -Force
        try {
            [IO.Directory]::Move($ch.Application, $etat.AncienCode)
        } catch {
            Noter ([string]$_)
            Echouer ("Un fichier du logiciel est encore utilisé (fenêtre de l'Explorateur ouverte dans son " +
                     "dossier ?). Fermez-la, ou redémarrez l'ordinateur, puis relancez ce fichier.")
        }
        $etat.CodeDeplace = $true
        [IO.Directory]::Move($etat.NouveauCode, $ch.Application)
        $etat.CodeRemplace = $true
        Reussi 'Nouvelle version copiée (l''ancienne est gardée de côté jusqu''à la fin).'
    }

    # --- 5. Bibliothèques -------------------------------------------------------------
    Etape 5 $TOTAL 'Mise à jour des bibliothèques'
    $exigencesNouvelles = Join-Path $ch.Source 'requirements.txt'
    $exigencesAnciennes = $null
    if ($etat.AncienCode) { $exigencesAnciennes = Join-Path $etat.AncienCode 'requirements.txt' }
    elseif ($script:OrthoSimulation) { $exigencesAnciennes = Join-Path $ch.Application 'requirements.txt' }
    $memeListe = $false
    if ($exigencesAnciennes -and (Test-Path -LiteralPath $exigencesAnciennes)) {
        $memeListe = ((Get-Content -LiteralPath $exigencesAnciennes -Raw) -eq (Get-Content -LiteralPath $exigencesNouvelles -Raw))
    }
    $envFonctionne = $false
    if (Test-Path -LiteralPath $ch.PythonEnv) {
        $r = Executer $ch.PythonEnv @('-c', 'import django') 'Environnement en état ?'
        $envFonctionne = ($r.Code -eq 0)
    }
    $roues = @(Get-ChildItem -LiteralPath $ch.Roues -Filter '*.whl' -File -ErrorAction SilentlyContinue)
    if ($memeListe -and $envFonctionne) {
        Reussi 'Les bibliothèques sont déjà à jour.'
    } elseif ($script:OrthoSimulation) {
        Simule ("refaire l'environnement Python privé, l'ancien gardé de côté jusqu'à la fin")
    } else {
        $etat.AncienEnv = Join-Path $ch.Destination ('environnement.ancien-' + $etat.Horodatage)
        if (Test-Path -LiteralPath $ch.Environnement) {
            [IO.Directory]::Move($ch.Environnement, $etat.AncienEnv)
            $etat.EnvDeplace = $true
        }
        Info "Création du nouvel environnement Python (environ une minute)..."
        $r = Executer $script:PythonBase @('-m', 'venv', $ch.Environnement) "Création de l'environnement"
        if ($r.Code -ne 0) { Echouer "Je n'ai pas pu créer le nouvel environnement Python." }
        $installe = $false
        if ($roues.Count -gt 0) {
            $r = Executer $ch.PythonEnv @('-m', 'pip', 'install', '--no-index', '--find-links', $ch.Roues,
                                          '--no-input', '--no-cache-dir', '-r', $exigencesNouvelles) 'Bibliothèques (paquet)'
            $installe = ($r.Code -eq 0)
        }
        if (-not $installe) {
            Info "Téléchargement depuis Internet..."
            $r = Executer $ch.PythonEnv @('-m', 'pip', 'install', '--no-input', '-r', $exigencesNouvelles) 'Bibliothèques (Internet)'
            if ($r.Code -ne 0) { Echouer "Je n'ai pas pu installer les bibliothèques (pas d'Internet ?)." }
        }
        Reussi 'Bibliothèques mises à jour.'
    }

    # --- 6. Vérification et évolutions de la base -------------------------------------
    Etape 6 $TOTAL 'Vérification de la nouvelle version et évolutions de la base'
    if ($script:OrthoSimulation) {
        Simule "vérifier la nouvelle version (manage.py check)"
        Simule "appliquer les évolutions de la base (manage.py migrate), sans rien supprimer"
    } else {
        $r = Executer $ch.PythonEnv @($ch.Manage, 'check') 'Vérification (check)'
        if ($r.Code -ne 0) { Echouer "La nouvelle version ne passe pas la vérification." }
        Reussi 'La nouvelle version est en état de marche.'
        $etat.MigrationCommencee = $true
        $r = Executer $ch.PythonEnv @($ch.Manage, 'migrate', '--noinput') 'Évolutions de la base (migrate)'
        if ($r.Code -ne 0) { Echouer "Les évolutions de la base ont échoué." }
        Reussi 'Base à jour.'
    }

    # --- 7. Fin -----------------------------------------------------------------------
    Etape 7 $TOTAL 'Fin de la mise à jour'
    if ($script:OrthoSimulation) {
        Simule "retirer l'ancienne version gardée de côté (le code seulement, jamais les données)"
        if (-not $SansLancement) { Simule 'relancer le logiciel' }
    } else {
        $installeLe = Valeur $ch.Installation 'installe_le'
        $raccourcis = [bool](Valeur $ch.Installation 'raccourcis')
        if (-not $SansRaccourcis -and (Test-Path -LiteralPath $ch.RaccourciDemarrage)) {
            $r = Executer $ch.PythonEnv @($ch.Manage, 'installer_demarrage', '--dossier-demarrage', $ch.Demarrage) 'Lancement automatique'
            if ($r.Code -ne 0) { Attention "le lancement automatique n'a pas pu être rafraîchi ; l'ancien reste en place." }
        } elseif (-not $SansRaccourcis -and $raccourcis) {
            # Ouverture automatique retirée à la main : on la laisse retirée, mais les
            # scripts des icônes du bureau sont rafraîchis.
            $r = Executer $ch.PythonEnv @($ch.Manage, 'installer_demarrage', '--scripts-seulement') 'Scripts des icônes'
            if ($r.Code -ne 0) { Attention "les scripts des icônes n'ont pas pu être rafraîchis ; les anciens restent en place." }
        }
        if (-not $SansRaccourcis -and $raccourcis -and (Test-Path -LiteralPath $ch.Bureau -PathType Container)) {
            # Icône « Relancer » (D98), ajoutée aussi aux installations qui ne l'avaient pas.
            try {
                if (Poser-IconeRelance $ch) { Reussi ("Icône « Relancer " + $script:NomLogiciel + " » en place sur le bureau.") }
            } catch {
                $script:MessageEchec = $null
                Noter ([string]$_)
                Attention "l'icône « Relancer » n'a pas pu être posée (sans gravité pour la mise à jour)."
            }
        }
        Ecrire-Installation $ch $version $script:PythonBase $raccourcis $installeLe
        # La mise à jour est acquise : on ne reviendra plus en arrière.
        $etat.CodeDeplace = $false
        $etat.EnvDeplace = $false
        $etat.MigrationCommencee = $false
        foreach ($ancien in @($etat.AncienCode, $etat.AncienEnv)) {
            if ($ancien -and (Test-Path -LiteralPath $ancien)) {
                try { Supprimer-DossierLogiciel $ch $ancien }
                catch { Attention ("l'ancienne version n'a pas pu être retirée : " + $ancien + " (sans gravité).") }
            }
        }
        Reussi ("Version " + $version + " installée.")
    }

    Write-Host ''
    Dire ('=' * 72) 'Green'
    if ($script:OrthoSimulation) { Dire "  Simulation terminée : rien n'a été écrit." 'Green' }
    else { Dire '  La mise à jour est terminée.' 'Green' }
    Dire ('=' * 72) 'Green'
    Info ("Vos données sont au même endroit : " + $ch.Donnees)
    if ($etat.CopieBase) { Info ("Copie de sécurité d'avant la mise à jour : " + $etat.CopieBase) }
    if (-not $script:OrthoSimulation -and -not $SansLancement) {
        Lancer-Logiciel $ch
    }
    Terminer 0
} catch {
    $erreur = $_
    $annule = $true
    $modifie = ($etat.CodeDeplace -or $etat.EnvDeplace -or $etat.MigrationCommencee -or
                ($etat.NouveauCode -and (Test-Path -LiteralPath $etat.NouveauCode)))
    if ($ch -and $modifie) { $annule = Annuler-MiseAJour $ch }
    Afficher-Echec $erreur
    if ($modifie) {
        Write-Host ''
        if ($annule) {
            Dire "La mise à jour n'a pas pu se terminer. J'ai remis l'ancienne version : le logiciel fonctionne comme avant." 'Yellow'
            Dire "Vos données n'ont pas été supprimées." 'Yellow'
        } else {
            Dire "ATTENTION : je n'ai pas pu remettre l'ancienne version entièrement. N'ouvrez pas le logiciel ; envoyez-moi le fichier ci-dessus." 'Red'
            if ($etat.CopieBase) { Dire ("Vos données sont intactes ; la copie de sécurité est ici : " + $etat.CopieBase) 'Red' }
        }
    }
    if ($Automatique -and -not $SansLancement -and $ch -and ($annule -or -not $modifie)) {
        # L'ancienne version est en place : on la rouvre. Elle ne retentera pas d'elle-même
        # cette mise à jour (voir apps/socle/mise_a_jour.py).
        try {
            if (-not (Application-Tourne $ch)) { Lancer-Logiciel $ch }
        } catch { Noter ([string]$_) }
        Start-Sleep -Seconds 8
    }
    Terminer 1
}
