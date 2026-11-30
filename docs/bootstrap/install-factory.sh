#!/usr/bin/env bash
# One-time bootstrap, run by the owner (not an agent) from the repo root.
# Installs the software factory kit and puts the drafted AGENTS.md and
# Makefile in place. These are protected paths, so agents cannot commit them.
#
#   docs/bootstrap/install-factory.sh [PATH_TO_SOFTWARE_FACTORY_CLONE]
set -euo pipefail

kit="${1:-}"
if [[ -z "$kit" ]]; then
	kit="$(mktemp -d)/software-factory"
	git clone --depth 1 https://github.com/codanael/software-factory "$kit"
fi

"$kit/install.sh" --owner @codanael .
cp docs/bootstrap/AGENTS.md AGENTS.md
cp docs/bootstrap/Makefile Makefile
git rm -rq docs/bootstrap

git add -A
FACTORY_ALLOW_PROTECTED=1 git commit -m "chore: install the software factory kit"
echo "Done. Review with 'git show --stat', then push."
