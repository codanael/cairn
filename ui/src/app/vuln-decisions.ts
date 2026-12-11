import { DatePipe } from '@angular/common';
import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Decision, DecisionCreate, ExposureDecision } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { errorText } from './format';
import { VulnerabilitiesApi } from './vulnerabilities-api';

// Decisions on a vulnerability (ADR 0045): the form that records one for one or more items, and the history of the
// decisions with "Revoke". The CVE page and the Vulnerabilities section of the item page use them; both load on
// first use, so this file is not in the first download.

export type DecisionStatus = ExposureDecision['status'];
export type Justification = NonNullable<ExposureDecision['justification']>;

export const STATUSES: readonly { code: DecisionStatus; label: string }[] = [
  { code: 'not_affected', label: 'Not affected' },
  { code: 'false_positive', label: 'False positive' },
  { code: 'mitigated', label: 'Mitigated' },
  { code: 'risk_accepted', label: 'Risk accepted' },
  { code: 'confirmed', label: 'Confirmed: affected' },
];

export const JUSTIFICATIONS: readonly { code: Justification; label: string }[] = [
  { code: 'code_not_present', label: 'The vulnerable code is not present' },
  { code: 'code_not_reachable', label: 'The vulnerable code is not reachable' },
  { code: 'requires_configuration', label: 'It needs a configuration the item does not have' },
  { code: 'requires_dependency', label: 'It needs a dependency the item does not have' },
  { code: 'requires_environment', label: 'It needs an environment the item does not run in' },
  { code: 'protected_by_compiler', label: 'Protected by the compiler' },
  { code: 'protected_at_runtime', label: 'Protected at run time' },
  { code: 'protected_at_perimeter', label: 'Protected at the perimeter' },
  { code: 'protected_by_mitigating_control', label: 'Protected by another control' },
];

/** The statuses that need an end date. */
const ENDS: readonly DecisionStatus[] = ['risk_accepted', 'mitigated'];

/** `risk_accepted` → `Risk accepted`. */
export function statusWord(status: DecisionStatus): string {
  return STATUSES.find((s) => s.code === status)?.label ?? status;
}

/** "Not affected: the vulnerable code is not reachable", "Risk accepted until 2027-03-01", "False positive". */
export function decisionText(d: Pick<ExposureDecision, 'status' | 'justification' | 'expires_at'>): string {
  const word = statusWord(d.status);
  if (d.justification) {
    const why = JUSTIFICATIONS.find((j) => j.code === d.justification)?.label ?? d.justification;
    return `${word}: ${why[0].toLowerCase()}${why.slice(1)}`;
  }
  return d.expires_at ? `${word} until ${d.expires_at.slice(0, 10)}` : word;
}

/** What became of a decision, in words: "In force", "Replaced by a newer decision", "Revoked by ada on 2026-12-10". */
export function stateWord(d: Pick<Decision, 'state' | 'expires_at' | 'revoked_by' | 'revoked_at'>): string {
  switch (d.state) {
    case 'in_force':
      return 'In force';
    case 'replaced':
      return 'Replaced by a newer decision, or the item moved';
    case 'expired':
      return `Ended on ${d.expires_at?.slice(0, 10) ?? '—'}`;
    case 'revoked':
      return `Revoked by ${d.revoked_by ?? '—'} on ${d.revoked_at?.slice(0, 10) ?? '—'}`;
  }
}

/** The fields of the form, as typed. */
export interface DecisionDraft {
  status: DecisionStatus | '';
  justification: Justification | '';
  note: string;
  /** `yyyy-mm-dd`, or '' for none. */
  until: string;
}

/** The end of the day `until` (UTC), as the API takes it. */
export function endOfDay(until: string): string {
  return `${until}T23:59:59Z`;
}

/** What is wrong with a draft, in words, before it is sent; null when it can be sent. `today` is `yyyy-mm-dd`. */
export function draftProblem(d: DecisionDraft, today: string): string | null {
  if (!d.status) return 'Choose a decision.';
  if (d.status === 'not_affected' && !d.justification) return 'Say why the items are not affected.';
  if (!d.note.trim()) return 'Write a note: why, in a few words.';
  if (ENDS.includes(d.status) && !d.until) return 'An accepted risk or a mitigation needs an end date.';
  if (d.until && d.until <= today) return 'The end date must be after today.';
  if (d.until) {
    const limit = new Date(`${today}T00:00:00Z`);
    limit.setUTCFullYear(limit.getUTCFullYear() + 1);
    if (d.until >= limit.toISOString().slice(0, 10)) return 'The end date is at most one year away.';
  }
  return null;
}

