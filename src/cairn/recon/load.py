"""Load a JSON bundle through the push API: `python -m cairn.recon.load bundle.json` (ADR 0034).

The bundle (see `cairn.recon.bundle`) is checked first: a problem, such as a link to a key that is not in the bundle,
is printed and nothing is sent. Then the loader opens a run of the bundle's source, sends its records in batches and
completes the run, with the same calls as any client of the push API (`POST /sources/{code}/runs`, `.../records`,
`.../complete`); the worker then plans and applies the run. A bundle of any size is sent this way; `POST
/imports/bundle` takes a bundle of up to 10 MiB in one call.

Loading the same bundle again changes nothing. The source needs the mapping row `identity` (with "may create") for
the record type `ci`, so that the bundle may create items.

It uses the connector toolkit (`cairn.recon.sdk`, ADR 0035): the bundle is a connector, sent with `HttpSink`.

Standard library only. The address of Cairn (http or https) comes from `--url` or `CAIRN_URL`, the access token from
`CAIRN_TOKEN` (sign-in on). Redirects are not followed: the token goes only to the address given. Exit status: 0
loaded, 1 the bundle has problems, 2 Cairn refused it or cannot be reached.
"""

import argparse
import json
import os
import sys
import urllib.parse
from collections.abc import Iterator, Sequence
from typing import TextIO

from cairn.recon.bundle import RECORD_TYPE, Bundle, BundleError, parse
from cairn.recon.sdk import Config, HttpSink, Record, RunResult, Send, SinkError, http_sender, run_connector

BATCH = 1000
MAX_BATCH = 5000

__all__ = ["BATCH", "MAX_BATCH", "LoadError", "Send", "http_sender", "load", "main"]

# Cairn refused a call: the message says which and why (the SDK's error).
LoadError = SinkError


class _BundleConnector:
    """The records of a bundle, as a connector of the SDK."""

    name = "bundle"
    record_types = (RECORD_TYPE,)
    mapping: tuple[dict[str, object], ...] = ()

    def __init__(self, bundle: Bundle) -> None:
        self.bundle = bundle

    def collect(self, config: Config) -> Iterator[Record]:
        del config
        for r in self.bundle.records:
            links = r.get("links")
            payload = r.get("payload")
            yield Record(
                type=str(r["type"]),
                key=str(r["key"]),
                payload=payload if isinstance(payload, dict) else {},
                links=[x for x in links if isinstance(x, dict)] if isinstance(links, list) else [],
            )


def load(bundle: Bundle, send: Send, batch: int = BATCH) -> dict[str, object]:
    """Send the bundle as one run of its source (with the SDK); returns the run, as `complete` answers it. A run that
    is not complete is aborted, also when Cairn stopped answering."""
    done: RunResult = run_connector(
        _BundleConnector(bundle), HttpSink(send), Config(source=bundle.source), full=bundle.full, batch=batch
    )
    return done.run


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
