"""SQL access of the collab module (schema `collab`, migrations 0079 to 0081): one named statement per operation.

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

# `{ci_id, max_files, items}`: the files of an item that are not removed, newest first (no bytes).
ATTACHMENTS = "select collab.attachments_json(%(ci)s::uuid)"

# The new file (migration 0080): the row and its bytes in one statement. CMD03 when the caller may not change the
# item; CMD01 for a bad name, a 51st file, a program, or bytes that are not what the row says.
ADD_ATTACHMENT = (
    "select collab.add_attachment(%(ci)s::uuid, %(name)s, %(media_type)s, %(scan_state)s, %(sha256)s, %(data)s)"
)

# One row (meta, data) for a download, read in the binary format; none when the caller may not read the file, it is
# removed, or its bytes are purged.
ATTACHMENT_CONTENT = "select meta, data from collab.attachment_content(%(id)s::uuid)"

# The removed file; null when the caller may not read it or it was removed already.
REMOVE_ATTACHMENT = "select collab.remove_attachment(%(id)s::uuid)"

# The job collab.purge: `{purged}`, the count of files whose bytes were deleted.
PURGE = "select collab.purge(%(days)s::int)"

# --- Ticket links (migration 0081) ----------------------------------------------------------------------------------

# `{items, default_code, may_manage}`: every ticket tool, by name.
TICKET_SYSTEMS = "select collab.ticket_systems_json()"

# The new tool; CMD03 when the caller is not an administrator, CMD01 for a bad template, pattern, name or code.
ADD_TICKET_SYSTEM = "select collab.add_ticket_system(%(body)s::jsonb)"

# The changed tool, `{"stale": true}` for an old row_version, or null when there is no such tool.
UPDATE_TICKET_SYSTEM = "select collab.update_ticket_system(%(code)s, %(changes)s::jsonb, %(row_version)s::int)"

# True, or null when there is no such tool; CMD01 when it has ticket links.
DELETE_TICKET_SYSTEM = "select collab.delete_ticket_system(%(code)s)"

# `{ci_id, items}`: the ticket links of an item, each with its address.
CI_TICKETS = "select collab.ci_tickets_json(%(ci)s::uuid)"

# The new ticket link; CMD03 when the caller may not change the item, CMD01 for an unknown tool or a bad reference.
ADD_CI_TICKET = "select collab.add_ci_ticket(%(ci)s::uuid, %(system)s, %(ref)s, %(label)s)"

# True, or null when the caller may not read the ticket link.
DELETE_CI_TICKET = "select collab.delete_ci_ticket(%(id)s::uuid)"

# `{system, system_name, ref, url, items}`: the items linked to one ticket that the caller reads; null for no tool.
TICKET_ITEMS = "select collab.ticket_items_json(%(system)s, %(ref)s)"

# For each reference, in order: the address of its ticket in the default tool, or null (no default tool that is on,
# not a valid reference, or not the form of the references of the tool). Reads only the tools.
CHANGE_TICKET_URLS = "select collab.change_ticket_urls_json(%(refs)s::text[])"
