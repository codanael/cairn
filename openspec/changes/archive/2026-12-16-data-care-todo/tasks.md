# Tasks

- [x] `GET /home/todo` (reporting store and API), `DUPLICATE_COUNT` of the cmdb module, `RUN_NEEDS_ACTION` and `GET /sync-runs?needs_action=true` of the recon module; openapi.json, UI client
- [x] The page To do (`todo.ts`, `todo-rows.ts`) and the link "To do" in the navigation of Data care and of an administrator
- [x] Home of Data care and of an administrator (`home-blocks.ts`, `home.ts`, `home-platform.ts`)
- [x] Sync runs: the filter "Needs action" by default for Data care, in the address; the sentence of a run (`run-text.ts`)
- [x] `tests/test_home_todo.py`, `todo.spec.ts`, `sync-runs-todo.spec.ts`, `tests/test_e2e_todo.py`
- [x] Review: the links to every run name `state=all`; the counts of records stop at a bound ("1,000+") and migration 0075 adds the indexes of the counts; a file import is compared with the same person's imports; the number links are named by their label
