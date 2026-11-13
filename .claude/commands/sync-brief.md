---
description: Met à jour docs/BRIEF.md depuis le doc Claude « Brief Claude Code — Logiciel de gestion d'activité orthophonique »
---

Synchronise le brief de CE projet (gestion d'activité orthophonique), selon la procédure
« Synchroniser le brief » de `CLAUDE.md` :

1. Avec le connecteur claude.ai « Claude Docs », exporte l'onglet `0f10e926-0472` du projet
   `994902c5-5938-4576-b936-81a9b284bfff` au format `markdown`. Le résultat est volumineux :
   il est enregistré dans un fichier ; lis-y le champ `rev` et décode `data.bytes_b64` (UTF-8).
2. Si `rev` est égal à la révision notée en tête de `docs/BRIEF.md`, dis-le en une ligne et
   arrête-toi là.
3. Sinon, écris le contenu dans `docs/BRIEF.md`, précédé de la ligne
   `<!-- synchronisé depuis la révision N le AAAA-MM-JJ -->`.
4. Montre `git diff --stat docs/BRIEF.md`, puis résume en quelques lignes, en langage simple,
   ce qui a changé dans le besoin et ce que cela touche dans le code déjà écrit. Compare
   aussi avec `docs/DECISIONS.md` : signale toute décision de l'utilisateur que le nouveau
   texte contredit.
5. Propose un commit `docs: synchronise le brief (rév. N)`, sans le faire sans accord.

Si le connecteur n'est pas disponible, arrête-toi et rappelle la méthode manuelle : dans le
doc, menu Exporter → Markdown, puis remplacer `docs/BRIEF.md` par le fichier téléchargé.
