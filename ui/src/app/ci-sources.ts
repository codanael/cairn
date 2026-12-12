import { DatePipe, formatDate } from '@angular/common';
import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Ci, CiSources, Claim, FieldSources, SetByHand, SourceRecordRef } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { criticalityText, errorText, modelText, show, words } from './format';
import { ReconApi } from './recon-api';
import { Dialog } from './ui/dialog';

// Where the values of an item come from (ADR 0030): the "Sources" section of the item page, and the helpers of the
// "set by hand" marks of the edit form. The item page loads this file on first use (`@defer`), so the first download
// does not grow.

/** The fields whose value is the id of an organization or of a product model. */
const ID_FIELDS = new Set(['organization', 'product_model', 'os_model']);

/** Names of organizations and product models by id, to show a value that is an id. */
export type Names = ReadonlyMap<string, string>;

/** A value of field `field` as the item stores it, in words. */
export function valueText(field: string, value: unknown, names: Names): string {
  if (value === null || value === undefined || value === '') {
    return 'Empty';
  }
  if (typeof value === 'string') {
    if (field === 'lifecycle') return words(value);
    if (field === 'criticality') return criticalityText(value);
    if (ID_FIELDS.has(field)) {
      return names.get(value) ?? (field === 'organization' ? 'An organization you cannot see' : 'A product model you cannot see');
    }
  }
  return show(value);
}

/** The ids of organizations and models that `panel` shows and `names` does not know. */
export function unknownIds(panel: CiSources, names: Names): { organizations: boolean; models: boolean } {
  const missing = { organizations: false, models: false };
  for (const f of panel.fields) {
    if (!ID_FIELDS.has(f.field)) continue;
    for (const v of [f.value, ...f.claims.map((c) => c.value)]) {
      if (typeof v === 'string' && !names.has(v)) {
        missing[f.field === 'organization' ? 'organizations' : 'models'] = true;
      }
    }
  }
  return missing;
}

/** Who gives the value of a field: a source, edits by hand, or nobody. */
export function winnerText(f: FieldSources): string {
  const w = f.winner;
  if (!w) return 'No source claims this value';
  if (w.kind === 'manual') return w.actor ? `Set by hand by ${w.actor}` : 'Set by hand';
  return w.run_id === null ? w.source_label : `${w.source_label} · run ${w.run_id}`;
}

/** "Set by hand by olga on 2026-12-01"; the actor and the date only when they are shown to the user. */
export function handText(s: SetByHand): string {
  const by = s.actor ? ` by ${s.actor}` : '';
  const on = s.at ? ` on ${formatDate(s.at, 'yyyy-MM-dd', 'en-US')}` : '';
  return `Set by hand${by}${on}`;
}

/**
 * The mark of a field set by hand in the edit form: "Set by hand by olga on 2026-12-01. vCenter DC1 gives 16." The
 * second sentence names the source that wins once the field is unlocked, when its value differs.
 */
export function handMarkText(f: FieldSources, names: Names): string {
  const hand = f.set_by_hand ? handText(f.set_by_hand) : 'Set by hand';
  if (f.set_by_hand && !f.set_by_hand.wins && f.winner) {
    return `${hand}, but ${f.winner.source_label} wins this field.`;
  }
  const next = nextWinner(f);
  if (next && !next.hidden && JSON.stringify(next.value) !== JSON.stringify(f.value)) {
    return `${hand}. ${next.source_label} gives ${valueText(f.field, next.value, names)}.`;
  }
  return `${hand}.`;
}

/** Names the item itself gives: its organization, product model and operating system. */
export function itemNames(ci: Ci | null): Names {
  const names = new Map<string, string>();
  if (ci?.organization_id && ci.organization_name) names.set(ci.organization_id, ci.organization_name);
  if (ci?.product_model) names.set(ci.product_model.id, modelText(ci.product_model));
  if (ci?.os_model) names.set(ci.os_model.id, modelText(ci.os_model));
  return names;
}

