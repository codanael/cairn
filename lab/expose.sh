#!/usr/bin/env bash
# Serve the lab's Cairn (the UI and the API) on an address of this machine.
#
#   lab/expose.sh              http://127.0.0.1:8080, for this machine only
#   lab/expose.sh 10.0.0.1     another address of this machine, for example its VPN address
#
# The lab has no sign-in: whoever reaches the address can read and change everything in it.
# Runs in the foreground: Ctrl-C stops it. The lab must be up (lab/up.sh).
set -euo pipefail
# shellcheck source=lab/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

lab_need kubectl
address="${1:-127.0.0.1}"

echo "lab: Cairn answers on http://$address:8080, without sign-in (Ctrl-C stops)"
exec kubectl --context "kind-$LAB_CLUSTER" -n "$LAB_NAMESPACE" port-forward \
	--address "$address" svc/cairn-api 8080:8080
