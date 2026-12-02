# Shared helpers for deploy targets. Source it; do not run it.
# shellcheck shell=bash

# Pinned Helm (v3 flags). The archive is checked against the checksum Helm publishes next to it.
HELM_VERSION="${HELM_VERSION:-v3.19.0}"

cd_info() { printf 'deploy: %s\n' "$*" >&2; }
cd_die() {
	printf 'deploy: error: %s\n' "$*" >&2
	exit 1
}
cd_need() { [[ -n "${!1:-}" ]] || cd_die "$1 is not set. See deploy/README.md."; }

# retry N CMD...: run CMD up to N times, waiting 10s, 20s, 40s... between tries.
# The Red Hat registry sometimes refuses anonymous pulls for a while; this rides it out.
retry() {
	local tries="$1" wait=10 n=1
	shift
	until "$@"; do
		((n >= tries)) && return 1
		cd_info "attempt $n of $tries failed, retrying in ${wait}s: $*"
		sleep "$wait"
		n=$((n + 1))
		wait=$((wait * 2))
	done
}

# The container engine of the runner: podman or docker.
cd_engine() {
	if [[ -n "${CAIRN_CONTAINER_ENGINE:-}" ]]; then
		echo "$CAIRN_CONTAINER_ENGINE"
	elif command -v docker >/dev/null 2>&1; then
		echo docker
	elif command -v podman >/dev/null 2>&1; then
		echo podman
	else
		cd_die "no container engine (docker or podman) on this runner"
	fi
}

# Version tag of this build: the commit, so every deploy is traceable to its source.
cd_version() {
	local sha="${CAIRN_COMMIT:-${GITHUB_SHA:-}}"
	[[ -n "$sha" ]] || sha="$(git -C "$CD_ROOT" rev-parse HEAD)"
	echo "${sha:0:12}"
}

# Optional login to the Red Hat registry, when the runner has credentials for it.
cd_redhat_login() {
	local engine="$1" host
	[[ -n "${REDHAT_REGISTRY_USER:-}" && -n "${REDHAT_REGISTRY_TOKEN:-}" ]] || return 0
	for host in registry.access.redhat.com registry.redhat.io; do
		printf '%s' "$REDHAT_REGISTRY_TOKEN" |
			"$engine" login --username "$REDHAT_REGISTRY_USER" --password-stdin "$host" >/dev/null ||
			cd_info "login to $host failed; trying anonymous pulls"
	done
}

# Pull the external base images of a Dockerfile, with retries, so the build itself needs no registry.
cd_pull_bases() {
	local engine="$1" dockerfile="$2" image
	local -A stages=()
	while read -r image alias; do
		[[ "$image" == scratch || -n "${stages[$image]:-}" ]] || retry 5 "$engine" pull --quiet "$image" >/dev/null
		[[ -z "$alias" ]] || stages[$alias]=1
	done < <(sed -nE 's/^[[:space:]]*FROM[[:space:]]+(--[^[:space:]]+[[:space:]]+)*([^[:space:]]+)([[:space:]]+AS[[:space:]]+([^[:space:]]+))?.*/\2 \4/Ip' "$dockerfile")
}

# cd_build_push ENGINE DOCKERFILE IMAGE: build from the repository root and push.
cd_build_push() {
	local engine="$1" dockerfile="$2" image="$3"
	cd_info "building $image from $dockerfile"
	cd_pull_bases "$engine" "$CD_ROOT/$dockerfile"
	# One plain image manifest, no attestations. Docker (BuildKit) adds a provenance attestation by default,
	# which turns the push into a manifest list; the OpenShift registry answers 500 to that.
	local -a plain=()
	[[ "$engine" != docker ]] || plain=(--provenance=false --sbom=false)
	BUILDX_NO_DEFAULT_ATTESTATIONS=1 retry 3 "$engine" build "${plain[@]}" --file "$CD_ROOT/$dockerfile" \
		--tag "$image" --label "org.opencontainers.image.revision=${CAIRN_COMMIT:-${GITHUB_SHA:-}}" "$CD_ROOT"
	retry 3 "$engine" push "$image"
}

# Install the pinned Helm into $CD_TOOLS/bin (job-local: nothing global on the runner).
cd_install_helm() {
	local arch os file url
	command -v helm >/dev/null 2>&1 && [[ "$(helm version --template '{{.Version}}')" == "$HELM_VERSION" ]] && return 0
	case "$(uname -m)" in
	x86_64) arch=amd64 ;;
	aarch64 | arm64) arch=arm64 ;;
	*) cd_die "unsupported CPU: $(uname -m)" ;;
	esac
	os="$(uname -s | tr '[:upper:]' '[:lower:]')"
	file="helm-$HELM_VERSION-$os-$arch.tar.gz"
	url="https://get.helm.sh/$file"
	mkdir -p "$CD_TOOLS/bin"
	cd_info "installing Helm $HELM_VERSION"
	retry 3 curl -fsSL -o "$CD_TOOLS/$file" "$url"
	retry 3 curl -fsSL -o "$CD_TOOLS/$file.sha256sum" "$url.sha256sum"
	(cd "$CD_TOOLS" && sha256sum --check --quiet "$file.sha256sum") || cd_die "Helm checksum mismatch"
	tar -xzf "$CD_TOOLS/$file" -C "$CD_TOOLS" "$os-$arch/helm"
	mv "$CD_TOOLS/$os-$arch/helm" "$CD_TOOLS/bin/helm"
	export PATH="$CD_TOOLS/bin:$PATH"
}

# A cancelled job can leave a Helm release in a pending-* state; every later deploy then fails with
# "another operation is in progress". Clear it: drop a half-done first install, roll back anything else.
cd_helm_unstick() {
	local release="$1" ns="$2" status
	status="$(helm status "$release" --namespace "$ns" --output json 2>/dev/null |
		grep -oE '"status":"[a-z-]+"' | head -n 1 | cut -d'"' -f4)" || true
	case "$status" in
	pending-install)
		cd_info "release $release was left half-installed; removing it"
		helm uninstall "$release" --namespace "$ns" --wait || cd_info "could not remove it; trying the install anyway"
		;;
	pending-upgrade | pending-rollback)
		cd_info "release $release was left in $status; rolling back"
		# No --wait: the upgrade that follows waits. If the rollback fails, the release is marked failed,
		# and Helm can upgrade a failed release.
		helm rollback "$release" --namespace "$ns" || cd_info "rollback failed; trying the upgrade anyway"
		;;
	esac
}
