# Tasks

- [x] Migration 0016: role, switch, policies, definer checks, visibility guards, masked walks, CSV matching
  (AC1-AC8, `tests/test_tenancy_rls.py`)
- [x] `store.session` runs the set-up statement for every signed-in request; impact, report and history masks
- [x] API: `GET/PUT /read-scope`, grants refused before lookup (AC5, AC7)
- [x] UI: the switch on the Access page (`ui/src/app/tenancy-rls.spec.ts`); list, search and detail
  (`tests/test_e2e_tenancy_rls.py`)
- [x] Plan check on the large seed (AC8); ADR 0017, data access rules and deploy notes updated
- [x] Security review: organizations managed by administrators, CSV resolver under a hidden parent, relationship and
  party history by the organizations of their write time, masked reasons once, pg_temp last in definer functions
  (cmdb-core AC9, AC10; party AC2, AC3; `tests/test_tenancy_rls_review.py`)
