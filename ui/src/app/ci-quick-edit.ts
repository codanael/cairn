import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Ci, Contact, LifecycleState } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { ContactPicker } from './contact-picker';
import { saveErrorText } from './edit';
import { CRITICALITIES, Criticality, criticalityOf, errorText, words } from './format';
import { partySaveError } from './party';
import { Drawer } from './ui/drawer';
import { Field } from './ui/field';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';

// Quick edit of the item page (UX plan step U12, section 5.3): one field in a side panel, with the reason of the
// change, so a person does not open the whole form for one value. The full form stays behind "Edit". The item page
// loads this file on first use (`@defer`), so the first download does not grow.

/** The fields of a quick edit: two roles of the contacts, and two fields of the item. */
export type QuickField = 'owner' | 'support_team' | 'criticality' | 'lifecycle';

const LABELS: Readonly<Record<QuickField, string>> = {
  owner: 'Owner',
  support_team: 'Support team',
  criticality: 'Criticality',
  lifecycle: 'Lifecycle',
};

/** `support_team` → `Support team`. */
export function quickLabel(field: QuickField): string {
  return LABELS[field];
}

/** Is the field a role of the contacts (its code is the code of the role, migration 0017)? */
export function isRole(field: QuickField): field is 'owner' | 'support_team' {
  return field === 'owner' || field === 'support_team';
}

/**
 * The lifecycle states offered: the one the item is in, and those the rules of its class allow from there (`allowed`
 * null: no rule, or the rules could not be read; the server still decides). The same rule as the full form.
 */
export function lifecycleChoices(states: LifecycleState[], current: string, allowed: ReadonlySet<string> | null): LifecycleState[] {
  return allowed === null ? states : states.filter((s) => s.code === current || allowed.has(s.code));
}

/**
 * The side panel of one quick edit. For a role: who has it now, and a person or team to put in their place (the new
 * contact is added first, then the old ones of the role are removed, with the same reason). For criticality and
 * lifecycle: the new value, saved with the version the page read. A refusal of the server shows its message.
 * `saved` fires after the change; `closed` on Cancel, Escape or the close button.
 */
