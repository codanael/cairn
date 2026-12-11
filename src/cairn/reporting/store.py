"""SQL access of the reporting module (schema `reporting`, migration 0060): one named statement per operation.

The logic lives in the database functions. They run as the caller, inside the session of `cairn.cmdb.api.session`, so
row level security and the rights checks of the triggers apply; they run the engine only through the functions the
cmdb module publishes (`cmdb.search_json`, `cmdb.search_rows`, `cmdb.filter_check`). `me` is the Keycloak subject of
the caller (null with sign-in off). Each statement returns one JSON document, but the rows of an export.
"""

# `{total, limit, offset, items}`: the searches the caller sees, favourites first.
SAVED_QUERIES = "select reporting.saved_queries_json(%(me)s, %(favourites)s::boolean, %(limit)s::int, %(offset)s::int)"

# Null when the caller may not open the search.
SAVED_QUERY = "select reporting.saved_query_get(%(code)s, %(me)s)"

# The new search; CMD03 for a sharing the caller may not do, CMD01 for a query the engine refuses.
SAVE_QUERY = """
select reporting.save_query(%(name)s, %(description)s, %(query)s::jsonb, %(visibility)s, %(organization)s::uuid)
"""

# Null when the caller may not open it; `{"stale": true}` for an old row_version; CMD03 when not the owner or an
# administrator.
UPDATE_QUERY = "select reporting.update_saved_query(%(code)s, %(me)s, %(changes)s::jsonb, %(row_version)s::int)"

# Null when the caller may not open it; CMD03 when not the owner or an administrator.
DELETE_QUERY = "select reporting.delete_saved_query(%(code)s, %(me)s)"

# A page of the items of the search, as the caller; null when they may not open it; CMD01 when it needs a fix.
RUN_QUERY = "select reporting.run_json(%(code)s, %(me)s, %(limit)s::int, %(offset)s::int)"

# The rows of the search for an export (the header first); no row when the caller may not open it. Read by
# `Session.stream` in blocks (ADR 0054).
QUERY_ROWS = "select r from reporting.saved_query_rows(%(code)s, %(me)s, %(max)s::int) r"

# Whether the search has the caller's star now; null when they may not open it.
SET_FAVOURITE = "select reporting.set_favourite(%(code)s, %(me)s, %(on)s::boolean)"
