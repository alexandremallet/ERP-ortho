@echo off
rem Gestion orthophonique : installation. Double-cliquez sur ce fichier.
rem Lance installer.ps1 pour CE lancement seulement (-ExecutionPolicy Bypass) :
rem aucun reglage de Windows n'est modifie, aucun droit administrateur n'est demande.
setlocal
set "ORTHO_SCRIPT=%~dp0application\deploiement\installer.ps1"
if not exist "%ORTHO_SCRIPT%" set "ORTHO_SCRIPT=%~dp0installer.ps1"
rem Dossier de travail hors du logiciel : il peut ainsi etre remplace ou retire.
cd /d "%TEMP%"
rem Tout sur une ligne : la fenetre ne relit pas ce fichier apres coup (il peut avoir ete retire).
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File "%ORTHO_SCRIPT%" %* & exit /b
