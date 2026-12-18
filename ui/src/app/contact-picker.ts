import { Component, computed, inject, input, model, output, signal } from '@angular/core';
import { ApiService } from './api.service';
import { Field } from './ui/field';
import { debounced } from './ui/later';

const RESULTS = 10;

/** A person or a team found by the picker. */
export interface PartyChoice {
  id: string;
  name: string;
  kind: 'person' | 'team';
}

interface Choice extends PartyChoice {
  note: string;
}

/**
 * Choose one active person or team: type part of a name, then pick one of the people and teams found. `value` is the
 * chosen id; `chosen` also gives its name and kind (for a page that keeps a list of them, like the recipients of a
 * trigger). The choice picked from a search stays (still checked) after a new search, until another one is made.
 */
@Component({
  selector: 'app-contact-picker',
  imports: [Field],
  template: `
    <fieldset class="choices c-choices c-picker">
      <legend class="label">{{ label() }}</legend>
      <div appField label="Find a person or a team by name" [for]="prefix() + '-search'">
        <input type="search" [id]="prefix() + '-search'" #q (input)="onSearch(q.value)" autocomplete="off" />
      </div>
      @for (p of choices(); track p.id) {
        <label class="c-check">
          <input type="radio" [name]="prefix()" [checked]="value() === p.id" (change)="pick(p)" />
          <span>{{ p.name }}<span class="muted"> · {{ p.note }}</span></span>
        </label>
      }
      <p class="muted c-picker__status" aria-live="polite">{{ status() }}</p>
    </fieldset>
  `,
})
export class ContactPicker {
  readonly label = input.required<string>();
  /** Makes the ids and the radio group unique on the page. */
  readonly prefix = input.required<string>();
  readonly value = model<string | null>(null);
  /** The person or team just picked. */
  readonly chosen = output<PartyChoice>();

  private readonly api = inject(ApiService);
  private readonly found = signal<Choice[]>([]);
  private readonly picked = signal<Choice | null>(null);
  protected readonly status = signal('');
  private readonly typing = debounced(250);
  private latest = 0;

  protected readonly choices = computed(() => {
    const picked = this.picked();
    const found = this.found();
    if (picked && picked.id === this.value() && !found.some((c) => c.id === picked.id)) {
      return [picked, ...found];
    }
    return found;
  });

  protected pick(choice: Choice): void {
    this.picked.set(choice);
    this.value.set(choice.id);
    this.chosen.emit({ id: choice.id, name: choice.name, kind: choice.kind });
  }

  protected onSearch(text: string): void {
    this.typing.run(() => void this.search(text.trim()));
  }

  private async search(text: string): Promise<void> {
    const ticket = ++this.latest;
    if (!text) {
      this.found.set([]);
      this.status.set('');
      return;
    }
    try {
      const [people, teams] = await Promise.all([
        this.api.listPeople({ q: text, limit: RESULTS }),
        this.api.listTeams({ q: text, limit: RESULTS }),
      ]);
      if (ticket !== this.latest) {
        return;
      }
      const choices: Choice[] = [
        ...people.items.map((p) => ({ id: p.id, name: p.name, kind: 'person' as const, note: p.organization ? `Person · ${p.organization.name}` : 'Person' })),
        ...teams.items.map((t) => ({ id: t.id, name: t.name, kind: 'team' as const, note: `Team · ${t.organization.name}` })),
      ];
      this.found.set(choices);
      const more = people.total > RESULTS || teams.total > RESULTS;
      this.status.set(choices.length === 0 ? 'No person or team matches.' : more ? 'More match: type more of the name.' : '');
    } catch {
      if (ticket === this.latest) {
        this.found.set([]);
        this.status.set('The people and teams could not be searched.');
      }
    }
  }
}
