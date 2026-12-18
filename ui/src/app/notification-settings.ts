import { Component, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { NotificationChannels, NotificationSettings, NotificationSettingsIn } from './api';
import { ApiError } from './api.service';
import { Auth } from './auth';
import { errorText } from './format';
import { NotificationSettingsApi } from './notification-settings-api';
import { Facts } from './ui/facts';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Section } from './ui/section';

/** How the mail server is reached, in words. */
const TLS_TEXT: Record<string, string> = {
  starttls: 'STARTTLS',
  tls: 'TLS from the start',
  none: 'no TLS (a server on the same machine)',
};

/** The mail server of the deployer in one line, or why there is none. */
export function emailChannelText(c: NotificationChannels['email']): string {
  if (!c.set_up || !c.host) {
    return 'Not set up: the deployer sets the mail server of Cairn.';
  }
  const how = c.tls ? (TLS_TEXT[c.tls] ?? c.tls) : '';
  const login = c.sign_in ? ', with a sign-in' : '';
  return `${c.host}:${c.port ?? ''}, ${how}${login}, from ${c.sender ?? ''}`;
}

/** The hosts webhooks may call, in one line, or why none. */
export function webhookChannelText(w: NotificationChannels['webhooks']): string {
  if (!w.on || w.allowed_hosts.length === 0) {
    return 'Off: the deployer has not allowed any host.';
  }
  return `${w.allowed_hosts.join(', ')} (ports ${w.allowed_ports.join(', ')})`;
}

/** The message of an error answer of the API (its `detail`), else a plain one. */
function detailOf(e: unknown, fallback: string): string {
  const body = e instanceof ApiError ? e.body : null;
  const detail = body && typeof body === 'object' && 'detail' in body ? (body as { detail: unknown }).detail : null;
  if (typeof detail === 'string' && detail) {
    return detail.charAt(0).toUpperCase() + detail.slice(1) + '.';
  }
  return fallback;
}

/**
 * The page "Notification settings" (`/notification-settings`, ADR 0074). For every person: which notifications also
 * come by email, and the language of the emails. With no mail server it says "Email is not set up". For an
 * administrator: what the deployer set up (the mail server, the hosts webhooks may call, the address of Cairn for
 * the links) and a test email to themselves. Reached from the bell panel, the page "Notifications" and the
 * Administration area; loaded on first use.
 */
@Component({
  selector: 'app-notification-settings',
  imports: [RouterLink, Facts, FormActions, Loading, Message, PageHeader, Section],
  styles: `
    :host .c-notify-settings__set { display: grid; gap: var(--space-2); margin: 0 0 var(--space-4); padding: 0; border: 0; }
    :host .c-notify-settings__set legend { margin-bottom: var(--space-2); padding: 0; font-weight: 600; }
  `,
  template: `
    <header appPageHeader heading="Notification settings">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Cairn tells you about your items under the bell of the top bar. Choose what also comes by email.</span>
      </ng-container>
    </header>

    <section appSection id="my-email">
      <h2 id="my-email-title">Your emails</h2>
      @if (failure(); as message) {
        <p appMessage kind="error" role="alert">{{ message }}</p>
      } @else if (settings(); as s) {
        @if (!s.email_set_up) {
          <p appMessage kind="info" id="email-off">Email is not set up: your notifications show in Cairn only, under the bell.</p>
        }
        @if (!s.person) {
          <p class="muted" id="email-no-person">Your sign-in is not linked to a person in Cairn, so you get no notifications.</p>
        } @else {
          @if (!s.address) {
            <p appMessage kind="warning" id="email-no-address">Cairn has no email address for you. Ask an administrator to add it to your person.</p>
          }
          <form id="email-settings" (submit)="save($event)">
            <fieldset class="c-notify-settings__set">
              <legend>Send me an email for</legend>
              <label class="c-check"><input type="checkbox" id="email-mentions" [checked]="draft().email_mentions" (change)="set('email_mentions', $any($event.target).checked)" /><span>Mentions of me in a note</span></label>
              <label class="c-check"><input type="checkbox" id="email-my-items" [checked]="draft().email_my_items" (change)="set('email_my_items', $any($event.target).checked)" /><span>My items: an item I am a contact of is retired, deleted or moved</span></label>
              <label class="c-check"><input type="checkbox" id="email-alerts" [checked]="draft().email_alerts" (change)="set('email_alerts', $any($event.target).checked)" /><span>Other notifications: the triggers that tell me, alerts before a date</span></label>
            </fieldset>
            <fieldset class="c-notify-settings__set">
              <legend>Language of the emails</legend>
              <label class="c-check"><input type="radio" name="email-language" id="email-language-en" [checked]="draft().language === 'en'" (change)="set('language', 'en')" /><span>English</span></label>
              <label class="c-check"><input type="radio" name="email-language" id="email-language-fr" [checked]="draft().language === 'fr'" (change)="set('language', 'fr')" /><span lang="fr">Français</span></label>
            </fieldset>
            <div appFormActions>
              <button type="submit" class="primary" id="email-save" [disabled]="busy()">Save</button>
            </div>
          </form>
          @if (saved(); as message) {
            <p appMessage kind="success" role="status">{{ message }}</p>
          }
          @if (saveFailure(); as message) {
            <p appMessage kind="error" role="alert">{{ message }}</p>
          }
        }
        <p class="muted">Your notifications in Cairn: <a routerLink="/notifications">Notifications</a>.</p>
      } @else {
        <p appLoading>Loading…</p>
      }
    </section>

    @if (isAdmin()) {
      <section appSection id="channels">
        <h2 id="channels-title">Channels</h2>
        @if (channelsFailure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        } @else if (channels(); as c) {
          <p class="muted">What the deployer set up. It changes only with the settings of the deployment.</p>
          <dl appFacts id="channel-facts">
            <dt>Email</dt>
            <dd id="channel-email">{{ emailText(c.email) }}</dd>
            <dt>Webhooks</dt>
            <dd id="channel-webhooks">{{ webhookText(c.webhooks) }}</dd>
            <dt>Links in emails</dt>
            <dd id="channel-links">{{ c.public_url ?? 'None: the deployer has not set the address of Cairn.' }}</dd>
          </dl>
          @if (c.email.set_up) {
            <button type="button" id="email-test" [disabled]="testing()" (click)="sendTest()">Send me a test email</button>
          }
          @if (tested(); as message) {
            <p appMessage kind="success" role="status">{{ message }}</p>
          }
          @if (testFailure(); as message) {
            <p appMessage kind="error" role="alert">{{ message }}</p>
          }
        } @else {
          <p appLoading>Loading…</p>
        }
      </section>
    }
  `,
})
export class NotificationSettingsPage {
  private readonly api = inject(NotificationSettingsApi);
  private readonly auth = inject(Auth);

