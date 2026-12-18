import { DatePipe, NgTemplateOutlet } from '@angular/common';
import { Component, inject, signal, viewChild } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Delivery, NotifyEvent, Webhook, WebhookList } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { EVENT_TYPES, typeLabel } from './events-page';
import { errorText } from './format';
import { NotifyApi } from './notify-api';
import { OrganizationChoice, organizationChoices, partySaveError } from './party';
import { Dialog } from './ui/dialog';
import { Field, FieldControl } from './ui/field';
import { focusWhenDrawn } from './ui/later';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { OpenForm } from './ui/open-form';
import { PageHeader } from './ui/page-header';
import { Table, TableScroll } from './ui/table';

type EventType = NotifyEvent['type'];

/** The event types a new webhook listens to, until the person chooses others. */
const DEFAULT_TYPES: EventType[] = ['ci.created', 'ci.updated', 'ci.deleted'];

/** The short codes of a failed attempt, in words (the API keeps no answer). */
const ERRORS: Record<string, string> = {
  status: 'The receiver answered with an error',
  redirect: 'The receiver answered with a redirect, which Cairn does not follow',
  gone: 'The receiver answered 410: it no longer wants calls',
  timeout: 'No answer in time',
  connect: 'The connection was refused or failed',
  tls: 'The certificate of the receiver was refused',
  dns: 'The host name does not resolve',
  database_dns: 'The host name of the database does not resolve, so no call went out (it is tried again)',
  io: 'The connection broke',
  refused_host: 'The host is not allowed by the deployer',
  refused_address: 'The host resolves to an address that is never called',
  secret_missing: 'The secret is not set on the server',
  secret_bad: 'The secret is not in the form whsec_ followed by base64',
};

/** Why a webhook cannot be saved, in words; null when it can (the API checks the allow list of the deployer). */
export function webhookProblem(w: { code?: string; name: string; url: string; secret: string; previous: string; types: EventType[] }): string | null {
  if (w.code !== undefined && !/^[a-z][a-z0-9-]{0,39}$/.test(w.code.trim())) {
    return 'The code holds 1 to 40 small letters, digits or -, and starts with a letter.';
  }
  if (!w.name.trim()) {
    return 'Give the name.';
  }
  if (!/^https:\/\/[^/?#@\s]+([/?][^\s#]*)?$/i.test(w.url.trim())) {
    return 'The address must start with https://, and hold no user name, no space and no #.';
  }
  const secret = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}$/;
  if (!secret.test(w.secret.trim()) || (w.previous.trim() !== '' && !secret.test(w.previous.trim()))) {
    return 'The name of a secret holds letters, digits, _, . or -, and does not start with . or -.';
  }
  if (w.types.length === 0) {
    return 'Choose at least one type of event.';
  }
  return null;
}

/** The host of an address: the page shows only the host, as the path may hold a token. An address that does not
 * parse is not shown at all. */
export function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return '(invalid address)';
  }
}

/** The state of a webhook in words. */
export function webhookState(w: Pick<Webhook, 'enabled' | 'disabled_reason' | 'failing_since'>): string {
  if (!w.enabled) {
    if (w.disabled_reason === 'gone') {
      return 'Off: the receiver answered that it no longer wants calls';
    }
    if (w.disabled_reason === 'failing') {
      return 'Off: every call failed for 3 days';
    }
    return 'Off';
  }
  return w.failing_since ? 'On, failing' : 'On';
}

export function errorLabel(code: string | null): string {
  return code ? (ERRORS[code] ?? code) : '';
}

/**
 * The page "Webhooks" (`/webhooks`, roadmap 7.2, ADR 0071), in the Administration area: addresses outside Cairn that
 * get the events of an organization, signed with a secret that the deployer mounted. Each webhook is fed by a trigger
 * (event types and organization), made in the same form; the page "Triggers" sets the origins, the class and the
 * conditions, and more triggers per webhook. The last deliveries show their outcome; a failed one can be
 * sent again. Administrators only.
 */