/** The body of the call for a draft that has no problem. */
export function draftBody(code: string, ciIds: string[], d: DecisionDraft): DecisionCreate {
  return {
    id: code,
    ci_ids: ciIds,
    status: d.status as DecisionStatus,
    note: d.note.trim(),
    ...(d.status === 'not_affected' && d.justification ? { justification: d.justification } : {}),
    ...(d.until && d.status !== 'not_affected' && d.status !== 'false_positive' ? { expires_at: endOfDay(d.until) } : {}),
  };
}

/** "1 item", "40 items". */
function itemCount(n: number): string {
  return `${n} item${n === 1 ? '' : 's'}`;
}

function today(): string {
  return new Date().toISOString().slice(0, 10);
}

/**
 * The form that records a decision on vulnerability `code` for the items `ciIds`. Each item is checked by the server;
 * nothing is recorded when one is refused.
 */
@Component({
  selector: 'app-decision-form',
  imports: [ChangeFields],
  template: `
    <form class="edit" [attr.aria-label]="'Decide on ' + code()" (submit)="send($event)" novalidate>
      <h3>{{ title() }}</h3>
      <div class="field">
        <label [for]="prefix() + '-status'">Decision</label>
        <select [id]="prefix() + '-status'" #st (change)="status.set($any(st.value))">
          <option value="" [selected]="status() === ''">Choose…</option>
          @for (s of statuses; track s.code) {
            <option [value]="s.code" [selected]="s.code === status()">{{ s.label }}</option>
          }
        </select>
      </div>
      @if (status() === 'not_affected') {
        <div class="field">
          <label [for]="prefix() + '-why'">Why it is not affected</label>
          <select [id]="prefix() + '-why'" #wy (change)="justification.set($any(wy.value))">
            <option value="" [selected]="justification() === ''">Choose…</option>
            @for (j of justifications; track j.code) {
              <option [value]="j.code" [selected]="j.code === justification()">{{ j.label }}</option>
            }
          </select>
        </div>
      }
      @if (needsEnd()) {
        <div class="field">
          <label [for]="prefix() + '-until'">Until</label>
          <input [id]="prefix() + '-until'" type="date" #un [value]="until()" (input)="until.set(un.value)" />
        </div>
      }
      <div class="field">
        <label [for]="prefix() + '-note'">Note</label>
        <textarea [id]="prefix() + '-note'" rows="3" maxlength="4000" #nt [value]="note()" (input)="note.set(nt.value)"></textarea>
      </div>
      <app-change-fields [prefix]="prefix()" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div class="actions">
        <button type="submit" class="primary" [disabled]="busy()">Record the decision</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
      @if (error(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      }
    </form>
  `,
})
export class DecisionForm {
  private readonly api = inject(VulnerabilitiesApi);
  private readonly writer = inject(Author);

  readonly code = input.required<string>();
  readonly ciIds = input.required<string[]>();
  /** What the items are, for the heading: an item name, or nothing for a count. */
  readonly itemName = input<string | null>(null);
  /** Makes the field ids unique on the page. */
  readonly prefix = input('dc');
  readonly decided = output<Decision[]>();
  readonly cancelled = output<void>();

  protected readonly statuses = STATUSES;
  protected readonly justifications = JUSTIFICATIONS;
  protected readonly status = signal<DecisionStatus | ''>('');
  protected readonly justification = signal<Justification | ''>('');
  protected readonly note = signal('');
  protected readonly until = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly needsEnd = computed(() => {
    const s = this.status();
    return s !== '' && ENDS.includes(s);
  });
  protected readonly title = computed(() => {
    const name = this.itemName();
    return name ? `Decide on ${this.code()} for ${name}` : `Decide on ${this.code()} for ${itemCount(this.ciIds().length)}`;
  });

  protected async send(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) return;
    const draft: DecisionDraft = {
      status: this.status(),
      justification: this.justification(),
      note: this.note(),
      until: this.needsEnd() ? this.until() : '',
    };
    const problem = draftProblem(draft, today());
    if (problem) {
      this.error.set(problem);
      return;
    }
    this.busy.set(true);
    try {
      this.writer.remember(this.author());
      const made = await this.api.decide(draftBody(this.code(), this.ciIds(), draft), {
        actor: this.author(),
        reason: this.reason(),
        ticket: this.ticket(),
      });
      this.error.set(null);
      this.decided.emit(made);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.error.set(
        status === null
          ? 'The decision could not be recorded: the server cannot be reached.'
          : `The decision could not be recorded: ${e instanceof Error ? e.message : ''}`,
      );
    } finally {
      this.busy.set(false);
    }
  }
}

