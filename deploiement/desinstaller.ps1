<#
Gestion orthophonique : désinstallation.

Lancé par Desinstaller.cmd (double-clic). Pour CE lancement seulement :
    powershell -NoProfile -ExecutionPolicy Bypass -File desinstaller.ps1

Retire le logiciel, son environnement Python, les icônes du bureau (« Gestion
orthophonique » et « Relancer Gestion orthophonique ») et le lancement à l'ouverture de
Windows. Ne supprime JAMAIS les données (base, documents, sauvegardes,
copies d'avant mise à jour, journaux) et dit où elles se trouvent : une nouvelle
installation les reprendra.

Paramètres : -Destination, -DossierDonnees, -DossierBureau, -DossierDemarrage, -Port,
-Simulation, -SansQuestion (voir installer.ps1).
#>
[CmdletBinding()]
param(
    [string]$Destination,
    [string]$DossierDonnees,
    [string]$DossierBureau,
    [string]$DossierDemarrage,
    [int]$Port,
    [switch]$Simulation,
    [switch]$SansQuestion
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'commun.ps1')
Initialiser-Console
$script:OrthoSansQuestion = [bool]$SansQuestion
$script:OrthoSimulation = [bool]$Simulation
$TOTAL = 4

try {
    $ch = Resoudre-Chemins -Paquet $PSScriptRoot -Destination $Destination -DossierDonnees $DossierDonnees `
        -DossierBureau $DossierBureau -DossierDemarrage $DossierDemarrage -Port $Port -Ici $PSScriptRoot
    Titre "Désinstallation de $($script:NomLogiciel)"

    # --- 1. Recherche -----------------------------------------------------------------
    Etape 1 $TOTAL "Recherche du logiciel installé"
    $present = (Test-Path -LiteralPath $ch.Application) -or (Test-Path -LiteralPath $ch.Environnement) -or
               (Test-Path -LiteralPath $ch.Marqueur)
    $icones = (Raccourci-EstLeNotre $ch.RaccourciBureau) -or (Test-Path -LiteralPath $ch.RaccourciDemarrage) -or
              (Test-Path -LiteralPath $ch.ScriptLancement) -or (Test-Path -LiteralPath $ch.ScriptRelance) -or
              (Raccourci-EstLeNotre $ch.RaccourciRelance $script:NomScriptRelance)
    if (-not $present -and -not $icones) {
        Info ("Le logiciel n'est pas installé dans " + $ch.Destination + " : rien à retirer.")
        Info ("Vos données, s'il y en a, sont dans : " + $ch.Donnees)
        Terminer 0
    }
    Info ("Logiciel : " + $ch.Destination)
    Info ("Vos données, qui seront GARDÉES : " + $ch.Donnees)
    if (-not $script:OrthoSimulation) {
        if (-not (Demander-OuiNon 'Voulez-vous retirer le logiciel de cet ordinateur ? (Vos données restent.)' $true)) {
            Info "Rien n'a été modifié."
            Terminer 0
        }
        Ouvrir-Journal $ch.Donnees 'desinstallation'
    }

    # --- 2. Logiciel fermé ------------------------------------------------------------
    Etape 2 $TOTAL 'Fermeture du logiciel'
    Exiger-ApplicationFermee $ch

    # --- 3. Icône et lancement automatique --------------------------------------------
    Etape 3 $TOTAL "Retrait de l'icône et du lancement automatique"
    if ($script:OrthoSimulation) {
        Simule ("retirer " + $ch.RaccourciDemarrage + ", " + $ch.ScriptLancement + " et " + $ch.ScriptRelance)
        Simule ("retirer les icônes " + $ch.RaccourciBureau + " et " + $ch.RaccourciRelance)
    } else {
        $retire = $false
        if ((Test-Path -LiteralPath $ch.PythonEnv) -and (Test-Path -LiteralPath $ch.Manage)) {
            $env:ORTHO_DATA_DIR = $ch.Donnees
            $r = Executer $ch.PythonEnv @($ch.Manage, 'installer_demarrage', '--retirer', '--dossier-demarrage', $ch.Demarrage) 'Retrait du lancement automatique'
            $retire = ($r.Code -eq 0)
        }
        if (-not $retire) {
            # Le logiciel ne répond plus : on retire les deux fichiers directement.
            foreach ($fichier in @($ch.RaccourciDemarrage, $ch.ScriptLancement, $ch.ScriptRelance)) {
                if (Test-Path -LiteralPath $fichier -PathType Leaf) { Remove-Item -LiteralPath $fichier -Force }
            }
        }
        Reussi "Le logiciel ne s'ouvrira plus au démarrage de Windows."
        if (Raccourci-EstLeNotre $ch.RaccourciBureau) {
            Remove-Item -LiteralPath $ch.RaccourciBureau -Force
            Reussi "Icône du bureau retirée."
        } elseif (Test-Path -LiteralPath $ch.RaccourciBureau) {
            Attention ("une icône du même nom ne pointe pas vers ce logiciel : je la laisse (" + $ch.RaccourciBureau + ").")
        }
        if (Raccourci-EstLeNotre $ch.RaccourciRelance $script:NomScriptRelance) {
            Remove-Item -LiteralPath $ch.RaccourciRelance -Force
            Reussi "Icône « Relancer » retirée du bureau."
        } elseif (Test-Path -LiteralPath $ch.RaccourciRelance) {
            Attention ("une icône du même nom ne pointe pas vers ce logiciel : je la laisse (" + $ch.RaccourciRelance + ").")
        }
    }

    # --- 4. Logiciel ------------------------------------------------------------------
    Etape 4 $TOTAL 'Retrait du logiciel (vos données restent)'
    if ($script:OrthoSimulation) {
        Simule ("retirer " + $ch.Application + " et " + $ch.Environnement)
    } else {
        foreach ($dossier in @($ch.Environnement, $ch.Application)) {
            if (Test-Path -LiteralPath $dossier) {
                try {
                    Supprimer-DossierLogiciel $ch $dossier
                } catch {
                    if ($script:MessageEchec) { throw }
                    Noter ([string]$_)
                    Echouer ("Un fichier du logiciel est encore utilisé : " + $dossier + ". Redémarrez " +
                             "l'ordinateur, puis relancez ce fichier. Vos données n'ont pas été touchées.")
                }
            }
        }
        foreach ($fichier in @($ch.Marqueur, $ch.Icone)) {
            if (Test-Path -LiteralPath $fichier -PathType Leaf) { Remove-Item -LiteralPath $fichier -Force }
        }
        Reussi 'Logiciel retiré.'
    }

    Write-Host ''
    Dire ('=' * 72) 'Green'
    if ($script:OrthoSimulation) { Dire "  Simulation terminée : rien n'a été retiré." 'Green' }
    else { Dire '  Le logiciel est désinstallé.' 'Green' }
    Dire ('=' * 72) 'Green'
    Info "Vos données n'ont PAS été supprimées. Elles sont ici :"
    Info ("  " + $ch.Donnees)
    Info ("  - la base : " + $script:NomBase)
    Info "  - les documents (ordonnances, factures, comptes rendus) : dossier « documents »"
    Info "  - les copies faites avant chaque mise à jour : dossier « avant-mise-a-jour »"
    Info "  - les comptes rendus d'installation : dossier « journaux »"
    Info "Vos sauvegardes chiffrées restent sur votre clé USB ou disque externe."
    Info "Si vous réinstallez le logiciel, il reprendra ces données telles quelles."
    Terminer 0
} catch {
    Afficher-Echec $_
    Terminer 1
}
