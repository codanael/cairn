# shellcheck shell=bash
# Shared helpers for factory scripts. Source it, do not execute it.

factory_die() {
	printf 'factory: %s\n' "$*" >&2
	exit 1
}

factory_info() {
	printf 'factory: %s\n' "$*" >&2
}

# Absolute path of the repository root (the current git worktree).
factory_repo_root() {
	git rev-parse --show-toplevel 2>/dev/null || factory_die "not inside a git repository"
}

# True when the caller looks like an AI agent rather than the owner.
# Harness adapters set FACTORY_AGENT=1; the others are set by harnesses themselves.
factory_is_agent() {
	[[ -n "${FACTORY_AGENT:-}" || -n "${CLAUDECODE:-}" || -n "${AI_AGENT:-}" || -n "${OPENCODE:-}" ]]
}

# Directory holding the project's factory config (protected-paths, ...).
factory_config_dir() {
	printf '%s\n' "${FACTORY_CONFIG_DIR:-$(factory_repo_root)/.factory}"
}

# Per-clone state that must never be committed. Lives inside .git.
factory_state_dir() {
	local dir
	dir="$(git rev-parse --absolute-git-dir)/factory"
	mkdir -p "$dir"
	printf '%s\n' "$dir"
}

# Load .factory/config into the current shell, then fill in defaults for the
# intent pipeline. Values already set in the environment win over the file.
factory_load_config() {
	local file
	file="$(factory_config_dir)/config"
	if [[ -f "$file" ]]; then
		local name saved=()
		for name in FACTORY_OWNERS FACTORY_FORGE FACTORY_HARNESS FACTORY_TRIGGER_LABEL \
			FACTORY_QUESTION_LABEL FACTORY_BASE_BRANCH FACTORY_MAX_FIX_ROUNDS; do
			[[ -n "${!name:-}" ]] && saved+=("$name=${!name}")
		done
		# shellcheck disable=SC1090
		source "$file"
		for name in "${saved[@]+"${saved[@]}"}"; do
			export "${name?}"
		done
	fi
	FACTORY_FORGE="${FACTORY_FORGE:-github}"
	FACTORY_HARNESS="${FACTORY_HARNESS:-claude-code}"
	FACTORY_TRIGGER_LABEL="${FACTORY_TRIGGER_LABEL:-factory:run}"
	FACTORY_QUESTION_LABEL="${FACTORY_QUESTION_LABEL:-needs-human}"
	FACTORY_MAX_FIX_ROUNDS="${FACTORY_MAX_FIX_ROUNDS:-2}"
	# Tools installed by agent-setup into a job-local prefix come first.
	if [[ -n "${FACTORY_TOOLS_PREFIX:-}" ]]; then
		PATH="$FACTORY_TOOLS_PREFIX/bin:$PATH"
		export PATH
	fi
}

# True when $1 (a forge login, with or without "@") is listed in FACTORY_OWNERS.
# Team entries such as "@org/team" never match a single login.
factory_is_owner() {
	local login="${1#@}" owner
	[[ -n "$login" ]] || return 1
	for owner in ${FACTORY_OWNERS:-}; do
		[[ "${owner#@}" == "$login" ]] && return 0
	done
	return 1
}

# True when a pull request comment may reach the agent as feedback: $1 is its author, $2 its decoded body.
# Owners always; the factory's own answers (/review, /ask) too, so "fix what the review found" works. Those are
# trusted only when FACTORY_GIT_NAME names the factory's forge login (set by the GitHub App adapter) and the
# body starts with the factory's marker: a stranger who copies the marker is still ignored.
factory_is_trusted_feedback() {
	local login="${1#@}" body="$2"
	factory_is_owner "$login" && return 0
	[[ -n "${FACTORY_GIT_NAME:-}" && "$login" == "$FACTORY_GIT_NAME" ]] || return 1
	[[ "$body" == "<!-- factory:done -->"* ]]
}

# The forge adapter command: FACTORY_FORGE_CMD, or the adapter for FACTORY_FORGE.
factory_forge_cmd() {
	if [[ -n "${FACTORY_FORGE_CMD:-}" ]]; then
		printf '%s\n' "$FACTORY_FORGE_CMD"
	else
		printf '%s\n' "$(factory_kit_dir)/adapters/$FACTORY_FORGE/forge"
	fi
}

# The kit directory (.factory in a project, kit/ when developing the kit).
factory_kit_dir() {
	(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
}

# `env` arguments that hide forge, push and notification credentials from an agent.
# FACTORY_AGENT_SCRUB adds more names (space-separated).
factory_agent_env_args() {
	local var names=(GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITLAB_TOKEN GITEA_TOKEN FORGEJO_TOKEN
		FACTORY_BOT_TOKEN FACTORY_FORGE_TOKEN FACTORY_NTFY_URL FACTORY_NTFY_TOPIC FACTORY_NTFY_TOKEN
		ACTIONS_RUNTIME_TOKEN ACTIONS_ID_TOKEN_REQUEST_TOKEN ACTIONS_ID_TOKEN_REQUEST_URL
		FACTORY_ALLOW_PROTECTED FACTORY_COMMENT_BODY)
	# shellcheck disable=SC2206 # a space-separated list of names
	names+=(${FACTORY_AGENT_SCRUB:-})
	for var in "${names[@]}"; do printf '%s\n' -u "$var"; done
}
