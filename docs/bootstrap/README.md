# Factory bootstrap

The factory kit protects `.factory/`, `AGENTS.md`, `Makefile`,
`CONSTITUTION.md`, the harness configs and `.github/`. An agent cannot commit
them, so the owner installs the kit once:

```sh
git switch claude/project-thread-ucdma6   # or main, once the docs are merged
docs/bootstrap/install-factory.sh
git push
```

The script installs the kit with `--owner @codanael`, copies the drafted
`AGENTS.md` and `Makefile` from this folder into place, deletes this folder
and makes one commit. Read the drafts here before running it.
