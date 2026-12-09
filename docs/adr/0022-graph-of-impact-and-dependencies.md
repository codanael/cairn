# ADR 0022: A graph of impact and dependencies

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 2.5 asks for the dependencies of a CI ("what does this depend
on"), a graph of impact and dependencies to explore, and a printable CI page.
Three choices are hard to change later: how dependencies are computed, how the
graph hides the CIs of other organizations
([ADR 0017](0017-tenancy-every-ci-belongs-to-one-organization.md)), and
whether the UI needs a graph library.

## Decision

- **Dependencies are the reverse of impact.** `cmdb.depends_on_set` (migration
  0021) walks the edges of `cmdb.rel_flow` the other way: a CI depends on B
  exactly when B's failure impacts it. One rule set (`rel_type.impact_flows`,
  `rel_rule.impact_flows`) drives both, so they never disagree. No new
  relationship data.
- **The walk crosses organizations, the answer does not.** As for impact, the
  walk runs as the owner. It goes through the reviewed SECURITY DEFINER
  wrapper `cmdb.impacted_by_set_full`, which gets a direction argument, so the
  list of definer functions does not grow. The statement of the API masks what
  the caller may not read: a count (`hidden`), null ids in paths, and in the
  graph a node without id, name or class, with a key (`hidden-1`) that holds
  only within one answer. Such a node keeps the graph connected (an
  application of unit A behind an application of unit B is drawn in the right
  place), and shows only what the impact paths already show: that an item is
  there. Edges between two readable CIs are their relationships, read as the
  caller; an edge with a hidden end is only the step of the walk that reached
  it, never a relationship id.
- **The graph is bounded.** `max_nodes` (default 200, at most 500), nearest
  first; `truncated` and `total` say what was left out. The UI starts at depth
  3 and 150 nodes and adds more around one item on demand.
- **No graph library.** The UI draws SVG with a layered layout of about 100
  lines of TypeScript (`ui/src/app/graph-layout.ts`): one column per depth,
  barycentre ordering, no randomness. The graphs are small trees with a few
  cross edges; libraries that do this (dagre, ELK, Cytoscape) add 100 kB to
  1 MB, and a dependency under ADR 0004. SVG prints as vectors, so the print
  style sheet and the browser's "Save as PDF" give the PDF export: no PDF
  code on the server.

## Consequences

- A change of `impact_flows` changes impact and dependencies together.
- A large fan-out (a datacenter with hundreds of hosts) is cut at `max_nodes`;
  the list (impact or dependencies, without a node limit) stays the complete
  answer.
- If the graphs grow (several thousand nodes, crossing reduction that matters),
  a layout library can replace `layoutGraph` behind the same input and output.
