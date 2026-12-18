"""The texts of the mails of the notify module (phase 7 step 8, migration 0086, ADR 0074), in English and in French.

A mail is plain text (question 12 of the phase 7 design): an item name can never inject HTML. The language is the one
of the person (`notify.person_setting.language`, `en` by default). The sentences follow those of the web UI
(`ui/src/app/notification-text.ts`), built from the names and codes of a line (`params`). Data is not translated:
names of items, organizations, lifecycle states and actors stay as they are stored.

Every text that comes from the data goes through `plain`: control characters (CR and LF included) become a space, so a
name can neither add a header to the mail nor a fake line to its body, and the subject is one line of at most
`SUBJECT_MAX` characters.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, JsonValue

__all__ = ["LINES_MAX", "Language", "Line", "Mail", "line_path", "line_text", "lines_mail", "plain", "test_mail"]

Language = Literal["en", "fr"]
LINES_MAX = 20  # the lines of one mail; the others are counted ("and N more")
SUBJECT_MAX = 150
_CONTROL = re.compile(r"[\u0000-\u001f\u007f-\u009f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]+")


class Line(BaseModel):
    """One line of a mail, as `notify.email_lines` gives it: names and codes only."""

    id: int
    kind: str
    created_at: datetime
    organization: str | None
    ci_id: str | None
    item_count: int
    change_set_id: int | None
    params: dict[str, JsonValue]


@dataclass(frozen=True)
class Mail:
    """The subject and the plain-text body of one mail."""

    subject: str
    body: str


# What happened, for one item and for many, by type of event; the first type of this list wins (as the web UI).
_WHAT: dict[Language, list[tuple[str, str, str]]] = {
    "en": [
        ("ci.deleted", "was deleted", "were deleted"),
        ("ci.moved_out", "was moved to another organization", "were moved to another organization"),
        ("ci.moved", "was moved here", "were moved here"),
        ("ci.lifecycle_changed", "changed its lifecycle", "changed their lifecycle"),
        ("ci.restored", "was restored", "were restored"),
        ("ci.created", "was created", "were created"),
        ("ci.updated", "was changed", "were changed"),
        ("rel.created", "got a new relationship", "got new relationships"),
        ("rel.deleted", "lost a relationship", "lost relationships"),
        ("note.added", "got a note", "got notes"),
        ("attachment.added", "got a file", "got files"),
        ("link.added", "got a web link", "got web links"),
        ("ticket.linked", "was linked to a ticket", "were linked to tickets"),
        ("date.approaching", "reaches a date to watch", "reach a date to watch"),
    ],
    "fr": [
        ("ci.deleted", "a été supprimé", "ont été supprimés"),
        ("ci.moved_out", "a été déplacé vers une autre organisation", "ont été déplacés vers une autre organisation"),
        ("ci.moved", "a été déplacé ici", "ont été déplacés ici"),
        ("ci.lifecycle_changed", "a changé de cycle de vie", "ont changé de cycle de vie"),
        ("ci.restored", "a été restauré", "ont été restaurés"),
        ("ci.created", "a été créé", "ont été créés"),
        ("ci.updated", "a été modifié", "ont été modifiés"),
        ("rel.created", "a une nouvelle relation", "ont de nouvelles relations"),
        ("rel.deleted", "a perdu une relation", "ont perdu des relations"),
        ("note.added", "a une nouvelle note", "ont de nouvelles notes"),
        ("attachment.added", "a un nouveau fichier", "ont de nouveaux fichiers"),
        ("link.added", "a un nouveau lien web", "ont de nouveaux liens web"),
        ("ticket.linked", "a été lié à un ticket", "ont été liés à des tickets"),
        ("date.approaching", "atteint une date à surveiller", "atteignent une date à surveiller"),
    ],
}

_WORDS: dict[Language, dict[str, str]] = {
    "en": {
        "changed_one": "was changed",
        "changed_many": "were changed",
        "now_one": "is now {to}",
        "now_many": "are now {to}",
        "moved_one": "was moved to {org}",
        "moved_many": "were moved to {org}",
        "by": " by {actor}",
        "items": "{n} items",
        "an_item": "An item",
        "subject_many": "Cairn: {n} notifications",
        "subject_one": "Cairn: {text}",
        "intro": "What happened to the items you follow in Cairn:",
        "more": "and {n} more.",
        "all": "All your notifications: {url}",
        "settings": "Change your email settings: {url}",
        "settings_plain": "You can change your email settings in Cairn, on the page Notification settings.",
        "foot": "This mail was sent by Cairn. Do not reply to it.",
        "test_subject": "Cairn: test mail",
        "test_body": "This is a test mail from Cairn. Mail from Cairn reaches you.",
        "mention": "{actor} mentioned you in a note on {item}",
        "someone": "Someone",
        "date_one": "{item} reaches its {field} on {date}, {when}",
        "date_many": "{n} items reach their {field} within {days} days",
        "date_many_today": "{n} items reach their {field} today",
        "date_many_1": "{n} items reach their {field} within 1 day",
        "in_days": "in {n} days",
        "in_day": "in 1 day",
        "today": "today",
        "a_date": "date",
    },
    "fr": {
        "changed_one": "a été modifié",
        "changed_many": "ont été modifiés",
        "now_one": "est maintenant {to}",
        "now_many": "sont maintenant {to}",
        "moved_one": "a été déplacé vers {org}",
        "moved_many": "ont été déplacés vers {org}",
        "by": " par {actor}",
        "items": "{n} éléments",
        "an_item": "Un élément",
        "subject_many": "Cairn : {n} notifications",
        "subject_one": "Cairn : {text}",
        "intro": "Ce qui est arrivé aux éléments que vous suivez dans Cairn :",
        "more": "et {n} de plus.",
        "all": "Toutes vos notifications : {url}",
        "settings": "Modifier vos réglages d'e-mail : {url}",
        "settings_plain": "Vous pouvez modifier vos réglages d'e-mail dans Cairn, page Réglages des notifications.",
        "foot": "Ce message a été envoyé par Cairn. N'y répondez pas.",
        "test_subject": "Cairn : message de test",
        "test_body": "Ceci est un message de test de Cairn. Les messages de Cairn vous parviennent.",
        "mention": "{actor} vous a mentionné dans une note sur {item}",
        "someone": "Quelqu'un",
        "date_one": "{item} : {field} le {date}, {when}",
        "date_many": "{n} éléments : {field} dans {days} jours au plus",
        "date_many_today": "{n} éléments : {field} aujourd'hui",
        "date_many_1": "{n} éléments : {field} dans 1 jour au plus",
        "in_days": "dans {n} jours",
        "in_day": "dans 1 jour",
        "today": "aujourd'hui",
        "a_date": "date",
    },
}


def plain(value: object, limit: int = 300) -> str:
    """A text of the data on one line: control and invisible characters become one space, at most `limit` long."""
    text = _CONTROL.sub(" ", str(value)).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _text(value: JsonValue | None) -> str | None:
    return plain(value) if isinstance(value, str) and value.strip() else None


def _part(value: JsonValue | None) -> Mapping[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def _number(n: int, language: Language) -> str:
    return f"{n:,}".replace(",", "\u202f" if language == "fr" else ",")


def item_name(line: Line) -> str | None:
    """The name of the item of a line about one item; None for a line about many."""
    return _text(_part(line.params.get("item")).get("name"))


def line_text(line: Line, language: Language) -> str:
    """One line in words: "alpha-app is now retired by ana", "500 items are now retired by ana", "ana mentioned you
    in a note on alpha-app"."""
    words = _WORDS[language]
    if line.kind == "mention":
        return words["mention"].format(actor=_text(line.params.get("actor")) or words["someone"],
                                       item=item_name(line) or words["an_item"].lower())  # fmt: skip
    if line.kind == "date_alert":
        return _date_text(line, language)
    raw = line.params.get("types")
    types = [t for t in raw if isinstance(t, str)] if isinstance(raw, list) else []
    many = line.item_count > 1
    to = _text(_part(line.params.get("lifecycle")).get("to"))
    to = to.replace("_", " ") if to else None
    first = next((w for w in _WHAT[language] if w[0] in types), None)
    org = plain(line.organization) if line.organization else None
    if first is not None and first[0] == "ci.lifecycle_changed" and to:
        what = words["now_many" if many else "now_one"].format(to=to)
    elif first is not None and first[0] == "ci.moved" and org:
        what = words["moved_many" if many else "moved_one"].format(org=org)
    elif first is not None:
        what = first[2] if many else first[1]
    else:
        what = words["changed_many" if many else "changed_one"]
    actor = _text(line.params.get("actor"))
    # the actor of a date.approaching event is the job: no "by notify.date_alerts"
    by = words["by"].format(actor=actor) if actor and "date.approaching" not in types else ""
    if many:
        return f"{words['items'].format(n=_number(line.item_count, language))} {what}{by}"
    return f"{item_name(line) or words['an_item']} {what}{by}"


