#!/usr/bin/env bash
# Shared by the lab scripts: the repository root, the config and the tool check.
# shellcheck shell=bash
# The LAB_* variables and CHECK_IMAGE are used by the scripts that source this file.
# shellcheck disable=SC2034
set -euo pipefail

LAB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lab/config.env
source "$LAB_ROOT/lab/config.env"

LAB_CA_DIR="$LAB_ROOT/lab/.ca"

lab_need() {
	for tool in "$@"; do
		command -v "$tool" >/dev/null 2>&1 || {
			echo "lab: $tool is missing (kind, kubectl, helm, openssl, python3 and docker are needed; on NixOS, run with nix-shell -p kind kubectl kubernetes-helm openssl python314 docker)" >&2
			exit 1
		}
	done
}

lab_kubectl() { kubectl --context "kind-$LAB_CLUSTER" -n "$LAB_NAMESPACE" "$@"; }

# The tag of the check image, the same content hash as ci/in-container (the lab seeds with its Python tools).
lab_check_image_tag() {
	local hash
	hash="$(cd "$LAB_ROOT/ci" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 cat | git hash-object --stdin)"
	echo "cairn-check:${hash:0:12}"
}
