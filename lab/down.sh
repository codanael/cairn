#!/usr/bin/env bash
# Tear the lab down: the kind cluster holds everything (Cairn, the simulators, the data), so deleting it removes the
# lab. The generated CA goes with it.
set -euo pipefail
# shellcheck source=lab/lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

lab_need kind
kind delete cluster --name "$LAB_CLUSTER" # no error when there is no such cluster
rm -rf "$LAB_CA_DIR"
echo "lab: $LAB_CLUSTER is gone"
