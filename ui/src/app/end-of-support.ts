import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { EndOfSupportReport } from './api';
import { ApiError } from './api.service';
import { CatalogApi } from './catalog-api';
import { criticalityText, errorText, modelText } from './format';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Eos, OrgTag } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';

const PAGE_SIZE = 200;

/** The windows the report offers, in days. */
const WINDOWS = [30, 90, 180, 365];

/**
 * The items whose product model or operating system is past its end of support, or reaches it soon
 * (`/end-of-support`): the earliest first. Only the items the user may read are listed.
 */
@Component({
  selector: 'app-end-of-support',
  imports: [RouterLink, Eos, Loading, Message, OrgTag, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <p class="c-back"><a routerLink="/product-models">← Product models</a></p>
    <header appPageHeader heading="Items past or near the end of support">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Items in use whose product model or operating system has no support any more, or loses it soon. Retired and disposed items are not listed.</span>
      </ng-container>
    </header>
    <div class="filters">
      <label>
        Support ends within
        <select #wd (change)="setWindow(wd.value)">
          @for (w of windows; track w) {
            <option [value]="w" [selected]="w === within()">{{ w }} days</option>
          }
        </select>
      </label>
    </div>
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (report(); as r) {
      <div appTableToolbar [density]="r.items.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (r.total === 0) {
            No item is past or near the end of support.
          } @else {
            Showing {{ r.offset + 1 }}–{{ r.offset + r.items.length }} of {{ r.total }}
          }
        </p>
      </div>
      @if (r.items.length > 0) {
        <div appTableScroll label="Items past or near the end of support" [top]="r.offset">
        <table appTable>
          <caption class="visually-hidden">Items past or near the end of support</caption>
          <thead>
            <tr>
              <th scope="col">Item</th>
              <th scope="col">End of support</th>
              <th scope="col">Product model</th>
              <th scope="col">Operating system</th>
              <th scope="col">Criticality</th>
              <th scope="col">Organization</th>
            </tr>
          </thead>
          <tbody>
            @for (i of r.items; track i.ci.id) {
              <tr>
                <th scope="row"><a class="c-truncate c-table__primary" [routerLink]="['/cis', i.ci.id]">{{ i.ci.name }}</a></th>
                <td [class.eol-ended]="i.eol_status === 'ended'"><span [appEos]="i.eol_status" [date]="i.end_of_support"></span></td>
                <td>{{ i.product_model ? modelText(i.product_model) : '—' }}</td>
                <td>{{ i.os_model ? modelText(i.os_model) : '—' }}</td>
                <td>{{ criticalityText(i.criticality) }}</td>
                <td>
                  @if (i.organization_name; as org) {
                    <span [appOrg]="org"></span>
                  } @else {
                    —
                  }
                </td>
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
        @if (r.offset + r.items.length < r.total) {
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
export class EndOfSupport {
  private readonly catalog = inject(CatalogApi);

  protected readonly windows = WINDOWS;
  protected readonly within = signal(180);
  protected readonly report = signal<EndOfSupportReport | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly modelText = modelText;
  protected readonly criticalityText = criticalityText;
  private latest = 0;

  constructor() {
    void this.load(0);
  }

  protected setWindow(value: string): void {
    this.within.set(Number(value));
    void this.load(0);
  }

  protected async load(offset: number): Promise<void> {
    const ticket = ++this.latest;
    try {
      const report = await this.catalog.endOfSupport(this.within(), PAGE_SIZE, Math.max(0, offset));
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