@Component({
  selector: 'app-webhooks-page',
  imports: [DatePipe, NgTemplateOutlet, RouterLink, ChangeFields, Dialog, Field, FieldControl, Loading, Message, OpenForm, PageHeader, Table, TableScroll],
  host: { class: 'c-page--list' },
  styles: `
    :host .c-webhooks__types { display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); border: 0; margin: 0 0 var(--space-3); padding: 0; }
    :host .c-webhooks__types legend { font-weight: 600; margin-bottom: var(--space-2); padding: 0; }
  `,
  template: `
    <header appPageHeader heading="Webhooks">
      <ng-container ngProjectAs="[pageMeta]">
        <span>
          Addresses outside Cairn that get the events of an organization, within about a minute. Each call is signed with a secret
          that the deployer set up, and holds no value of an item: the receiver reads the item with its own access.
        </span>
      </ng-container>
    </header>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    @if (actionFailure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    }
    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (list(); as l) {
      @if (!l.on) {
        <p appMessage kind="warning" id="webhooks-off">Webhooks are off: the deployer has not allowed any host yet. No call goes out.</p>
      }
      @if (l.items.length === 0) {
        <p class="muted" id="webhooks-none">No webhook is set up.</p>
      } @else {
        <div appTableScroll label="Webhooks">
          <table appTable id="webhooks">
            <caption class="visually-hidden">Webhooks</caption>
            <thead>
              <tr>
                <th scope="col">Webhook</th>
                <th scope="col">Host</th>
                <th scope="col">Events</th>
                <th scope="col">State</th>
                <th scope="col" class="is-num">Waiting</th>
                <th scope="col" class="is-num">Failed</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              @for (w of l.items; track w.code) {
                <tr>
                  <th scope="row" class="c-table__primary">{{ w.name }} <span class="muted">· {{ w.code }}</span></th>
                  <td>{{ host(w.url) }}</td>
                  <td class="is-wrap">
                    @for (t of w.triggers; track t.code) {
                      <div>
                        {{ typesText(t.event_types) }} · {{ t.organization?.name ?? 'Every organization' }}
                        @if (!t.enabled) {
                          <span class="muted"> · off</span>
                        }
                      </div>
                    } @empty {
                      <span class="muted">No trigger</span>
                    }
                  </td>
                  <td>{{ state(w) }}</td>
                  <td class="is-num">{{ w.deliveries.queued }}</td>
                  <td class="is-num">{{ w.deliveries.failed }}</td>
                  <td>
                    @if (!changing() && !removing()) {
                      <button type="button" class="link" [id]="'deliveries-' + w.code" (click)="showDeliveries(w)" [attr.aria-label]="'Deliveries of ' + w.name">Deliveries</button>
                      <button type="button" class="link" [id]="'test-' + w.code" (click)="sendTest(w)" [disabled]="busy() || !w.enabled" [attr.aria-label]="'Send a test to ' + w.name">Send a test</button>
                      <button type="button" class="link" [id]="'change-' + w.code" (click)="askChange(w)" [attr.aria-label]="'Change the webhook ' + w.name">Change</button>
                      <button type="button" class="link" [id]="'remove-' + w.code" (click)="askRemove(w)" [attr.aria-label]="'Remove the webhook ' + w.name">Remove</button>
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        </div>
        <p class="muted" id="webhooks-triggers">To send only some origins, a class or the items that fit conditions, or to call a webhook from more triggers, use the page <a routerLink="/triggers">Triggers</a>.</p>
      }

      @if (shown(); as w) {
        <section aria-labelledby="deliveries-title">
          <h2 id="deliveries-title" tabindex="-1">Last deliveries of {{ w.name }}</h2>
          @if (deliveries(); as items) {
            @if (items.length === 0) {
              <p class="muted" id="deliveries-none">No delivery yet.</p>
            } @else {
              <div appTableScroll label="Deliveries">
                <table appTable id="deliveries">
                  <caption class="visually-hidden">Deliveries, newest first</caption>
                  <thead>
                    <tr>
                      <th scope="col" class="is-num">Delivery</th>
                      <th scope="col">Made (UTC)</th>
                      <th scope="col">What</th>
                      <th scope="col">State</th>
                      <th scope="col" class="is-num">Attempts</th>
                      <th scope="col">Last answer</th>
                      <th scope="col">Next attempt (UTC)</th>
                      <th scope="col"><span class="visually-hidden">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    @for (d of items; track d.id) {
                      <tr>
                        <td class="is-num">{{ d.id }}</td>
                        <td>{{ d.created_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC' }}</td>
                        <td>{{ d.test ? 'Test' : d.events + (d.events === 1 ? ' event' : ' events') }}@if (d.organization; as o) { · {{ o.name ?? '—' }} }</td>
                        <td>{{ deliveryState(d) }}</td>
                        <td class="is-num">{{ d.attempts }}</td>
                        <td class="is-wrap">{{ answer(d) }}</td>
                        <td>{{ d.next_attempt_at ? (d.next_attempt_at | date: 'yyyy-MM-dd HH:mm:ss' : 'UTC') : '—' }}</td>
                        <td>
                          @if (d.state === 'failed') {
                            <button type="button" class="link" [id]="'retry-' + d.id" (click)="retry(w, d)" [disabled]="busy()" [attr.aria-label]="'Retry delivery ' + d.id">Retry</button>
                          }
                        </td>
                      </tr>
                    }
                  </tbody>
                </table>
              </div>
            }
          } @else {
            <p appLoading>Loading…</p>
          }
        </section>
      }

      @if (changing(); as w) {
        <dialog appDialog labelledby="hook-change-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="saveChange($event, w)" novalidate aria-labelledby="hook-change-title">
            <h2 id="hook-change-title" tabindex="-1">Change the webhook {{ w.name }}</h2>
            <ng-container *ngTemplateOutlet="fields; context: { p: 'hc' }" />
            <label class="c-check"><input type="checkbox" id="hc-enabled" [checked]="enabled()" (change)="enabled.set(!enabled())" /><span>On: events are sent to it</span></label>
            <app-change-fields prefix="hcc" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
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
      @if (removing(); as w) {
        <dialog appDialog labelledby="hook-remove-title" (cancelled)="close()">
          <form class="edit confirm" (submit)="remove($event, w)" novalidate aria-labelledby="hook-remove-title">
            <h2 id="hook-remove-title" tabindex="-1">Remove the webhook {{ w.name }}?</h2>
            <p>Its triggers and its deliveries go too, also those still waiting. To stop the calls for a while, turn it off instead.</p>
            <app-change-fields prefix="hr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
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
        <app-open-form label="Add a webhook" buttonId="hook-add-open">
          <ng-template>
            <form class="edit" (submit)="add($event)" novalidate aria-labelledby="hook-add-title">
              <h2 id="hook-add-title">Add a webhook</h2>
              <div appField label="Code" for="ha-code" hint="Small letters, digits or -, for example ticket-tool. It never changes.">
                <input id="ha-code" appControl #hcode maxlength="40" [value]="code()" (input)="code.set(hcode.value)" />
              </div>
              <ng-container *ngTemplateOutlet="fields; context: { p: 'ha' }" />
              <app-change-fields prefix="hac" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              @if (failure(); as message) {
                <p class="message error" role="alert">{{ message }}</p>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Add webhook</button>
                <button type="button" (click)="cancelAdd()">Cancel</button>
              </div>
            </form>
          </ng-template>
        </app-open-form>
      }
    } @else {
      <p appLoading>Loading…</p>
    }

    <ng-template #fields let-p="p">
      <div appField label="Name" [for]="p + '-name'" hint="For example: Ticket tool of Retail">
        <input [id]="p + '-name'" appControl #hn maxlength="200" [value]="name()" (input)="name.set(hn.value)" />
      </div>
      <div appField label="Address" [for]="p + '-url'" hint="An https address on a host that the deployer allows">
        <input [id]="p + '-url'" appControl #hu type="url" maxlength="2000" [value]="url()" (input)="url.set(hu.value)" />
      </div>
      <div appField label="Secret name" [for]="p + '-secret'" hint="The name of the secret that the deployer mounted for this webhook; never the secret itself">
        <input [id]="p + '-secret'" appControl #hs maxlength="200" autocomplete="off" [value]="secret()" (input)="secret.set(hs.value)" />
      </div>
      <div appField label="Previous secret name" [for]="p + '-previous'" [optional]="true" hint="While you change the secret, calls are signed with both">
        <input [id]="p + '-previous'" appControl #hp maxlength="200" autocomplete="off" [value]="previous()" (input)="previous.set(hp.value)" />
      </div>
      <fieldset class="c-webhooks__types">
        <legend>Events to send</legend>
        @for (t of types; track t.value) {
          <label class="c-check"><input type="checkbox" [id]="p + '-type-' + t.value" [checked]="chosen().includes(t.value)" (change)="toggle(t.value)" /><span>{{ t.label }}</span></label>
        }
      </fieldset>
      <div appField label="Organization" [for]="p + '-org'" hint="The events of this organization and of those under it. An event of another organization is never sent.">
        <select [id]="p + '-org'" appControl #ho (change)="org.set(ho.value)">
          <option value="" [selected]="org() === ''">Every organization</option>
          @for (o of orgs(); track o.id) {
            <option [value]="o.id" [selected]="org() === o.id">{{ o.label }}</option>
          }
        </select>
      </div>
    </ng-template>
  `,
})
export class WebhooksPage {
  private readonly api = inject(NotifyApi);
  private readonly parties = inject(ApiService);
  private readonly writer = inject(Author);
  private readonly adder = viewChild(OpenForm);

