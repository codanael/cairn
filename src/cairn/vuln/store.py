"""SQL access of the vuln module (schema `vuln`, migrations 0042 and 0043): one named statement per operation.

The logic lives in the database functions; they run as the caller, inside the session of `cairn.cmdb.api.session`, so
the rights, the write scope and row level security apply. Each statement returns one JSON document.
"""

# The list of the item, as `vuln.list_json` with `changed`; null when the caller may not read the item.
UPLOAD_SBOM = "select vuln.upload_sbom(%(ci)s::uuid, %(doc)s::jsonb)"

# Null when the caller may not read the item.
CI_SOFTWARE = "select vuln.ci_software_json(%(ci)s::uuid, %(q)s, %(limit)s::int, %(offset)s::int)"

PACKAGES = "select vuln.packages_json(%(q)s, %(ecosystem)s, %(limit)s::int, %(offset)s::int)"

# Null when the caller sees the package on no item.
VERSIONS = "select vuln.versions_json(%(purl)s)"

# Null when the caller sees the package on no item; CMD01 (422) for a version the scheme cannot read.
INSTALLS = "select vuln.installs_json(%(purl)s, %(below)s, %(limit)s::int, %(offset)s::int)"
