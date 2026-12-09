# Tree

Hierarchies people expand and collapse: organizations, locations, the class tree.

**Markup.** `ul.c-tree[role="tree"][aria-label]` > `li[role="treeitem"][aria-level][aria-expanded?][aria-selected?][tabindex]` > `div.c-tree__row` (style `--level: n`) with `span.c-tree__toggle` (`chevron-right`, turned 90° when open), the name, and `.c-tree__count`; children in `ul[role="group"]`. Only one item has `tabindex="0"` (roving focus).

**Keyboard.** Up and Down move through visible items; Right opens a closed item or moves to its first child; Left closes an open item or moves to the parent; Home and End jump; Enter or Space selects a leaf and toggles a parent; typing a letter moves to the next item starting with it.

**Large trees** load children when opened, with a `c-spinner` row after 300 ms. Selected: `accent-soft`, 600 weight.