/**
 * Does the edit form mark field `f`? When it is set by hand and another source claims it too: then the edit by hand
 * holds a source back, or loses to it. A field only people set gets no mark, so the form stays quiet.
 */
export function marked(f: FieldSources): boolean {
  return f.set_by_hand !== null && f.claims.some((c) => c.kind !== 'manual');
}

/** The claims that lost: every claim but the winner. */
export function losers(f: FieldSources): Claim[] {
  return f.claims.filter((c) => !c.wins);
}

/** The claim that wins once the edit by hand is gone: the first claim of another source. */
export function nextWinner(f: FieldSources): Claim | null {
  return f.claims.find((c) => c.kind !== 'manual') ?? null;
}

/** What an unlock of field `f` does, in words. */
export function unlockEffect(f: FieldSources, names: Names): string {
  if (f.set_by_hand && !f.set_by_hand.wins) {
    return 'Another source wins this field already: its value stays.';
  }
  const next = nextWinner(f);
  if (!next) {
    return 'No source claims this field: the item keeps its value until a source gives one.';
  }
  if (next.hidden) {
    return `The next value comes from ${next.source_label}, written while the item belonged to an organization you cannot see.`;
  }
  const value = valueText(f.field, next.value, names);
  if (JSON.stringify(next.value) === JSON.stringify(f.value)) {
    return `${next.source_label} gives the same value (${value}): the item keeps it.`;
  }
  return `The value of ${next.source_label} replaces it: ${value}.`;
}

/** How a record found its item: `created`, `sticky`, `decision` or the kinds of an identification rule. */
export function matchedText(matchedBy: string | null, kinds: Names): string {
  if (!matchedBy) return '—';
  if (matchedBy === 'created') return 'Created by the source';
  if (matchedBy === 'sticky') return 'Same item as the run before';
  if (matchedBy === 'decision') return 'Decided by a person';
  return matchedBy
    .split('+')
    .map((k) => (k === 'name' ? 'Class and name' : (kinds.get(k) ?? k)))
    .join(' and ');
}

/** An id for the HTML of field `field` (`attr:cpu_count` → `attr-cpu_count`). */
export function fieldId(field: string): string {
  return field.replace(':', '-');
}

/**
 * The "set by hand" mark under a field of the edit form, with Unlock when the user may change the item. Its id
 * (`m-<field>`) describes the field.
 */
@Component({
  selector: 'app-hand-mark',
  template: `
    <p class="muted hint" [id]="'m-' + fieldId(field().field)">
      {{ handMarkText(field(), names()) }}
      @if (mayUnlock()) {
        <button type="button" class="link" [disabled]="busy()" (click)="unlock.emit()">
          Unlock<span class="visually-hidden"> {{ field().label }}</span>
        </button>
      }
    </p>
  `,
})
export class HandMark {
  readonly field = input.required<FieldSources>();
  readonly names = input<Names>(new Map());
  readonly mayUnlock = input(false);
  readonly busy = input(false);
  readonly unlock = output<void>();
  protected readonly handMarkText = handMarkText;
  protected readonly fieldId = fieldId;
}

/**
 * The "Sources" section of the item page: for each field the value, the source that gives it and since when; on
 * demand the claims that lost and why; Unlock for a field set by hand, when the user may change the item; the records
 * of the sources linked to the item, and their raw record when the user may see it. `changed` fires after an unlock,
 * so the page shows the new value and history.
 */