/**
 * The decisions of one vulnerability (`code`) or of one item (`ciId`), newest first, with who and when, and "Revoke"
 * for the ones the user may revoke. `version` reloads the list when it changes.
 */
@Component({
  selector: 'app-decision-history',
  imports: [DatePipe, RouterLink],
  template: `
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (items().length === 0) {
      <p class="muted">No decision yet.</p>
    } @else {
      <table [id]="tableId()">
        <caption class="visually-hidden">Decisions, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Decided</th>
            @if (!code()) {
              <th scope="col">Vulnerability</th>
            }
            @if (!ciId()) {
              <th scope="col">Item</th>
            }
            <th scope="col">Decision</th>
            <th scope="col">Note</th>
            <th scope="col">State</th>
          </tr>
        </thead>
        <tbody>
          @for (d of items(); track d.id) {
            <tr>
              <td>{{ d.decided_at | date: 'yyyy-MM-dd HH:mm' : 'UTC' }}<br /><span class="muted">by {{ d.decided_by }}</span></td>
              @if (!code()) {
                <td><a [routerLink]="['/vulnerabilities', d.code]">{{ d.code }}</a></td>
              }
              @if (!ciId()) {
                <td><a [routerLink]="['/cis', d.ci.id]">{{ d.ci.name }}</a></td>
              }
              <td>{{ text(d) }}</td>
              <td>{{ d.note }}</td>
              <td>
                {{ state(d) }}
                @if (d.may_revoke) {
                  <br /><button type="button" [disabled]="busy()" (click)="revoke(d)">Revoke</button>
                }
              </td>
            </tr>
          }
        </tbody>
      </table>
      @if (items().length < total()) {
        <p class="actions">
          <button type="button" [disabled]="busy()" (click)="more()">Show more decisions</button>
          <span class="muted">{{ items().length }} of {{ total() }}</span>
        </p>
      }
    }
    @if (revokeError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    }
  `,
})
export class DecisionHistory {
  private readonly api = inject(VulnerabilitiesApi);
  private readonly writer = inject(Author);

  readonly code = input<string | null>(null);
  readonly ciId = input<string | null>(null);
  readonly tableId = input('decision-history');
  /** A change of it reloads the list (after a new decision). */
  readonly version = input(0);
  readonly revoked = output<Decision[]>();

  protected readonly items = signal<Decision[]>([]);
  protected readonly total = signal(0);
  protected readonly error = signal<string | null>(null);
  protected readonly revokeError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly text = decisionText;
  protected readonly state = stateWord;
  private asked = 0;

  constructor() {
    effect(() => {
      const code = this.code();
      const ciId = this.ciId();
      this.version();
      untracked(() => void this.load(code, ciId));
    });
  }

  private async load(code: string | null, ciId: string | null): Promise<void> {
    const asked = ++this.asked;
    try {
      const page = await this.api.decisions({ code: code ?? undefined, ciId: ciId ?? undefined, limit: 50 });
      if (asked !== this.asked) return;
      this.items.set(page.items);
      this.total.set(page.total);
      this.error.set(null);
    } catch (e) {
      if (asked !== this.asked) return;
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The decisions'));
    }
  }

  protected async more(): Promise<void> {
    const asked = this.asked;
    this.busy.set(true);
    try {
      const page = await this.api.decisions({
        code: this.code() ?? undefined,
        ciId: this.ciId() ?? undefined,
        limit: 50,
        offset: this.items().length,
      });
      if (asked !== this.asked) return;
      this.items.update((list) => [...list, ...page.items]);
    } catch (e) {
      if (asked !== this.asked) return;
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The decisions'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async revoke(d: Decision): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    try {
      const done = await this.api.revoke([d.id], { actor: this.writer.name() });
      this.revokeError.set(null);
      this.revoked.emit(done);
      await this.load(this.code(), this.ciId());
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.revokeError.set(
        status === null
          ? 'The decision could not be revoked: the server cannot be reached.'
          : `The decision could not be revoked: ${e instanceof Error ? e.message : ''}`,
      );
    } finally {
      this.busy.set(false);
    }
  }
}
