import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LifecycleState, LifecycleTransition, LifecycleTransitions, Metamodel } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { ancestors } from './data-model-logic';
import { saveErrorText } from './edit';
import { MetamodelApi } from './metamodel-api';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Message } from './ui/message';
import { Table } from './ui/table';

/** One line of the rules: a state and the states an item may go to from it. */
export interface RuleLine {
  from: LifecycleState;
  to: LifecycleState[];
}

/**
 * The rules that hold for a class (ADR 0027): its own, or those of the nearest class above it with rules; null when
 * none has rules (every change is allowed).
 */
export function effectiveRules(model: Metamodel, code: string, all: LifecycleTransitions[]): LifecycleTransitions | null {
  const byClass = new Map(all.map((r) => [r.class, r]));
  const line = [...ancestors(model, code).map((c) => c.code), code].reverse();
  for (const c of line) {
    const found = byClass.get(c);
    if (found) {
      return found;
    }
  }
  return null;
}

/** The rules as lines, one per state with somewhere to go, in the order of the states. */
export function ruleLines(states: LifecycleState[], transitions: LifecycleTransition[]): RuleLine[] {
  return states
    .map((from) => ({ from, to: states.filter((s) => transitions.some((t) => t.from === from.code && t.to === s.code)) }))
    .filter((l) => l.to.length > 0);
}

/**
 * The "Lifecycle" section of a class on the data model page: which changes of lifecycle its items may make, and for
 * an administrator a form to set them. Part of the chunk of the data model page.
 */
@Component({
  selector: 'app-lifecycle-rules',
  imports: [RouterLink, ChangeFields, Form, FormActions, Message, Table],
  styles: `
    .c-lifecycle__states { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-6); min-width: 0; margin: 0; padding: 0; border: 0; }
    .c-lifecycle__states > legend { width: 100%; padding: 0; margin-bottom: var(--space-2); font-weight: 600; color: var(--text-strong); }
    .c-lifecycle__table { width: auto; min-width: 360px; }
  `,
  template: `
    <h2 id="lifecycle-title">Lifecycle</h2>
    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else {
      @if (rules(); as r) {
        @if (r.class !== classCode()) {
          <p>This class follows the rules of <a [routerLink]="[]" [queryParams]="{ class: r.class }">{{ r.class_label }}</a>.</p>
        }
        <table appTable id="lifecycle-rules" class="c-lifecycle__table">
          <caption class="visually-hidden">Changes of lifecycle allowed for {{ classLabel() }}</caption>
          <thead>
            <tr>
              <th scope="col">From</th>
              <th scope="col">May go to</th>
            </tr>
          </thead>
          <tbody>
            @for (l of lines(); track l.from.code) {
              <tr>
                <th scope="row">{{ l.from.label }}</th>
                <td>{{ labels(l.to) }}</td>
              </tr>
            }
          </tbody>
        </table>
        <p class="muted">An item in a state not listed cannot leave it. A new item may start in any state.</p>
      } @else {
        <p class="muted">Items of this class may go from any lifecycle state to any other.</p>
      }
      @if (admin() && !editing()) {
        <div class="actions">
          <button type="button" (click)="open()">{{ ownRules() ? 'Change the lifecycle rules' : 'Set lifecycle rules for this class' }}</button>
          @if (ownRules()) {
            <button type="button" class="danger" (click)="remove()" [disabled]="saving()">Remove the lifecycle rules of this class</button>
          }
        </div>
      }
      @if (editing()) {
        <form appForm (submit)="save($event)" novalidate aria-label="Lifecycle rules">
          @if (failure(); as message) {
            <p appMessage kind="error" role="alert">{{ message }}</p>
          }
          <p>For each state, choose the states an item of {{ classLabel() }} may go to. The classes under it follow these rules unless they have their own.</p>
          @for (from of states(); track from.code) {
            <fieldset class="c-lifecycle__states">
              <legend>From {{ from.label }}</legend>
              @for (to of states(); track to.code) {
                @if (to.code !== from.code) {
                  <label class="c-check">
                    <input type="checkbox" [checked]="chosen().has(key(from.code, to.code))" (change)="toggle(from.code, to.code)" />
                    <span>{{ to.label }}</span>
                  </label>
                }
              }
            </fieldset>
          }
          <app-change-fields prefix="lt" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
          <div appFormActions>
            <button type="submit" class="primary" [disabled]="saving()">Save the rules</button>
            <button type="button" (click)="close()">Cancel</button>
          </div>
        </form>
      }
      @if (!editing() && failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      }
    }
  `,
})
export class LifecycleRules {
  readonly model = input.required<Metamodel>();
  readonly classCode = input.required<string>();
  /** True for an administrator: may change the rules. */
  readonly admin = input(false);
  /** After a change, so the page reads its history again. */
  readonly saved = output<string>();

  private readonly api = inject(ApiService);
  private readonly meta = inject(MetamodelApi);
  private readonly writer = inject(Author);

  protected readonly states = signal<LifecycleState[]>([]);
  private readonly all = signal<LifecycleTransitions[]>([]);
  protected readonly loadError = signal<string | null>(null);
  protected readonly editing = signal(false);
  protected readonly chosen = signal(new Set<string>());
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  protected readonly rules = computed(() => effectiveRules(this.model(), this.classCode(), this.all()));
  protected readonly ownRules = computed(() => this.rules()?.class === this.classCode());
  protected readonly lines = computed(() => ruleLines(this.states(), this.rules()?.transitions ?? []));
  protected readonly classLabel = computed(() => this.model().classes.find((c) => c.code === this.classCode())?.label ?? this.classCode());

  constructor() {
    void this.load();
    effect(() => {
      this.classCode();
      untracked(() => this.close());
    });
  }

  protected key(from: string, to: string): string {
    return `${from}>${to}`;
  }

  protected labels(states: LifecycleState[]): string {
    return states.map((s) => s.label).join(', ');
  }

  protected open(): void {
    this.failure.set(null);
    this.chosen.set(new Set((this.rules()?.transitions ?? []).map((t) => this.key(t.from, t.to))));
    this.editing.set(true);
  }

  protected close(): void {
    this.editing.set(false);
    this.failure.set(null);
  }

  protected toggle(from: string, to: string): void {
    const next = new Set(this.chosen());
    const k = this.key(from, to);
    if (next.has(k)) {
      next.delete(k);
    } else {
      next.add(k);
    }
    this.chosen.set(next);
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.chosen().size === 0) {
      this.failure.set('Choose at least one change, or remove the rules of this class.');
      return;
    }
    const transitions = Array.from(this.chosen()).map((k) => {
      const [from, to] = k.split('>');
      return { from, to };
    });
    await this.write(transitions, 'The lifecycle rules are saved.');
  }

  protected async remove(): Promise<void> {
    await this.write([], 'The lifecycle rules of this class are removed.');
  }

  private async write(transitions: LifecycleTransition[], done: string): Promise<void> {
    if (this.saving()) {
      return;
    }
    this.saving.set(true);
    this.failure.set(null);
    this.writer.remember(this.author());
    try {
      await this.meta.setLifecycleTransitions(this.classCode(), transitions, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      this.editing.set(false);
      this.reason.set('');
      this.ticket.set('');
      await this.load();
      this.saved.emit(done);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The lifecycle rules'));
    } finally {
      this.saving.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      const [states, all] = await Promise.all([this.api.lifecycleStates(), this.meta.lifecycleTransitions()]);
      this.states.set(states);
      this.all.set(all);
      this.loadError.set(null);
    } catch {
      this.loadError.set('The lifecycle rules could not be loaded.');
    }
  }
}
