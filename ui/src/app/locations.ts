import { Component, computed, inject, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { LocationNode } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText, words } from './format';
import { TreeRow, initiallyExpanded, treeKey, visibleRows } from './tree';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Tree, TreeToggle } from './ui/tree';
import { focusWhenDrawn } from './ui/later';

/**
 * The places (sites, buildings, floors, rooms, datacenters) as a tree, each under the place it is located in
 * (WAI-ARIA tree view): arrow keys move and open or close a branch, Home and End go to the first and last place shown,
 * Enter opens the place. One place is in the tab order.
 */
@Component({
  selector: 'app-locations',
  imports: [RouterLink, Loading, Message, PageHeader, Tree, TreeToggle],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Locations">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Each place is shown under the place it is located in. To add a place, create an item of the class Site, Building, Floor or Room, and link it with "is located in".</span>
      </ng-container>
    </header>

    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (nodes(); as all) {
      @if (all.length === 0) {
        <p class="c-empty__text">No locations are recorded.</p>
      } @else {
        <div class="c-tree__tools">
          <button type="button" (click)="expandAll()">Expand all</button>
          <button type="button" (click)="collapseAll()">Collapse all</button>
        </div>
        <ul appTree role="tree" aria-label="Locations">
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
              (focus)="focused.set(r.node.id)"
            >
              <div class="c-tree__row" [style.--level]="r.level - 1">
                <span aria-hidden="true" [appTreeToggle]="r.hasChildren" [open]="r.expanded" (click)="r.hasChildren && toggle(r)"></span>
                <a [routerLink]="['/cis', r.node.id]" tabindex="-1">{{ r.node.name }}</a>
                <span class="c-tree__meta"> · {{ details(r.node) }}</span>
              </div>
            </li>
          }
        </ul>
      }
    } @else {
      <p appLoading>Loading…</p>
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
    focusWhenDrawn(`loc-${id}`);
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
