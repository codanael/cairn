import { LocationStrategy } from '@angular/common';
import { Component, ElementRef, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { Graph, GraphNode } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText, show, words } from './format';
import { Layout, NODE_HEIGHT, NODE_WIDTH, PlacedNode, edgePath, layoutGraph } from './graph-layout';

export type GraphDirection = 'impact' | 'dependencies';

/** Reads the graph around an item: by default the impact or the dependencies (`GET /cis/{id}/graph`). */
export type GraphFetch = (id: string, depth: number, maxNodes: number) => Promise<Graph>;

/** A node of the drawing: a node of the answer, in the column of its depth. */
export interface DrawnNode {
  key: string;
  id: string | null;
  name: string | null;
  class: string | null;
  hidden: boolean;
  layer: number;
}

export interface DrawnEdge {
  from: string;
  to: string;
  rel_type: string;
  /** The attributes of the relationship (ADR 0025), when it has some. */
  attrs?: Record<string, unknown>;
}

/** How far the first drawing goes, and how many items it may have. */
export const FIRST_DEPTH = 3;
export const FIRST_MAX = 150;
/** What "Show more" around one item adds. */
export const MORE_DEPTH = 2;
export const MORE_MAX = 60;

/** The depth of a node of an answer on the side drawn. */
function depthOf(n: GraphNode, direction: GraphDirection): number {
  return (direction === 'impact' ? n.impact_depth : n.dependency_depth) ?? 0;
}

/**
 * Add the nodes and edges of an answer about `base` to a drawing. A node already drawn keeps its column. The key of a
 * hidden item is only valid within its answer, so those of an added answer get the key of `base` in front.
 */
export function mergeGraph(
  nodes: Map<string, DrawnNode>,
  edges: DrawnEdge[],
  answer: Graph,
  direction: GraphDirection,
  base: DrawnNode | null,
): { nodes: Map<string, DrawnNode>; edges: DrawnEdge[] } {
  const next = new Map(nodes);
  const keyOf = (key: string, hidden: boolean) => (base && hidden ? `${base.key}/${key}` : key);
  const hiddenKeys = new Set(answer.nodes.filter((n) => n.hidden).map((n) => n.key));
  for (const n of answer.nodes) {
    const key = keyOf(n.key, n.hidden);
    if (!next.has(key)) {
      next.set(key, {
        key,
        id: n.id ?? null,
        name: n.name ?? null,
        class: n.class ?? null,
        hidden: n.hidden,
        layer: (base?.layer ?? 0) + depthOf(n, direction),
      });
    }
  }
  const seen = new Set(edges.map((e) => `${e.from} ${e.to} ${e.rel_type}`));
  const added = [...edges];
  for (const e of answer.edges) {
    const edge: DrawnEdge = { from: keyOf(e.from, hiddenKeys.has(e.from)), to: keyOf(e.to, hiddenKeys.has(e.to)), rel_type: e.rel_type, ...(e.attrs ? { attrs: e.attrs } : {}) };
    const id = `${edge.from} ${edge.to} ${edge.rel_type}`;
    if (!seen.has(id)) {
      seen.add(id);
      added.push(edge);
    }
  }
  return { nodes: next, edges: added };
}

/** The attributes of the relationship of an edge (ADR 0025), for its tooltip: ` · port: 5432`, or nothing. */
export function edgeAttributes(attrs: Record<string, unknown> | null | undefined): string {
  return Object.entries(attrs ?? {})
    .map(([key, value]) => ` · ${words(key).toLowerCase()}: ${show(value)}`)
    .join('');
}

/** The tooltip of an edge of the API map: "payments-backend provides payments-api v2". */
export function apiEdgeText(e: DrawnEdge, name: (key: string) => string): string {
  switch (e.rel_type) {
    case 'provides':
      return `${name(e.from)} provides ${name(e.to)}`;
    case 'consumes':
      return `${name(e.to)} consumes ${name(e.from)}`;
    case 'contains':
      return `${name(e.from)} contains ${name(e.to)}`;
    default:
      return `${name(e.from)} to ${name(e.to)} (${words(e.rel_type).toLowerCase()})`;
  }
}

/** A name cut to fit in a node. */
export function shortName(name: string, max = 24): string {
  return name.length <= max ? name : `${name.slice(0, max - 1)}…`;
}

let graphCount = 0;

/** How far an arrow key moves the drawing, in drawing units; the margin kept around an item brought into view. */
export const PAN_STEP = 40;
const MARGIN = 8;

/**
 * The impact or the dependencies of an item, drawn as a graph: the item on the left, then one column per step. An
 * arrow goes from an item to the one that depends on it (the way impact flows). Drag or the arrow keys to move, Ctrl
 * and the wheel or the buttons to zoom; an item reached with Tab is moved into view. A click on an item opens it; "+"
 * shows more around it. Items of other organizations are grey boxes without a name, and cannot be opened.
 */
