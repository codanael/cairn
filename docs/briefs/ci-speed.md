# Brief: a faster CI

The owner approved these changes of `ci/`, `.github/`, the `Makefile` and the
runner template on 2026-12-18. Measured on 34 green runs: `check` 434 s
(pytest 408 s on 4 CPUs), `e2e` 521 s (177 s to pull the browser image, 83 s
for the check image).

## Pull request 1

1. **Cache:** `ci/in-container` writes the build cache only in a run on `main`.
   Every run reads it.
2. **Python tests in three jobs.** A last job named `check` needs them and the
   lint job, and is green only when all of them are. Each test runs in one
   shard, and in one only. A check proves it: the shards together hold every
   test that `pytest --collect-only` finds.

## Pull request 2

3. **Documents only:** when a pull request changes only documents, `check` and
   `e2e` still report, but run the lint and the tests that read documents. A
   check fails when a test reads `docs/` or `openspec/` and is not in that set.
4. **`main` does not repeat the same content.** A run on `main` is skipped when a
   **full** green run exists for exactly the same tree. A run of the short path
   never counts as full. The tree is the one that was tested: the merge commit
   of the pull request, not its last commit. In doubt, run everything.

## Outside this repository

5. The template of the runner VMs holds the browser image and the base images
   of the check image. A template that is too old still works: it pulls.

## Rules

- No test is dropped or weakened. No retry.
- `check`, `e2e` and `cve` keep their names and report on every pull request.
  A skipped or cancelled job never counts as green by accident.
- `make check` on a machine still runs everything in one command.
