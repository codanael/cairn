import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { CiClass, DeletedCiPage } from './api';
import { ApiError, ApiService } from './api.service';
import { classOptions, errorText, words } from './format';

const PAGE_SIZE = 50;

/**
 * The deleted items the user may read (`/deleted`), the latest deleted first, with who deleted them and why (ADR 0026).
 * Each one opens its page, where those who may delete items of its class can restore it.
 */
@Component({
  selector: 'app-deleted-items',
  imports: [DatePipe, RouterLink],
  template: `
    <p><a routerLink="/">← All configuration items</a></p>
    <h1>Deleted items</h1>
    <div class="filters" role="search">
      <label>
        Name
        <input type="search" #search [value]="q()" (input)="onSearch(search.value)" placeholder="Part of a name" />
      </label>
      <div class="field">
        <label for="deleted-class">Class</label>
        <select id="deleted-class" #choice (change)="onClass(choice.value)">
          <option value="" [selected]="!cls()">All classes</option>
          @for (c of options(); track c.code) {
            <option [value]="c.code" [selected]="c.code === cls()" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
          }
        </select>
      </div>
    </div>

    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      <p class="count" aria-live="polite">
        @if (p.total === 0) {
          No deleted items match.
        } @else {
          Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
        }
      </p>
      @if (p.items.length > 0) {
        <table id="deleted-items">
          <caption class="visually-hidden">Deleted items, the latest deleted first</caption>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Class</th>
              <th scope="col">Organization</th>
              <th scope="col">Deleted</th>
              <th scope="col">By</th>
              <th scope="col">Reason</th>
            </tr>
          </thead>
          <tbody>
            @for (ci of p.items; track ci.id) {
              <tr>
                <th scope="row">
                  <a [routerLink]="['/cis', ci.id]">{{ ci.name }}</a>
                </th>
                <td>{{ label(ci.class) }}</td>
                <td>{{ ci.organization_name ?? '—' }}</td>
                <td>{{ ci.deleted_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ ci.deleted_by ?? '—' }}</td>
                <td>{{ ci.reason ?? '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
      }
      <nav class="paging" aria-label="Pages">
        @if (p.offset > 0) {
          <a [routerLink]="[]" [queryParams]="{ offset: previous(p) }" queryParamsHandling="merge" rel="prev">Previous</a>
        } @else {
          <span class="disabled">Previous</span>
        }
        @if (p.offset + p.items.length < p.total) {
          <a [routerLink]="[]" [queryParams]="{ offset: p.offset + p.limit }" queryParamsHandling="merge" rel="next">Next</a>
        } @else {
          <span class="disabled">Next</span>
        }
      </nav>
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class DeletedItems {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);

  protected readonly q = signal('');
  protected readonly cls = signal('');
  protected readonly page = signal<DeletedCiPage | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly options = signal<{ code: string; label: string; depth: number }[]>([]);
  private labels = new Map<string, string>();
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    this.api.classes().then(
      (classes: CiClass[]) => {
        this.labels = new Map(classes.map((c) => [c.code, c.label]));
        this.options.set(classOptions(classes));
      },
      () => undefined,
    );
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      this.q.set(params.get('q') ?? '');
      this.cls.set(params.get('class') ?? '');
      const offset = Number(params.get('offset') ?? 0);
      void this.load(Number.isInteger(offset) && offset > 0 ? offset : 0);
    });
  }

  protected label(code: string): string {
    return this.labels.get(code) ?? words(code);
  }

  protected previous(p: DeletedCiPage): number {
    return Math.max(0, p.offset - p.limit);
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.go({ q: value.trim() || null, offset: null }), 250);
  }

  protected onClass(value: string): void {
    void this.go({ class: value || null, offset: null });
  }

  private go(params: Record<string, string | null>): Promise<boolean> {
    return this.router.navigate([], { relativeTo: this.route, queryParams: params, queryParamsHandling: 'merge' });
  }

  private async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const page = await this.api.deletedCis({ q: this.q() || undefined, class: this.cls() || undefined, limit: PAGE_SIZE, offset });
      if (ticket === this.latest) {
        this.page.set(page);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        const status = e instanceof ApiError ? e.status : null;
        this.page.set(null);
        this.error.set(status === 422 ? 'This class is not known. Choose another one.' : errorText(status, 'The list of deleted items'));
      }
    }
  }
}
