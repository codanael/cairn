#!/usr/bin/env python3
"""The shared helper of the lab scripts: a port-forward to the lab API and the few HTTP and waiting helpers the
setup and the scenarios use. Not part of the package: the lab runs on the machine, with the Python of the shell.
"""

import json
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

LAB = Path(__file__).resolve().parent


def config() -> dict[str, str]:
    """The values of lab/config.env: `KEY=value` lines, comments and blank lines ignored, quotes stripped."""
    values: dict[str, str] = {}
    for line in (LAB / "config.env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key] = value.strip().strip("'\"")
    return values


CFG = config()
CLUSTER = CFG["LAB_CLUSTER"]
NAMESPACE = CFG["LAB_NAMESPACE"]


class Lab:
    """A port-forward to the Cairn API of the lab, and the helpers the setup and the scenarios use."""

    def __init__(self, port: int = 18080) -> None:
        self.port = port
        self.base = f"http://127.0.0.1:{port}"
        self._pf: subprocess.Popen[bytes] | None = None

    def __enter__(self) -> Lab:
        self._pf = subprocess.Popen(
            [
                "kubectl",
                "--context",
                f"kind-{CLUSTER}",
                "-n",
                NAMESPACE,
                "port-forward",
                "svc/cairn-api",
                f"{self.port}:8080",
            ],  # fmt: skip
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self._pf.poll() is not None:
                raise RuntimeError("the port-forward to the lab API died")
            try:
                with urllib.request.urlopen(f"{self.base}/healthz", timeout=2) as reply:  # noqa: S310 (the lab API)
                    if reply.status == 200:
                        return self
            except OSError:  # not ready yet (URLError and TimeoutError are OSErrors)
                pass
            time.sleep(1)
        raise RuntimeError("the lab API did not answer on the port-forward")

    def __exit__(self, *exc: object) -> None:
        if self._pf is not None:
            self._pf.terminate()
            self._pf.wait(timeout=10)

    def api(self, method: str, path: str, body: Any | None = None, actor: str = "lab") -> Any:
        """One call of the Cairn API; the error answer of a refusal is in the message, never a secret."""
        request = urllib.request.Request(  # noqa: S310 (the lab API, on the port-forward)
            f"{self.base}{path}", data=None if body is None else json.dumps(body).encode(), method=method,
            headers={"Content-Type": "application/json", "X-Actor": actor})  # fmt: skip
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:  # noqa: S310
                raw = reply.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            raise RuntimeError(f"{method} {path} -> {exc.code}: {raw.decode(errors='replace')[:400]}") from exc
        return json.loads(raw) if raw else None

    def wait(self, what: str, probe: Callable[[], Any | None], timeout: int = 300) -> Any:
        """Poll `probe` until it answers truthily; raise when the time is over."""
        deadline = time.monotonic() + timeout
        answer: Any = None
        while time.monotonic() < deadline:
            answer = probe()
            if answer:
                return answer
            time.sleep(3)
        raise RuntimeError(f"timed out after {timeout}s waiting for {what} (last answer: {answer!r})")

    def org(self, name: str) -> str:
        """The id of an organization of the tree, by name."""

        def walk(nodes: list[dict[str, Any]]) -> str | None:
            for node in nodes:
                if node.get("name") == name:
                    return str(node["id"])
                found = walk(node.get("children") or [])
                if found:
                    return found
            return None

        found = walk(self.api("GET", "/organizations/tree"))
        if found is None:
            raise RuntimeError(f"the organization {name} is not in the tree")
        return found

    def run_source(self, code: str) -> dict[str, Any]:
        """Run the collect schedule of a source now; return its job once it is `done` or `failed`."""
        job_id = self.api("POST", f"/jobs/schedules/recon_collect_{code}/run")["id"]

        def ended() -> dict[str, Any] | None:
            jobs: list[dict[str, Any]] = self.api("GET", "/jobs?kind=recon.collect&limit=50")
            return next((j for j in jobs if j["id"] == job_id and j["state"] in ("done", "failed")), None)

        job: dict[str, Any] = self.wait(f"the collect job of {code}", ended)
        return job

    def run_and_apply(self, code: str) -> dict[str, Any]:
        """Run a source, approve its run when it waits for a person, and return the applied run. The first run of a
        source must wait for that approval."""
        first = not self.api("GET", f"/sync-runs?source={code}&state=done&limit=1")["items"]
        job = self.run_source(code)
        if job["state"] == "failed":
            raise RuntimeError(f"the collect of {code} failed: {job['error']}")
        run_id = job["result"]["run_id"]

        def applied() -> dict[str, Any] | None:
            run: dict[str, Any] = self.api("GET", f"/sync-runs?run_id={run_id}")["items"][0]
            if run["state"] in ("failed", "cancelled"):
                raise RuntimeError(f"the run {run_id} of {code} is {run['state']}: {run['message']}")
            if run["state"] == "planned" and run["stop_reason"] and not run["approved_by"]:
                self.api("POST", f"/sync-runs/approve?run_id={run_id}")
            return run if run["state"] == "done" else None

        run: dict[str, Any] = self.wait(f"the run of {code} to be applied", applied)
        if first and not run["approved_by"]:
            raise RuntimeError(f"the first run of {code} was applied without an approval")
        return run
