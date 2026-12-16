import { DatePipe } from '@angular/common';
import { Component, computed, input } from '@angular/core';
import { RouterLink } from '@angular/router';
import type { HistoryRow, Loadable } from './ci-detail';
import { RelationshipGroup, words } from './format';
import { Section } from './ui/section';

/** How many relationships and history lines the Overview shows; the tabs show them all. */
export const OVERVIEW_ROWS = 5;

/**
 * The short lists of the Overview tab of the item page (UX plan section 5.3): the first relationships and the last
 * changes, each with a link to its tab, which has them all. The page gives the data it read already. The page loads
 * this file on first use (`@defer`), so the first download does not grow.
 */
@Component({
  selector: 'app-ci-overview',
  imports: [DatePipe, RouterLink, Section],
  template: `
    <section appSection id="overview-relationships">
      <h2>Relationships</h2>
      @if (relationships().state === 'loading') {
        <p class="message" role="status">Loading…</p>
      } @else if (errorOf(relationships()); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (rels().length === 0) {
        <p class="muted">This item has no relationships.</p>
      } @else {
        <dl class="facts">
          @for (r of rels(); track r.id) {
            <dt>{{ r.label }}</dt>
            <dd>
              <a [routerLink]="['/cis', r.ci.id]">{{ r.ci.name }}</a>
              <span class="muted"> · {{ classLabel(r.ci.class) }}</span>
            </dd>
          }
        </dl>
        <p>
          <a id="overview-all-relations" [routerLink]="[]" [queryParams]="{ tab: 'relations' }" queryParamsHandling="merge">{{ relationsLink() }}</a>
        </p>
      }
    </section>
    <section appSection id="overview-history">
      <h2>History</h2>
      @if (history().state === 'loading') {
        <p class="message" role="status">Loading…</p>
      } @else if (errorOf(history()); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (changes().length === 0) {
        <p class="muted">No history is recorded.</p>
      } @else {
        <table>
          <caption class="visually-hidden">The last changes of this item, newest first</caption>
          <thead>
            <tr>
              <th scope="col">When</th>
              <th scope="col">What changed</th>
              <th scope="col">By</th>
              <th scope="col">Reason</th>
            </tr>
          </thead>
          <tbody>
            @for (v of changes(); track v.key) {
              <tr>
                <td>{{ v.at | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ v.lines[0] }}</td>
                <td>{{ v.change_set.actor }}</td>
                <td>{{ v.change_set.reason ?? '—' }}</td>
              </tr>
            }
          </tbody>
        </table>
        <p>
          <a id="overview-all-history" [routerLink]="[]" [queryParams]="{ tab: 'activity' }" queryParamsHandling="merge">All the history</a>
        </p>
      }
    </section>
  `,
})
export class CiOverview {
  /** The state of the read of the relationships: loading, error, or ready. */
  readonly relationships = input.required<Loadable<unknown>>();
  /** The state of the read of the history. */
  readonly history = input.required<Loadable<unknown>>();
  readonly groups = input.required<RelationshipGroup[]>();
  /** The history, newest first. */
  readonly versions = input.required<HistoryRow[]>();
  /** The words of each class, by code. */
  readonly labels = input(new Map<string, string>());

  protected readonly all = computed(() => this.groups().flatMap((g) => g.items.map((r) => ({ ...r, label: g.label }))));
  protected readonly rels = computed(() => this.all().slice(0, OVERVIEW_ROWS));
  protected readonly changes = computed(() => this.versions().slice(0, OVERVIEW_ROWS));
  protected readonly relationsLink = computed(() => {
    const n = this.all().length;
    return n > OVERVIEW_ROWS ? `All ${n} relationships` : 'Relationships and impact';
  });

  protected errorOf(section: Loadable<unknown>): string {
    return section.state === 'error' ? section.message : '';
  }

  protected classLabel(code: string): string {
    return this.labels().get(code) ?? words(code);
  }
}