def _date_text(line: Line, language: Language) -> str:
    """A line of an alert before a date (ADR 0076): "alpha-db reaches its end of support on 2027-01-11, in 25 days",
    "12 items reach their end of support within 30 days". The label of the field is data (not translated)."""
    words = _WORDS[language]
    label = _text(line.params.get("field_label"))
    field = label[:1].lower() + label[1:] if label else words["a_date"]
    if line.item_count > 1:
        raw = line.params.get("days")
        days = [d for d in raw if isinstance(d, int)] if isinstance(raw, list) else []
        n = _number(line.item_count, language)
        if days and max(days) == 0:
            return words["date_many_today"].format(n=n, field=field)
        if days and max(days) == 1:
            return words["date_many_1"].format(n=n, field=field)
        return words["date_many"].format(n=n, field=field, days=max(days) if days else "?")
    left = line.params.get("days_left")
    if isinstance(left, int) and left == 0:
        when = words["today"]
    elif isinstance(left, int) and left == 1:
        when = words["in_day"]
    else:
        when = words["in_days"].format(n=left if isinstance(left, int) else "?")
    return words["date_one"].format(item=item_name(line) or words["an_item"], field=field,
                                    date=_text(line.params.get("date")) or "?", when=when)  # fmt: skip


_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _link(public_url: str | None, path: str) -> str | None:
    return f"{public_url.rstrip('/')}/ui/{path}" if public_url else None