@Component({
  selector: 'app-ci-graph',
  template: `
    <div class="graph">
      @if (error(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (loading()) {
        <p class="message" role="status">Loading…</p>
      } @else if (nodes().size <= 1) {
        <p class="muted">{{ emptyText() }}</p>
      } @else {
        <div class="graph-controls actions">
          <button type="button" (click)="zoom(1.25)">Zoom in</button>
          <button type="button" (click)="zoom(0.8)">Zoom out</button>
          <button type="button" (click)="reset()">Fit</button>
          @if (truncated() && !grown()) {
            <span class="muted">The nearest {{ firstDrawn() }} of {{ total() }} items are drawn. Use + on an item to see more around it.</span>
          }
        </div>
        <svg
          #canvas
          class="graph-canvas"
          role="group"
          tabindex="0"
          [attr.aria-label]="label()"
          aria-description="Arrow keys move the drawing."
          [attr.viewBox]="'0 0 ' + layout().width + ' ' + layout().height"
          preserveAspectRatio="xMidYMin meet"
          (pointerdown)="startDrag($event)"
          (pointermove)="drag($event)"
          (pointerup)="endDrag($event)"
          (pointercancel)="endDrag($event)"
          (wheel)="wheel($event)"
          (keydown)="pan($event)"
          (focusin)="reveal($event)"
        >
          <defs>
            <marker [attr.id]="arrowId" class="arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
              <path d="M 0 0 L 10 5 L 0 10 z" />
            </marker>
          </defs>
          <g class="viewport" [attr.transform]="transform()">
            @for (e of drawnEdges(); track e.id) {
              <path class="edge" [class.optional]="e.optional" [attr.d]="e.d" [attr.marker-end]="arrowRef"><title>{{ e.title }}</title></path>
            }
            @for (n of drawnNodes(); track n.key) {
              <g class="node" [class.root]="n.root" [class.hidden]="n.hidden" [attr.data-key]="n.key" [attr.transform]="'translate(' + n.x + ',' + n.y + ')'">
                @if (n.hidden) {
                  <rect [attr.width]="w" [attr.height]="h" rx="3" />
                  <text x="8" [attr.y]="h / 2 + 4">Other organization</text>
                  <title>An item of another organization</title>
                } @else if (n.root || !n.id) {
                  <rect [attr.width]="w" [attr.height]="h" rx="3" />
                  <text x="8" [attr.y]="h / 2 + 4">{{ n.short }}</text>
                  <title>{{ n.title }}</title>
                } @else {
                  <a [attr.href]="n.href" [attr.aria-label]="n.name" (click)="open($event, n.id)">
                    <rect [attr.width]="w" [attr.height]="h" rx="3" />
                    <text x="8" [attr.y]="h / 2 + 4">{{ n.short }}</text>
                    <title>{{ n.title }}</title>
                  </a>
                  @if (!n.expanded) {
                    <g
                      class="expand"
                      role="button"
                      tabindex="0"
                      [attr.aria-label]="'Show more around ' + n.name"
                      [attr.transform]="'translate(' + (w - 22) + ',4)'"
                      (click)="expand(n.key)"
                      (keydown.enter)="expand(n.key)"
                      (keydown.space)="$event.preventDefault(); expand(n.key)"
                    >
                      <rect width="18" [attr.height]="h - 8" rx="2" />
                      <text x="5" [attr.y]="h / 2 + 1">+</text>
                    </g>
                  }
                }
              </g>
            }
          </g>
        </svg>
        @if (moreError(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
      }
    </div>
  `,
})
export class CiGraph {
  readonly ciId = input.required<string>();
  readonly rootName = input('');
  readonly direction = input.required<GraphDirection>();
  /** The API map (ADR 0051): `reader` reads it, the edges are `provides`, `consumes` and `contains`. */
  readonly apiMap = input(false);
  /** Reads another graph than the impact or the dependencies; its nodes give their column as `impact_depth`. */
  readonly reader = input<GraphFetch | null>(null);

  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly location = inject(LocationStrategy);
  private readonly canvas = viewChild<ElementRef<SVGSVGElement>>('canvas');

  protected readonly w = NODE_WIDTH;
  protected readonly h = NODE_HEIGHT;
  protected readonly loading = signal(true);
  protected readonly error = signal<string | null>(null);
  protected readonly moreError = signal<string | null>(null);
  readonly nodes = signal(new Map<string, DrawnNode>());
  readonly edges = signal<DrawnEdge[]>([]);
  protected readonly expanded = signal(new Set<string>());
  protected readonly truncated = signal(false);
  protected readonly total = signal(0);
  /** The items of the first answer besides the item itself, and whether "+" added more since. */
  protected readonly firstDrawn = signal(0);
  protected readonly grown = signal(false);
  /** One arrowhead per graph: the id is unique in the page. */
  protected readonly arrowId = `graph-arrow-${++graphCount}`;
  protected readonly arrowRef = `url(#${this.arrowId})`;
  protected readonly scale = signal(1);
  protected readonly tx = signal(0);
  protected readonly ty = signal(0);
  private dragging: { x: number; y: number; tx: number; ty: number; id: number } | null = null;
  private latest = 0;

