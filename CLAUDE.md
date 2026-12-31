# Projet : logiciel de gestion d'activité orthophonique (domicile & EHPAD)

## Source de vérité
Le besoin fonctionnel est rédigé dans un doc Claude :
https://claude.ai/artifact/KvqqPBw7Cg9HifYihEifta
(projet 994902c5-5938-4576-b936-81a9b284bfff, onglet 0f10e926-0472)

`docs/BRIEF.md` en est la copie locale, versionnée dans git. Elle est chargée ci-dessous à chaque session :

@docs/BRIEF.md

## Règles de travail
- Le brief prime sur tes suppositions. Si le code et le brief divergent, signale-le avant de modifier quoi que ce soit.
- **Au début de chaque session, avant toute autre action**, synchronise le brief sans demander : lis la révision du doc via le connecteur claude.ai « Claude Docs » ; si elle diffère de celle notée en tête de `docs/BRIEF.md`, applique la procédure « Synchroniser le brief » ci-dessous (sauf le commit, à proposer). Si le connecteur est indisponible, dis-le en une ligne et travaille sur la copie locale.
- Après une synchronisation, lis le diff de `docs/BRIEF.md` et liste les impacts sur le code déjà écrit (règles de facturation, relances, non-conformités, tests) avant de coder.
- Ne modifie jamais `docs/BRIEF.md` à la main : il est réécrit uniquement par la procédure ci-dessous. Les questions ou désaccords sur le besoin vont dans `docs/QUESTIONS.md`.
- Aucune donnée patient réelle dans le code, les tests, les fixtures ou les commits. Le code CPS n'est jamais demandé, stocké ni journalisé.

## Publier une version (D140)
- `main` est la branche publiée : ce qui y est poussé s'installe tout seul sur le poste du cabinet dès que les tests passent. Travaille sur une branche, lance la suite complète, puis fusionne.
- À chaque changement visible, ajoute un chapitre daté en haut de `docs/NOUVEAUTES.md`, en phrases simples, pour l'utilisatrice.
- Règles de facturation, suppression de données ou migration irréversible : demande un accord explicite avant de fusionner dans `main`.

## Synchroniser le brief
À appliquer au démarrage (voir plus haut) ou quand je dis « synchronise le brief ».

1. Avec le connecteur claude.ai « Claude Docs », exporte l'onglet `0f10e926-0472` du projet `994902c5-5938-4576-b936-81a9b284bfff` au format `markdown`. Décode le contenu (`bytes_b64`, UTF-8).
2. Écris-le dans `docs/BRIEF.md`, précédé d'une ligne `<!-- synchronisé depuis la révision N le AAAA-MM-JJ -->` (N = champ `rev` du résultat).
3. Montre `git diff --stat docs/BRIEF.md`, puis résume en quelques lignes ce qui a changé dans le besoin et ce que cela impacte dans le code existant.
4. Propose un commit `docs: synchronise le brief (rév. N)`, sans le faire sans mon accord.

Si le connecteur Claude Docs n'est pas disponible, arrête-toi et rappelle la méthode manuelle : dans le doc, menu Exporter → Markdown, puis remplacer `docs/BRIEF.md` par le fichier téléchargé.
