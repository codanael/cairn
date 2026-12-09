import { LocationStrategy } from '@angular/common';
import { Component, ElementRef, computed, effect, inject, input, signal, untracked, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { Graph, GraphNode } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText, words } from './format';
import { Layout, NODE_HEIGHT, NODE_WIDTH, PlacedNode, edgePath, layoutGraph } from './graph-layout';

export type GraphDirection = 'impact' | 'dependencies';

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
 * Add the nodes and edges of an answer about `base` to a drawing. A node already drawn keeps its column. The keys of
 * hidden items only hold within one answer, so those of an added answer get the key of `base` in front.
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
    const edge = { from: keyOf(e.from, hiddenKeys.has(e.from)), to: keyOf(e.to, hiddenKeys.has(e.to)), rel_type: e.rel_type };
    const id = `${edge.from} ${edge.to} ${edge.rel_type}`;
    if (!seen.has(id)) {
      seen.add(id);
      added.push(edge);
    }
  }
  return { nodes: next, edges: added };
}

/** A name cut to fit in a node. */
export function shortName(name: string, max = 24): string {
  return name.length <= max ? name : `${name.slice(0, max - 1)}…`;
}

/**
 * The impact or the dependencies of an item, drawn as a graph: the item on the left, then one column per step. Drag
 * to move, Ctrl and the wheel or the buttons to zoom. A click on an item opens it; "+" shows more around it. Items of
 * other organizations are grey boxes without a name, and cannot be opened.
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
        <p class="muted">{{ direction() === 'impact' ? 'No other item is impacted.' : 'This item depends on no other item.' }}</p>
      } @else {
        <div class="graph-controls actions">
          <button type="button" (click)="zoom(1.25)">Zoom in</button>
          <button type="button" (click)="zoom(0.8)">Zoom out</button>
          <button type="button" (click)="reset()">Fit</button>
          @if (truncated()) {
            <span class="muted">The nearest {{ nodes().size - 1 }} of {{ total() }} items are drawn. Use + on an item to see more around it.</span>
          }
        </div>
        <svg
          #canvas
          class="graph-canvas"
          role="group"
          [attr.aria-label]="label()"
          [attr.viewBox]="'0 0 ' + layout().width + ' ' + layout().height"
          preserveAspectRatio="xMidYMin meet"
          (pointerdown)="startDrag($event)"
          (pointermove)="drag($event)"
          (pointerup)="endDrag($event)"
          (pointercancel)="endDrag($event)"
          (wheel)="wheel($event)"
        >
          <g class="viewport" [attr.transform]="transform()">
            @for (e of drawnEdges(); track e.id) {
              <path class="edge" [attr.d]="e.d"><title>{{ e.title }}</title></path>
            }
            @for (n of drawnNodes(); track n.key) {
              <g class="node" [class.root]="n.root" [class.hidden]="n.hidden" [attr.transform]="'translate(' + n.x + ',' + n.y + ')'">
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
  protected readonly scale = signal(1);
  protected readonly tx = signal(0);
  protected readonly ty = signal(0);
  private dragging: { x: number; y: number; tx: number; ty: number; id: number } | null = null;
  private latest = 0;

  protected readonly label = computed(() =>
    this.direction() === 'impact' ? `Impact of ${this.rootName()}, as a graph` : `What ${this.rootName()} depends on, as a graph`,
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
        title: `${name(e.to)} depends on ${name(e.from)} (${words(e.rel_type).toLowerCase()})`,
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
      const answer = await this.api.graph(id, direction, FIRST_DEPTH, FIRST_MAX);
      if (ticket !== this.latest) {
        return;
      }
      const merged = mergeGraph(new Map(), [], answer, direction, null);
      this.nodes.set(merged.nodes);
      this.edges.set(merged.edges);
      this.truncated.set(answer.truncated);
      this.total.set(answer.total);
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
      const answer = await this.api.graph(node.id, this.direction(), MORE_DEPTH, MORE_MAX);
      if (ticket !== this.latest) {
        return;
      }
      const merged = mergeGraph(this.nodes(), this.edges(), answer, this.direction(), node);
      this.nodes.set(merged.nodes);
      this.edges.set(merged.edges);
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