  protected readonly label = computed(() =>
    this.apiMap()
      ? `API map of ${this.rootName()}, as a graph`
      : this.direction() === 'impact'
        ? `Impact of ${this.rootName()}, as a graph`
        : `What ${this.rootName()} depends on, as a graph`,
  );

  protected readonly emptyText = computed(() =>
    this.apiMap()
      ? 'No API is linked to this item.'
      : this.direction() === 'impact'
        ? 'No other item is impacted.'
        : 'This item depends on no other item.',
  );

  readonly layout = computed<Layout>(() =>
    layoutGraph(
      [...this.nodes().values()].map((n) => ({ key: n.key, layer: n.layer })),
      this.edges(),
    ),
  );

  protected readonly transform = computed(() => `translate(${this.tx()},${this.ty()}) scale(${this.scale()})`);

  protected readonly drawnNodes = computed(() => {
    const placed = this.layout().nodes;
    const expanded = this.expanded();
    const root = this.ciId();
    return [...this.nodes().values()].map((n) => {
      const at = placed.get(n.key) as PlacedNode;
      const name = n.name ?? '';
      return {
        ...n,
        x: at.x,
        y: at.y,
        root: n.key === root,
        expanded: expanded.has(n.key),
        short: shortName(name),
        title: n.class ? `${name} · ${words(n.class)}` : name,
        href: n.id ? this.location.prepareExternalUrl(this.router.serializeUrl(this.router.createUrlTree(['/cis', n.id]))) : null,
      };
    });
  });

  protected readonly drawnEdges = computed(() => {
    const placed = this.layout().nodes;
    const nodes = this.nodes();
    const name = (key: string) => {
      const n = nodes.get(key);
      return n?.hidden ? 'an item of another organization' : (n?.name ?? '');
    };
    return this.edges()
      .filter((e) => placed.has(e.from) && placed.has(e.to))
      .map((e) => ({
        id: `${e.from} ${e.to} ${e.rel_type}`,
        d: edgePath(placed.get(e.from) as PlacedNode, placed.get(e.to) as PlacedNode),
        title: this.apiMap()
          ? `${apiEdgeText(e, name)}${edgeAttributes(e.attrs)}`
          : `${name(e.to)} depends on ${name(e.from)} (${words(e.rel_type).toLowerCase()})${edgeAttributes(e.attrs)}`,
        optional: e.attrs?.['criticality'] === 'optional',
      }));
  });

  constructor() {
    effect(() => {
      const id = this.ciId();
      const direction = this.direction();
      untracked(() => void this.load(id, direction));
    });
  }

