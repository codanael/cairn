import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { LinkChange, RecordLink, RecordLinks, Source, SourceRecordItem } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { saveErrorText } from './edit';
import { errorText } from './format';
import {
  RecordLinksApi,
  linkableSources,
  linkedToText,
  methodText,
  recordName,
  roleFor,
  seenText,
  summaryLines,
} from './record-links-api';

// The "Linked records" section of the item page (roadmap 8.2, ADR 0050): the records of the delivery tools linked to a
// component, an instance or a workload (a Git repository, a Sonar project, a package), grouped by source, and the
// "Link a source" form. On an application it shows, read only, the links of its components and instances. The item
// page loads this file on first use (`@defer`), so the first download does not grow.

/** The links grouped by source, in the order the API gives them. */
export function bySource(links: RecordLink[]): { source: string; label: string; links: RecordLink[] }[] {
  const groups: { source: string; label: string; links: RecordLink[] }[] = [];
  for (const l of links) {
    const last = groups.at(-1);
    if (last && last.source === l.source) last.links.push(l);
    else groups.push({ source: l.source, label: l.source_label, links: [l] });
  }
  return groups;
}

/** One change of the links: "Linked pay/api (Source code)", "Unlinked pay/api", "Marked wrong: pay/api". */
export function changeText(h: LinkChange): string {
  const what = `${h.source_label ?? 'A source'} ${h.key ?? ''}`.trim();
  if (h.kind === 'refusal') return h.op === 'D' ? `No longer marked wrong: ${what}` : `Marked wrong: ${what}`;
  const role = h.role_label ? ` (${h.role_label})` : '';
  return { I: `Linked ${what}${role}`, U: `Changed ${what}${role}`, D: `Unlinked ${what}` }[h.op];
}

function failure(e: unknown, what: string): string {
  return saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', what);
}

