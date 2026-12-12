import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { CiState } from './api';
import { ApiError, ApiService } from './api.service';
import { atOfInput, localInput } from './at-time';
import { CiStateApi } from './ci-state-api';
import { AttributeRow, RelationshipGroup, attributeRows, errorText, groupRelationships, modelText, words } from './format';
import { DetailLayout } from './ui/detail-layout';
import { Facts } from './ui/facts';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { PrintLine } from './ui/print-line';
import { Section } from './ui/section';
import { SectionNav } from './ui/section-nav';
import { Crit, OrgTag } from './ui/status';

export { atOfInput, localInput };

/** Why the item cannot be shown at that date, in words. */
export function stateErrorText(status: number | null): string {
  if (status === 404) {
    return 'This item did not exist at that date, or you could not see it then.';
  }
  if (status === 422) {
    return 'This date cannot be read. Choose a date and a time.';
  }
  return errorText(status, 'The item at this date');
}

/**
 * The page "Item at a date" (`/cis/:id/at?at=...`, roadmap 6.5, ADR 0057): the item as it was at a time, read only,
 * from its history. `at` is kept as the address gives it (the history gives times to the microsecond); without it,
 * now. Contacts, software, vulnerabilities, impact, the location and "last seen" are not kept by date: the page says
 * so and does not show them.
 */
@Component({
  selector: 'app-ci-at-date',
  imports: [Crit, DatePipe, DetailLayout, Facts, Message, OrgTag, PageHeader, PrintLine, RouterLink, Section, SectionNav],
  host: { class: 'c-page--detail' },
  template: `
    <p class="c-back"><a [routerLink]="['/cis', id()]" id="see-today">← See this item today</a></p>

    @if (failure(); as message) {
      <header appPageHeader heading="Item at a date"></header>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (state(); as s) {
      <p appPrintLine></p>
      <header appPageHeader [heading]="s.ci.name">
        <ng-container ngProjectAs="[pageMeta]">
          <span>{{ words(s.ci.class) }}</span>
          @if (s.ci.organization_name) {
            <span [appOrg]="s.ci.organization_name"></span>
          }
          <span [appCrit]="s.ci.criticality"></span>
        </ng-container>
        <ng-container ngProjectAs="[pageActions]">
          <button type="button" id="print-state" (click)="print()">Print</button>
        </ng-container>
      </header>
      <!-- The banner of a past date: the page is read only, and not today. -->
      <p appMessage id="state-at">
        The item as it was on {{ s.at | date: 'd MMMM y' }} at {{ s.at | date: 'HH:mm:ss' }} ({{ s.at | date: 'ZZZZ' }}).
      </p>
    } @else {
      <header appPageHeader heading="Item at a date"></header>
      <p class="message" role="status">Loading…</p>
    }

    <form class="filters" (submit)="show($event, when.value)" novalidate>
      <div class="field">
        <label for="state-when">Date and time</label>
        <input id="state-when" #when type="datetime-local" step="1" [value]="inputValue()" />
      </div>
      <div class="actions">
        <button type="submit">Show</button>
      </div>
    </form>

    @if (!failure()) {
      @if (state(); as s) {
        @if (s.ci.deleted_at) {
          <p appMessage kind="warning" id="state-deleted">This item was deleted at that date (on {{ s.ci.deleted_at | date: 'yyyy-MM-dd HH:mm' }}).</p>
        }
        <nav appSectionNav [root]="main"></nav>
        <div appDetailLayout>
          <aside class="c-detail__side" aria-label="Key facts">
            <dl appFacts [stack]="true">
              @if (s.ci.organization_id) {
                <dt>Organization</dt>
                <dd>{{ s.ci.organization_name ?? 'Unknown organization' }}</dd>
              }
              <dt>Criticality</dt>
              <dd><span [appCrit]="s.ci.criticality"></span></dd>
              @for (m of [{ label: 'Product model', ref: s.ci.product_model }, { label: 'Operating system', ref: s.ci.os_model }]; track m.label) {
                @if (m.ref; as ref) {
                  <dt>{{ m.label }}</dt>
                  <dd>{{ modelText(ref) }}</dd>
                }
              }
              <dt>Lifecycle</dt>
              <dd>{{ words(s.ci.lifecycle) }}</dd>
              <dt>Created</dt>
              <dd>{{ s.ci.created_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
              <dt>This version</dt>
              <dd id="state-version">
                {{ s.valid_from | date: 'yyyy-MM-dd HH:mm:ss' }} by {{ s.change_set.actor }}
                @if (s.change_set.reason) {
                  <span class="muted"> · {{ s.change_set.reason }}</span>
                }
                @if (s.valid_to) {
                  <span class="muted"> · replaced on {{ s.valid_to | date: 'yyyy-MM-dd HH:mm:ss' }}</span>
                } @else {
                  <span class="muted"> · still the current version</span>
                }
              </dd>
            </dl>
          </aside>
          <div class="c-detail__main" #main>
            <section appSection id="attributes">
              <h2>Attributes</h2>
              @if (attributes().length === 0) {
                <p class="muted">No attributes were recorded.</p>
              } @else {
                <dl class="facts" id="state-attributes">
                  @for (a of attributes(); track a.key) {
                    <dt>{{ a.label }}</dt>
                    <dd>{{ a.value }}</dd>
                  }
                </dl>
              }
            </section>

            <section appSection id="ci-identifiers">
              <h2>Identifiers</h2>
              @if (s.identifiers.length === 0) {
                <p class="muted">No identifiers were recorded.</p>
              } @else {
                <table id="state-identifiers">
                  <caption class="visually-hidden">Identifiers of {{ s.ci.name }} at that date</caption>
                  <thead>
                    <tr>
                      <th scope="col">Kind</th>
                      <th scope="col">Value</th>
                      <th scope="col">Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (i of s.identifiers; track i.id) {
                      <tr>
                        <th scope="row">{{ i.kind_label }}</th>
                        <td>{{ i.value }}</td>
                        <td>{{ i.source ?? '—' }}</td>
                      </tr>
                    }
                  </tbody>
                </table>
              }
            </section>

            <section appSection id="relationships">
              <h2>Relationships</h2>
              @if (groups().length === 0) {
                <p class="muted">This item had no relationships at that date.</p>
              }
              @for (g of groups(); track g.direction + g.label) {
                <section class="group" [attr.aria-label]="g.label">
                  <h3>{{ g.label }}</h3>
                  <ul>
                    @for (r of g.items; track r.id) {
                      <li>
                        <a [routerLink]="['/cis', r.ci.id, 'at']" [queryParams]="{ at: s.at }">{{ r.ci.name }}</a>
                        <span class="muted"> · {{ words(r.ci.class) }}</span>
                      </li>
                    }
                  </ul>
                </section>
              }
            </section>

            <section appSection id="not-shown">
              <h2>Not shown at a date</h2>
              <p class="muted" id="state-limits">
                Contacts, software, vulnerabilities, impact, location and the time an item was last seen are not kept by date.
                Names of classes, organizations and product models are today's names.
              </p>
            </section>
          </div>
        </div>
      }
    }
  `,
})
export class CiAtDate {
  /** The `:id` of the route. */
  readonly id = input.required<string>();
  /** The `at` query parameter: a time in ISO 8601; the item now without it. */
  readonly at = input<string | undefined>(undefined);

