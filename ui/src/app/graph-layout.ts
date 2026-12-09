/**
 * A layered layout for a small graph: one column per layer (the depth from the item the graph is about), and in each
 * column an order that keeps linked nodes close (barycentre ordering). No randomness: the same input gives the same
 * picture.
 */

export interface LayoutNode {
  key: string;
  /** The column: 0 for the item the graph is about, then 1, 2... */
  layer: number;
}

export interface LayoutEdge {
  from: string;
  to: string;
}

export interface PlacedNode {
  key: string;
  layer: number;
  /** Position in its column, from the top. */
  order: number;
  /** Top left corner. */
  x: number;
  y: number;
}

export interface Layout {
  nodes: Map<string, PlacedNode>;
  width: number;
  height: number;
}

export const NODE_WIDTH = 190;
export const NODE_HEIGHT = 28;
export const GAP_X = 70;
export const GAP_Y = 12;
export const PADDING = 8;

/**
 * Place the nodes. Columns are the distinct layers, left to right. Inside a column, nodes start in their input order,
 * then each sweep (down the columns, then back up) sorts a column by the mean position of its neighbours in the column
 * before it; a node without such neighbours keeps its place. Ties keep the previous order, so the result only depends
 * on the input. Each column is centred on the tallest one.
 */
export function layoutGraph(nodes: LayoutNode[], edges: LayoutEdge[], sweeps = 4): Layout {
  const layerOf = new Map<string, number>();
  for (const n of nodes) {
    if (!layerOf.has(n.key)) {
      layerOf.set(n.key, n.layer);
    }
  }
  const layers = [...new Set(layerOf.values())].sort((a, b) => a - b);
  const columns: string[][] = layers.map(() => []);
  const columnOf = new Map(layers.map((layer, i) => [layer, i]));
  for (const [key, layer] of layerOf) {
    columns[columnOf.get(layer) as number].push(key);
  }

  const neighbours = new Map<string, string[]>();
  for (const e of edges) {
    if (e.from === e.to || !layerOf.has(e.from) || !layerOf.has(e.to)) {
      continue;
    }
    neighbours.set(e.from, [...(neighbours.get(e.from) ?? []), e.to]);
    neighbours.set(e.to, [...(neighbours.get(e.to) ?? []), e.from]);
  }

  const tallest = Math.max(0, ...columns.map((c) => c.length));
  // The centred position of every node in its column.
  const position = new Map<string, number>();
  const place = (column: string[]) => {
    const offset = (tallest - column.length) / 2;
    column.forEach((key, i) => position.set(key, i + offset));
  };
  columns.forEach(place);

  const reorder = (index: number, from: number) => {
    const column = columns[index];
    const side = new Set(columns[from]);
    const keyed = column.map((key, i) => {
      const near = (neighbours.get(key) ?? []).filter((k) => side.has(k));
      const centre = near.length ? near.reduce((sum, k) => sum + (position.get(k) as number), 0) / near.length : (position.get(key) as number);
      return { key, centre, i };
    });
    keyed.sort((a, b) => a.centre - b.centre || a.i - b.i);
    columns[index] = keyed.map((k) => k.key);
    place(columns[index]);
  };
  for (let s = 0; s < sweeps; s++) {
    for (let i = 1; i < columns.length; i++) {
      reorder(i, i - 1);
    }
    for (let i = columns.length - 2; i >= 0; i--) {
      reorder(i, i + 1);
    }
  }

  const placed = new Map<string, PlacedNode>();
  columns.forEach((column, c) => {
    column.forEach((key, order) => {
      placed.set(key, {
        key,
        layer: layers[c],
        order,
        x: PADDING + c * (NODE_WIDTH + GAP_X),
        y: PADDING + (position.get(key) as number) * (NODE_HEIGHT + GAP_Y),
      });
    });
  });
  const width = columns.length ? 2 * PADDING + columns.length * NODE_WIDTH + (columns.length - 1) * GAP_X : 2 * PADDING;
  const height = tallest ? 2 * PADDING + tallest * NODE_HEIGHT + (tallest - 1) * GAP_Y : 2 * PADDING;
  return { nodes: placed, width, height };
}

/** The path of an edge between two placed nodes: a curve from the right side of the left node to the left side of
 * the right one; between two nodes of one column, a loop on their right side. */
export function edgePath(a: PlacedNode, b: PlacedNode): string {
  const ay = a.y + NODE_HEIGHT / 2;
  const by = b.y + NODE_HEIGHT / 2;
  if (a.layer === b.layer) {
    const x = a.x + NODE_WIDTH;
    const bend = x + GAP_X / 2;
    return `M ${x} ${ay} C ${bend} ${ay}, ${bend} ${by}, ${x} ${by}`;
  }
  const [left, right, ly, ry] = a.x < b.x ? [a, b, ay, by] : [b, a, by, ay];
  const x1 = left.x + NODE_WIDTH;
  const x2 = right.x;
  const mid = (x1 + x2) / 2;
  return `M ${x1} ${ly} C ${mid} ${ly}, ${mid} ${ry}, ${x2} ${ry}`;
}
