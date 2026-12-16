# UX plan step U16: Sources form in groups, guided add, one Import entry

## Why

Section 5.6 and idea 6 of the UX plan. Adding a source takes four pages
in no order (the form, the mapping, a first run, the schedule of a
connector), and the form shows every setting at once, though most teams
keep the defaults. Import has two links in the navigation and in "More"
of the item list, and a person must know which one fits their file.
Identification rules and Which source wins look like pages to change,
though most teams never change them.

## What changes

- The Sources list shows name, kind, last run, state and next run (from
  the schedule of a connector source, or who starts the runs).
- The source form has a basic part (name, connector, owner organization,
  schedule of a connector on its edit form, on, priority, settings), then
  three folded groups: "Safety stop", "Missing records" and "Roles of its
  runs". Each summary shows the defaults and one line of help; a group is
  open when it holds a value that is not the default, or an error.
- "Add a source" runs through the Steps: Source (the form), Mapping (the
  mapping page with `?guide=1`), Test run (`/sources/:code/test-run`) and
  Schedule (`/sources/:code/schedule`). For a connector source the test
  run uses the APIs of before: the source gets its schedule turned off
  (`PATCH /sources/{code}`, `PATCH /jobs/schedules/{name}`), then one job
  of it (`POST /jobs/schedules/{name}/run`); the first run waits for
  approval, as always. A push or file source has no button there: the
  page says who starts the run and links to the import. The last step
  saves the schedule and turns it on.
- One entry "Import" (`/import/start`) in the navigation and in "More":
  its first step asks what the file is ("a file with our column names",
  "a file with other columns") and opens one of the two imports. `/import`
  and `/import/file` keep working; the link "Import" is current on them.
- Identification rules and Which source wins start with a short text: what
  it decides, an example, and "Most teams never change this."
- A new check: the styles of a component reach their host with `:host`,
  never with its host class (such rules matched nothing on three pages).

## Out of scope

- No new API: a test run of a push or file source is started by its client
  or by a person who imports a file, as before.
