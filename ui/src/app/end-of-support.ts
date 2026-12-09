import { Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { EndOfSupportReport } from './api';
import { ApiError } from './api.service';
import { CatalogApi } from './catalog-api';
import { criticalityText, eolText, errorText, modelText } from './format';

const PAGE_SIZE = 200;

/** The windows the report offers, in days. */
const WINDOWS = [30, 90, 180, 365];

/**
 * The items whose product model or operating system is past its end of support, or reaches it soon
 * (`/end-of-support`): the earliest first. Only the items the user may read are listed.
 */
@Component({
  selector: 'app-end-of-support',
  imports: [RouterLink],
  template: `
    <p><a routerLink="/product-models">← Product models</a></p>
    <h1>Items past or near the end of support</h1>
    <p class="muted">Items in use whose product model or operating system has no support any more, or loses it soon. Retired and disposed items are not listed.</p>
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
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (report(); as r) {
      <p class="count" aria-live="polite">
        @if (r.total === 0) {
          No item is past or near the end of support.
        } @else {
          Showing {{ r.offset + 1 }}–{{ r.offset + r.items.length }} of {{ r.total }}
        }
      </p>
      @if (r.items.length > 0) {
        <table>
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
                <th scope="row"><a [routerLink]="['/cis', i.ci.id]">{{ i.ci.name }}</a></th>
                <td [class.eol-ended]="i.eol_status === 'ended'">{{ eolText(i.eol_status, i.end_of_support) }}</td>
                <td>{{ i.product_model ? modelText(i.product_model) : '—' }}</td>
                <td>{{ i.os_model ? modelText(i.os_model) : '—' }}</td>
                <td>{{ criticalityText(i.criticality) }}</td>
                <td>{{ i.organization_name ?? '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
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
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class EndOfSupport {
  private readonly catalog = inject(CatalogApi);

  protected readonly windows = WINDOWS;
  protected readonly within = signal(180);
  protected readonly report = signal<EndOfSupportReport | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly eolText = eolText;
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
