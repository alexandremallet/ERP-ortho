# Gestion orthophonique : fonctions communes aux scripts d'installation, de mise à jour
# et de désinstallation. Ce fichier est lu par les trois autres (« dot-source ») ; il ne
# fait rien tout seul.
#
# Compatible Windows PowerShell 5.1 (celui de Windows 10 et 11). Enregistré en UTF-8 AVEC
# BOM : sans cette marque, PowerShell 5.1 lit les accents de travers.
#
# Règles tenues par ces scripts :
#   - rien n'est changé de façon permanente dans Windows (ni registre, ni stratégie
#     d'exécution, ni variable d'environnement du système) ;
#   - aucun droit administrateur ;
#   - les données (base, documents, sauvegardes) ne sont jamais supprimées ;
#   - aucune trace technique brute à l'écran : le détail va dans un fichier journal.

$script:NomLogiciel = 'Gestion orthophonique'
$script:NomRaccourci = 'Gestion orthophonique.lnk'   # même nom que apps/socle/demarrage.py
$script:NomScriptLancement = 'lancer-ortho.vbs'       # idem (dossier « demarrage » des données)
$script:NomRaccourciRelance = 'Relancer Gestion orthophonique.lnk'  # idem (D98)
$script:NomScriptRelance = 'relancer-ortho.vbs'       # idem
$script:NomBase = 'ortho.sqlite3'                     # idem config/settings.py
$script:PortParDefaut = 8765                          # idem config/settings.py
$script:IdentifiantApplication = 'ortho-gestion'      # réponse de l'adresse /sante/
$script:VersionPythonMinimale = [Version]'3.12'

$script:MessageEchec = $null
$script:Journal = $null
$script:OrthoSansQuestion = $false
$script:OrthoSimulation = $false
$script:OrthoAutomatique = $false

# --- Console et environnement de CE lancement seulement ------------------------------

function Initialiser-Console {
    # Les variables ci-dessous ne valent que pour cette fenêtre et les programmes qu'elle
    # lance : rien n'est écrit dans les réglages de Windows.
    try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PYTHONUTF8 = '1'
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
    $env:DJANGO_SETTINGS_MODULE = 'config.settings'
    foreach ($nom in @('VIRTUAL_ENV', 'PYTHONHOME', 'PYTHONPATH', 'PYTHONSTARTUP',
                       'PIP_REQUIRE_VIRTUALENV', 'PIP_USER', 'PYTHONUSERBASE')) {
        Remove-Item -LiteralPath ("Env:" + $nom) -ErrorAction SilentlyContinue
    }
    $global:ProgressPreference = 'SilentlyContinue'
}

# --- Messages ------------------------------------------------------------------------

function Noter([string]$Texte) {
    if ($script:Journal) {
        try { Add-Content -LiteralPath $script:Journal -Value $Texte -Encoding UTF8 } catch { }
    }
}

function Dire([string]$Texte, [string]$Couleur = 'Gray') {
    Write-Host $Texte -ForegroundColor $Couleur
    Noter $Texte
}

function Titre([string]$Texte) {
    Write-Host ''
    Dire ('=' * 72) 'White'
    Dire ('  ' + $Texte) 'White'
    Dire ('=' * 72) 'White'
    if ($script:OrthoSimulation) {
        Dire '  SIMULATION : je dis ce que je ferais, sans rien écrire ni rien installer.' 'Magenta'
    }
}

function Etape([int]$Numero, [int]$Total, [string]$Texte) {
    Write-Host ''
    Dire ("Étape {0} sur {1} : {2}" -f $Numero, $Total, $Texte) 'Cyan'
}

function Reussi([string]$Texte) { Dire ('  OK : ' + $Texte) 'Green' }
function Info([string]$Texte) { Dire ('  ' + $Texte) 'Gray' }
function Attention([string]$Texte) { Dire ('  Attention : ' + $Texte) 'Yellow' }
function Simule([string]$Texte) { Dire ('  [Simulation] Je ferais : ' + $Texte) 'Magenta' }

function Echouer([string]$Message) {
    # Arrêt prévu, avec un message clair pour l'utilisateur.
    $script:MessageEchec = $Message
    throw 'ORTHO_ARRET_PREVU'
}

