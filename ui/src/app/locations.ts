import { Component, computed, inject, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { LocationNode } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText, words } from './format';
import { TreeRow, initiallyExpanded, treeKey, visibleRows } from './tree';

/**
 * The places (sites, buildings, floors, rooms, datacenters) as a tree, each under the place it is located in
 * (WAI-ARIA tree view): arrow keys move and open or close a branch, Home and End go to the first and last place shown,
 * Enter opens the place. One place is in the tab order.
 */
@Component({
  selector: 'app-locations',
  imports: [RouterLink],
  template: `
    <h1>Locations</h1>
    <p class="muted">Each place is shown under the place it is located in. To add a place, create an item of the class Site, Building, Floor or Room, and link it with "is located in".</p>

    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (nodes(); as all) {
      @if (all.length === 0) {
        <p class="muted">No locations are recorded.</p>
      } @else {
        <div class="actions">
          <button type="button" (click)="expandAll()">Expand all</button>
          <button type="button" (click)="collapseAll()">Collapse all</button>
        </div>
        <ul class="tree" role="tree" aria-label="Locations">
          @for (r of rows(); track r.node.id) {
            <li
              role="treeitem"
              [id]="'loc-' + r.node.id"
              [attr.aria-level]="r.level"
              [attr.aria-setsize]="r.siblings"
              [attr.aria-posinset]="r.position"
              [attr.aria-expanded]="r.hasChildren ? r.expanded : null"
              [attr.aria-selected]="r.node.id === current()"
              [attr.tabindex]="r.node.id === current() ? 0 : -1"
              (keydown)="onKey($event, r)"
              [style.padding-left.rem]="(r.level - 1) * 1.5"
              (focus)="focused.set(r.node.id)"
            >
              @if (r.hasChildren) {
                <span class="twisty" aria-hidden="true" (click)="toggle(r)">{{ r.expanded ? '▾' : '▸' }}</span>
              } @else {
                <span class="twisty" aria-hidden="true"></span>
              }
              <a [routerLink]="['/cis', r.node.id]" tabindex="-1">{{ r.node.name }}</a>
              <span class="muted"> · {{ details(r.node) }}</span>
            </li>
          }
        </ul>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class Locations {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);

  protected readonly nodes = signal<LocationNode[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly labels = signal(new Map<string, string>());
  protected readonly expanded = signal<Set<string>>(new Set());
  protected readonly focused = signal<string | null>(null);
  protected readonly rows = computed(() => visibleRows(this.nodes() ?? [], this.expanded()));
  /** The place in the tab order: the last focused one if it is shown, else the first. */
  protected readonly current = computed(() => {
    const rows = this.rows();
    const id = this.focused();
    return rows.some((r) => r.node.id === id) ? id : (rows[0]?.node.id ?? null);
  });

  constructor() {
    void this.load();
    this.api.classes().then(
      (classes) => this.labels.set(new Map(classes.map((c) => [c.code, c.label]))),
      () => undefined, // the class codes are shown instead
    );
  }

  /** "Room · 3 items", and the lifecycle when the place is not active. */
  protected details(n: LocationNode): string {
    const parts = [this.labels().get(n.class) ?? words(n.class)];
    if (n.lifecycle !== 'active') {
      parts.push(words(n.lifecycle));
    }
    if (n.items > 0) {
      parts.push(`${n.items} ${n.items === 1 ? 'item' : 'items'}`);
    }
    return parts.join(' · ');
  }

  protected toggle(r: TreeRow): void {
    this.setExpanded(r.node.id, !r.expanded);
    this.focus(r.node.id);
  }

  protected expandAll(): void {
    this.expanded.set(new Set((this.nodes() ?? []).filter((n) => n.children > 0).map((n) => n.id)));
  }

  protected collapseAll(): void {
    this.expanded.set(new Set());
  }

  protected onKey(event: KeyboardEvent, row: TreeRow): void {
    const action = treeKey(event.key, this.rows(), row);
    if (!action) {
      return;
    }
    event.preventDefault();
    if ('focus' in action) {
      this.focus(action.focus);
    } else if ('expand' in action) {
      this.setExpanded(action.expand, action.open);
    } else {
      void this.router.navigate(['/cis', action.activate]);
    }
  }

  private setExpanded(id: string, open: boolean): void {
    this.expanded.update((set) => {
      const next = new Set(set);
      if (open) {
        next.add(id);
      } else {
        next.delete(id);
      }
      return next;
    });
  }

  private focus(id: string): void {
    this.focused.set(id);
    setTimeout(() => document.getElementById(`loc-${id}`)?.focus());
  }

  private async load(): Promise<void> {
    try {
      const nodes = await this.api.locationTree();
      this.nodes.set(nodes);
      this.expanded.set(initiallyExpanded(nodes));
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The locations'));
    }
  }
}
