/** What a tree view needs of a node: the API gives the nodes depth first, each with its depth and children count. */
export interface TreeNode {
  id: string;
  parent_id: string | null;
  depth: number;
  children: number;
}

/** One node of a tree view, with what the view needs. */
export interface TreeRow<N extends TreeNode = TreeNode> {
  node: N;
  /** 1 for a root (aria-level). */
  level: number;
  hasChildren: boolean;
  expanded: boolean;
  /** Position among its siblings, from 1, and their number (aria-posinset, aria-setsize). */
  position: number;
  siblings: number;
}

/**
 * The rows to show: the API gives the tree depth first, so a node is visible when every ancestor is expanded.
 * `expanded` holds the ids of the expanded nodes.
 */
export function visibleRows<N extends TreeNode>(nodes: N[], expanded: ReadonlySet<string>): TreeRow<N>[] {
  const siblings = new Map<string | null, number>();
  for (const n of nodes) {
    siblings.set(n.parent_id, (siblings.get(n.parent_id) ?? 0) + 1);
  }
  const seen = new Map<string | null, number>();
  const shown = new Set<string>();
  const rows: TreeRow<N>[] = [];
  for (const n of nodes) {
    const position = (seen.get(n.parent_id) ?? 0) + 1;
    seen.set(n.parent_id, position);
    const visible = n.parent_id === null || (shown.has(n.parent_id) && expanded.has(n.parent_id));
    if (!visible) {
      continue;
    }
    shown.add(n.id);
    rows.push({
      node: n,
      level: n.depth + 1,
      hasChildren: n.children > 0,
      expanded: n.children > 0 && expanded.has(n.id),
      position,
      siblings: siblings.get(n.parent_id) ?? 1,
    });
  }
  return rows;
}

/** The nodes to expand at first: the roots, so the first two levels are visible. */
export function initiallyExpanded(nodes: TreeNode[]): Set<string> {
  return new Set(nodes.filter((n) => n.parent_id === null && n.children > 0).map((n) => n.id));
}

/** What a key does in a tree view (WAI-ARIA tree pattern). */
export type TreeKeyAction = { focus: string } | { expand: string; open: boolean } | { activate: string } | null;

/**
 * The action of `key` on `row` among the visible `rows`: arrows move and open or close a branch, Home and End go to
 * the first and last row, Enter opens the node. Null when the key does nothing in a tree.
 */
export function treeKey(key: string, rows: TreeRow[], row: TreeRow): TreeKeyAction {
  const at = rows.findIndex((r) => r.node.id === row.node.id);
  if (at < 0) {
    return null;
  }
  switch (key) {
    case 'ArrowDown':
      return { focus: rows[Math.min(at + 1, rows.length - 1)].node.id };
    case 'ArrowUp':
      return { focus: rows[Math.max(at - 1, 0)].node.id };
    case 'Home':
      return { focus: rows[0].node.id };
    case 'End':
      return { focus: rows[rows.length - 1].node.id };
    case 'ArrowRight':
      if (row.hasChildren && !row.expanded) {
        return { expand: row.node.id, open: true };
      }
      return row.expanded && rows[at + 1] ? { focus: rows[at + 1].node.id } : null;
    case 'ArrowLeft':
      if (row.expanded) {
        return { expand: row.node.id, open: false };
      }
      return row.node.parent_id ? { focus: row.node.parent_id } : null;
    case 'Enter':
      return { activate: row.node.id };
    default:
      return null;
  }
}
