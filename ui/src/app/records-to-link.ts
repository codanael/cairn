import { Component, inject, signal } from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { CiSummary, Source, SourceRecordItem } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { saveErrorText } from './edit';
import { errorText } from './format';
import { RecordLinksApi, linkableSources, recordName, roleFor, seenText, summaryLines } from './record-links-api';

// The page "Records to link" (`/records-to-link`, roadmap 8.2, ADR 0050): the records of the delivery tools that are
// linked to no item, for bulk work. Link one to an item, or ignore it (a test repository, a sandbox namespace). Only
// the records of the sources you may read are listed.

const PAGE = 100;

function failure(e: unknown, what: string): string {
  return saveErrorText(e instanceof ApiError ? e.status : null, e instanceof ApiError ? e.message : '', what);
}

@Component({
  selector: 'app-records-to-link',
  imports: [RouterLink],
  template: `
    <h1>Records to link</h1>
    <p class="see-also">See also: <a routerLink="/sources">Sources</a> · <a routerLink="/sync-review">Records to review</a></p>
    <div class="filters">
      <div class="field">
        <label for="rtl-source">Source</label>
        <select id="rtl-source" #src (change)="setSource(src.value)">
          <option value="">Every source</option>
          @for (s of sources(); track s.code) {
            <option [value]="s.code" [selected]="s.code === source()">{{ s.label }}</option>
          }
        </select>
      </div>
      <div class="field">
        <label for="rtl-show">Show</label>
        <select id="rtl-show" #show (change)="setIgnored(show.value === 'ignored')">
          <option value="to_link" [selected]="!ignored()">Records to link</option>
          <option value="ignored" [selected]="ignored()">Ignored records</option>
        </select>
      </div>
    </div>
    @if (failureText(); as m) {
      <p class="message error" role="alert">{{ m }}</p>
    }
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (records(); as list) {
      @if (list.length === 0) {
        <p class="muted" id="rtl-none">{{ ignored() ? 'No record is ignored.' : 'Every record is linked to an item, or ignored.' }}</p>
      } @else {
        <table id="records-to-link">
          <caption class="visually-hidden">Records of the sources</caption>
          <thead>
            <tr>
              <th scope="col">Record</th>
              <th scope="col">Seen</th>
              <th scope="col">Action</th>
            </tr>
          </thead>
          <tbody>
            @for (r of list; track r.id) {
              <tr>
                <th scope="row">
                  {{ name(r.key, r.record) }}
                  <div class="muted">{{ r.source_label }} · {{ r.record_type }} {{ r.key }}</div>
                  @for (line of summary(r.record); track line) {
                    <div class="muted">{{ line }}</div>
                  }
                  @if (r.record?.url; as url) {
                    <div><a [href]="url" target="_blank" rel="noopener noreferrer">Open in {{ r.source_label }}</a></div>
                  }
                </th>
                <td [class.gone]="r.record?.gone">{{ seen(r.record) }}</td>
                <td>
                  @if (ignored()) {
                    <button type="button" [disabled]="busy()" (click)="decide(r, 'clear')">
                      Stop ignoring<span class="visually-hidden"> {{ r.key }}</span>
                    </button>
                  } @else if (open() === r.id) {
                    <form class="edit" [attr.aria-label]="'Link ' + r.key + ' to an item'" (submit)="link($event, r)">
                      <div class="field">
                        <label [for]="'rtl-q-' + r.id">Item name</label>
                        <input [id]="'rtl-q-' + r.id" type="search" #q [value]="query()" (input)="query.set(q.value)" (keydown.enter)="findItems($event)" />
                      </div>
                      <p class="actions"><button type="button" (click)="findItems($event)">Search</button></p>
                      @if (items(); as found) {
                        @if (found.length === 0) {
                          <p class="muted">No item has this name.</p>
                        } @else {
                          <fieldset class="choices">
                            <legend class="label">Item</legend>
                            @for (c of found; track c.id) {
                              <label class="check">
                                <input type="radio" [name]="'rtl-item-' + r.id" [checked]="item() === c.id" (change)="item.set(c.id)" />
                                {{ c.name }} <span class="muted">· {{ c.class }}</span>
                              </label>
                            }
                          </fieldset>
                        }
                      }
                      <div class="field">
                        <label [for]="'rtl-role-' + r.id">Role</label>
                        <select [id]="'rtl-role-' + r.id" #role (change)="roleCode.set(role.value)">
                          <option value="">Choose a role</option>
                          @for (x of roles(); track x.code) {
                            <option [value]="x.code" [selected]="x.code === roleCode()">{{ x.label }}</option>
                          }
                        </select>
                      </div>
                      @if (formError(); as m) {
                        <p class="field-error" role="alert">{{ m }}</p>
                      }
                      <div class="actions">
                        <button type="submit" class="primary" [disabled]="busy()">Link</button>
                        <button type="button" (click)="open.set(null)">Cancel</button>
                      </div>
                    </form>
                  } @else {
                    <div class="actions">
                      <button type="button" (click)="start(r)">Link to an item<span class="visually-hidden"> {{ r.key }}</span></button>
                      <button type="button" [disabled]="busy()" (click)="decide(r, 'ignore')">
                        Ignore<span class="visually-hidden"> {{ r.key }}</span>
                      </button>
                    </div>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (more()) {
          <p class="muted">Only the first {{ list.length }} are shown: choose a source.</p>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class RecordsToLink {
  private readonly api = inject(RecordLinksApi);
  private readonly writer = inject(Author);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);

  protected readonly roles = signal<{ code: string; label: string }[]>([]);
  protected readonly sources = signal<Source[]>([]);
  protected readonly source = signal(this.route.snapshot.queryParamMap.get('source') ?? '');
  protected readonly ignored = signal(this.route.snapshot.queryParamMap.get('show') === 'ignored');
  protected readonly records = signal<SourceRecordItem[] | null>(null);
  protected readonly more = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly failureText = signal<string | null>(null);
  protected readonly busy = signal(false);

  // The form to link one record.
  protected readonly open = signal<number | null>(null);
  protected readonly query = signal('');
  protected readonly items = signal<CiSummary[] | null>(null);
  protected readonly item = signal<string | null>(null);
  protected readonly roleCode = signal('');
  protected readonly formError = signal<string | null>(null);

  protected readonly name = recordName;
  protected readonly seen = seenText;
  protected readonly summary = summaryLines;
  private asked = 0;

  constructor() {
    void this.loadSources();
    void this.load();
  }

  private async loadSources(): Promise<void> {
    try {
      this.sources.set(linkableSources(await this.api.sources()));
      this.roles.set(await this.api.roles());
    } catch {
      // The list still works for every source; a role cannot be chosen, and the form says so.
    }
  }

  private async load(): Promise<void> {
    const asked = ++this.asked;
    this.records.set(null);
    this.error.set(null);
    try {
      const page = await this.api.records({
        source: this.source() || undefined,
        filter: this.ignored() ? 'ignored' : 'to_link',
        limit: PAGE,
      });
      if (asked !== this.asked) return;
      this.records.set(page.items);
      this.more.set(page.more);
    } catch (e) {
      if (asked !== this.asked) return;
      this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The records'));
    }
  }

  private navigate(): void {
    void this.router.navigate([], {
      queryParams: { source: this.source() || null, show: this.ignored() ? 'ignored' : null },
      replaceUrl: true,
    });
    void this.load();
  }

  protected setSource(code: string): void {
    this.source.set(code);
    this.navigate();
  }

  protected setIgnored(on: boolean): void {
    this.ignored.set(on);
    this.navigate();
  }

  protected start(r: SourceRecordItem): void {
    this.open.set(r.id);
    this.query.set('');
    this.items.set(null);
    this.item.set(null);
    this.roleCode.set(roleFor(r.record_type, this.roles().map((x) => x.code)));
    this.formError.set(null);
  }

  protected async findItems(event: Event): Promise<void> {
    event.preventDefault();
    const q = this.query().trim();
    if (!q) return;
    try {
      this.items.set((await this.api.items(q)).items);
    } catch (e) {
      this.formError.set(errorText(e instanceof ApiError ? e.status : null, 'The items'));
    }
  }

  protected async link(event: Event, r: SourceRecordItem): Promise<void> {
    event.preventDefault();
    this.formError.set(null);
    const item = this.item();
    if (!item) {
      this.formError.set('Choose an item.');
      return;
    }
    if (!this.roleCode()) {
      this.formError.set('Choose a role.');
      return;
    }
    this.busy.set(true);
    try {
      await this.api.add(item, [r.id], this.roleCode(), { actor: this.writer.name() });
      this.open.set(null);
      this.records.update((list) => (list ?? []).filter((x) => x.id !== r.id));
    } catch (e) {
      this.formError.set(failure(e, 'The link'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async decide(r: SourceRecordItem, decision: 'ignore' | 'clear'): Promise<void> {
    this.failureText.set(null);
    this.busy.set(true);
    try {
      await this.api.decide(r.id, decision, { actor: this.writer.name() });
      this.records.update((list) => (list ?? []).filter((x) => x.id !== r.id));
    } catch (e) {
      this.failureText.set(failure(e, 'The decision'));
    } finally {
      this.busy.set(false);
    }
  }
}