function Afficher-Echec($Erreur) {
    Write-Host ''
    if ($script:MessageEchec) {
        Dire $script:MessageEchec 'Red'
    } else {
        Dire "Un problème inattendu a arrêté l'opération." 'Red'
        Noter '--- Détail technique ---'
        Noter ($Erreur | Out-String)
        if ($Erreur.ScriptStackTrace) { Noter $Erreur.ScriptStackTrace }
    }
    if ($script:Journal -and (Test-Path -LiteralPath $script:Journal)) {
        Dire "Le détail est noté dans ce fichier (à m'envoyer si vous demandez de l'aide) :" 'Yellow'
        Dire ('  ' + $script:Journal) 'Yellow'
    }
}

function Terminer([int]$Code) {
    if (-not $script:OrthoSansQuestion) {
        Write-Host ''
        [void](Read-Host 'Appuyez sur la touche Entrée pour fermer cette fenêtre')
    }
    exit $Code
}

function Demander-OuiNon([string]$Question, [bool]$ParDefaut) {
    if ($script:OrthoSansQuestion) {
        Info ($Question + ' -> ' + $(if ($ParDefaut) { 'oui' } else { 'non' }) + ' (réponse automatique)')
        return $ParDefaut
    }
    while ($true) {
        $reponse = Read-Host ('  ' + $Question + ' Tapez O pour oui ou N pour non, puis Entrée')
        if ($reponse -match '^\s*[oOyY]') { Noter ($Question + ' -> oui'); return $true }
        if ($reponse -match '^\s*[nN]') { Noter ($Question + ' -> non'); return $false }
    }
}

