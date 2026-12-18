"""Notifications (roadmap phase 7, ADR 0070), in the schema `notify`: events, later triggers, webhooks and
notifications.

Events are read from the history of the change sets by the job worker (`cairn.notify.jobs`), never written by a
request. Each event carries the organization it belongs to, and is read as the caller. Other modules import only
`cairn.notify.api`.
"""
