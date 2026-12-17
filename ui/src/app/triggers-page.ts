import { NgTemplateOutlet } from '@angular/common';
import { Component, computed, effect, inject, signal, untracked, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Condition, NotifyTrigger, SearchQuery, TriggerIn, TriggerPatch, Webhook } from './api';
import { ApiError, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { ConditionBuilder } from './condition-builder';
import { EVENT_TYPES, EventType, typeLabel } from './events-page';
import { FilterData, clearUnknown } from './filter-data';
import { errorText } from './format';
import { NotifyApi } from './notify-api';
import { partySaveError } from './party';
import { SearchApi } from './search-api';
import { GroupNode, Places, conditionWords, emptyState, fromQuery, linkOptions, missing, newGroup, placeError, toQuery } from './search-query';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { OpenForm } from './ui/open-form';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';

export type TriggerOrigin = NotifyTrigger['origins'][number];

/** The origins of a change, in the words of the page. Sync is off by default: a first sync changes every item. */
export const ORIGIN_CHOICES: { value: TriggerOrigin; label: string }[] = [
  { value: 'ui', label: 'Web UI' },
  { value: 'api', label: 'API' },
  { value: 'csv', label: 'CSV import' },
  { value: 'job', label: 'Job' },
  { value: 'sync', label: 'Sync (connector runs)' },
];

const DEFAULT_ORIGINS: TriggerOrigin[] = ['ui', 'api', 'csv', 'job'];
const DEFAULT_TYPES: EventType[] = ['ci.created', 'ci.updated', 'ci.deleted'];

/** Why a trigger cannot be saved, in words; null when it can (the server checks the condition with the engine). */
export function triggerProblem(t: { code?: string; name: string; types: string[]; origins: string[]; webhook: string }): string | null {
  if (t.code !== undefined && !/^[a-z][a-z0-9-]{0,39}$/.test(t.code.trim())) {
    return 'The code holds 1 to 40 small letters, digits or -, and starts with a letter.';
  }
  if (!t.name.trim()) {
    return 'Give the name.';
  }
  if (t.types.length === 0) {
    return 'Choose at least one type of event.';
  }
  if (t.origins.length === 0) {
    return 'Choose at least one origin.';
  }
  if (!t.webhook) {
    return 'Choose the webhook to call.';
  }
  return null;
}

/** The state of a trigger in words: off, needs a fix (with why), or on. */
export function triggerState(t: Pick<NotifyTrigger, 'enabled' | 'state' | 'problem'>): string {
  if (t.state === 'needs_fix') {
    const why = t.problem ? `: ${t.problem.charAt(0).toUpperCase()}${t.problem.slice(1)}` : '';
    return `Needs a fix${why}`;
  }
  return t.enabled ? 'On' : 'Off';
}

export function originsText(origins: readonly string[]): string {
  return ORIGIN_CHOICES.filter((o) => origins.includes(o.value))
    .map((o) => o.label)
    .join(', ');
}

/** The same JSON value, whatever the order of the keys (the server gives the keys of a condition in its own order). */
export function sameJson(a: unknown, b: unknown): boolean {
  const sorted = (v: unknown): unknown =>
    Array.isArray(v)
      ? v.map(sorted)
      : v !== null && typeof v === 'object'
        ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, sorted((v as Record<string, unknown>)[k])]))
        : v;
  return JSON.stringify(sorted(a)) === JSON.stringify(sorted(b));
}

/**
 * The page "Triggers" (`/triggers`, roadmap 7.2, ADR 0072), in the Administration area: when events of these types,
 * from these origins, happen in this organization (and those under it) to an item of this class that fits the
 * conditions, call this webhook. The conditions use the condition builder of the search screen. A trigger whose
 * condition no longer fits the model says "Needs a fix" and is skipped until it is changed. Administrators only.
 */
