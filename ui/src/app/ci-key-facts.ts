import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Ci, CiCriticality, Contact } from './api';
import { ApiService } from './api.service';
import type { QuickField } from './ci-quick-edit';
import { words } from './format';
import { Facts } from './ui/facts';
import { Icon } from './ui/icon';
import { pencil } from './ui/icons/pencil';
import { Crit } from './ui/status';

/** The roles of the contacts in the key facts, by code (migration 0017). */
const ROLES = [
  { code: 'owner', label: 'Owner' },
  { code: 'support_team', label: 'Support team' },
] as const;

/**
 * The key facts of the item page a person changes most (UX plan section 5.3): owner, support team, criticality (and
 * the effective criticality) and lifecycle. Each has a pencil button "Change the …" for a person who may change the item: it asks the page
 * to open the quick edit. The page loads this file on first use (`@defer`), so the first download does not grow. A
 * read that fails leaves its facts out (the own criticality and the lifecycle are always shown).
 */
@Component({
  selector: 'app-ci-key-facts',
  imports: [Crit, Facts, Icon, RouterLink],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dl appFacts [stack]="true" id="key-facts">
      @if (contacts(); as list) {
        @for (r of roles; track r.code) {
          <dt>{{ r.label }}</dt>
          <dd [id]="'fact-' + r.code">
            @for (c of holders(list, r.code); track c.id) {
              @if (!$first) {
                <span>, </span>
              }
              <a [routerLink]="[c.party.kind === 'team' ? '/teams' : '/people', c.party.id]">{{ c.party.name }}</a>
            } @empty {
              <span class="c-facts__empty">Not set</span>
            }
            @if (mayEdit()) {
              <button type="button" class="c-facts__action" [id]="'quick-' + r.code" [attr.aria-label]="'Change the ' + r.label.toLowerCase()" [attr.title]="'Change the ' + r.label.toLowerCase()" (click)="edit.emit(r.code)"><app-icon [icon]="pencil" size="sm" /></button>
            }
          </dd>
        }
      }
      <dt>Criticality</dt>
      <dd id="fact-criticality">
        <span [appCrit]="ci().criticality"></span>
        @if (mayEdit()) {
          <button type="button" class="c-facts__action" id="quick-criticality" aria-label="Change the criticality" title="Change the criticality" (click)="edit.emit('criticality')"><app-icon [icon]="pencil" size="sm" /></button>
        }
      </dd>
      @if (effective(); as e) {
        @if ((e.source && e.effective_criticality) || e.hidden_impacted > 0) {
          <dt>Effective criticality</dt>
          <dd>
            <span [appCrit]="e.effective_criticality"></span>
            @if (e.source) {
              <span class="muted">
                · from <a [routerLink]="['/cis', e.source.id]">{{ e.source.name }}</a>, which its failure impacts
              </span>
            }
            @if (e.hidden_impacted > 0) {
              <span class="muted">
                · Items of other organizations are not counted ({{ e.hidden_impacted }})
              </span>
            }
          </dd>
        }
      }
      <dt>Lifecycle</dt>
      <dd id="fact-lifecycle">
        {{ words(ci().lifecycle) }}
        @if (mayEdit()) {
          <button type="button" class="c-facts__action" id="quick-lifecycle" aria-label="Change the lifecycle" title="Change the lifecycle" (click)="edit.emit('lifecycle')"><app-icon [icon]="pencil" size="sm" /></button>
        }
      </dd>
    </dl>
  `,
})
export class CiKeyFacts {
  readonly ci = input.required<Ci>();
  readonly mayEdit = input(false);
  /** Goes up after a change of the item: the contacts and the effective criticality are read again. */
  readonly reload = input(0);
  /** "Change" was clicked: the page opens the quick edit of this field. */
  readonly edit = output<QuickField>();

  private readonly api = inject(ApiService);
  protected readonly roles = ROLES;
  protected readonly words = words;
  protected readonly pencil = pencil;
  protected readonly contacts = signal<Contact[] | null>(null);
  /** The effective criticality; null while loading or when it cannot be read (the own value is still shown). */
  protected readonly effective = signal<CiCriticality | null>(null);
  private readonly id = computed(() => this.ci().id);
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      this.reload();
      untracked(() => this.load(id));
    });
  }

  protected holders(list: Contact[], role: string): Contact[] {
    return list.filter((c) => c.role === role);
  }

  private load(id: string): void {
    const ticket = ++this.latest;
    const current = () => ticket === this.latest;
    this.api.contacts(id).then(
      (contacts) => current() && this.contacts.set(contacts),
      () => current() && this.contacts.set(null),
    );
    this.api.criticality(id).then(
      (value) => current() && this.effective.set(value),
      () => current() && this.effective.set(null),
    );
  }
}
