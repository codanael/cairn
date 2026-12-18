"""The web UI names every type of event of the API (ADR 0076): a missing one shows as a raw code on the pages of the
triggers, the webhooks and the events, and a form that is saved drops it."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_ui_lists_every_event_type_of_the_api() -> None:
    api = set(
        json.loads((ROOT / "openapi.json").read_text())["components"]["schemas"]["NotifyEvent"]["properties"]["type"][
            "enum"
        ]
    )
    page = (ROOT / "ui/src/app/events-page.ts").read_text()
    block = page.split("export const EVENT_TYPES", 1)[1].split("];", 1)[0]
    ui = set(re.findall(r"value: '([a-z._]+)'", block))
    assert api <= ui, (
        f"ui/src/app/events-page.ts: EVENT_TYPES lacks {sorted(api - ui)}. "
        "Add `{ value: '<type>', label: '<words>' }` "
        "for each of them, and a sentence for it in src/cairn/notify/texts.py and ui/src/app/notification-text.ts."
    )