@Component({
  selector: 'app-record-links',
  imports: [RouterLink, ChangeFields],
  template: `
    <section aria-labelledby="record-links-title">
      <h2 id="record-links-title">Linked records</h2>
      @if (loadError(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (data(); as d) {
        @if (failure(); as m) {
          <p class="message error" role="alert">{{ m }}</p>
        }
        @if (d.links.length === 0) {
          <p class="muted" id="record-links-none">
            @if (isApplication()) {
              No records of the delivery tools are linked to the components or instances of this application.
            } @else {
              No records of the delivery tools are linked, such as a Git repository, a Sonar project or a package.
            }
          </p>
        }
        @for (g of groups(); track g.source) {
          <h3>{{ g.label }}</h3>
          <table class="record-links" [attr.aria-label]="'Records of ' + g.label">
            <thead>
              <tr>
                <th scope="col">Record</th>
                <th scope="col">Role</th>
                @if (isApplication()) {
                  <th scope="col">Linked to</th>
                }
                <th scope="col">Seen</th>
                <th scope="col">Link</th>
              </tr>
            </thead>
            <tbody>
              @for (l of g.links; track l.record_id + '-' + l.item.id) {
                <tr>
                  <th scope="row">
                    {{ name(l.key, l.record) }}
                    <div class="muted">{{ l.record_type }} {{ l.key }}</div>
                    @for (line of summary(l.record); track line) {
                      <div class="muted">{{ line }}</div>
                    }
                    @if (l.record?.url; as url) {
                      <div><a [href]="url" target="_blank" rel="noopener noreferrer">Open in {{ g.label }}</a></div>
                    }
                  </th>
                  <td>{{ l.role_label }}</td>
                  @if (isApplication()) {
                    <td><a [routerLink]="['/cis', l.item.id]">{{ l.item.name }}</a></td>
                  }
                  <td [class.gone]="l.record?.gone">{{ seen(l.record) }}</td>
                  <td>
                    {{ how(l) }}
                    @if (d.may_change && l.own) {
                      @if (unlinking() === l.record_id) {
                        <div class="confirm">
                          <label class="check">
                            <input type="checkbox" [checked]="wrong()" (change)="wrong.set(!wrong())" />
                            This link is wrong: never suggest it again
                          </label>
                          <div class="actions">
                            <button type="button" class="danger" [disabled]="busy()" (click)="unlink(l)">
                              Unlink<span class="visually-hidden"> {{ l.key }}</span>
                            </button>
                            <button type="button" (click)="unlinking.set(null)">Cancel</button>
                          </div>
                        </div>
                      } @else {
                        <div>
                          <button type="button" class="link" (click)="askUnlink(l.record_id)">
                            Unlink<span class="visually-hidden"> {{ l.key }}</span>
                          </button>
                        </div>
                      }
                    }
                  </td>
                </tr>
              }
            </tbody>
          </table>
        }
        @if (d.refusals.length > 0) {
          <h3>Links marked wrong</h3>
          <ul id="record-refusals">
            @for (r of d.refusals; track r.record_id) {
              <li>
                {{ r.source_label }} · {{ r.record_type }} {{ r.key }}
                <span class="muted">by {{ r.refused_by }} on {{ r.refused_at.slice(0, 10) }}</span>
                @if (d.may_change) {
                  <button type="button" class="link" [disabled]="busy()" (click)="allow(r.record_id)">
                    Allow again<span class="visually-hidden"> {{ r.key }}</span>
                  </button>
                }
              </li>
            }
          </ul>
        }
        @if (d.may_change && !isApplication()) {
          @if (!adding()) {
            <p class="actions"><button type="button" (click)="openForm()">Link a source</button></p>
          } @else {
            <form class="edit confirm" id="link-source" aria-labelledby="link-source-title" (submit)="save($event)">
              <h3 id="link-source-title">Link a source</h3>
              <div class="field">
                <label for="link-source-tool">Tool</label>
                <select id="link-source-tool" #tool (change)="pickSource(tool.value)">
                  <option value="">Choose a source</option>
                  @for (s of sources(); track s.code) {
                    <option [value]="s.code" [selected]="s.code === source()">{{ s.label }}</option>
                  }
                </select>
              </div>
              @if (source()) {
                <div class="field">
                  <label for="link-source-q">Name, key or URL</label>
                  <input id="link-source-q" type="search" #q [value]="query()" (input)="query.set(q.value)" (keydown.enter)="search($event)" />
                </div>
                <p class="actions"><button type="button" (click)="search($event)">Search</button></p>
              }
              @if (found(); as list) {
                @if (list.length === 0) {
                  <p class="muted">No record of this source fits.</p>
                } @else {
                  <fieldset class="choices">
                    <legend class="label">Records</legend>
                    @for (r of list; track r.id) {
                      <label class="check">
                        <input type="checkbox" [checked]="picked().has(r.id)" (change)="toggle(r)" />
                        {{ name(r.key, r.record) }} <span class="muted">· {{ r.record_type }} {{ r.key }}</span>
                        @if (linkedTo(r); as text) {
                          <span class="muted"> · {{ text }}</span>
                        }
                      </label>
                    }
                  </fieldset>
                  @if (more()) {
                    <p class="muted">Only the first {{ list.length }} are shown: type more of the name.</p>
                  }
                }
              }
              <div class="field">
                <label for="link-source-role">Role</label>
                <select id="link-source-role" #rl (change)="role.set(rl.value)">
                  <option value="">Choose a role</option>
                  @for (r of d.roles; track r.code) {
                    <option [value]="r.code" [selected]="r.code === role()">{{ r.label }}</option>
                  }
                </select>
              </div>
              <app-change-fields prefix="ls" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              @if (formError(); as m) {
                <p class="field-error" role="alert">{{ m }}</p>
              }
              <div class="actions">
                <button type="submit" class="primary" [disabled]="busy()">Link</button>
                <button type="button" (click)="closeForm()">Cancel</button>
              </div>
            </form>
          }
        }
        @if (d.history.length > 0) {
          <details id="record-links-history">
            <summary>Changes of the links</summary>
            <ul>
              @for (h of d.history; track $index) {
                <li>
                  {{ change(h) }}
                  <span class="muted">· {{ h.at.slice(0, 16).replace('T', ' ') }} UTC{{ h.actor ? ' · ' + h.actor : '' }}{{ h.reason ? ' · ' + h.reason : '' }}</span>
                </li>
              }
            </ul>
          </details>
        }
      } @else {
        <p class="message" role="status">Loading…</p>
      }
    </section>
  `,
})
export class RecordLinksPanel {
  private readonly api = inject(RecordLinksApi);
  private readonly writer = inject(Author);

  readonly ciId = input.required<string>();
  /** True on an application: the links of its components and instances, read only. */
  readonly isApplication = input(false);

