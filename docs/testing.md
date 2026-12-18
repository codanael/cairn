# Writing fast and stable tests

Read this before you add or change a test. These rules come from the work
that made CI faster and stable (PRs 101, 104, 111, 118 and 119). The full
suite runs in `make check` with 4 pytest-xdist workers
(`-n auto --maxprocesses 4 --dist loadgroup`). Each worker starts its own
PostgreSQL 18 server.

The goal: the whole suite takes about 3 minutes on the CI runner (4 CPUs,
8 GB). Keep it there.

## 1. Databases

- **New database: create it, then call `migrate.migrate(url)` with no
  other arguments.** `tests/conftest.py` then turns it into a copy of a
  migrated template database. This takes milliseconds instead of about one
  second. Pass a folder or a tracer only when the test is about migrations.
- **Large demo estate: call `demo.load(url, large=True)` right after the
  migration, before you write anything.** This is a copy too. A load after
  other writes, or with other options, costs about 10 s each time.
- **Call them as `migrate.migrate(...)` and `demo.load(...)`** (import the
  module: `from cairn import demo, migrate`). The conftest patches these
  module attributes. `from cairn.migrate import migrate` skips the fast path.
- **Never keep a database across test files.** Every database a test file
  creates is dropped when the file ends. To share data between tests, use a
  `scope="module"` fixture in the same file.
- **Never name a database `cairn_migrated` or `cairn_large`.** These are
  the templates.

## 2. Waiting and timeouts

- **Never let a request wait for a database that does not exist.** With
  `DEAD_URL` or a stopped server, each request that uses the pool waits 5 s.
  Use a migrated database, unless the test is about the database being down.
- **Test pools wait for their first connection** (`tests/conftest.py`, PR
  104). A pool on a test server waits up to 30 s for it. Do not add your own
  retry or sleep for this.
- **Never use `sleep` to wait for something.** Wait for the event itself
  (a row, a status, a log line), with an outer limit that only catches a
  hang (for example 30 s).

## 3. Limits on time

A wall-clock limit fails at random on a busy CI runner. Before you add one,
choose the best of these, in this order:

1. **Count the work, not the time.** For "this query must not be slow", use
   `blocks()` from `tests/plan_work.py` (PR 111). It counts the pages a
   query reads. The count is the same on every machine. Set the limit a few
   times above the real count, and check that the bug you guard against goes
   far above it.
2. **Check the result, not the speed.** For example: "stop returns, and it
   waited `STOP_SECONDS`", not "stop takes less than 2.5 s".
3. **If you really need a wall-clock limit** (`*_scale.py` tests): set it
   at 3 times or more what CI measures, and put the test in the `scale`
   xdist group, so it never runs next to another scale test.

## 4. The longest test sets the time of the CI job

- Keep each new test under about 30 s. Check with
  `pytest --durations=20`.
- A test of several minutes needs its own `xdist_group`, and must start
  first: add it to the sort key of `pytest_collection_modifyitems` in
  `tests/conftest.py`. Today, only `test_recon_apply_scale` (about 80 s)
  does this.
- A test that is far above the rest also gets its weight in `SHARD_SECONDS` in
  `tests/conftest.py` (see "Three shards" below).
- More workers do not help: after 4, the run is not faster and it uses more
  memory.

### Three shards in CI

CI runs the Python tests in three jobs (`test-1`, `test-2`, `test-3`),
next to the lint job. The job `check` needs all four and is green only when
each one is `success`. A skipped or cancelled job fails it.

- `CAIRN_TEST_SHARD=N/M` (or `pytest --shard N/M`) runs only part N of M. With
  neither, every test runs: `make check` is not changed. A wrong value
  (`0/3`, `4/3`, `abc`) stops the run at start with a usage error, and the
  pytest header shows `cairn test shard: N/M`.
- A xdist group goes whole to one shard. A test with no group goes with the
  other tests of its file, because they share module fixtures. So a new
  xdist group or file never splits across shards.
- The cut is by time. A file weighs `SHARD_SECONDS[file]` seconds, or
  0.5 s per test if it is not listed. List only a file that is far above the
  rest, with the time you measured. A new file still lands in a shard.
- The cut is stable: the same tests give the same shards.
- `tests/test_ci_speed.py` proves that the shards together hold every
  collected test once (it collects the whole suite with the real option), and
  that `ci.yml` runs the targets of `check-native`, with no `continue-on-error`.
  The `lint` job runs the test of the workflow too, so a lost shard cannot
  drop it.
