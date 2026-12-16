import { Component, computed, inject, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { OrganizationNode } from './api';
import { ApiError, ApiService } from './api.service';
import { Auth } from './auth';
import { errorText } from './format';
import { TreeRow, initiallyExpanded, mayChangeParties, visibleRows } from './party';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Tree, TreeToggle } from './ui/tree';
import { focusWhenDrawn } from './ui/later';

/**
 * The organizations as a tree (WAI-ARIA tree view): arrow keys move and open or close a branch, Home and End go to
 * the first and last organization shown, Enter opens the organization. One organization is in the tab order.
 */
@Component({
  selector: 'app-organizations',
  imports: [RouterLink, Loading, Message, PageHeader, Tree, TreeToggle],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Organizations">
      <ng-container ngProjectAs="[pageActions]">
        @if (canWrite()) {
          <a class="c-btn c-btn--primary" routerLink="/organizations/new">New organization</a>
        }
      </ng-container>
    </header>
    <div class="filters">
      <label class="check">
        <input type="checkbox" #inactive [checked]="showInactive()" (change)="setInactive(inactive.checked)" />
        Show inactive organizations
      </label>
    </div>

    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (nodes(); as all) {
      @if (all.length === 0) {
        <p class="c-empty__text">No organizations are recorded.</p>
      } @else {
        <div class="c-tree__tools">
          <button type="button" (click)="expandAll()">Expand all</button>
          <button type="button" (click)="collapseAll()">Collapse all</button>
        </div>
        <ul appTree role="tree" aria-label="Organizations">
          @for (r of rows(); track r.node.id) {
            <li
              role="treeitem"
              [id]="'org-' + r.node.id"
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
                <a [routerLink]="['/organizations', r.node.id]" tabindex="-1">{{ r.node.name }}</a>
                @if (!r.node.active) {
                  <span class="c-tree__meta"> (inactive)</span>
                }
                <span class="c-tree__meta"> · {{ counts(r.node) }}</span>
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
export class Organizations {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly auth = inject(Auth);
  protected readonly canWrite = computed(() => mayChangeParties(this.auth));

  protected readonly nodes = signal<OrganizationNode[] | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly showInactive = signal(false);
  protected readonly expanded = signal<Set<string>>(new Set());
  protected readonly focused = signal<string | null>(null);
  protected readonly rows = computed(() => visibleRows(this.nodes() ?? [], this.expanded()));
  /** The organization in the tab order: the last focused one if it is shown, else the first. */
  protected readonly current = computed(() => {
    const rows = this.rows();
    const id = this.focused();
    return rows.some((r) => r.node.id === id) ? id : (rows[0]?.node.id ?? null);
  });
  private latest = 0;

  constructor() {
    void this.load(true);
  }

  protected counts(n: OrganizationNode): string {
    const part = (count: number, one: string, many: string) => `${count} ${count === 1 ? one : many}`;
    return `${part(n.teams, 'team', 'teams')}, ${part(n.people, 'person', 'people')}`;
  }

  protected setInactive(value: boolean): void {
    this.showInactive.set(value);
    void this.load(false);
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
    const rows = this.rows();
    const at = rows.findIndex((r) => r.node.id === row.node.id);
    if (at < 0) {
      return;
    }
    let target: string | null = null;
    switch (event.key) {
      case 'ArrowDown':
        target = rows[Math.min(at + 1, rows.length - 1)].node.id;
        break;
      case 'ArrowUp':
        target = rows[Math.max(at - 1, 0)].node.id;
        break;
      case 'Home':
        target = rows[0].node.id;
        break;
      case 'End':
        target = rows[rows.length - 1].node.id;
        break;
      case 'ArrowRight':
        if (row.hasChildren && !row.expanded) {
          this.setExpanded(row.node.id, true);
        } else if (row.expanded) {
          target = rows[at + 1]?.node.id ?? null;
        }
        break;
      case 'ArrowLeft':
        if (row.expanded) {
          this.setExpanded(row.node.id, false);
        } else {
          target = row.node.parent_id;
        }
        break;
      case 'Enter':
        void this.router.navigate(['/organizations', row.node.id]);
        break;
      default:
        return;
    }
    event.preventDefault();
    if (target) {
      this.focus(target);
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
    focusWhenDrawn(`org-${id}`);
  }

  private async load(first: boolean): Promise<void> {
    const ticket = ++this.latest;
    try {
      const nodes = await this.api.organizationTree(this.showInactive());
      if (ticket === this.latest) {
        this.nodes.set(nodes);
        this.error.set(null);
        if (first) {
          this.expanded.set(initiallyExpanded(nodes));
        }
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The organizations'));
      }
    }
  }
}