  private async load(id: string, direction: GraphDirection): Promise<void> {
    const ticket = ++this.latest;
    this.loading.set(true);
    this.error.set(null);
    this.moreError.set(null);
    this.expanded.set(new Set([id]));
    this.reset();
    try {
      const answer = await this.read(id, direction, FIRST_DEPTH, FIRST_MAX);
      if (ticket !== this.latest) {
        return;
      }
      const merged = mergeGraph(new Map(), [], answer, direction, null);
      this.nodes.set(merged.nodes);
      this.edges.set(merged.edges);
      this.truncated.set(answer.truncated);
      this.total.set(answer.total);
      this.firstDrawn.set(merged.nodes.size - 1);
      this.grown.set(false);
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The graph'));
      }
    } finally {
      if (ticket === this.latest) {
        this.loading.set(false);
      }
    }
  }

  private read(id: string, direction: GraphDirection, depth: number, maxNodes: number): Promise<Graph> {
    const reader = this.reader();
    return reader ? reader(id, depth, maxNodes) : this.api.graph(id, direction, depth, maxNodes);
  }

  /** Add what is around one item, on the same side. */
  async expand(key: string): Promise<void> {
    const node = this.nodes().get(key);
    if (!node?.id || this.expanded().has(key)) {
      return;
    }
    const ticket = this.latest;
    this.expanded.update((s) => new Set(s).add(key));
    this.moreError.set(null);
    try {
      const answer = await this.read(node.id, this.direction(), MORE_DEPTH, MORE_MAX);
      if (ticket !== this.latest) {
        return;
      }
      const merged = mergeGraph(this.nodes(), this.edges(), answer, this.direction(), node);
      this.nodes.set(merged.nodes);
      this.edges.set(merged.edges);
      this.grown.set(true);
    } catch (e) {
      if (ticket === this.latest) {
        this.expanded.update((s) => {
          const copy = new Set(s);
          copy.delete(key);
          return copy;
        });
        this.moreError.set(errorText(e instanceof ApiError ? e.status : null, 'The items around it'));
      }
    }
  }

  protected open(event: MouseEvent, id: string): void {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
      return; // let the browser open a new tab or window
    }
    event.preventDefault();
    void this.router.navigate(['/cis', id]);
  }

  protected zoom(factor: number): void {
    const next = Math.min(8, Math.max(0.2, this.scale() * factor));
    // Keep the centre of the drawing where it is.
    const { width, height } = this.layout();
    const cx = width / 2;
    const cy = height / 2;
    const ratio = next / this.scale();
    this.tx.set(cx - (cx - this.tx()) * ratio);
    this.ty.set(cy - (cy - this.ty()) * ratio);
    this.scale.set(next);
  }

  reset(): void {
    this.scale.set(1);
    this.tx.set(0);
    this.ty.set(0);
  }

  /** Drawing units per screen pixel. */
  private unit(): number {
    const svg = this.canvas()?.nativeElement;
    const matrix = svg?.getScreenCTM?.();
    return matrix && matrix.a ? 1 / matrix.a : 1;
  }

  /** The part of the drawing the canvas shows, in drawing units (before the move and zoom). */
  private shown(): { x0: number; y0: number; x1: number; y1: number } {
    const svg = this.canvas()?.nativeElement;
    const matrix = svg?.getScreenCTM?.();
    const box = svg?.getBoundingClientRect();
    if (matrix && matrix.a && matrix.d && box && box.width && box.height) {
      return {
        x0: (box.left - matrix.e) / matrix.a,
        y0: (box.top - matrix.f) / matrix.d,
        x1: (box.right - matrix.e) / matrix.a,
        y1: (box.bottom - matrix.f) / matrix.d,
      };
    }
    const { width, height } = this.layout();
    return { x0: 0, y0: 0, x1: width, y1: height };
  }

  /** Arrow keys move the drawing, as a drag does. */
  protected pan(event: KeyboardEvent): void {
    const moves: Record<string, [number, number]> = {
      ArrowLeft: [PAN_STEP, 0],
      ArrowRight: [-PAN_STEP, 0],
      ArrowUp: [0, PAN_STEP],
      ArrowDown: [0, -PAN_STEP],
    };
    const move = moves[event.key];
    if (!move || event.altKey || event.ctrlKey || event.metaKey) {
      return;
    }
    event.preventDefault();
    this.tx.update((x) => x + move[0]);
    this.ty.update((y) => y + move[1]);
  }

  /** When the focus (Tab) reaches an item outside the part shown, move the drawing so that the item is in view. */
  protected reveal(event: FocusEvent): void {
    const key = (event.target as Element | null)?.closest?.('g.node')?.getAttribute('data-key');
    const at = key ? this.layout().nodes.get(key) : undefined;
    if (!at) {
      return;
    }
    const view = this.shown();
    const s = this.scale();
    const fit = (start: number, size: number, low: number, high: number): number => {
      if (start < low + MARGIN) {
        return low + MARGIN - start;
      }
      if (start + size > high - MARGIN) {
        return Math.max(low + MARGIN - start, high - MARGIN - (start + size));
      }
      return 0;
    };
    this.tx.update((x) => x + fit(x + at.x * s, NODE_WIDTH * s, view.x0, view.x1));
    this.ty.update((y) => y + fit(y + at.y * s, NODE_HEIGHT * s, view.y0, view.y1));
  }

  protected wheel(event: WheelEvent): void {
    if (!event.ctrlKey && !event.metaKey) {
      return; // the wheel alone scrolls the page
    }
    event.preventDefault();
    this.zoom(event.deltaY < 0 ? 1.1 : 1 / 1.1);
  }

  protected startDrag(event: PointerEvent): void {
    const target = event.target as Element | null;
    if (event.button !== 0 || target?.closest('a, .expand')) {
      return;
    }
    this.dragging = { x: event.clientX, y: event.clientY, tx: this.tx(), ty: this.ty(), id: event.pointerId };
    (event.currentTarget as Element).setPointerCapture?.(event.pointerId);
  }

  protected drag(event: PointerEvent): void {
    const d = this.dragging;
    if (!d || d.id !== event.pointerId) {
      return;
    }
    const unit = this.unit();
    this.tx.set(d.tx + (event.clientX - d.x) * unit);
    this.ty.set(d.ty + (event.clientY - d.y) * unit);
  }

  protected endDrag(event: PointerEvent): void {
    if (this.dragging?.id === event.pointerId) {
      this.dragging = null;
    }
  }
}