  protected readonly types = EVENT_TYPES;
  protected readonly host = hostOf;
  protected readonly state = webhookState;
  protected readonly list = signal<WebhookList | null>(null);
  protected readonly orgs = signal<OrganizationChoice[]>([]);
  protected readonly error = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly actionFailure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly changing = signal<Webhook | null>(null);
  protected readonly removing = signal<Webhook | null>(null);
  protected readonly shown = signal<Webhook | null>(null);
  protected readonly deliveries = signal<Delivery[] | null>(null);
  protected readonly code = signal('');
  protected readonly name = signal('');
  protected readonly url = signal('');
  protected readonly secret = signal('');
  protected readonly previous = signal('');
  protected readonly chosen = signal<EventType[]>([...DEFAULT_TYPES]);
  protected readonly org = signal('');
  protected readonly enabled = signal(true);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  constructor() {
    void this.load();
    void organizationChoices(this.parties).then((choices) => this.orgs.set(choices));
  }

  protected typesText(types: string[]): string {
    return types.map(typeLabel).join(', ');
  }

  protected toggle(type: EventType): void {
    const now = this.chosen();
    this.chosen.set(now.includes(type) ? now.filter((t) => t !== type) : EVENT_TYPES.map((t) => t.value).filter((t) => t === type || now.includes(t)));
  }