  private readonly api = inject(ApiService);
  private readonly states = inject(CiStateApi);
  private readonly title = inject(Title);
  private readonly router = inject(Router);

  protected readonly state = signal<CiState | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly attributes = signal<AttributeRow[]>([]);
  protected readonly groups = signal<RelationshipGroup[]>([]);
  protected readonly inputValue = signal('');
  protected readonly words = words;
  protected readonly modelText = modelText;
  /** The latest load: an answer to an older one is dropped. */
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      const at = this.at() ?? null;
      untracked(() => void this.load(id, at));
    });
  }

  /** Print the page as it is shown (the browser can also save it as a PDF file). */
  protected print(): void {
    window.print();
  }

  /** Open the item at the date of the field; an empty field is now. */
  protected show(event: Event, value: string): void {
    event.preventDefault();
    void this.router.navigate(['/cis', this.id(), 'at'], { queryParams: { at: atOfInput(value) } });
  }

  private async load(id: string, at: string | null): Promise<void> {
    const ticket = ++this.latest;
    this.state.set(null);
    this.failure.set(null);
    this.attributes.set([]);
    this.groups.set([]);
    this.inputValue.set(at ? localInput(at) : '');
    this.title.setTitle('Item at a date · Cairn');
    try {
      const s = await this.states.state(id, at);
      if (ticket !== this.latest) {
        return;
      }
      this.state.set(s);
      this.inputValue.set(localInput(s.at));
      this.attributes.set(attributeRows(s.ci.attrs, []));
      this.groups.set(groupRelationships(s.relationships));
      this.title.setTitle(`${s.ci.name} at a date · Cairn`);
      // The labels of the attributes, as the model has them today; without them, the codes.
      this.api.attributes(s.ci.class).then(
        (defs) => ticket === this.latest && this.attributes.set(attributeRows(s.ci.attrs, defs)),
        () => undefined,
      );
    } catch (e) {
      if (ticket === this.latest) {
        this.failure.set(stateErrorText(e instanceof ApiError ? e.status : null));
      }
    }
  }
}
