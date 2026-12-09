# Impact graph

Shows which items and business services depend on an item, so people see how far a CVE reaches.

**Drawing.** Hand-made SVG, left to right: the root item, then each level of items that use it. Nodes are `g.c-graph__node` (200 × 52, `rect` + `.c-graph__name` + `.c-graph__sub` "Class · Criticality"). Variants: `--root` (`graph-root` fill, 2 px `accent` edge), `--hidden` (dashed, `eye-off`, "Hidden item"), `--more` (dashed `text-link` edge, "Show 4 more"; expands that level). A CVE match adds `.c-graph__flag` ("CVE match"). Edges are `path.c-graph__edge` curves with an arrowhead: the arrow points the way impact travels (A is used by B). Always add the legend (`.c-graph-legend`).

**Layout.** Columns 288 px apart, rows 88 px apart; at most 7 nodes per column before a "more" node; at most 3 levels before "Show next level". Edges never cross a node.

**Keyboard.** Every node is focusable (`tabindex="0"`, `role="link"`, `aria-label` with name, class, criticality and CVE match). Tab follows columns top to bottom; Enter opens the item; Enter on a "more" node expands it.

**Text alternative.** The impact list (a Data table with the same items, their level and the path) sits under the graph and is the main way for screen reader users; the graph's caption says so.

**Print.** Prints in light colours on one page; the list prints after it.
