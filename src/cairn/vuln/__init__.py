"""Software inventory and CVEs (roadmap phase 5, ADR 0037 and 0038), in the schema `vuln`.

Step 1 (migration 0042): packages, versions, purl and CPE reading, and the version keys. Step 2 (migration 0043): the
software lists of items (SBOMs, package lists) and the SBOM upload. Other modules import only `cairn.vuln.api`.
"""
