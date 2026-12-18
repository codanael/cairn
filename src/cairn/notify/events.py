"""The types of events of the notify module (migration 0082, ADR 0070): the check of `notify.event.type`."""

from typing import Literal, get_args

__all__ = ["EVENT_TYPES", "EventType"]

EventType = Literal[
    "ci.created",
    "ci.updated",
    "ci.deleted",
    "ci.restored",
    "ci.lifecycle_changed",
    "ci.moved",
    "ci.moved_out",
    "rel.created",
    "rel.deleted",
    "note.added",
    "attachment.added",
    "link.added",
    "ticket.linked",
]
EVENT_TYPES: tuple[str, ...] = get_args(EventType)
