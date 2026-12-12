"""Renovate (renovate.json, ci/renovate, ADR 0056): its custom managers find every pin they are written for.

Renovate's regular expressions are ECMAScript; the ones here use only the syntax that Python reads the same way,
once the named groups `(?<name>` are written `(?P<name>`.
"""

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG: dict[str, Any] = json.loads((ROOT / "renovate.json").read_text())


def manager(description_start: str) -> dict[str, Any]:
    return next(m for m in CONFIG["customManagers"] if m["description"].startswith(description_start))


def python_re(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern.replace("(?<", "(?P<"))


def files(m: dict[str, Any]) -> list[Path]:
    patterns = [python_re(p.strip("/")) for p in m["managerFilePatterns"]]
    return [
        p
        for p in sorted(ROOT.rglob("*"))
        if p.is_file() and ".git" not in p.parts and any(r.search(str(p.relative_to(ROOT))) for r in patterns)
    ]


def matches(m: dict[str, Any]) -> list[dict[str, str | Any]]:
    found: list[dict[str, str | Any]] = []
    for path in files(m):
        for pattern in m["matchStrings"]:
            found += [x.groupdict() for x in python_re(pattern).finditer(path.read_text(errors="replace"))]
    return found


def test_images_pinned_in_ci_scripts_are_found() -> None:
    names = {x["depName"]: x for x in matches(manager("Images pinned by tag and digest in scripts"))}
    assert {"mcr.microsoft.com/playwright", "ghcr.io/aquasecurity/trivy", "ghcr.io/renovatebot/renovate"} <= set(names)
    assert all(x["currentDigest"].startswith("sha256:") for x in names.values())


def test_images_copied_by_the_deploy_are_found_with_their_version() -> None:
    found = {x["depName"]: x for x in matches(manager("Images that a deploy copies to the cluster"))}
    keycloak = found["quay.io/keycloak/keycloak"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", keycloak["currentValue"])
    assert keycloak["currentDigest"].startswith("sha256:")


def test_helm_and_kubectl_are_found() -> None:
    helm = matches(manager("Helm"))
    kubectl = matches(manager("kubectl"))
    assert len(helm) == 1 and helm[0]["currentValue"].startswith("v3.")
    assert len(kubectl) == 1 and kubectl[0]["currentValue"].startswith("v1.")


def test_the_copies_of_the_lock_files_follow_each_update() -> None:
    rule = next(r for r in CONFIG["packageRules"] if "postUpgradeTasks" in r)
    assert rule["postUpgradeTasks"]["commands"] == ["bash ci/sync-generated"]
    assert set(rule["matchManagers"]) == {"pep621", "npm"}
    script = (ROOT / "ci" / "renovate").read_text()
    allowed = re.search(r"RENOVATE_ALLOWED_COMMANDS='\[\"(.+)\"\]'", script)
    assert allowed and re.fullmatch(allowed.group(1), "bash ci/sync-generated")
    assert CONFIG["pip_requirements"]["enabled"] is False  # the requirements files are generated
    assert "ci/ui-package.json" in CONFIG["ignorePaths"]


def test_the_playwright_image_and_package_update_together() -> None:
    rule = next(r for r in CONFIG["packageRules"] if r.get("groupName") == "Playwright")
    assert {"playwright", "mcr.microsoft.com/playwright"} <= set(rule["matchPackageNames"])


def test_the_workflow_uses_an_app_token_on_a_self_hosted_runner() -> None:
    text = (ROOT / ".github" / "workflows" / "renovate.yml").read_text()
    assert "actions/create-github-app-token@" in text and "RENOVATE_TOKEN: ${{ steps.app.outputs.token }}" in text
    assert "self-hosted" in text and "run: ci/renovate" in text
    assert "ghcr.io/renovatebot/renovate:" in (ROOT / "ci" / "renovate").read_text()


def test_updates_merge_by_themselves_except_the_ones_that_need_a_plan() -> None:
    assert CONFIG["automerge"] is True and CONFIG["platformAutomerge"] is True
    planned = next(r for r in CONFIG["packageRules"] if r.get("dependencyDashboardApproval"))
    assert planned["automerge"] is False


def test_the_workflow_does_not_start_itself_and_does_not_rely_on_the_schedule_alone() -> None:
    text = (ROOT / ".github" / "workflows" / "renovate.yml").read_text()
    assert "github.event.sender.type != 'Bot'" in text  # Renovate's own edits of the dashboard
    assert "workflow_run:" in text and "workflows: [ci]" in text


def test_the_post_upgrade_step_installs_python_before_uv() -> None:
    rule = next(r for r in CONFIG["packageRules"] if "postUpgradeTasks" in r)
    assert list(rule["postUpgradeTasks"]["installTools"]) == ["python", "uv"]  # uv is a pip tool: python first