@Component({
  selector: 'app-ci-sources',
  imports: [DatePipe, RouterLink, ChangeFields, Dialog],
  styles: `
    .raw { background: var(--bg-sunken); padding: 0.4rem 0.6rem; overflow-x: auto; margin: 0; max-height: 24rem; }
    td.details { padding-top: 0; }
    td.details table { margin: 0.25rem 0 0.5rem; }
  `,
  template: `
    <h2>Sources</h2>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (panel(); as p) {
      @if (unlocked(); as text) {
        <p class="message" role="status">{{ text }}</p>
      }
      @if (p.fields.length === 0) {
        <p class="muted">No field of this item has a value.</p>
      } @else {
        <table id="field-sources">
          <caption class="visually-hidden">Where the values of {{ p.name }} come from</caption>
          <thead>
            <tr>
              <th scope="col">Field</th>
              <th scope="col">Value</th>
              <th scope="col">Comes from</th>
              <th scope="col">Since</th>
              <th scope="col"><span class="visually-hidden">Details</span></th>
            </tr>
          </thead>
          <tbody>
            @for (f of p.fields; track f.field) {
              <tr [id]="'src-' + fieldId(f.field)">
                <th scope="row">{{ f.label }}</th>
                <td>{{ valueText(f.field, f.value, names()) }}</td>
                <td>
                  <span [class.muted]="!f.winner">{{ winnerText(f) }}</span>
                  @if (f.differs && f.winner) {
                    <div>Not on the item yet: {{ f.winner.source_label }} gives {{ valueText(f.field, f.winner.value, names()) }}</div>
                  }
                  @if (f.set_by_hand; as hand) {
                    @if (!hand.wins) {
                      <div class="muted">{{ handText(hand) }}, but this source wins</div>
                    }
                  }
                </td>
                <td>{{ f.winner?.observed_at ? (f.winner?.observed_at | date: 'yyyy-MM-dd HH:mm') : '—' }}</td>
                <td>
                  @if (losers(f).length > 0) {
                    <button
                      type="button"
                      class="link"
                      [attr.aria-expanded]="open().has(f.field)"
                      [attr.aria-controls]="'lost-' + fieldId(f.field)"
                      (click)="toggle(f.field)"
                    >
                      Other claims<span class="visually-hidden"> of {{ f.label }}</span> ({{ losers(f).length }})
                    </button>
                  }
                  @if (mayUnlock() && f.set_by_hand && unlocking() !== f.field) {
                    <button type="button" class="link unlock" (click)="askUnlock(f.field)">
                      Unlock<span class="visually-hidden"> {{ f.label }}</span>
                    </button>
                  }
                  @if (unlocking() === f.field) {
                    <dialog appDialog [labelledby]="'unlock-' + fieldId(f.field)" (cancelled)="cancelUnlock()">
                      <form class="edit confirm" (submit)="unlock($event, f)" novalidate [attr.aria-labelledby]="'unlock-' + fieldId(f.field)">
                        <h3 [id]="'unlock-' + fieldId(f.field)" tabindex="-1">Unlock {{ f.label }}?</h3>
                        <p>{{ confirmText(f) }}</p>
                        @if (unlockError(); as message) {
                          <p class="message error" role="alert">{{ message }}</p>
                        }
                        <app-change-fields prefix="ul" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                        <div class="actions">
                          <button type="submit" class="primary" [disabled]="busy()">Unlock</button>
                          <button type="button" (click)="cancelUnlock()">Cancel</button>
                        </div>
                      </form>
                    </dialog>
                  }
                </td>
              </tr>
              @if (open().has(f.field)) {
                <tr>
                  <td colspan="5" class="details" [id]="'lost-' + fieldId(f.field)">
                    <table>
                      <caption class="visually-hidden">Claims of {{ f.label }} that lost</caption>
                      <thead>
                        <tr>
                          <th scope="col">Source</th>
                          <th scope="col">Value</th>
                          <th scope="col">Given</th>
                          <th scope="col">Why it lost</th>
                        </tr>
                      </thead>
                      <tbody>
                        @for (c of losers(f); track c.source) {
                          <tr>
                            <th scope="row">
                              {{ c.source_label }}
                              @if (c.kind === 'manual' && c.actor) {
                                <span class="muted"> · {{ c.actor }}</span>
                              }
                            </th>
                            @if (c.hidden) {
                              <td colspan="2" class="muted">Not shown: written while the item belonged to an organization you cannot see</td>
                            } @else {
                              <td>{{ valueText(f.field, c.value, names()) }}</td>
                              <td>
                                {{ c.observed_at | date: 'yyyy-MM-dd HH:mm' }}
                                @if (c.run_id !== null) {
                                  <span class="muted"> · run {{ c.run_id }}</span>
                                }
                              </td>
                            }
                            <td>{{ c.why ?? '—' }}</td>
                          </tr>
                        }
                      </tbody>
                    </table>
                  </td>
                </tr>
              }
            }
          </tbody>
        </table>
      }

      <h3>Records of the sources</h3>
      @if (p.records.length === 0) {
        <p class="muted">No record of a source is linked to this item.</p>
      } @else {
        <table id="source-records">
          <caption class="visually-hidden">Records of the sources linked to {{ p.name }}</caption>
          <thead>
            <tr>
              <th scope="col">Source</th>
              <th scope="col">Record</th>
              <th scope="col">State</th>
              <th scope="col">Found by</th>
              <th scope="col">First seen</th>
              <th scope="col">Last seen</th>
              <th scope="col"><span class="visually-hidden">Raw record</span></th>
            </tr>
          </thead>
          <tbody>
            @for (r of p.records; track r.id) {
              <tr>
                <th scope="row"><a [routerLink]="['/sources', r.source]">{{ r.source_label }}</a></th>
                <td>{{ r.key }} <span class="muted">· {{ words(r.record_type) }}</span></td>
                <td>
                  @if (r.status === 'gone') {
                    Not seen by {{ r.source_label }} since {{ r.last_seen_at | date: 'yyyy-MM-dd HH:mm' }}
                  } @else {
                    {{ words(r.status) }}
                  }
                </td>
                <td>{{ matchedText(r.matched_by, kinds()) }}</td>
                <td>run {{ r.first_seen_run }}</td>
                <td>{{ r.last_seen_at | date: 'yyyy-MM-dd HH:mm' }} <span class="muted">· run {{ r.last_seen_run }}</span></td>
                <td>
                  @if (r.payload) {
                    <button
                      type="button"
                      class="link"
                      [attr.aria-expanded]="raw().has(r.id)"
                      [attr.aria-controls]="'raw-' + r.id"
                      (click)="toggleRaw(r.id)"
                    >
                      Raw record<span class="visually-hidden"> {{ r.key }}</span>
                    </button>
                  }
                </td>
              </tr>
              @if (r.payload && raw().has(r.id)) {
                <tr>
                  <td colspan="7" class="details">
                    <pre class="raw" [id]="'raw-' + r.id" tabindex="0">{{ rawText(r) }}</pre>
                  </td>
                </tr>
              }
            }
          </tbody>
        </table>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class CiSourcesPanel {
  readonly ciId = input.required<string>();
  /** The item as the page shows it: the names of its organization and models. */
  readonly ci = input<Ci | null>(null);
  /** False for a deleted item: nothing can be unlocked. */
  readonly canChange = input(true);
  readonly changed = output<void>();

  private readonly api = inject(ApiService);
  private readonly recon = inject(ReconApi);
  private readonly writer = inject(Author);

  protected readonly panel = signal<CiSources | null>(null);
  protected readonly loadError = signal<string | null>(null);
  /** Names of the organizations and product models that values hold. */
  private readonly lookedUp = signal<Names>(new Map());
  protected readonly names = computed<Names>(() => new Map([...itemNames(this.ci()), ...this.lookedUp()]));
  /** Labels of the kinds of identifier, for how a record found its item. */
  protected readonly kinds = signal<Names>(new Map());
  /** The fields whose lost claims are shown. */
  protected readonly open = signal<ReadonlySet<string>>(new Set());
  /** The records whose raw record is shown. */
  protected readonly raw = signal<ReadonlySet<number>>(new Set());
  protected readonly unlocking = signal<string | null>(null);
  protected readonly unlockError = signal<string | null>(null);
  protected readonly unlocked = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly mayUnlock = computed(() => this.canChange() && (this.panel()?.may_unlock ?? false));

  protected readonly valueText = valueText;
  protected readonly winnerText = winnerText;
  protected readonly losers = losers;
  protected readonly handText = handText;
  protected readonly matchedText = matchedText;
  protected readonly fieldId = fieldId;
  protected readonly words = words;
  private latest = 0;
  private namesAsked = { organizations: false, models: false };
  private kindsAsked = false;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => void this.load(id));
    });
  }

  protected toggle(field: string): void {
    this.open.update((s) => (s.has(field) ? new Set([...s].filter((f) => f !== field)) : new Set([...s, field])));
  }

  protected toggleRaw(id: number): void {
    this.raw.update((s) => (s.has(id) ? new Set([...s].filter((r) => r !== id)) : new Set([...s, id])));
  }

  /** "Set by hand by olga on 2026-12-01. The value of vCenter DC1 replaces it: 16." */
  protected confirmText(f: FieldSources): string {
    const hand = f.set_by_hand ? `${handText(f.set_by_hand)}. ` : '';
    return hand + unlockEffect(f, this.names());
  }

  protected rawText(r: SourceRecordRef): string {
    return JSON.stringify(r.payload, null, 2);
  }

  protected askUnlock(field: string): void {
    this.unlocking.set(field);
    this.unlockError.set(null);
    this.unlocked.set(null);
    setTimeout(() => document.getElementById(`unlock-${fieldId(field)}`)?.focus());
  }

  protected cancelUnlock(): void {
    const field = this.unlocking();
    this.unlocking.set(null);
    if (field) {
      setTimeout(() => (document.querySelector(`#src-${fieldId(field)} button.unlock`) as HTMLElement | null)?.focus());
    }
  }

  protected async unlock(event: Event, f: FieldSources): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.unlockError.set(null);
    this.writer.remember(this.author());
    try {
      const panel = await this.recon.unlock(this.ciId(), f.field, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.panel.set(panel);
      this.unlocking.set(null);
      this.reason.set('');
      this.ticket.set('');
      const now = panel.fields.find((x) => x.field === f.field);
      this.unlocked.set(`${f.label} is unlocked. ${now ? `Its value: ${valueText(f.field, now.value, this.names())}.` : ''}`.trim());
      this.lookUp(panel);
      this.changed.emit();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.unlockError.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The unlock'));
    } finally {
      this.busy.set(false);
    }
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.panel.set(null);
    this.loadError.set(null);
    this.unlocking.set(null);
    this.unlocked.set(null);
    this.open.set(new Set());
    this.raw.set(new Set());
    try {
      const panel = await this.recon.ciSources(id);
      if (ticket === this.latest) {
        this.panel.set(panel);
        this.lookUp(panel);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The sources of this item'));
      }
    }
  }

  /** Read the names of the organizations and models the panel shows, and the kinds of identifier, once and if needed. */
  private lookUp(panel: CiSources): void {
    const missing = unknownIds(panel, this.names());
    if (missing.organizations && !this.namesAsked.organizations) {
      this.namesAsked.organizations = true;
      this.api.organizationTree(true).then(
        (orgs) => this.addNames(orgs.map((o) => [o.id, o.name])),
        () => undefined, // the values stay "an organization you cannot see"
      );
    }
    if (missing.models && !this.namesAsked.models) {
      this.namesAsked.models = true;
      this.api.productModels().then(
        (models) => this.addNames(models.map((m) => [m.id, modelText(m)])),
        () => undefined,
      );
    }
    if (panel.records.length > 0 && !this.kindsAsked) {
      this.kindsAsked = true;
      this.api.identifierKinds().then(
        (kinds) => this.kinds.set(new Map(kinds.map((k) => [k.code, k.label]))),
        () => undefined, // the codes are shown
      );
    }
  }

  private addNames(entries: [string, string][]): void {
    this.lookedUp.update((n) => new Map([...n, ...entries]));
  }
}