def line_path(line: Line) -> str | None:
    """The page of a line about one item, under /ui/: the item, or for a mention its note on the tab Activity."""
    if not line.ci_id or line.item_count != 1 or not _UUID.match(line.ci_id):
        return None
    note = line.params.get("note_id")
    if line.kind == "mention" and isinstance(note, str) and _UUID.match(note):
        return f"cis/{line.ci_id}?tab=activity#note-{note}"
    return f"cis/{line.ci_id}"


def lines_mail(lines: Sequence[Line], more: int, language: Language, public_url: str | None) -> Mail:
    """The mail of the lines of one person in one pass: at most `LINES_MAX` lines, then "and N more" for the others
    (those the pass counted, and those beyond the limit here). Each line about one item links to it, from
    `public_url` (CAIRN_PUBLIC_URL); with no public address, the mail has no link."""
    words = _WORDS[language]
    shown = list(lines[:LINES_MAX])
    rest = more + max(len(lines) - LINES_MAX, 0)
    body = [words["intro"], ""]
    for line in shown:
        where = ", ".join(x for x in (plain(line.organization) if line.organization else None,
                                      line.created_at.strftime("%Y-%m-%d %H:%M UTC")) if x)  # fmt: skip
        body.append(f"- {line_text(line, language)} ({where})")
        if (path := line_path(line)) and (link := _link(public_url, path)):
            body.append(f"  {link}")
    if rest > 0:
        body.append(words["more"].format(n=_number(rest, language)))
    body.append("")
    if public_url:
        body.append(words["all"].format(url=_link(public_url, "notifications")))
        body.append(words["settings"].format(url=_link(public_url, "notification-settings")))
    else:
        body.append(words["settings_plain"])
    body += ["", words["foot"]]
    total = len(shown) + rest
    if total == 1 and shown:
        subject = words["subject_one"].format(text=line_text(shown[0], language))
    else:
        subject = words["subject_many"].format(n=_number(total, language))
    return Mail(plain(subject, SUBJECT_MAX), "\n".join(body) + "\n")


def test_mail(language: Language, public_url: str | None) -> Mail:
    """The test mail of `POST /notification-channels/email/test`."""
    words = _WORDS[language]
    body = [words["test_body"], ""]
    if public_url:
        body.append(words["settings"].format(url=_link(public_url, "notification-settings")))
        body.append("")
    body.append(words["foot"])
    return Mail(words["test_subject"], "\n".join(body) + "\n")
