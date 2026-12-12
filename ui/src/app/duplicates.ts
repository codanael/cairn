import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { CiClass, DuplicateReason, DuplicatesReport, IdentifierKind } from './api';
import { ApiError, ApiService } from './api.service';
import { errorText } from './format';
import { IdentifierApi } from './identifier-api';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const PAGE_SIZE = 100;

/** Why two items may be the same, in words, e.g. `Same serial number: CZ-123` or `Similar names (85 %)`. */
export function reasonText(reason: DuplicateReason, kinds: ReadonlyMap<string, string>): string {
  switch (reason.reason) {
    case 'identifier': {
      const label = kinds.get(reason.kind ?? '') ?? reason.kind ?? 'identifier';
      return `Same ${label.length > 1 && label[1] === label[1].toUpperCase() ? label : label.toLowerCase()}: ${reason.value ?? ''}`;
    }
    case 'same_name':
      return 'Same name';
    default:
      return `Similar names (${Math.round((reason.similarity ?? 0) * 100)} %)`;
  }
}

/**
 * Pairs of items that may be the same thing (`/duplicates`, ADR 0024): they share an identifier, or they are of the
 * same class and have the same or a very similar name. Only the items the user may read are listed.
 */
@Component({
  selector: 'app-duplicates',
  imports: [RouterLink, Loading, Message, OrgTag, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Possible duplicates">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          Pairs of items that share an identifier, or items of the same class with the same or a very similar name.
          Deleted items are not listed. To stop new duplicates, add a <a routerLink="/uniqueness-rules">uniqueness rule</a>.
        </span>
      </ng-container>
    </header>
    <div class="filters">
      <label>
        Class
        <select #cl (change)="setClass(cl.value)">
          <option value="" [selected]="!cls()">All classes</option>
          @for (c of classes(); track c.code) {
            <option [value]="c.code" [selected]="c.code === cls()">{{ c.label }}</option>
          }
        </select>
      </label>
    </div>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (report(); as r) {
      <div appTableToolbar [density]="r.pairs.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (r.total === 0) {
            No possible duplicates are found.
          } @else {
            Showing {{ r.offset + 1 }}–{{ r.offset + r.pairs.length }} of {{ r.total }} pairs
          }
        </p>
      </div>
      @if (r.pairs.length > 0) {
        <div appTableScroll label="Possible duplicates" [top]="r.offset">
        <table appTable id="duplicates">
          <caption class="visually-hidden">Possible duplicates</caption>
          <thead>
            <tr>
              <th scope="col">Item</th>
              <th scope="col">Possible duplicate</th>
              <th scope="col">Why</th>
              <th scope="col">Class</th>
            </tr>
          </thead>
          <tbody>
            @for (p of r.pairs; track p.a.id + p.b.id) {
              <tr>
                <th scope="row">
                  <a class="c-table__primary" [routerLink]="['/cis', p.a.id]">{{ p.a.name }}</a>
                  @if (p.a.organization_name; as org) {
                    {{ ' ' }}<span [appOrg]="org"></span>
                  }
                </th>
                <td>
                  <a [routerLink]="['/cis', p.b.id]">{{ p.b.name }}</a>
                  @if (p.b.organization_name; as org) {
                    {{ ' ' }}<span [appOrg]="org"></span>
                  }
                </td>
                <td class="is-wrap">{{ reasonsText(p.reasons) }}</td>
                <td>{{ p.a.class === p.b.class ? p.a.class_label : p.a.class_label + ', ' + p.b.class_label }}</td>
              </tr>
            }
          </tbody>
        </table>
        </div>
      }
      <nav class="paging" aria-label="Pages">
        @if (r.offset > 0) {
          <button type="button" class="link" (click)="load(r.offset - r.limit)">Previous</button>
        } @else {
          <span class="disabled">Previous</span>
        }
        @if (r.offset + r.pairs.length < r.total) {
          <button type="button" class="link" (click)="load(r.offset + r.limit)">Next</button>
        } @else {
          <span class="disabled">Next</span>
        }
      </nav>
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class Duplicates {
  /** `?class=` limits the report to a class and its subclasses. */
  readonly class = input<string>();

  private readonly api = inject(ApiService);
  private readonly ident = inject(IdentifierApi);
  private readonly router = inject(Router);

  protected readonly classes = signal<CiClass[]>([]);
  protected readonly kindLabels = signal<ReadonlyMap<string, string>>(new Map());
  protected readonly cls = signal('');
  protected readonly report = signal<DuplicatesReport | null>(null);
  protected readonly error = signal<string | null>(null);
  private latest = 0;

  constructor() {
    // The class comes from the address, so that a filtered report can be shared; changing it reloads.
    effect(() => {
      const cls = this.class() ?? '';
      untracked(() => {
        this.cls.set(cls);
        void this.load(0);
      });
    });
    this.api.classes().then(
      (classes) => this.classes.set(classes),
      () => this.classes.set([]),
    );
    this.api.identifierKinds().then(
      (kinds: IdentifierKind[]) => this.kindLabels.set(new Map(kinds.map((k) => [k.code, k.label]))),
      () => undefined,
    );
  }

  protected reasonsText(reasons: readonly DuplicateReason[]): string {
    return reasons.map((r) => reasonText(r, this.kindLabels())).join('; ');
  }

  protected setClass(code: string): void {
    void this.router.navigate([], { queryParams: { class: code || null }, replaceUrl: true });
  }

  protected async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const report = await this.ident.duplicates(this.cls() || null, PAGE_SIZE, Math.max(0, offset));
      if (ticket === this.latest) {
        this.report.set(report);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.report.set(null);
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The report'));
      }
    }
  }
}