@Component({
  selector: 'app-ci-quick-edit',
  imports: [ChangeFields, ContactPicker, Drawer, Field, Form, FormActions],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog appDrawer [heading]="'Change the ' + label().toLowerCase()" [sub]="ci().name" (cancelled)="closed.emit()">
      <form appForm id="quick-edit" (submit)="save($event)" novalidate [attr.aria-label]="'Change the ' + label().toLowerCase()">
        @if (failure(); as message) {
          <p class="message error" role="alert" id="quick-error">{{ message }}</p>
        }
        @switch (field()) {
          @case ('criticality') {
            <div appField label="Criticality" for="q-criticality">
              <select id="q-criticality" #cr (change)="criticality.set(criticalityOf(cr.value))">
                <option value="" [selected]="!criticality()">Not set</option>
                @for (c of criticalities; track c) {
                  <option [value]="c" [selected]="c === criticality()">{{ words(c) }}</option>
                }
              </select>
            </div>
          }
          @case ('lifecycle') {
            <div appField label="Lifecycle" for="q-lifecycle">
              <select id="q-lifecycle" #lc (change)="lifecycle.set(lc.value)">
                @for (s of stateChoices(); track s.code) {
                  <option [value]="s.code" [selected]="s.code === lifecycle()">{{ s.label }}</option>
                }
              </select>
            </div>
          }
          @default {
            <p id="quick-now">
              Now:
              @if (holders() === null) {
                <span class="muted">Loading…</span>
              } @else if (holders()!.length === 0) {
                <span class="muted">Not set</span>
              } @else {
                <strong>{{ names() }}</strong>
              }
            </p>
            <app-contact-picker [label]="'New ' + label().toLowerCase()" prefix="q-party" [(value)]="party" />
            @if (holders()?.length) {
              <p class="muted">The new one takes the place of {{ names() }}.</p>
            }
          }
        }
        <app-change-fields prefix="q" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions>
          <button type="submit" class="primary" [disabled]="busy()">Save</button>
          <button type="button" (click)="closed.emit()">Cancel</button>
        </div>
      </form>
    </dialog>
  `,
})
export class CiQuickEdit {
  /** The item as the page read it: its version is sent with the change. */
  readonly ci = input.required<Ci>();
  readonly field = input.required<QuickField>();
  readonly saved = output<void>();
  readonly closed = output<void>();

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  protected readonly label = computed(() => quickLabel(this.field()));
  protected readonly criticalities = CRITICALITIES;
  protected readonly criticalityOf = criticalityOf;
  protected readonly words = words;
  protected readonly criticality = signal<Criticality | null>(null);
  protected readonly lifecycle = signal('');
  private readonly states = signal<LifecycleState[]>([]);
  private readonly allowed = signal<ReadonlySet<string> | null>(null);
  protected readonly stateChoices = computed(() => lifecycleChoices(this.states(), this.ci().lifecycle, this.allowed()));
  /** The contacts with the role now; null while they are read. */
  protected readonly holders = signal<Contact[] | null>(null);
  protected readonly names = computed(() => (this.holders() ?? []).map((c) => c.party.name).join(', '));
  protected readonly party = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    effect(() => {
      const ci = this.ci();
      const field = this.field();
      untracked(() => this.start(ci, field));
    });
  }

  private start(ci: Ci, field: QuickField): void {
    this.failure.set(null);
    this.criticality.set(criticalityOf(ci.criticality));
    this.lifecycle.set(ci.lifecycle);
    if (field === 'lifecycle') {
      // Without the states, the list offers the state the item is in, so a save changes nothing.
      this.states.set([{ code: ci.lifecycle, label: words(ci.lifecycle), is_operational: true }]);
      this.api.lifecycleStates().then(
        (states) => this.states.set(states),
        () => undefined,
      );
      this.api.classLifecycleTransitions(ci.class).then(
        (rules) => rules.defined_on && this.allowed.set(new Set(rules.transitions.filter((t) => t.from === ci.lifecycle).map((t) => t.to))),
        () => undefined,
      );
    }
    if (isRole(field)) {
      this.api.contacts(ci.id).then(
        (contacts) => this.holders.set(contacts.filter((c) => c.role === field)),
        (e: unknown) => {
          this.holders.set([]);
          this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The contacts'));
        },
      );
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    const field = this.field();
    const ci = this.ci();
    this.writer.remember(this.author());
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.failure.set(null);
    if (isRole(field)) {
      const party = this.party();
      if (!party) {
        this.failure.set('Choose a person or a team first.');
        return;
      }
      const old = (this.holders() ?? []).filter((c) => c.party.id !== party);
      if (old.length === (this.holders() ?? []).length - 1) {
        this.failure.set(`This person or team is the ${this.label().toLowerCase()} already.`);
        return;
      }
      await this.run(field, async () => {
        await this.api.addContact(ci.id, party, field, change);
        for (const c of old) {
          await this.api.removeContact(ci.id, c.id, change);
        }
      });
      return;
    }
    const patch =
      field === 'criticality'
        ? this.criticality() !== (ci.criticality ?? null)
          ? { criticality: this.criticality() }
          : null
        : this.lifecycle() !== ci.lifecycle
          ? { lifecycle: this.lifecycle() }
          : null;
    if (!patch) {
      this.closed.emit();
      return;
    }
    await this.run(field, () => this.api.updateCi(ci.id, { ...patch, row_version: ci.row_version }, change));
  }

  private async run(field: QuickField, action: () => Promise<unknown>): Promise<void> {
    this.busy.set(true);
    try {
      await action();
      this.saved.emit();
    } catch (e) {
      const what = `The ${this.label().toLowerCase()}`;
      this.failure.set(
        isRole(field)
          ? partySaveError(e, what, 'this person or team has this role already.')
          : saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', what),
      );
    } finally {
      this.busy.set(false);
    }
  }
}