  protected readonly data = signal<RecordLinks | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly groups = computed(() => bySource(this.data()?.links ?? []));
  protected readonly unlinking = signal<number | null>(null);
  protected readonly wrong = signal(false);

  // The "Link a source" form.
  protected readonly adding = signal(false);
  protected readonly sources = signal<Source[]>([]);
  protected readonly source = signal('');
  protected readonly query = signal('');
  protected readonly found = signal<SourceRecordItem[] | null>(null);
  protected readonly more = signal(false);
  protected readonly picked = signal<ReadonlySet<number>>(new Set());
  protected readonly role = signal('');
  protected readonly formError = signal<string | null>(null);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  protected readonly name = recordName;
  protected readonly seen = seenText;
  protected readonly how = methodText;
  protected readonly summary = summaryLines;
  protected readonly linkedTo = linkedToText;
  protected readonly change = changeText;
  /** The number of the last query asked: an answer for another item is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.data.set(null);
        this.loadError.set(null);
        this.closeForm();
        void this.load(id);
      });
    });
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await this.api.links(id);
      if (asked !== this.asked) return;
      this.data.set(found);
    } catch (e) {
      if (asked !== this.asked) return;
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The linked records'));
    }
  }

  private changeOf() {
    return { actor: this.writer.name() };
  }

  protected askUnlink(recordId: number): void {
    this.wrong.set(false);
    this.unlinking.set(recordId);
  }

  protected async unlink(l: RecordLink): Promise<void> {
    await this.write(() => this.api.remove(this.ciId(), l.record_id, this.wrong(), this.changeOf()), 'The link');
    this.unlinking.set(null);
  }

  protected async allow(recordId: number): Promise<void> {
    await this.write(() => this.api.removeRefusal(this.ciId(), recordId, this.changeOf()), 'The change');
  }

  private async write(call: () => Promise<RecordLinks>, what: string): Promise<boolean> {
    this.failure.set(null);
    this.busy.set(true);
    try {
      this.data.set(await call());
      return true;
    } catch (e) {
      this.failure.set(failure(e, what));
      return false;
    } finally {
      this.busy.set(false);
    }
  }

  protected async openForm(): Promise<void> {
    this.adding.set(true);
    this.formError.set(null);
    try {
      this.sources.set(linkableSources(await this.api.sources()));
    } catch (e) {
      this.formError.set(errorText(e instanceof ApiError ? e.status : null, 'The sources'));
    }
  }

  protected closeForm(): void {
    this.adding.set(false);
    this.source.set('');
    this.query.set('');
    this.found.set(null);
    this.picked.set(new Set());
    this.role.set('');
    this.formError.set(null);
  }

  protected pickSource(code: string): void {
    this.source.set(code);
    this.found.set(null);
    this.picked.set(new Set());
    if (code) void this.search(null);
  }

  protected async search(event: Event | null): Promise<void> {
    event?.preventDefault();
    const source = this.source();
    if (!source) return;
    this.formError.set(null);
    try {
      const page = await this.api.records({ source, q: this.query().trim() || undefined, limit: 50 });
      if (source !== this.source()) return;
      this.found.set(page.items);
      this.more.set(page.more);
    } catch (e) {
      this.formError.set(errorText(e instanceof ApiError ? e.status : null, 'The records of this source'));
    }
  }

  protected toggle(r: SourceRecordItem): void {
    const next = new Set(this.picked());
    if (next.has(r.id)) next.delete(r.id);
    else next.add(r.id);
    this.picked.set(next);
    if (!this.role() && next.size > 0) {
      this.role.set(roleFor(r.record_type, (this.data()?.roles ?? []).map((x) => x.code)));
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    this.formError.set(null);
    const ids = [...this.picked()];
    if (ids.length === 0) {
      this.formError.set('Choose at least one record.');
      return;
    }
    if (!this.role()) {
      this.formError.set('Choose a role.');
      return;
    }
    this.writer.remember(this.author());
    this.busy.set(true);
    try {
      this.data.set(
        await this.api.add(this.ciId(), ids, this.role(), { actor: this.author(), reason: this.reason(), ticket: this.ticket() }),
      );
      this.closeForm();
    } catch (e) {
      this.formError.set(failure(e, 'The link'));
    } finally {
      this.busy.set(false);
    }
  }
}
