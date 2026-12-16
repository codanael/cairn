"""SQL access of the collab module (schema `collab`, migration 0079): one named statement per operation.

The logic lives in the database functions. They run as the caller, inside the session of `cairn.cmdb.api.session`, so
row level security and the rights checks of the triggers apply. `me` is the Keycloak subject of the caller (null with
sign-in off). Each statement returns one JSON document, or null when the caller may not read the item.
"""

# `{total, limit, offset, may_add, items}`: a page of the notes of an item, newest first.
NOTES = "select collab.notes_json(%(ci)s::uuid, %(me)s, %(limit)s::int, %(offset)s::int)"

# The new note; CMD03 when the caller may not add a note to the item, CMD01 for an empty text or a deleted item.
ADD_NOTE = "select collab.add_note(%(ci)s::uuid, %(body)s, %(me)s)"

# The removed note (no text); CMD03 when the caller is not its author or an administrator.
REMOVE_NOTE = "select collab.remove_note(%(id)s::uuid, %(me)s)"

# `{ci_id, items}`: the links of an item, by label.
LINKS = "select collab.links_json(%(ci)s::uuid)"

# The new link; CMD03 when the caller may not change the item, CMD01 for an address or a label that is not valid.
ADD_LINK = "select collab.add_link(%(ci)s::uuid, %(label)s, %(url)s)"

# The changed link, or `{"stale": true}` for an old row_version.
UPDATE_LINK = "select collab.update_link(%(id)s::uuid, %(changes)s::jsonb, %(row_version)s::int)"

# True, or null when the caller may not read the link.
DELETE_LINK = "select collab.delete_link(%(id)s::uuid)"
