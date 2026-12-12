import { DatePipe } from '@angular/common';
import { Component, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { CiClass, DeletedCiPage } from './api';
import { ApiError, ApiService } from './api.service';
import { classOptions, errorText, words } from './format';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Pagination } from './ui/pagination';
import { OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const PAGE_SIZE = 50;

/**
 * The deleted items the user may read (`/deleted`), the latest deleted first, with who deleted them and why (ADR 0027).
 * Each one opens its page, where those who may delete items of its class can restore it.
 */
@Component({
  selector: 'app-deleted-items',
  imports: [DatePipe, RouterLink, Loading, Message, OrgTag, PageHeader, Pagination, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <p class="c-back"><a routerLink="/">← All configuration items</a></p>
    <header appPageHeader heading="Deleted items"></header>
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
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (page(); as p) {
      <div appTableToolbar [density]="p.items.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (p.total === 0) {
            No deleted items match.
          } @else {
            Showing {{ p.offset + 1 }}–{{ p.offset + p.items.length }} of {{ p.total }}
          }
        </p>
      </div>
      @if (p.items.length > 0) {
        <div appTableScroll label="Deleted items" [top]="p.offset">
        <table appTable id="deleted-items">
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
                  <a class="c-truncate c-table__primary" [routerLink]="['/cis', ci.id]">{{ ci.name }}</a>
                </th>
                <td>{{ label(ci.class) }}</td>
                <td>
                  @if (ci.organization_name; as org) {
                    <span [appOrg]="org"></span>
                  } @else {
                    —
                  }
                </td>
                <td>{{ ci.deleted_at | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ ci.deleted_by ?? '—' }}</td>
                <td class="is-wrap">{{ ci.reason ?? '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
        </div>
      }
      @if (p.total > 0) {
        <nav appPagination class="paging" [offset]="p.offset" [limit]="p.limit" [shown]="p.items.length" [total]="p.total"></nav>
      }
    } @else {
      <p appLoading>Loading…</p>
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