  protected readonly isAdmin = computed(() => this.auth.mode() === 'open' || (this.auth.user()?.roles ?? []).includes('admin'));
  protected readonly settings = signal<NotificationSettings | null>(null);
  protected readonly draft = signal<NotificationSettingsIn>({ email_mentions: true, email_my_items: false, email_alerts: true, language: 'en' });
  protected readonly failure = signal<string | null>(null);
  protected readonly saved = signal<string | null>(null);
  protected readonly saveFailure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly channels = signal<NotificationChannels | null>(null);
  protected readonly channelsFailure = signal<string | null>(null);
  protected readonly tested = signal<string | null>(null);
  protected readonly testFailure = signal<string | null>(null);
  protected readonly testing = signal(false);
  protected readonly emailText = emailChannelText;
  protected readonly webhookText = webhookChannelText;

  constructor() {
    void this.load();
    if (this.isAdmin()) {
      void this.loadChannels();
    }
  }

  private async load(): Promise<void> {
    try {
      const s = await this.api.mine();
      this.settings.set(s);
      this.draft.set({ email_mentions: s.email_mentions, email_my_items: s.email_my_items, email_alerts: s.email_alerts, language: s.language });
    } catch (e) {
      this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'Your settings'));
    }
  }

  private async loadChannels(): Promise<void> {
    try {
      this.channels.set(await this.api.channels());
    } catch (e) {
      this.channelsFailure.set(errorText(e instanceof ApiError ? e.status : null, 'The channels'));
    }
  }

  protected set<K extends keyof NotificationSettingsIn>(key: K, value: NotificationSettingsIn[K]): void {
    this.draft.update((d) => ({ ...d, [key]: value }));
    this.saved.set(null);
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.busy.set(true);
    this.saved.set(null);
    this.saveFailure.set(null);
    try {
      this.settings.set(await this.api.save(this.draft()));
      this.saved.set('Your settings are saved.');
    } catch (e) {
      this.saveFailure.set(detailOf(e, 'Your settings could not be saved. Try again.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async sendTest(): Promise<void> {
    this.testing.set(true);
    this.tested.set(null);
    this.testFailure.set(null);
    try {
      await this.api.testMail();
      this.tested.set('A test email is on its way to your address. It leaves within a minute.');
    } catch (e) {
      this.testFailure.set(detailOf(e, 'The test email could not be sent. Try again.'));
    } finally {
      this.testing.set(false);
    }
  }
}