@Component({
  selector: 'app-triggers-page',
  imports: [NgTemplateOutlet, RouterLink, ChangeFields, ConditionBuilder, Dialog, Field, FieldControl, Loading, Message, OpenForm, PageHeader, Table, TableScroll],
  host: { class: 'c-page--list' },
  providers: [FilterData],
  styles: `
    :host .c-triggers__choices { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); border: 0; margin: 0 0 var(--space-3); padding: 0; }
    :host .c-triggers__choices legend { font-weight: 600; margin-bottom: var(--space-2); padding: 0; }
    :host .c-triggers__conditions { border: 0; margin: 0 0 var(--space-3); padding: 0; min-width: 0; }
    :host .c-triggers__conditions > legend { font-weight: 600; padding: 0; color: var(--text-strong); }
    :host .c-triggers__sentence { margin: 0 0 var(--space-3); padding: var(--space-2) var(--space-3); border-left: var(--stroke-2) solid var(--border-control); background: var(--bg-sunken); }
  `,
  template: `
    <header appPageHeader heading="Triggers">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          When events of these types happen to the items of an organization, call a webhook. An event of another organization never reaches
          it. The conditions are tested on the item as it is when the event is sent.
        </span>
      </ng-container>
    </header>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as items) {
      @if (items.length === 0) {
        <p class="muted" id="triggers-none">No trigger is set up.</p>
      } @else {
        <div appTableScroll label="Triggers">
          <table appTable id="triggers">
            <caption class="visually-hidden">Triggers</caption>
            <thead>
              <tr>
                <th scope="col">Trigger</th>
                <th scope="col">Events</th>
                <th scope="col">Items</th>
                <th scope="col">Webhook</th>
                <th scope="col">State</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              @for (t of items; track t.code) {
                <tr>
                  <th scope="row" class="c-table__primary">{{ t.name }} <span class="muted">· {{ t.code }}</span></th>
                  <td class="is-wrap">
                    {{ typesText(t.event_types) }}
                    <div class="muted">From: {{ originsOf(t.origins) }}</div>
                  </td>
                  <td class="is-wrap">
                    {{ t.organization?.name ?? 'Every organization' }} · {{ t.class_label ?? (t.class_code ? t.class_code : 'Every class') }}
                    @if (t.condition) {
                      <div class="muted">Only the items that fit its conditions</div>
                    }
                  </td>
                  <td>{{ t.webhook ?? '—' }}</td>
                  <td class="is-wrap">{{ state(t) }}</td>
                  <td>
                    @if (!changing() && !removing()) {
                      <button type="button" class="link" [id]="'change-' + t.code" (click)="askChange(t)" [attr.aria-label]="'Change the trigger ' + t.name">Change</button>
                      <button type="button" class="link" [id]="'remove-' + t.code" (click)="askRemove(t)" [attr.aria-label]="'Remove the trigger ' + t.name">Remove</button>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      }

      @if (changing(); as t) {
        <dialog appDialog labelledby="trigger-change-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="saveChange($event, t)" novalidate aria-labelledby="trigger-change-title">
            <h2 id="trigger-change-title" tabindex="-1">Change the trigger {{ t.name }}</h2>
            <ng-container *ngTemplateOutlet="fields; context: { p: 'tc' }" />
            <label class="c-check"><input type="checkbox" id="tc-enabled" [checked]="enabled()" (change)="enabled.set(!enabled())" /><span>On: its events are sent</span></label>
            <app-change-fields prefix="tcc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Save</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (removing(); as t) {
        <dialog appDialog labelledby="trigger-remove-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="remove($event, t)" novalidate aria-labelledby="trigger-remove-title">
            <h2 id="trigger-remove-title" tabindex="-1">Remove the trigger {{ t.name }}?</h2>
            <p>Its deliveries stay. To stop it for a while, turn it off instead.</p>
            <app-change-fields prefix="tr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            @if (failure(); as message) {
              <p class="message error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="danger" [disabled]="busy()">Remove</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        </dialog>
      }
      @if (!changing() && !removing()) {
        @if (hooks().length === 0) {
          <p class="muted" id="triggers-no-webhook">A trigger calls a webhook: <a routerLink="/webhooks">add a webhook</a> first.</p>
        } @else {
          <app-open-form label="Add a trigger" buttonId="trigger-add-open" (openChange)="opened($event)">
            <ng-template>
              <form class="edit" (submit)="add($event)" novalidate aria-labelledby="trigger-add-title">
                <h2 id="trigger-add-title">Add a trigger</h2>
                <div appField label="Code" for="ta-code" hint="Small letters, digits or -, for example critical-apps. It never changes.">
                  <input id="ta-code" appControl #tcode maxlength="40" [value]="code()" (input)="code.set(tcode.value)" />
                </div>
                <ng-container *ngTemplateOutlet="fields; context: { p: 'ta' }" />
                <app-change-fields prefix="tac" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
                @if (failure(); as message) {
                  <p class="message error" role="alert">{{ message }}</p>
                }
                <div class="actions">
                  <button type="submit" class="primary" [disabled]="busy()">Add trigger</button>
                  <button type="button" (click)="cancelAdd()">Cancel</button>
                </div>
              </form>
            </ng-template>
          </app-open-form>
        }
      }
    } @else {
      <p appLoading>Loading…</p>
    }

    <ng-template #fields let-p="p">
      <div appField label="Name" [for]="p + '-name'" hint="For example: Critical applications of Retail">
        <input [id]="p + '-name'" appControl #tn maxlength="200" [value]="name()" (input)="name.set(tn.value)" />
      </div>
      <div appField label="Description" [for]="p + '-description'" [optional]="true">
        <textarea [id]="p + '-description'" appControl #td maxlength="2000" rows="2" [value]="description()" (input)="description.set(td.value)"></textarea>
      </div>
      <fieldset class="c-triggers__choices">
        <legend>Events to send</legend>
        @for (t of types; track t.value) {
          <label class="c-check"><input type="checkbox" [id]="p + '-type-' + t.value" [checked]="chosen().includes(t.value)" (change)="toggleType(t.value)" /><span>{{ t.label }}</span></label>
        }
      </fieldset>
      <fieldset class="c-triggers__choices">
        <legend>From changes made by</legend>
        @for (o of originChoices; track o.value) {
          <label class="c-check"><input type="checkbox" [id]="p + '-origin-' + o.value" [checked]="origins().includes(o.value)" (change)="toggleOrigin(o.value)" /><span>{{ o.label }}</span></label>
        }
      </fieldset>
      <div appField label="Organization" [for]="p + '-org'" hint="The events of this organization and of those under it. An event of another organization is never sent.">
        <select [id]="p + '-org'" appControl #to (change)="org.set(to.value)">
          <option value="" [selected]="org() === ''">Every organization</option>
          @for (o of data.orgs(); track o.id) {
            <option [value]="o.id" [selected]="org() === o.id">{{ o.label }}</option>
          }
        </select>
      </div>
      <div appField label="Class" [for]="p + '-class'" hint="Items of this class and of its subclasses">
        <select [id]="p + '-class'" appControl #tk (change)="onClass(tk.value)">
          <option value="" [selected]="cls() === ''">Every class</option>
          @for (c of data.classChoices(); track c.code) {
            <option [value]="c.code" [selected]="c.code === cls()" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
          }
        </select>
      </div>
      <fieldset class="c-triggers__conditions">
        <legend>Only the items that fit these conditions</legend>
        <app-condition-builder [prefix]="p + 'q'" [root]="root()" [cls]="cls()" [version]="rev()" [errors]="nodeErrors()" (changed)="changed()" (removed)="dropError($event)" />
      </fieldset>
      <p class="c-triggers__sentence" [id]="p + '-words'">{{ words() }}</p>
      <div appField label="Webhook" [for]="p + '-webhook'" hint="Where the events are sent">
        <select [id]="p + '-webhook'" appControl #tw (change)="webhook.set(tw.value)">
          <option value="" [selected]="webhook() === ''">Choose a webhook</option>
          @for (w of hooks(); track w.code) {
            <option [value]="w.code" [selected]="webhook() === w.code">{{ w.name }}</option>
          }
        </select>
      </div>
    </ng-template>
  `,
})
export class TriggersPage {
  protected readonly data = inject(FilterData);
  private readonly api = inject(NotifyApi);
  private readonly searchApi = inject(SearchApi);
  private readonly writer = inject(Author);
  private readonly adder = viewChild(OpenForm);

