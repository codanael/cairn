# Tasks

- [x] Migration 0021: `cmdb.depends_on_set` and its definer wrapper
  `cmdb.depends_on_set_full` (`tests/test_dependencies.py`,
  `tests/test_definer_signatures.py`)
- [ ] Owner: security review of `cmdb.depends_on_set_full`, then its name on
  the list of `tests/test_tenancy_rls.py`
- [x] API and OpenAPI: `GET /cis/{id}/dependencies`, `GET /cis/{id}/graph`
- [x] Plan check on the large seed (`CAIRN_GRAPH_EXPLAIN`, cmdb-core AC6)
- [x] UI: views, lists, graph, print (`ui/src/app/graph.spec.ts`,
  `tests/test_e2e_graph.py`)
- [x] Docs: data access (plan numbers), README (print to PDF)
