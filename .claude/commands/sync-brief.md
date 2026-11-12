---
description: Met à jour CLAUDE.md depuis l'artifact « Brief Catalogue Papier Peint »
---

Synchronise le brief du projet depuis claude.ai :

1. Lis l'artifact https://claude.ai/artifact/Foa7nvxv7vRRRPW6syRd2Y avec l'outil Artifact (`action: "read"`). Le résultat indique le chemin du fichier HTML complet sauvegardé localement.
2. Lance : `.venv\Scripts\python.exe tools\brief_sync.py "<chemin du HTML sauvegardé>"`
3. Si CLAUDE.md a changé, résume en quelques lignes ce qui a bougé (sections ajoutées ou modifiées, nouvelles décisions ⛔), puis relis CLAUDE.md : c'est désormais la référence pour la suite de la session.