  protected readonly types = EVENT_TYPES;
  protected readonly originChoices = ORIGIN_CHOICES;
  protected readonly state = triggerState;
  protected readonly originsOf = originsText;
  protected readonly list = signal<NotifyTrigger[] | null>(null);
  protected readonly hooks = signal<Webhook[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly changing = signal<NotifyTrigger | null>(null);
  protected readonly removing = signal<NotifyTrigger | null>(null);
  protected readonly code = signal('');
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly chosen = signal<EventType[]>([...DEFAULT_TYPES]);
  protected readonly origins = signal<TriggerOrigin[]>([...DEFAULT_ORIGINS]);
  protected readonly org = signal('');
  protected readonly cls = signal('');
  protected readonly webhook = signal('');
  protected readonly enabled = signal(true);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  /** The conditions, changed in place by the builder; `rev` says that they changed. */
  private conditionRoot: GroupNode = newGroup();
  protected readonly rev = signal(0);
  protected readonly nodeErrors = signal<Map<number, string>>(new Map());

  protected readonly words = computed(() => {
    this.rev();
    const root = this.conditionRoot;
    const what = conditionWords(root, this.data.names(root, this.data.contexts(root, this.cls())));
    return what ? `Only the items that match: ${what}.` : 'Every item: add a condition to keep only some items.';
  });

  constructor() {
    void this.load();
    // The fields of the class of the trigger, for the condition builder.
    effect(() => {
      this.rev();
      const cls = this.cls();
      untracked(() => this.data.loadFields(cls || this.data.rootClass()));
    });
  }

  protected root(): GroupNode {
    this.rev();
    return this.conditionRoot;
  }

  protected changed(): void {
    this.rev.update((n) => n + 1);
  }

  protected dropError(key: number): void {
    this.nodeErrors.update((all) => {
      const next = new Map(all);
      next.delete(key);
      return next;
    });
  }

  protected typesText(types: string[]): string {
    return types.map(typeLabel).join(', ');
  }

  protected toggleType(type: EventType): void {
    const now = this.chosen();
    this.chosen.set(now.includes(type) ? now.filter((t) => t !== type) : EVENT_TYPES.map((t) => t.value).filter((t) => t === type || now.includes(t)));
  }

  protected toggleOrigin(origin: TriggerOrigin): void {
    const now = this.origins();
    this.origins.set(now.includes(origin) ? now.filter((o) => o !== origin) : ORIGIN_CHOICES.map((o) => o.value).filter((o) => o === origin || now.includes(o)));
  }

  /** A new class: the conditions on fields and links it does not have start again. */
  protected async onClass(value: string): Promise<void> {
    this.cls.set(value);
    this.changed();
    const code = value || this.data.rootClass();
    try {
      const fields = await this.data.fieldsNow(code);
      if (this.cls() !== value) {
        return;
      }
      const mm = this.data.metamodel();
      clearUnknown(this.conditionRoot, fields, mm ? linkOptions(mm, [code]) : null);
      this.changed();
    } catch {
      // the fields cannot be read now: the check before the save says what is wrong
    }
  }

  /** Puts the values of trigger `t` (or those of a new one) in the fields. */
  protected fill(t: NotifyTrigger | null, keepDone = false): void {
    this.code.set('');
    this.name.set(t?.name ?? '');
    this.description.set(t?.description ?? '');
    this.chosen.set(t ? [...t.event_types] : [...DEFAULT_TYPES]);
    this.origins.set(t ? [...t.origins] : [...DEFAULT_ORIGINS]);
    this.org.set(t?.organization?.id ?? '');
    this.cls.set(t?.class_code ?? '');
    this.webhook.set(t?.webhook ?? (this.hooks().length === 1 ? this.hooks()[0].code : ''));
    this.enabled.set(t?.enabled ?? true);
    this.conditionRoot = t?.condition ? fromQuery({ v: 1, where: t.condition as Condition }).root : newGroup();
    this.nodeErrors.set(new Map());
    this.failure.set(null);
    if (!keepDone) {
      this.done.set(null);
    }
    this.changed();
  }

  /** A new form starts from the values of a new trigger. */
  protected opened(open: boolean): void {
    if (open) {
      this.fill(null);
    }
  }

  protected askChange(t: NotifyTrigger): void {
    this.fill(t);
    this.changing.set(t);
    focusWhenDrawn('trigger-change-title');
  }

  protected askRemove(t: NotifyTrigger): void {
    this.failure.set(null);
    this.done.set(null);
    this.removing.set(t);
    focusWhenDrawn('trigger-remove-title');
  }

  protected close(): void {
    const t = this.changing() ?? this.removing();
    this.changing.set(null);
    this.removing.set(null);
    this.failure.set(null);
    if (t) {
      focusWhenDrawn(`change-${t.code}`);
    }
  }

  protected cancelAdd(): void {
    this.fill(null);
    this.adder()?.close();
  }

  /** The conditions as the server takes them, or null when there is none. */
  private conditionOut(places?: Places): Condition | null {
    return toQuery({ ...emptyState(), root: this.conditionRoot }, places).where ?? null;
  }

  /** The conditions are complete and the engine takes them; else their messages are on the conditions. */
  private async conditionsOk(): Promise<{ ok: boolean; condition: Condition | null }> {
    const gaps = missing({ ...emptyState(), root: this.conditionRoot });
    this.nodeErrors.set(gaps);
    if (gaps.size > 0) {
      this.failure.set('Some conditions are not complete. See the messages under them.');
      return { ok: false, condition: null };
    }
    const places: Places = new Map();
    const condition = this.conditionOut(places);
    if (!condition) {
      return { ok: true, condition: null };
    }
    const query: SearchQuery = { v: 1, ...(this.cls() ? { class: this.cls() } : {}), include_obsolete: true, where: condition };
    try {
      const checked = await this.searchApi.check(query);
      if (checked.valid) {
        return { ok: true, condition };
      }
      const nodes = new Map<number, string>();
      let general: string | null = null;
      for (const e of checked.errors) {
        const placed = placeError(e, places);
        if (placed.key !== null && placed.key !== this.conditionRoot.key) {
          nodes.set(placed.key, placed.message);
        } else {
          general ??= placed.message;
        }
      }
      this.nodeErrors.set(nodes);
      this.failure.set(general ?? 'The conditions do not fit the model. See the messages on them.');
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The conditions could not be checked'));
    }
    return { ok: false, condition: null };
  }

  private fields(code?: string) {
    return { code, name: this.name(), types: this.chosen(), origins: this.origins(), webhook: this.webhook() };
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const problem = triggerProblem(this.fields(this.code()));
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const checked = await this.conditionsOk();
    if (!checked.ok) {
      return;
    }
    const body: TriggerIn = {
      code: this.code().trim(),
      name: this.name().trim(),
      description: this.description().trim() || null,
      event_types: this.chosen(),
      origins: this.origins(),
      organization_id: this.org() || null,
      class_code: this.cls() || null,
      condition: checked.condition,
      webhook: this.webhook(),
    };
    if (await this.run(() => this.api.addTrigger(body, this.change()), `${body.name} is added.`)) {
      this.fill(null, true);
      this.adder()?.close();
    }
  }

  protected async saveChange(event: Event, t: NotifyTrigger): Promise<void> {
    event.preventDefault();
    const problem = triggerProblem(this.fields());
    if (problem) {
      this.failure.set(problem);
      return;
    }
    // The class and the condition as they were: no check, so a trigger that needs a fix can be renamed or switched off.
    const condition = this.conditionOut();
    const same = (this.cls() || null) === t.class_code && sameJson(condition, t.condition ?? null);
    if (same) {
      this.nodeErrors.set(new Map());
    }
    const checked = same ? { ok: true, condition } : await this.conditionsOk();
    if (!checked.ok) {
      return;
    }
    const body: TriggerPatch = {
      name: this.name().trim(),
      description: this.description().trim() || null,
      event_types: this.chosen(),
      origins: this.origins(),
      organization_id: this.org() || null,
      webhook: this.webhook(),
      enabled: this.enabled(),
      row_version: t.row_version,
    };
    // The class and the condition are sent only when they changed: a trigger that needs a fix stays so until they do.
    if ((this.cls() || null) !== t.class_code) {
      body.class_code = this.cls() || null;
    }
    if (!sameJson(checked.condition, t.condition ?? null)) {
      body.condition = checked.condition;
    }
    if (await this.run(() => this.api.updateTrigger(t.code, body, this.change()), `${body.name} is saved.`)) {
      this.changing.set(null);
      focusWhenDrawn(`change-${t.code}`);
    }
  }

  protected async remove(event: Event, t: NotifyTrigger): Promise<void> {
    event.preventDefault();
    if (await this.run(() => this.api.removeTrigger(t.code, this.change()), `${t.name} is removed.`)) {
      this.removing.set(null);
      focusWhenDrawn('trigger-add-open');
    }
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.failure.set(null);
    this.done.set(null);
    try {
      await write();
      this.reason.set('');
      this.ticket.set('');
      await this.load();
      this.done.set(done);
      return true;
    } catch (e) {
      this.failure.set(partySaveError(e, 'The trigger', 'a trigger with this code exists already.'));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      const [triggers, hooks] = await Promise.all([this.api.triggers(), this.api.webhooks()]);
      this.list.set(triggers.items);
      this.hooks.set(hooks.items);
      this.error.set(null);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The triggers'));
    }
  }
}
