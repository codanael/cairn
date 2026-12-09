# Dependency analysis and a graph of impact and dependencies

## Why

Roadmap item 2.5 closes three gaps: "Dependency analysis" (what does this
item depend on), "Graphical impact view" (a graph to explore and print) and
"Print a CI page". Impact exists in the API, but not on screen, and nothing
answers the reverse question.

## What changes

- Migration 0021: `cmdb.depends_on_set`, the reverse of the impact walk
  (each relationship followed against the direction impact flows for its
  type and class pair; once per CI, cycles end), and a new SECURITY
  DEFINER wrapper `cmdb.depends_on_set_full`, built like
  `cmdb.impacted_by_set_full` (which does not change). The new definer
  function needs the owner's security review: it goes on the list of
  `tests/test_tenancy_rls.py` only after that review.
- API:
  - `GET /cis/{id}/dependencies?max_depth=N`: depth, path, relationship
    types; CIs of other organizations counted (`hidden`), null in paths.
  - `GET /cis/{id}/graph?direction=impact|dependencies|both&depth=N&max_nodes=M`:
    nodes and edges, nearest first, bounded (`truncated`, `total`); a hidden
    CI is a node without id, name or class only when it lies on the path of
    a readable node, otherwise it is only counted (`hidden`).
  - One SQL statement each; plan checked on the large seed.
- Web UI, item page:
  - Views Impact and Depends on (`?view=`), loaded only when chosen: a list
    sortable by depth and name, the count of hidden items, and an SVG graph
    (layered layout with barycentre ordering, no new library): drag, zoom, a
    click opens an item, "+" shows more around it.
  - A Print button (`window.print()`) and a print style sheet: no
    controls, the open view's list and the whole graph. PDF is the
    browser's "Save as PDF".

## Out of scope

- Several items failing together on screen (the API has `also_failing`).
- A graph image file or a server-side PDF.
- Filters on the graph (by class, by relationship type).
