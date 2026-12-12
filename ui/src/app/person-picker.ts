import { Component, DestroyRef, computed, inject, input, model, signal } from '@angular/core';
import { PartyRef, PersonSummary } from './api';
import { ApiService } from './api.service';
import { Field } from './ui/field';

const RESULTS = 10;

interface Choice {
  id: string;
  name: string;
  note: string;
}

/**
 * Choose one active person: type part of a name, then pick one of the people found. `value` is the chosen id; with
 * `allowNone` the first choice is "Nobody" (null). `current` is the person chosen before, shown as a choice. The person
 * picked from a search stays a choice (still checked) after a new search, until another choice is made.
 */
@Component({
  selector: 'app-person-picker',
  imports: [Field],
  template: `
    <fieldset class="choices c-choices c-picker">
      <legend class="label">{{ label() }}</legend>
      <div appField label="Find by name" [for]="prefix() + '-search'">
        <input type="search" [id]="prefix() + '-search'" #q (input)="onSearch(q.value)" autocomplete="off" />
      </div>
      @if (allowNone()) {
        <label class="c-check"><input type="radio" [name]="prefix()" [checked]="value() === null" (change)="value.set(null)" /><span>Nobody</span></label>
      }
      @for (p of choices(); track p.id) {
        <label class="c-check">
          <input type="radio" [name]="prefix()" [checked]="value() === p.id" (change)="pick(p)" />
          <span>{{ p.name }}@if (p.note) {<span class="muted"> · {{ p.note }}</span>}</span>
        </label>
      }
      <p class="muted c-picker__status" aria-live="polite">{{ status() }}</p>
    </fieldset>
  `,
})
export class PersonPicker {
  readonly label = input.required<string>();
  /** Makes the ids and the radio group unique on the page. */
  readonly prefix = input.required<string>();
  readonly allowNone = input(false);
  readonly current = input<PartyRef | null>(null);
  /** People that cannot be chosen (the person themself, members already in the team). */
  readonly exclude = input<readonly string[]>([]);
  readonly value = model<string | null>(null);

  private readonly api = inject(ApiService);
  private readonly found = signal<PersonSummary[]>([]);
  /** The last person picked from a search, kept as a choice while it is the value. */
  private readonly picked = signal<Choice | null>(null);
  protected readonly status = signal('');
  private timer: ReturnType<typeof setTimeout> | undefined;
  private latest = 0;

  protected readonly choices = computed(() => {
    const out: Choice[] = [];
    const current = this.current();
    if (current) {
      out.push({ id: current.id, name: current.name, note: 'current' });
    }
    const picked = this.picked();
    const found = this.found();
    if (picked && picked.id === this.value() && picked.id !== current?.id && !found.some((p) => p.id === picked.id)) {
      out.push(picked);
    }
    for (const p of found) {
      if (!this.exclude().includes(p.id) && p.id !== current?.id) {
        out.push({ id: p.id, name: p.name, note: p.organization?.name ?? '' });
      }
    }
    return out;
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
  }

  protected pick(choice: Choice): void {
    this.picked.set(choice);
    this.value.set(choice.id);
  }

  protected onSearch(text: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.search(text.trim()), 250);
  }

  private async search(text: string): Promise<void> {
    const ticket = ++this.latest;
    if (!text) {
      this.found.set([]);
      this.status.set('');
      return;
    }
    try {
      const page = await this.api.listPeople({ q: text, limit: RESULTS });
      if (ticket === this.latest) {
        this.found.set(page.items);
        this.status.set(page.total === 0 ? 'Nobody matches.' : page.total > RESULTS ? `${page.total} people match; the first ${RESULTS} are shown.` : '');
      }
    } catch {
      if (ticket === this.latest) {
        this.found.set([]);
        this.status.set('The people could not be searched.');
      }
    }
  }
}
