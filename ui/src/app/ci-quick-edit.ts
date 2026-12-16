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
 * `saved` fires after the change, with the item as the server returned it (null for a role); `changed` when the
 * change is only partly done or the item changed meanwhile (the panel stays open, the page reads the item again);
 * `closed` on Cancel, Escape or the close button.
 */
@Component({
  selector: 'app-ci-quick-edit',
  imports: [ChangeFields, ContactPicker, Drawer, Field, Form, FormActions],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog appDrawer [heading]="'Change the ' + label().toLowerCase()" [sub]="item().name" (cancelled)="closed.emit()">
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
          <button type="submit" class="primary" [disabled]="busy() || !ready()">Save</button>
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
  readonly saved = output<Ci | null>();
  readonly changed = output<void>();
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
  /** The item read again by the panel after a version conflict, while the page has not given a newer one. */
  private readonly fresh = signal<Ci | null>(null);
  /** The item the change is made on: the newest of the one of the page and the one the panel read. */
  protected readonly item = computed(() => this.fresh() ?? this.ci());
  protected readonly stateChoices = computed(() => lifecycleChoices(this.states(), this.item().lifecycle, this.allowed()));
  /** The contacts with the role now; null while they are read. */
  protected readonly holders = signal<Contact[] | null>(null);
  /** Were the contacts with the role read? Without them a new one would be added next to the old ones. */
  private readonly holdersRead = signal(false);
  /** May Save run: for a role, once the contacts with the role are read. */
  protected readonly ready = computed(() => !isRole(this.field()) || this.holdersRead());
  protected readonly names = computed(() => (this.holders() ?? []).map((c) => c.party.name).join(', '));
  protected readonly party = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  /** The item and field the panel was started for: a newer version of the same item keeps the choice of the person. */
  private started: { id: string; field: QuickField } | null = null;

  constructor() {
    effect(() => {
      const ci = this.ci();
      const field = this.field();
      untracked(() => {
        if (this.started?.id === ci.id && this.started.field === field) {
          const fresh = this.fresh();
          if (fresh && fresh.row_version <= ci.row_version) {
            this.fresh.set(null);
          }
          return;
        }
        this.started = { id: ci.id, field };
        this.fresh.set(null);
        this.start(ci, field);
      });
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
      this.readTransitions(ci);
    }
    if (isRole(field)) {
      void this.readHolders(ci.id, field);
    }
  }

  /** The states the rules of the class allow from the state of the item. */
  private readTransitions(ci: Ci): void {
    this.allowed.set(null);
    this.api.classLifecycleTransitions(ci.class).then(
      (rules) => rules.defined_on && this.allowed.set(new Set(rules.transitions.filter((t) => t.from === ci.lifecycle).map((t) => t.to))),
      () => undefined,
    );
  }

  /** Reads who has the role now. False, with a message, when the contacts cannot be read: Save stays off. */
  private async readHolders(id: string, role: string): Promise<boolean> {
    this.holdersRead.set(false);
    try {
      const contacts = await this.api.contacts(id);
      this.holders.set(contacts.filter((c) => c.role === role));
      this.holdersRead.set(true);
      return true;
    } catch (e) {
      this.holders.set([]);
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The contacts'));
      return false;
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy() || !this.ready()) {
      return;
    }
    const field = this.field();
    const ci = this.item();
    this.writer.remember(this.author());
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.failure.set(null);
    if (isRole(field)) {
      await this.saveRole(ci, field, change);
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
    this.busy.set(true);
    try {
      this.saved.emit(await this.api.updateCi(ci.id, { ...patch, row_version: ci.row_version }, change));
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      const detail = e instanceof ApiError ? e.message : '';
      if (status === 409 && !detail.includes('already') && (await this.readAgain(ci.id))) {
        // The choice of the person stays: only the version (and what it shows) is new.
        this.failure.set('The item changed meanwhile. It now shows the new version: check your choice and save again.');
        this.changed.emit();
      } else {
        this.failure.set(saveErrorText(status, detail, `The ${this.label().toLowerCase()}`));
      }
    } finally {
      this.busy.set(false);
    }
  }

  /** After a version conflict: reads the item, so the next Save sends its new version. False when it cannot be read. */
  private async readAgain(id: string): Promise<boolean> {
    try {
      const fresh = await this.api.getCi(id);
      const before = this.item();
      this.fresh.set(fresh);
      if (this.field() === 'lifecycle' && fresh.lifecycle !== before.lifecycle) {
        this.readTransitions(fresh);
      }
      return true;
    } catch {
      return false;
    }
  }

  /**
   * Puts the chosen person or team in the place of the holders of the role: added first (unless they hold it
   * already), then the others removed, with the same reason. A removal that finds the contact gone is done. When a
   * removal fails, the panel reads the holders again, the page reads the item again, and the message says what is done.
   */
  private async saveRole(ci: Ci, role: 'owner' | 'support_team', change: { actor: string; reason: string; ticket: string }): Promise<void> {
    const party = this.party();
    if (!party) {
      this.failure.set('Choose a person or a team first.');
      return;
    }
    const holders = this.holders() ?? [];
    const kept = holders.find((c) => c.party.id === party);
    const old = holders.filter((c) => c.party.id !== party);
    const label = this.label().toLowerCase();
    if (kept && old.length === 0) {
      this.failure.set(`This person or team is the ${label} already.`);
      return;
    }
    this.busy.set(true);
    try {
      let name = kept?.party.name ?? '';
      if (!kept) {
        try {
          name = (await this.api.addContact(ci.id, party, role, change)).party.name;
        } catch (e) {
          this.failure.set(partySaveError(e, `The ${label}`, 'this person or team has this role already.'));
          return;
        }
      }
      const left: string[] = [];
      let reason = '';
      for (const c of old) {
        try {
          await this.api.removeContact(ci.id, c.id, change);
        } catch (e) {
          if (e instanceof ApiError && e.status === 404) {
            continue; // removed meanwhile: what the person asked for
          }
          left.push(c.party.name);
          reason ||= serverText(e);
        }
      }
      if (left.length === 0) {
        this.saved.emit(null);
        return;
      }
      const read = await this.readHolders(ci.id, role);
      const again = read ? '' : ' The contacts could not be read again: close the panel and open it again.';
      this.failure.set(`${name} is now the ${label}, but ${left.join(', ')} could not be removed: ${reason}${again}`);
      this.changed.emit();
    } finally {
      this.busy.set(false);
    }
  }
}

/** What the server said, as the end of a sentence: its message, or what went wrong. */
export function serverText(e: unknown): string {
  if (!(e instanceof ApiError) || e.status === null) {
    return 'the server cannot be reached.';
  }
  const message = e.message.replace(/\.$/, '');
  return message ? `${message}.` : `the server answered with an error (${e.status}).`;
}
