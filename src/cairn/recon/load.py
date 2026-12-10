"""Load a JSON bundle through the push API: `python -m cairn.recon.load bundle.json` (ADR 0034).

The bundle (see `cairn.recon.bundle`) is checked first: a problem, such as a link to a key that is not in the bundle,
is printed and nothing is sent. Then the loader opens a run of the bundle's source, sends its records in batches and
completes the run, with the same calls as any client of the push API (`POST /sources/{code}/runs`, `.../records`,
`.../complete`); the worker then plans and applies the run. A bundle of any size is sent this way; `POST
/imports/bundle` takes a bundle of up to 10 MiB in one call.

Loading the same bundle again changes nothing. The source needs the mapping row `identity` (with "may create") for
the record type `ci`, so that the bundle may create items.

Standard library only. The address of Cairn (http or https) comes from `--url` or `CAIRN_URL`, the access token from
`CAIRN_TOKEN` (sign-in on). Redirects are not followed: the token goes only to the address given. Exit status: 0
loaded, 1 the bundle has problems, 2 Cairn refused it or cannot be reached.
"""

import argparse
import contextlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from typing import TextIO

from cairn.recon.bundle import RECORD_TYPE, Bundle, BundleError, parse

BATCH = 1000
MAX_BATCH = 5000

# One call of the API: method, path and JSON body in; status and decoded JSON answer out.
Send = Callable[[str, str, object], tuple[int, object]]


class LoadError(Exception):
    """Cairn refused a call: the message says which and why."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not followed: urllib would send the token to the new address, and a POST as a GET."""

    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def http_sender(url: str, token: str | None, change: dict[str, str], timeout: float = 120) -> Send:
    """Calls of the API at `url` with urllib: JSON in and out, the token and the change headers on each call."""
    base = url.rstrip("/")
    opener = urllib.request.build_opener(_NoRedirect())
    head = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        head["Authorization"] = f"Bearer {token}"
    head |= {k: urllib.parse.quote(v, safe=" ") for k, v in change.items() if v}

    def send(method: str, path: str, body: object) -> tuple[int, object]:
        request = urllib.request.Request(  # noqa: S310 (an address the person gives)
            base + path, data=json.dumps(body).encode(), method=method, headers=head
        )
        try:
            with opener.open(request, timeout=timeout) as reply:
                return reply.status, json.loads(reply.read() or b"null")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, {"detail": raw.decode(errors="replace")[:500]}

    return send


def _detail(answer: object) -> str:
    if isinstance(answer, dict) and "detail" in answer:
        return json.dumps(answer["detail"]) if not isinstance(answer["detail"], str) else answer["detail"]
    return json.dumps(answer)[:500]


def _call(send: Send, what: str, method: str, path: str, body: object, expect: int = 200) -> dict[str, object]:
    status, answer = send(method, path, body)
    if status != expect or not isinstance(answer, dict):
        raise LoadError(f"{what}: Cairn answered {status}: {_detail(answer)}")
    return answer


def load(bundle: Bundle, send: Send, batch: int = BATCH) -> dict[str, object]:
    """Send the bundle as one run of its source; returns the run, as `complete` answers it."""
    runs = f"/sources/{urllib.parse.quote(bundle.source, safe='')}/runs"
    opened = _call(
        send, "open a run", "POST", runs, {"full": bundle.full, "record_types": [RECORD_TYPE], "mode": "auto"}, 201
    )
    rid = opened["id"]
    try:
        for start in range(0, len(bundle.records), batch):
            chunk = bundle.records[start : start + batch]
            _call(send, f"send records {start + 1} to {start + len(chunk)}", "POST", f"{runs}/{rid}/records",
                  {"records": chunk})  # fmt: skip
        return _call(
            send, "complete the run", "POST", f"{runs}/{rid}/complete", {"counts": {RECORD_TYPE: len(bundle.records)}}
        )
    except LoadError, OSError:
        # Nothing of a run that is not complete is applied; abort it so the next load can start (also when Cairn
        # stopped answering: the abort may fail too, and the first error is the one reported).
        with contextlib.suppress(OSError):
            send("POST", f"{runs}/{rid}/abort", {})
        raise


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout, err: TextIO = sys.stderr) -> int:
    parser = argparse.ArgumentParser(prog="python -m cairn.recon.load", description=__doc__.split("\n\n")[0])
    parser.add_argument("bundle", help="the JSON bundle file")
    parser.add_argument("--url", default=os.environ.get("CAIRN_URL", "http://127.0.0.1:8000"), help="Cairn's API")
    parser.add_argument("--batch", type=int, default=BATCH, help=f"records per call (1 to {MAX_BATCH})")
    parser.add_argument("--actor", default="", help="who loads the bundle, when sign-in is off")
    parser.add_argument("--reason", default="", help="why: stored with the changes")
    parser.add_argument("--ticket", default="", help="a change or incident reference")
    args = parser.parse_args(argv)
    if not 1 <= args.batch <= MAX_BATCH:
        parser.error(f"--batch is between 1 and {MAX_BATCH}")
    if urllib.parse.urlsplit(args.url).scheme not in ("http", "https"):
        parser.error("--url is an http or https address")
    try:
        with open(args.bundle, encoding="utf-8") as f:
            bundle = parse(json.load(f))
    except OSError as exc:
        print(f"The bundle cannot be read: {exc.strerror}", file=err)
        return 1
    except RecursionError:
        print("The bundle is not JSON Cairn reads: it is nested too deeply", file=err)
        return 1
    except ValueError as exc:  # JSON or UTF-8 that cannot be decoded
        if isinstance(exc, BundleError):
            print("The bundle was not loaded:", file=err)
            for problem in exc.problems:
                print(f"- {problem}", file=err)
        else:
            print(f"The bundle is not JSON: {exc}", file=err)
        return 1
    change = {"X-Actor": args.actor, "X-Change-Reason": args.reason, "X-Change-Ticket": args.ticket}
    send = http_sender(args.url, os.environ.get("CAIRN_TOKEN"), change)
    try:
        run = load(bundle, send, args.batch)
    except LoadError as exc:
        print(f"The bundle was not loaded: {exc}", file=err)
        return 2
    except OSError as exc:  # urllib.error.URLError, a timeout, a closed connection
        print(f"Cairn cannot be reached at {args.url}: {exc}", file=err)
        return 2
    print(
        f"Run {run['id']} of {bundle.source}: {len(bundle.records)} items and {bundle.relationships} relationships "
        f"sent; the run is {run['state']}.",
        file=out,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