  protected deliveryState(d: Delivery): string {
    if (d.state === 'sent') {
      return 'Sent';
    }
    if (d.state === 'failed') {
      return 'Failed';
    }
    return d.attempts === 0 ? 'Waiting' : 'Waiting to be sent again';
  }

  protected answer(d: Delivery): string {
    const parts = [d.last_status ? `HTTP ${d.last_status}` : '', errorLabel(d.last_error)].filter((p) => p);
    return parts.join(': ') || '—';
  }

  /** Puts the values of webhook `w` (or empty ones) in the fields; `keepDone` keeps the message of the last action. */
  private fill(w: Webhook | null, keepDone = false): void {
    const trigger = w?.triggers.find((t) => t.code === w.code) ?? w?.triggers[0] ?? null;
    this.code.set('');
    this.name.set(w?.name ?? '');
    this.url.set(w?.url ?? '');
    this.secret.set(w?.secret_name ?? '');
    this.previous.set(w?.previous_secret_name ?? '');
    this.chosen.set(trigger ? [...trigger.event_types] : w ? [] : [...DEFAULT_TYPES]);
    this.org.set(trigger?.organization?.id ?? '');
    this.enabled.set(w?.enabled ?? true);
    this.failure.set(null);
    if (!keepDone) {
      this.done.set(null);
    }
  }

  protected askChange(w: Webhook): void {
    this.fill(w);
    this.changing.set(w);
    focusWhenDrawn('hook-change-title');
  }

  protected askRemove(w: Webhook): void {
    this.fill(null);
    this.removing.set(w);
    focusWhenDrawn('hook-remove-title');
  }

  protected close(): void {
    const w = this.changing() ?? this.removing();
    this.changing.set(null);
    this.removing.set(null);
    this.failure.set(null);
    if (w) {
      focusWhenDrawn(`change-${w.code}`);
    }
  }

  protected cancelAdd(): void {
    this.fill(null);
    this.adder()?.close();
  }

