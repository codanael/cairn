# Phase 7, steps 11 to 15: French, operations and guides

This page says what the last steps of phase 7 hold. The owner answered the
questions below on 2026-12-18.

## Decisions of the owner

- **Data names stay in English.** Only the texts of the screens become French.
  Labels of classes, attributes and states are data, so a French page can say
  "Classe : Server". The roadmap already lists translated data values as not
  planned.
- **Glossary first.** The owner approves about 50 French terms before the pages
  are translated.
- **A database team runs PostgreSQL and its backups.** Cairn ships no backup
  job. The guide says what Cairn needs, and a test proves a restore.
- **An OTLP collector receives the telemetry.** Cairn adds no `/metrics` page.
- **A user guide in English and in French.**
- **The first on-premises installation is expected within 3 months**, so by
  March 2027. The company Keycloak settings are part of step 13.
- **50 to 300 people will use Cairn.** The load test uses 300.

## Steps

| Step | Holds | Proof | Size |
|------|-------|-------|------|
| p7s11 | French set-up: the translation mechanism (with its ADR), one language per person shared with the mails, the page language, the shell, the navigation, the shared components, the glossary | unit test, screenshot of the shell in French, a lint rule that refuses new hard-coded text in what is already translated | M |
| p7s12 | French for all pages, the error sentences and the bell texts. No more match on English words of a server message (`ui/src/app/edit.ts`) | a check "no text without French", one browser journey in French, screenshots of the widest pages | L, two pull requests if needed |
| p7s13 | Operator guide: installation with an external PostgreSQL, every setting, upgrade and rollback, backup needs, retention, sizing. Company Keycloak in the deploy script. The README status is corrected | a test that every setting is in the guide and the chart, a dump and restore test, a load test for 300 people, a test of the Keycloak settings | L |
| p7s14 | Monitoring and hardening: list of metrics, suggested alerts with what to do for each, NetworkPolicy in the chart | a chart test, a test that every alert names a metric the code emits | M |
| p7s15 | User guide, short, per persona, in both languages | a test that both languages have the same pages and that the screens they name exist | M |

**Changed on 2026-12-18:** step 15 is on hold, and steps 11 and 12 are proposed
after the new screens of [phase 9](phase9-usability.md).

Step 12 needs step 11 and the approved glossary. Step 15 needs the French
terms of step 12. Steps 13 and 14 need neither: they can go first if the
installation date comes close.

## Choices made by default

- English stays the default language. Dates stay `YYYY-MM-DD`.
- API messages and operator documents stay in English.
- Browser tests stay in English, plus one French journey.
- The translation mechanism is proposed in step 11: Angular's own, with one
  build per language. Its package follows ADR 0004.
- The dark theme of roadmap 7.5 is already done.

## Still open

- What the company Keycloak needs (address, realm, groups, certificate
  authority): ask the owner before step 13.
- Issue #12, who may edit an application, only changes the part of the user
  guide about rights.
