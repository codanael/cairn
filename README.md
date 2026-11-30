# Cairn

An on-premises CMDB: the configuration items of our estate, how they depend
on each other, who owns them and what software they run, reconciled from the
tools we already have. Built to answer one question fast when a new CVE
drops: which business services are at risk, and what do we fix first?

- [Vision and scope](docs/vision.md)
- [Data model principles](docs/data-model.md)
- [Decision records](docs/adr/): PostgreSQL core, tech stack, modular monolith with SQL first, dependency policy
- [Dependencies](docs/dependencies.md)
- [Rules for agents](AGENTS.md) and the [constitution](CONSTITUTION.md)

Cairn is built with the [software factory kit](https://github.com/codanael/software-factory):
the owner writes intents as issues, agents turn them into specs, code and
tests, and `make check` gates every change.

## Status

Bootstrapping: context, decisions and the factory are in place; no
application code yet.