  private fields(code?: string) {
    return { code, name: this.name(), url: this.url(), secret: this.secret(), previous: this.previous(), types: this.chosen() };
  }

  protected async add(event: Event): Promise<void> {
    event.preventDefault();
    const fields = this.fields(this.code());
    const problem = webhookProblem(fields);
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const body = {
      code: this.code().trim(),
      name: fields.name.trim(),
      url: fields.url.trim(),
      secret_name: fields.secret.trim(),
      previous_secret_name: fields.previous.trim() || null,
      trigger: { event_types: this.chosen(), organization_id: this.org() || null },
    };
    if (await this.run(() => this.api.addWebhook(body, this.change()), `${body.name} is added.`, 'The webhook')) {
      this.fill(null, true);
      this.adder()?.close();
    }
  }

  protected async saveChange(event: Event, w: Webhook): Promise<void> {
    event.preventDefault();
    const fields = this.fields();
    const problem = webhookProblem(fields);
    if (problem) {
      this.failure.set(problem);
      return;
    }
    const body = {
      name: fields.name.trim(),
      url: fields.url.trim(),
      secret_name: fields.secret.trim(),
      previous_secret_name: fields.previous.trim() || null,
      enabled: this.enabled(),
      row_version: w.row_version,
    };
    const trigger = w.triggers.find((t) => t.code === w.code) ?? w.triggers[0] ?? null;
    const events = { event_types: this.chosen(), organization_id: this.org() || null };
    const write = async () => {
      await this.api.updateWebhook(w.code, body, this.change());
      if (trigger) {
        await this.api.updateTrigger(trigger.code, { ...events, row_version: trigger.row_version }, this.change());
      } else {
        await this.api.addTrigger({ code: w.code, name: body.name, webhook: w.code, ...events }, this.change());
      }
    };
    if (await this.run(write, `${body.name} is saved.`, 'The webhook')) {
      this.close();
    }
  }

  protected async remove(event: Event, w: Webhook): Promise<void> {
    event.preventDefault();
    if (await this.run(() => this.api.removeWebhook(w.code, this.change()), `${w.name} is removed.`, 'The removal')) {
      this.removing.set(null);
      if (this.shown()?.code === w.code) {
        this.shown.set(null);
      }
      focusWhenDrawn('hook-add-open');
    }
  }

  protected async sendTest(w: Webhook): Promise<void> {
    const message = `A test call to ${w.name} is queued. It goes out within about a minute: its outcome shows in the deliveries.`;
    if (await this.run(() => this.api.testWebhook(w.code, this.change()), message, 'The test', false)) {
      await this.showDeliveries(w, false);
    }
  }

  protected async retry(w: Webhook, d: Delivery): Promise<void> {
    if (await this.run(() => this.api.retry(w.code, d.id, this.change()), `Delivery ${d.id} is queued again.`, 'The retry', false)) {
      await this.showDeliveries(w, false);
    }
  }

  protected async showDeliveries(w: Webhook, focus = true): Promise<void> {
    this.shown.set(w);
    this.deliveries.set(null);
    if (focus) {
      focusWhenDrawn('deliveries-title');
    }
    try {
      const page = await this.api.deliveries(w.code, { limit: 50 });
      if (this.shown()?.code === w.code) {
        this.deliveries.set(page.items);
      }
    } catch (e) {
      this.deliveries.set([]);
      this.actionFailure.set(errorText(e instanceof ApiError ? e.status : null, 'The deliveries'));
    }
  }

  private change(): Change {
    this.writer.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string, what: string, inForm = true): Promise<boolean> {
    if (this.busy()) {
      return false;
    }
    this.busy.set(true);
    this.failure.set(null);
    this.actionFailure.set(null);
    this.done.set(null);
    try {
      await write();
      this.reason.set('');
      this.ticket.set('');
      await this.load();
      this.done.set(done);
      return true;
    } catch (e) {
      const text = partySaveError(e, what, 'a webhook or a trigger with this code exists already.');
      if (inForm) {
        this.failure.set(text);
      } else {
        this.actionFailure.set(text);
      }
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  private async load(): Promise<void> {
    try {
      this.list.set(await this.api.webhooks());
      this.error.set(null);
    } catch (e) {
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The webhooks'));
    }
  }
}
