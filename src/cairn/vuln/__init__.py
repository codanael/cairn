"""Software inventory and CVEs (roadmap phase 5, ADR 0037), in the schema `vuln`.

Step 1 has SQL only (migration 0042): packages, versions, purl and CPE reading, and the version keys. Other modules
will import only `cairn.vuln.api`.
"""
