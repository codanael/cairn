# CLAUDE.md

@AGENTS.md

Les règles du projet sont dans AGENTS.md (importé ci-dessus). Ce fichier ajoute
seulement ce qui concerne Claude Code. Gardez-le court : il est relu à chaque appel.

## Langue

Messages, PR et documents en anglais simple : phrases courtes, mots courants.

## Travail par étapes du roadmap

- L'état du travail vit dans `docs/roadmap-state.md`. Lisez-le au début de chaque
  session et mettez-le à jour à la fin de chaque étape (étape en cours, branches,
  décisions, questions ouvertes).
- Une étape = la skill `/feature-step <id>`. Elle lance l'agent `implementer`,
  puis `reviewer`, puis `fixer`, puis ouvre la PR.
- Poussez chaque étape terminée sur une branche distante, même sans PR.
  Rien ne doit rester seulement en local.
- Une session par phase. Entre deux phases : mettez à jour l'état, puis `/clear`.

## Coût

- Les agents qui codent tournent sur Sonnet. Opus seulement pour `reviewer` et
  `designer`. Ne changez pas de modèle au milieu d'une session (le cache repart de zéro).
- Lisez le code avec Grep et Read ciblés (offset/limit), pas avec `cat` de fichiers entiers.
- Ne collez jamais un log complet dans le contexte. Cherchez les lignes utiles.

## Local model (pi)

- For simple tasks (big logs, summaries, docstrings, test data, PR text), use the `/pi` skill first.
  It runs a local qwen model and costs no Claude tokens. Check its answer before using it.
- Never use pi for design, security, SQL or data access.
- Only one pi call at a time: never in parallel (the machine serves one call only).

## Watching PRs

- After you open a PR and turn on auto-merge, watch CI with a background command:
  `gh pr checks <n> --watch --fail-fast` (run in background). Do not poll in a loop.
- For a PR with review comments, use `/steward` (the built-in watch).

## Compact instructions

Quand vous compactez, gardez : l'étape en cours, les branches et SHA, les décisions
du propriétaire, les tests qui échouent. Oubliez les sorties de commandes.
