# Cairn web UI

An Angular UI: find a CI, open it, follow its relationships, create and edit
CIs, add or remove relationships, import CIs and relationships from CSV
files, and see background jobs and their schedules (turn one on or off, run
one now). It is served by the API under `/ui/` (see
[ADR 0008](../docs/adr/0008-web-ui-delivery.md)).

```text
npm ci               # packages come from the npm registry; set npm_config_registry for an internal mirror
npm run lint         # lint
npm test             # unit tests (Vitest, no browser)
npm run build        # production build into dist/ui/browser
npm run api:generate # regenerate src/app/api from ../openapi.json
npm start            # dev server on http://localhost:4200/ui/, API proxied to localhost:8080
```

The design rules are in [docs/ui-design.md](../docs/ui-design.md) and the
design system in [docs/design-system/](../docs/design-system/README.md).
Shared parts live in `src/app/ui/` (the shell: `side-nav.ts`, `top-bar.ts`;
the display choices of the person: `prefs.ts`). Light and dark themes come
from the tokens; the person picks one in "Display" in the top bar.

After changing `package.json` or `package-lock.json`, copy them for the check
image: `cp package.json ../ci/ui-package.json` and
`cp package-lock.json ../ci/ui-package-lock.json`.

`make check` also lints Markdown in the whole tree. If you ran `npm ci` here,
delete `node_modules` first, or run `make check` from a clean clone.