- The wall-clock limits of the scale tests do not change.

## 5. Shared setup

- **Do expensive setup once.** Setup that many tests share belongs in a
  `session` or `module` fixture, or in a template database like above, not
  in each test.
- **Tests that share files in the repository** (for example
  `ui/node_modules` or `ui/dist`) must share an xdist group (`ui`), or they
  break each other.
- **Tests that build on each other's changes** to a `module` fixture (a test
  reads what an earlier test of the file changed) must share an xdist group
  (`pytestmark = pytest.mark.xdist_group("<file>")`): with `--dist
  loadgroup`, tests with no group go to any worker, each with its own copy of
  the fixture.
- **Each end-to-end test runs in the group of its file.** tests/conftest.py
  gives every test of a `tests/test_e2e_*.py` file with no group of its own
  the group `<file name>` (for example `test_e2e_recon_apply`), and
  tests/test_xdist_groups.py checks it. A file may still set its own group.
- **`ci/e2e` runs in parallel and builds the UI once per run.** A new file
  takes `built_ui` from `tests/test_e2e_ui.py`; it never builds the UI itself.

## 6. Flaky tests

- **A flaky test is a bug. Fix it, do not rerun CI or add a retry.** Read
  the failed runs and find the cause. Most causes so far: a time limit too
  tight for a busy runner, or a wait for a first connection.
- Prove the fix: the test must still fail when you put the bug back.

## 7. Speed of SQL in tests and migrations

A slow migration or function makes both the product and the tests slow. When
you change recon, rights, triggers or history, follow the rules in
[data-access.md](data-access.md) and these (PR 118):

- After a bulk change to a work table that later statements filter on, run
  `analyze` on it. Otherwise the planner uses old row counts.
- A function called per row (trigger, rights check) must be cheap to plan.
  Measure it with `track_functions` and `pg_stat_user_functions`.
- In a SQL function, a subquery used several times runs each time: compute
  it once with `with x as materialized (...)`.
- When you already know the ids, use `= any (array)` instead of a join to a
  large work table.
- Measure before and after with the scale tests, and look at plans with
  `auto_explain`. Do not guess.
- `test_recon_apply_scale` must not get slower (about 75 to 85 s on the
  check image).

## 8. Short paths in CI

`ci/changed_scope.py` prints one word. Every CI job reads it first. The job
runs the script of the base commit (`git show HEAD^1:ci/changed_scope.py`),
never the one of the pull request, so a change cannot judge itself. If the
base has no script, or the script fails, the answer is `full`.

- `full`: run everything. This is the answer in any doubt, error or API
  failure, and for schedules and manual runs.
- `docs`: a pull request on `main` that changes only documents (`docs/`,
  `openspec/`, Markdown at the root, except `AGENTS.md` and `CLAUDE.md`;
  renames and deletions count with both paths). A pull request on another
  branch is `full`: a change of base starts no new run. CI runs the whole
  lint and the tests marked `reads_docs`.
- `same`: a push to `refs/heads/main` whose tree was already tested in full
  and green in the run of its pull request. CI only builds the image to
  write the cache.

The job `check` needs `lint`, `test` and `e2e`. When all three succeeded and
all said exactly `full` (each part of `test` has its own output name), `check`
stores an artifact named `tested-tree-<tree>` before it reports. A failed
upload does not turn `check` red; it only costs a second run on `main`.

The run on `main` finds the run of the pull request by its commit, branch and
repository (GitHub leaves `pull_requests` empty for a merged pull request),
takes the newest one, and needs exactly one merged pull request for the
commit. If that run is not completed, it asks again for about 60 s, then
answers `full`.

A test that reads a file under `docs/` or `openspec/`, or a Markdown file at
the root, must have `@pytest.mark.reads_docs`. A guard (`tests/docs_guard.py`)
fails the test if it does not. It cannot see:

- reads in other processes (for example `pymarkdown scan .`),
- reads by symlink, in a test that is skipped, or in a shared fixture
  (counted for one test only),
- `Path.exists()`, `is_file()` and `os.stat`: they do not open the file,
- a path inside a shell string (`sh -c "cat docs/x.md"`): only the arguments
  of a process are checked, not the words inside one argument,
- an option that holds the path (`--config=docs/x.md`).