function Ouvrir-Journal([string]$DossierDonnees, [string]$Prefixe) {
    if ($script:OrthoSimulation) { return }
    $dossier = Join-Path $DossierDonnees 'journaux'
    [void](New-Item -ItemType Directory -Force -Path $dossier)
    $script:Journal = Join-Path $dossier ($Prefixe + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.txt')
    Noter ("Journal ouvert le " + (Get-Date -Format 'dd/MM/yyyy HH:mm:ss'))
    Noter ("Windows " + [Environment]::OSVersion.VersionString + ", PowerShell " + $PSVersionTable.PSVersion)
}

# --- Lancer un programme sans afficher sa sortie brute -------------------------------

function Executer {
    param([string]$Programme, [string[]]$Arguments, [string]$Quoi)
    Noter ''
    Noter ('> ' + $Quoi)
    Noter ('  ' + $Programme + ' ' + ($Arguments -join ' '))
    $ancienne = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $lignes = @()
    $code = -1
    try {
        $lignes = @(& $Programme @Arguments 2>&1 | ForEach-Object { [string]$_ })
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
    } catch {
        $lignes += [string]$_
        $code = -1
    } finally {
        $ErrorActionPreference = $ancienne
    }
    foreach ($ligne in $lignes) { Noter ('  | ' + $ligne) }
    Noter ('  code de sortie : ' + $code)
    return [pscustomobject]@{ Code = $code; Sortie = $lignes }
}

# --- Chemins -------------------------------------------------------------------------

function Dossier-LocalAppData {
    if ($env:LOCALAPPDATA) { return $env:LOCALAPPDATA }
    return [Environment]::GetFolderPath('LocalApplicationData')
}

function Chemin-Complet([string]$Chemin) {
    return [IO.Path]::GetFullPath($Chemin).TrimEnd('\')
}

function Lire-Installation([string]$Destination) {
    $fichier = Join-Path $Destination 'installation.json'
    if (-not (Test-Path -LiteralPath $fichier -PathType Leaf)) { return $null }
    try {
        return (Get-Content -LiteralPath $fichier -Raw -Encoding UTF8 | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Valeur($Objet, [string]$Nom) {
    if ($null -eq $Objet) { return $null }
    $propriete = $Objet.PSObject.Properties[$Nom]
    if ($null -eq $propriete) { return $null }
    return $propriete.Value
}

function Resoudre-Chemins {
    param([string]$Paquet, [string]$Destination, [string]$DossierDonnees,
          [string]$DossierBureau, [string]$DossierDemarrage, [int]$Port, [string]$Ici)
    $racine = Join-Path (Dossier-LocalAppData) 'OrthoGestion'
    if (-not $Destination) { $Destination = $racine }
    $Destination = Chemin-Complet $Destination
    $installation = Lire-Installation $Destination

    # Paramètre donné > valeur retenue à l'installation > valeur par défaut de Windows.
    if (-not $DossierDonnees) { $DossierDonnees = Valeur $installation 'dossier_donnees' }
    if (-not $DossierDonnees) { $DossierDonnees = $racine }
    if (-not $DossierBureau) { $DossierBureau = Valeur $installation 'dossier_bureau' }
    if (-not $DossierBureau) { $DossierBureau = [Environment]::GetFolderPath('Desktop') }
    if (-not $DossierDemarrage) { $DossierDemarrage = Valeur $installation 'dossier_demarrage' }
    if (-not $DossierDemarrage) { $DossierDemarrage = [Environment]::GetFolderPath('Startup') }
    if (-not $Port) { $Port = [int](Valeur $installation 'port') }
    if (-not $Port -and $env:ORTHO_PORT) { $Port = [int]$env:ORTHO_PORT }
    if (-not $Port) { $Port = $script:PortParDefaut }
    if (-not $Paquet) { $Paquet = Split-Path -Parent (Split-Path -Parent $Ici) }
    $Paquet = Chemin-Complet $Paquet
    $DossierDonnees = Chemin-Complet $DossierDonnees

    $environnement = Join-Path $Destination 'environnement'
    return [pscustomobject]@{
        Paquet            = $Paquet
        Source            = Join-Path $Paquet 'application'
        Roues             = Join-Path $Paquet 'roues'
        Destination       = $Destination
        Application       = Join-Path $Destination 'application'
        Environnement     = $environnement
        PythonEnv         = Join-Path $environnement 'Scripts\python.exe'
        Manage            = Join-Path (Join-Path $Destination 'application') 'manage.py'
        Marqueur          = Join-Path $Destination 'installation.json'
        Icone             = Join-Path $Destination 'gestion-orthophonique.ico'
        Installation      = $installation
        Donnees           = $DossierDonnees
        Base              = Join-Path $DossierDonnees $script:NomBase
        AvantMiseAJour    = Join-Path $DossierDonnees 'avant-mise-a-jour'
        ScriptLancement   = Join-Path (Join-Path $DossierDonnees 'demarrage') $script:NomScriptLancement
        ScriptRelance     = Join-Path (Join-Path $DossierDonnees 'demarrage') $script:NomScriptRelance
        Bureau            = Chemin-Complet $DossierBureau
        Demarrage         = Chemin-Complet $DossierDemarrage
        RaccourciBureau   = Join-Path $DossierBureau $script:NomRaccourci
        RaccourciRelance  = Join-Path $DossierBureau $script:NomRaccourciRelance
        RaccourciDemarrage = Join-Path $DossierDemarrage $script:NomRaccourci
        Port              = $Port
    }
}

function Lire-VersionPaquet([string]$Paquet) {
    $fichier = Join-Path $Paquet 'VERSION.txt'
    if (-not (Test-Path -LiteralPath $fichier -PathType Leaf)) { return $null }
    foreach ($ligne in (Get-Content -LiteralPath $fichier -Encoding UTF8)) {
        if ($ligne -match '^\s*Version\s*:\s*(.+?)\s*$') { return $Matches[1] }
    }
    return 'inconnue'
}

function Verifier-Paquet($Ch) {
    $version = Lire-VersionPaquet $Ch.Paquet
    $manage = Join-Path $Ch.Source 'manage.py'
    if ($null -eq $version -or -not (Test-Path -LiteralPath $manage -PathType Leaf)) {
        Echouer ("Ce fichier doit être lancé depuis le dossier du paquet d'installation " +
                 "(celui qui contient VERSION.txt et le dossier « application »). " +
                 "Dossier actuel : " + $Ch.Paquet)
    }
    if ((Chemin-Complet $Ch.Source) -ieq (Chemin-Complet $Ch.Application)) {
        Echouer ("Ce fichier appartient au logiciel déjà installé. Pour installer ou mettre à " +
                 "jour, lancez-le depuis le dossier du NOUVEAU paquet d'installation.")
    }
    return $version
}

function Installation-Existe($Ch) {
    return (Test-Path -LiteralPath $Ch.Marqueur -PathType Leaf)
}

function Ecrire-Installation($Ch, [string]$Version, [string]$Python, [bool]$Raccourcis,
                             [string]$InstalleLe) {
    if (-not $InstalleLe) { $InstalleLe = (Get-Date -Format 's') }
    $contenu = [ordered]@{
        logiciel          = $script:NomLogiciel
        version           = $Version
        installe_le       = $InstalleLe
        mis_a_jour_le     = (Get-Date -Format 's')
        dossier_donnees   = $Ch.Donnees
        dossier_bureau    = $Ch.Bureau
        dossier_demarrage = $Ch.Demarrage
        raccourcis        = $Raccourcis
        port              = $Ch.Port
        python            = $Python
    }
    $texte = ($contenu | ConvertTo-Json)
    [IO.File]::WriteAllText($Ch.Marqueur, $texte, (New-Object System.Text.UTF8Encoding $false))
}

# --- Suppression prudente : seulement les dossiers du logiciel -----------------------

function Supprimer-DossierLogiciel($Ch, [string]$Chemin) {
    if (-not (Test-Path -LiteralPath $Chemin)) { return }
    $complet = Chemin-Complet $Chemin
    $parent = Chemin-Complet (Split-Path -Parent $complet)
    $nom = Split-Path -Leaf $complet
    $autorise = ($nom -match '^(application|environnement)(\.(ancienne|ancien|nouvelle|nouveau)-\d{8}-\d{6})?$')
    if (-not $autorise -or ($parent -ine $Ch.Destination) -or ($complet -ieq $Ch.Donnees)) {
        Echouer ("Par prudence, je refuse de supprimer ce dossier : " + $complet)
    }
    if (Get-ChildItem -LiteralPath $complet -Filter '*.sqlite3' -File -ErrorAction SilentlyContinue) {
        Echouer ("Par prudence, je refuse de supprimer ce dossier qui contient une base : " + $complet)
    }
    for ($essai = 1; $essai -le 4; $essai++) {
        try {
            [IO.Directory]::Delete($complet, $true)
            return
        } catch {
            if ($essai -eq 4) { throw }
            Start-Sleep -Seconds 2
        }
    }
}

# --- Python, Chrome ------------------------------------------------------------------

$script:CodeInfoPython = 'import sys,struct,json;print(json.dumps([sys.version_info[0],sys.version_info[1],sys.version_info[2],struct.calcsize(''P'')*8,getattr(sys,''_base_executable'',sys.executable)]))'

function Interroger-Python([string]$Executable) {
    $r = Executer $Executable @('-I', '-c', $script:CodeInfoPython) ('Interroge ' + $Executable)
    if ($r.Code -ne 0 -or $r.Sortie.Count -eq 0) { return $null }
    try {
        $infos = $r.Sortie[-1] | ConvertFrom-Json
        return [pscustomobject]@{
            Version = [Version]('{0}.{1}.{2}' -f $infos[0], $infos[1], $infos[2])
            Bits    = [int]$infos[3]
            Chemin  = [string]$infos[4]
        }
    } catch {
        return $null
    }
}

function Trouver-Python {
    # Rend le meilleur Python installé (3.12 ou plus, 64 bits), ou un objet qui dit
    # pourquoi aucun ne convient.
    $candidats = New-Object System.Collections.Generic.List[string]
    $lanceur = Get-Command 'py.exe' -CommandType Application -ErrorAction SilentlyContinue |
               Select-Object -First 1
    if ($lanceur) {
        $liste = Executer $lanceur.Path @('-0p') 'Liste des Python connus du lanceur py'
        foreach ($ligne in $liste.Sortie) {
            if ($ligne -match '([A-Za-z]:\\.*?python[w]?\.exe)\s*$') { $candidats.Add($Matches[1]) }
        }
    }
    foreach ($commande in @(Get-Command 'python.exe' -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $candidats.Add($commande.Path)
    }
    $motifs = @(
        (Join-Path (Dossier-LocalAppData) 'Programs\Python\Python3*\python.exe'),
        (Join-Path $env:ProgramFiles 'Python3*\python.exe'),
        'C:\Python3*\python.exe'
    )
    foreach ($motif in $motifs) {
        foreach ($f in @(Get-ChildItem -Path $motif -ErrorAction SilentlyContinue)) { $candidats.Add($f.FullName) }
    }

    $retenu = $null
    $trop_ancien = $null
    $store = $false
    $vus = @{}
    foreach ($candidat in $candidats) {
        if ($vus.ContainsKey($candidat.ToLower())) { continue }
        $vus[$candidat.ToLower()] = $true
        if (-not (Test-Path -LiteralPath $candidat -PathType Leaf)) { continue }
        $infos = Interroger-Python $candidat
        if ($null -eq $infos) { continue }
        if ($infos.Chemin -match '\\WindowsApps\\') { $store = $true; continue }
        if ($infos.Bits -ne 64) { continue }
        if ($infos.Version -lt $script:VersionPythonMinimale) {
            if ($null -eq $trop_ancien -or $infos.Version -gt $trop_ancien) { $trop_ancien = $infos.Version }
            continue
        }
        if ($null -eq $retenu -or $infos.Version -gt $retenu.Version) { $retenu = $infos }
    }
    return [pscustomobject]@{ Python = $retenu; TropAncien = $trop_ancien; Store = $store }
}

function Exiger-Python {
    $recherche = Trouver-Python
    if ($recherche.Python) { return $recherche.Python }
    $explication = ("Pour l'installer : ouvrez https://www.python.org/downloads/windows/ dans Chrome, " +
                    "téléchargez « Windows installer (64-bit) » d'une version 3.12 ou plus récente, " +
                    "lancez-le et cochez la case « Add python.exe to PATH » avant de cliquer sur " +
                    "« Install Now ». Relancez ensuite ce fichier.")
    if ($recherche.Store) {
        Echouer ("Python est installé depuis le Microsoft Store : cette version range les " +
                 "fichiers du logiciel dans un dossier caché de Windows, ce qui gênerait vos " +
                 "sauvegardes. " + $explication)
    }
    if ($recherche.TropAncien) {
        Echouer ("Python est installé, mais en version " + $recherche.TropAncien +
                 " : il faut la version 3.12 ou plus récente. " + $explication)
    }
    Echouer ("Python n'est pas installé sur cet ordinateur ; le logiciel en a besoin pour " +
             "fonctionner. " + $explication)
}

function Trouver-Chrome {
    $chemins = New-Object System.Collections.Generic.List[string]
    foreach ($variable in @('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')) {
        $racine = [Environment]::GetEnvironmentVariable($variable)
        if ($racine) { $chemins.Add((Join-Path $racine 'Google\Chrome\Application\chrome.exe')) }
    }
    foreach ($cle in @('HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe',
                       'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe')) {
        try {
            # Lecture seule du registre : rien n'y est écrit.
            $valeur = (Get-ItemProperty -LiteralPath $cle -ErrorAction Stop).'(default)'
            if ($valeur) { $chemins.Add($valeur.Trim('"')) }
        } catch { }
    }
    foreach ($chemin in $chemins) {
        if (Test-Path -LiteralPath $chemin -PathType Leaf) { return $chemin }
    }
    return $null
}

# --- Le logiciel est-il ouvert ? -----------------------------------------------------

function Application-Ouverte([int]$Port) {
    try {
        $requete = [System.Net.HttpWebRequest]::Create(('http://127.0.0.1:{0}/sante/' -f $Port))
        $requete.Proxy = $null
        $requete.Timeout = 2000
        $requete.ReadWriteTimeout = 2000
        $reponse = $requete.GetResponse()
        try {
            $lecteur = New-Object System.IO.StreamReader($reponse.GetResponseStream())
            $texte = $lecteur.ReadToEnd()
        } finally {
            $reponse.Close()
        }
        return ($texte -match ('"application"\s*:\s*"' + $script:IdentifiantApplication + '"'))
    } catch {
        return $false
    }
}

function Processus-Application($Ch) {
    $manage = $Ch.Manage
    try {
        return @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction Stop |
                 Where-Object { $_.CommandLine -and
                                $_.CommandLine.IndexOf($manage, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                                $_.CommandLine -match '\blancer\b' })
    } catch {
        return @()
    }
}

function Application-Tourne($Ch) {
    # Ouverte et qui répond, OU bloquée (elle ne répond plus mais son processus tourne).
    if (Application-Ouverte $Ch.Port) { return $true }
    return (@(Processus-Application $Ch).Count -gt 0)
}

function Exiger-ApplicationFermee($Ch) {
    if (-not (Application-Tourne $Ch)) {
        Reussi 'Le logiciel est fermé.'
        return
    }
    if ($script:OrthoSimulation) {
        Simule "demander de fermer le logiciel, qui est ouvert en ce moment"
        return
    }
    if ($script:OrthoAutomatique) {
        # Le logiciel vient de se fermer lui-même : on lui laisse le temps de finir.
        Info 'Le logiciel se ferme...'
        for ($attente = 1; $attente -le 30; $attente++) {
            Start-Sleep -Seconds 1
            if (-not (Application-Tourne $Ch)) {
                Reussi 'Le logiciel est fermé.'
                return
            }
        }
    }
    for ($tour = 1; $tour -le 5; $tour++) {
        Attention ("Le logiciel est encore ouvert. Il continue de tourner en arrière-plan même " +
                   "quand sa fenêtre est fermée.")
        $processus = @(Processus-Application $Ch)
        if ($processus.Count -gt 0) {
            if (Demander-OuiNon 'Voulez-vous que je l''arrête maintenant ? (Enregistrez d''abord la saisie en cours.)' $true) {
                foreach ($p in $processus) {
                    Noter ('Arrêt du processus ' + $p.ProcessId)
                    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
                }
                Start-Sleep -Seconds 3
            }
        } elseif (-not $script:OrthoSansQuestion) {
            [void](Read-Host "  Fermez le logiciel (ou redémarrez l'ordinateur), puis appuyez sur Entrée")
        }
        if (-not (Application-Tourne $Ch)) {
            Reussi 'Le logiciel est fermé.'
            return
        }
        if ($script:OrthoSansQuestion) { break }
    }
    Echouer ("Le logiciel est encore ouvert : je ne peux pas continuer sans risque. " +
             "Redémarrez l'ordinateur, puis relancez ce fichier tout de suite. Rien n'a été modifié.")
}

# --- Aide Python (copie de la base, icône) -------------------------------------------

function Lancer-Aide($Python, [string]$Aide, [string[]]$Arguments, [string]$Quoi) {
    return Executer $Python (@('-I', $Aide) + $Arguments) $Quoi
}

function Creer-Raccourci([string]$Chemin, [string]$Cible, [string]$Arguments,
                         [string]$DossierTravail, [string]$Icone, [string]$Description) {
    $shell = New-Object -ComObject WScript.Shell
    $raccourci = $shell.CreateShortcut($Chemin)
    $raccourci.TargetPath = $Cible
    $raccourci.Arguments = $Arguments
    $raccourci.WorkingDirectory = $DossierTravail
    if ($Icone -and (Test-Path -LiteralPath $Icone)) { $raccourci.IconLocation = ($Icone + ',0') }
    $raccourci.Description = $Description
    $raccourci.Save()
    if (-not (Test-Path -LiteralPath $Chemin -PathType Leaf)) {
        Echouer ("Je n'ai pas pu créer l'icône : " + $Chemin)
    }
}

function Raccourci-EstLeNotre([string]$Chemin, [string]$NomScript = $script:NomScriptLancement) {
    # Vrai si l'icône lance CE script (« \lancer-ortho.vbs » ne confond pas
    # « \relancer-ortho.vbs »).
    if (-not (Test-Path -LiteralPath $Chemin -PathType Leaf)) { return $false }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $raccourci = $shell.CreateShortcut($Chemin)
        return ($raccourci.Arguments -like ('*\' + $NomScript + '*'))
    } catch {
        return $false
    }
}

function Poser-IconeRelance($Ch) {
    # Icône « Relancer Gestion orthophonique » (D98) : relance propre quand le logiciel
    # est bloqué ou que sa fenêtre ne s'ouvre plus. Rend $true si elle est en place.
    if (-not (Test-Path -LiteralPath $Ch.ScriptRelance -PathType Leaf)) {
        Attention "le script de relance manque : l'icône « Relancer » n'a pas été posée."
        return $false
    }
    if ((Test-Path -LiteralPath $Ch.RaccourciRelance) -and
        -not (Raccourci-EstLeNotre $Ch.RaccourciRelance $script:NomScriptRelance)) {
        Attention ("un autre fichier porte déjà le nom de l'icône de relance : " + $Ch.RaccourciRelance +
                   ". Je le laisse ; renommez-le puis relancez ce fichier pour avoir l'icône.")
        return $false
    }
    Creer-Raccourci -Chemin $Ch.RaccourciRelance -Cible (Wscript) -Arguments ('"' + $Ch.ScriptRelance + '"') `
        -DossierTravail $Ch.Donnees -Icone $Ch.Icone `
        -Description ("Relance " + $script:NomLogiciel + " s'il est bloqué")
    return $true
}

function Wscript {
    return (Join-Path $env:SystemRoot 'System32\wscript.exe')
}

function Lancer-Logiciel($Ch) {
    if (Test-Path -LiteralPath $Ch.ScriptLancement -PathType Leaf) {
        Start-Process -FilePath (Wscript) -ArgumentList ('"' + $Ch.ScriptLancement + '"') -WorkingDirectory $Ch.Donnees
    } else {
        $env:ORTHO_DATA_DIR = $Ch.Donnees
        Start-Process -FilePath $Ch.PythonEnv -ArgumentList @(('"' + $Ch.Manage + '"'), 'lancer') -WorkingDirectory $Ch.Donnees -WindowStyle Hidden
    }
    Reussi 'Le logiciel démarre ; sa fenêtre s''ouvre dans quelques secondes.'
}
