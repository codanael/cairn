import { Component, computed, inject, signal } from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { Dashboard, DashboardIn, DashboardPatch, FilterField, SavedQuery, WidgetResult } from './api';
import { ApiError } from './api.service';
import { Author } from './author';
import { ConditionBuilder } from './condition-builder';
import {
  KINDS,
  MAX_GROUPS,
  MAX_WIDGETS,
  WidgetDraft,
  WidgetKind,
  draftOf,
  draftProblem,
  groupFields,
  isDateField,
  kindText,
  newDraft,
  widgetMessage,
  widgetOf,
} from './dashboard-widgets';
import { WidgetBody, loadErrorText } from './dashboards';
import { DashboardsApi } from './dashboards-api';
import { FilterData, clearUnknown } from './filter-data';
import { errorText } from './format';
import { QualityApi } from './quality-api';
import { ShareFields, Visibility } from './save-search';
import { SavedQueriesApi } from './saved-queries-api';
import { linkOptions } from './search-query';

// The editor of a dashboard (roadmap 6.6, design section 3.4): its name, who sees it, and its widgets: add, change,
// move and remove them. A widget counts the items of a saved search or of conditions defined here (the condition builder
// of the search screen), per value of a field, lists the first items, or shows the data quality errors per rule. "Show
// the numbers" computes the widgets before a save, among the items the user may read. Every role may make its own
// dashboards; the server checks who may share. A download of its own, loaded on first use.

/** The words of a refused save or delete. */
function refusal(e: unknown, what: string): string {
  if (e instanceof ApiError && (e.status === 403 || e.status === 409 || e.status === 422) && e.message) {
    return widgetMessage(e.message);
  }
  return errorText(e instanceof ApiError ? e.status : null, what);
}

@Component({
  selector: 'app-dashboard-editor',
  imports: [RouterLink, ConditionBuilder, ShareFields, WidgetBody],
  providers: [FilterData],
  styles: `
    form.dashboard { display: flex; flex-direction: column; gap: 0.75rem; max-width: 60rem; }
    .field { display: flex; flex-direction: column; gap: 0.25rem; max-width: 36rem; }
    .field label { font-weight: 600; }
    .field input[type='number'] { max-width: 8rem; }
    fieldset { border: none; padding: 0; margin: 0; min-width: 0; }
    fieldset.part { border-top: 1px solid var(--line); padding-top: 0.75rem; }
    fieldset.part > legend { font-size: 1.15rem; font-weight: 600; padding: 0; margin-bottom: 0.5rem; }
    legend { font-weight: 600; padding: 0; }
    label.check { display: flex; gap: 0.4rem; align-items: center; }
    ol.widgets { padding-left: 1.5rem; margin: 0 0 0.75rem; }
    ol.widgets > li { padding: 0.4rem 0; border-bottom: 1px solid var(--line); }
    .row { display: flex; flex-wrap: wrap; gap: 0.5rem 0.75rem; align-items: baseline; }
    .row .name { font-weight: 600; }
    .widget-form { display: flex; flex-direction: column; gap: 0.75rem; margin: 0.75rem 0 0.5rem; }
    .grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0 2.5rem; }
    @media (max-width: 900px) { .grid { grid-template-columns: minmax(0, 1fr); } }
    .grid section { min-width: 0; }
  `,
  template: `
    <h1>{{ code() ? 'Edit the dashboard' : 'New dashboard' }}</h1>
    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form class="dashboard" aria-label="The dashboard" (submit)="$event.preventDefault(); save()">
        <div class="field">
          <label for="d-name">Name</label>
          <input id="d-name" maxlength="200" #nameBox [value]="name()" (input)="name.set(nameBox.value)" [attr.aria-invalid]="nameError() ? true : null" aria-describedby="d-name-err" />
          @if (nameError(); as e) {
            <p class="field-error" id="d-name-err">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="d-description">Description</label>
          <textarea id="d-description" maxlength="2000" rows="2" #descBox [value]="description()" (input)="description.set(descBox.value)"></textarea>
        </div>
        <app-share-fields prefix="d-share" [(visibility)]="visibility" [(organization)]="organization" />

        <fieldset class="part">
          <legend>Widgets</legend>
          @if (list().length === 0) {
            <p>No widgets yet.</p>
          }
          <ol class="widgets">
            @for (d of list(); track d.key; let i = $index, first = $first, last = $last) {
              <li>
                <div class="row">
                  <span class="name">{{ d.title.trim() || 'Widget ' + (i + 1) }}</span>
                  <span class="muted">{{ kind(d.kind) }}</span>
                  <button type="button" class="link" (click)="toggle(d)" [attr.aria-expanded]="open() === d.key" [attr.aria-label]="'Edit widget ' + (i + 1)">Edit</button>
                  <button type="button" class="link" (click)="move(i, -1)" [disabled]="first" [attr.aria-label]="'Move up widget ' + (i + 1)">Move up</button>
                  <button type="button" class="link" (click)="move(i, 1)" [disabled]="last" [attr.aria-label]="'Move down widget ' + (i + 1)">Move down</button>
                  <button type="button" class="link" (click)="removeWidget(i)" [attr.aria-label]="'Remove widget ' + (i + 1)">Remove</button>
                </div>
                @if (widgetErrors().get(d.key); as e) {
                  <p class="field-error">{{ e }}</p>
                }
                @if (open() === d.key) {
                  <div class="widget-form" role="group" [attr.aria-label]="'Widget ' + (i + 1)">
                    <div class="field">
                      <label for="w-title">Title</label>
                      <input id="w-title" maxlength="200" #titleBox [value]="d.title" (input)="d.title = titleBox.value; changed()" />
                    </div>
                    <div class="field">
                      <label for="w-kind">Shows</label>
                      <select id="w-kind" #kindBox (change)="setKind(d, kindBox.value)">
                        @for (k of kinds; track k.code) {
                          <option [value]="k.code" [selected]="k.code === d.kind">{{ k.label }}</option>
                        }
                      </select>
                    </div>
                    @if (d.kind === 'quality') {
                      <div class="field">
                        <label for="w-category">Rules</label>
                        <select id="w-category" #catBox (change)="d.category = catBox.value; changed()">
                          <option value="" [selected]="!d.category">Every rule that is on</option>
                          @for (c of categories(); track c) {
                            <option [value]="c" [selected]="c === d.category">Category {{ c }}</option>
                          }
                        </select>
                      </div>
                    } @else {
                      <fieldset>
                        <legend>Items</legend>
                        <label class="check"><input type="radio" name="w-source" value="here" [checked]="d.source === 'here'" (change)="setSource(d, 'here')" />Items that match conditions</label>
                        <label class="check"><input type="radio" name="w-source" value="saved" [checked]="d.source === 'saved'" (change)="setSource(d, 'saved')" />The items of a saved search</label>
                      </fieldset>
                      @if (d.source === 'saved') {
                        <div class="field">
                          <label for="w-saved">Saved search</label>
                          <select id="w-saved" #savedBox (change)="setSaved(d, savedBox.value)">
                            <option value="" [selected]="!d.savedQuery">Choose a saved search</option>
                            @for (q of savedSearches(); track q.code) {
                              <option [value]="q.code" [selected]="q.code === d.savedQuery">{{ q.name }}</option>
                            }
                            @if (d.savedQuery && !knownSaved(d.savedQuery)) {
                              <option [value]="d.savedQuery" selected>{{ d.savedQuery }} (not found)</option>
                            }
                          </select>
                        </div>
                      } @else {
                        <div class="field">
                          <label for="w-class">Class</label>
                          <select id="w-class" #clsBox (change)="setClass(d, clsBox.value)">
                            <option value="" [selected]="!d.state.cls">All classes</option>
                            @for (c of data.classChoices(); track c.code) {
                              <option [value]="c.code" [selected]="c.code === d.state.cls" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
                            }
                          </select>
                        </div>
                        <label class="check">
                          <input type="checkbox" #obsolete [checked]="d.state.includeObsolete" (change)="d.state.includeObsolete = obsolete.checked; changed()" />
                          Include retired and disposed items
                        </label>
                        <fieldset>
                          <legend>Conditions</legend>
                          <app-condition-builder prefix="wq" [root]="d.state.root" [cls]="d.state.cls" [version]="rev()" (changed)="changed()" />
                        </fieldset>
                      }
                      @if (d.kind === 'groups') {
                        <div class="field">
                          <label for="w-group">Group by</label>
                          <select id="w-group" #groupBox (change)="setGroup(d, groupBox.value)">
                            <option value="" [selected]="!d.groupBy">Choose a field</option>
                            @for (f of groupChoices(d); track f.field) {
                              <option [value]="f.field" [selected]="f.field === d.groupBy">{{ f.label }}</option>
                            }
                            @if (d.groupBy && !knownField(d)) {
                              <option [value]="d.groupBy" selected>{{ d.groupBy }}</option>
                            }
                          </select>
                        </div>
                        @if (dateField(d)) {
                          <div class="field">
                            <label for="w-chart">Draw as</label>
                            <select id="w-chart" #chartBox (change)="setChart(d, chartBox.value)">
                              <option value="bars" [selected]="d.chart === 'bars'">Bars, one per month</option>
                              <option value="line" [selected]="d.chart === 'line'">A line of months</option>
                            </select>
                          </div>
                        }
                        <div class="field">
                          <label for="w-top">{{ dateField(d) ? 'Months shown' : 'Groups shown' }}</label>
                          <input id="w-top" type="number" min="1" [max]="maxGroups" placeholder="10" #topBox [value]="d.top ?? ''" (input)="d.top = numberOf(topBox.value); changed()" aria-describedby="w-top-hint" />
                          <p class="muted" id="w-top-hint">1 to {{ maxGroups }}. The others are counted as "Other".</p>
                        </div>
                      }
                      @if (d.kind === 'list') {
                        <div class="field">
                          <label for="w-rows">Items shown</label>
                          <input id="w-rows" type="number" min="1" [max]="maxGroups" placeholder="10" #rowsBox [value]="d.rows ?? ''" (input)="d.rows = numberOf(rowsBox.value); changed()" aria-describedby="w-rows-hint" />
                          <p class="muted" id="w-rows-hint">1 to {{ maxGroups }}.</p>
                        </div>
                      }
                    }
                    <p><button type="button" (click)="done()">Done</button></p>
                  </div>
                }
              </li>
            }
          </ol>
          @if (list().length < maxWidgets) {
            <p><button type="button" (click)="add()">Add a widget</button></p>
          } @else {
            <p class="muted">A dashboard has {{ maxWidgets }} widgets at most.</p>
          }
        </fieldset>

        @if (formError(); as e) {
          <p class="message error" role="alert">{{ e }}</p>
        }
        <p class="actions">
          <button type="submit" class="primary" [disabled]="saving()">{{ saving() ? 'Saving…' : 'Save' }}</button>
          <button type="button" (click)="showNumbers()" [disabled]="previewing() || list().length === 0">{{ previewing() ? 'Counting…' : 'Show the numbers' }}</button>
          <a [routerLink]="code() ? ['/dashboards', code()] : ['/dashboards']">Cancel</a>
        </p>
      </form>

      @if (preview(); as widgets) {
        <h2 id="preview" tabindex="-1">The numbers now</h2>
        <p class="muted">Not saved yet. Counted among the items you may read.</p>
        <div class="grid">
          @for (w of widgets; track w.position) {
            <section [attr.aria-labelledby]="'preview-' + w.position">
              <h3 [id]="'preview-' + w.position">{{ w.title || 'Widget ' + (w.position + 1) }}</h3>
              <app-widget-body [widget]="w" />
            </section>
          }
        </div>
      }

      @if (code()) {
        <h2>Delete the dashboard</h2>
        @if (!confirmDelete()) {
          <p><button type="button" (click)="confirmDelete.set(true)">Delete this dashboard</button></p>
        } @else {
          <p role="alert">
            Delete "{{ name() }}"?
            <button type="button" (click)="remove()">Delete</button>
            <button type="button" (click)="confirmDelete.set(false)">Keep it</button>
          </p>
        }
      }
    } @else {
      <p class="message" role="status">Loading…</p>
    }
  `,
})
export class DashboardEditor {
  protected readonly data = inject(FilterData);
  private readonly api = inject(DashboardsApi);
  private readonly author = inject(Author);
  private readonly router = inject(Router);

  protected readonly kinds = KINDS;
  protected readonly kind = kindText;
  protected readonly maxWidgets = MAX_WIDGETS;
  protected readonly maxGroups = MAX_GROUPS;

  /** The code of the dashboard being changed; null for a new one. */
  protected readonly code = signal<string | null>(null);
  protected readonly ready = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly visibility = signal<Visibility>('private');
  protected readonly organization = signal<string | null>(null);
  private rowVersion: number | null = null;

  /** The widgets, changed in place by the form: `rev` tells the page to read them again. */
  private drafts: WidgetDraft[] = [];
  protected readonly rev = signal(0);
  protected readonly list = computed(() => {
    this.rev();
    return [...this.drafts];
  });
  /** The key of the widget whose form is open. */
  protected readonly open = signal<number | null>(null);

  protected readonly savedSearches = signal<SavedQuery[]>([]);
  protected readonly categories = signal<string[]>([]);

  protected readonly nameError = signal<string | null>(null);
  protected readonly widgetErrors = signal<Map<number, string>>(new Map());
  protected readonly formError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly confirmDelete = signal(false);
  protected readonly preview = signal<WidgetResult[] | null>(null);
  protected readonly previewing = signal(false);

  constructor() {
    const route = inject(ActivatedRoute);
    void inject(SavedQueriesApi)
      .list()
      .then(
        (l) => this.savedSearches.set(l.items),
        () => undefined,
      );
    void inject(QualityApi)
      .rules(null)
      .then(
        (l) => this.categories.set([...new Set(l.items.map((r) => r.category))].sort()),
        () => undefined,
      );
    const code = route.snapshot.paramMap.get('code');
    const from = route.snapshot.queryParamMap.get('from');
    if (code) {
      this.code.set(code);
      this.api.get(code).then(
        (d) => {
          if (!d.may_change) {
            this.loadError.set('Only its owner or an administrator may change this dashboard. Use "Save a copy" on its page.');
            return;
          }
          this.read(d);
          this.rowVersion = d.row_version;
          this.visibility.set(d.visibility);
          this.organization.set(d.organization?.id ?? null);
        },
        (e) => this.loadError.set(loadErrorText(e, 'The dashboard')),
      );
    } else if (from) {
      this.api.get(from).then(
        (d) => {
          this.read(d);
          this.name.set(`Copy of ${d.name}`.slice(0, 200));
        },
        (e) => this.loadError.set(loadErrorText(e, 'The dashboard')),
      );
    } else {
      this.ready.set(true);
    }
  }

  private read(d: Dashboard): void {
    this.name.set(d.name);
    this.description.set(d.description ?? '');
    this.drafts = d.widgets.map((w) => draftOf(w.definition));
    this.widgetErrors.set(new Map(d.widgets.flatMap((w, i) => (w.problem ? [[this.drafts[i].key, `Needs a fix: ${w.problem}`] as const] : []))));
    this.ready.set(true);
    this.changed();
  }

  protected changed(): void {
    this.rev.update((n) => n + 1);
  }

  // --- The list of widgets -------------------------------------------------------------------------------------------

  protected add(): void {
    if (this.drafts.length >= MAX_WIDGETS) {
      return;
    }
    const d = newDraft();
    this.drafts.push(d);
    this.openForm(d);
    this.changed();
    setTimeout(() => document.getElementById('w-title')?.focus());
  }

  protected toggle(d: WidgetDraft): void {
    if (this.open() === d.key) {
      this.open.set(null);
    } else {
      this.openForm(d);
    }
  }

  private openForm(d: WidgetDraft): void {
    this.open.set(d.key);
    this.data.loadFields(d.state.cls || this.data.rootClass());
    this.data.loadFields(this.groupClass(d));
    this.data.loadFieldsOf(d.state.root, d.state.cls);
  }

  protected done(): void {
    const key = this.open();
    this.open.set(null);
    const d = this.drafts.find((x) => x.key === key);
    if (d) {
      this.setWidgetError(d, draftProblem(d));
      const i = this.drafts.indexOf(d);
      setTimeout(() => document.querySelector<HTMLElement>(`[aria-label="Edit widget ${i + 1}"]`)?.focus());
    }
  }

  protected move(i: number, by: -1 | 1): void {
    const j = i + by;
    if (j < 0 || j >= this.drafts.length) {
      return;
    }
    [this.drafts[i], this.drafts[j]] = [this.drafts[j], this.drafts[i]];
    this.changed();
    // Keep the focus on the button that moved, unless it is now at an end.
    const label = by < 0 ? (j === 0 ? 'Move down' : 'Move up') : j === this.drafts.length - 1 ? 'Move up' : 'Move down';
    setTimeout(() => document.querySelector<HTMLElement>(`[aria-label="${label} widget ${j + 1}"]`)?.focus());
  }

  protected removeWidget(i: number): void {
    const [gone] = this.drafts.splice(i, 1);
    if (gone && this.open() === gone.key) {
      this.open.set(null);
    }
    if (gone) {
      this.setWidgetError(gone, null);
    }
    this.changed();
  }

  private setWidgetError(d: WidgetDraft, error: string | null): void {
    this.widgetErrors.update((all) => {
      const next = new Map(all);
      if (error) {
        next.set(d.key, error);
      } else {
        next.delete(d.key);
      }
      return next;
    });
  }

  // --- The form of a widget ------------------------------------------------------------------------------------------

  protected setKind(d: WidgetDraft, value: string): void {
    d.kind = KINDS.find((k) => k.code === value)?.code ?? ('count' as WidgetKind);
    this.changed();
  }

  protected setSource(d: WidgetDraft, source: WidgetDraft['source']): void {
    d.source = source;
    this.changed();
  }

  protected setSaved(d: WidgetDraft, code: string): void {
    d.savedQuery = code;
    this.data.loadFields(this.groupClass(d));
    this.changed();
  }

  protected knownSaved(code: string): boolean {
    return this.savedSearches().some((q) => q.code === code);
  }

  /** A new class: the conditions on fields and links it does not have start again. */
  protected async setClass(d: WidgetDraft, value: string): Promise<void> {
    d.state.cls = value;
    this.changed();
    const code = value || this.data.rootClass();
    try {
      const fields = await this.data.fieldsNow(code);
      if (d.state.cls !== value) {
        return;
      }
      const mm = this.data.metamodel();
      clearUnknown(d.state.root, fields, mm ? linkOptions(mm, [code]) : null);
      this.changed();
    } catch {
      // the fields cannot be read now: the numbers or the save say what is wrong
    }
  }

  /** The class whose fields make the groups: of the saved search, or of the conditions here. */
  private groupClass(d: WidgetDraft): string {
    const cls = d.source === 'saved' ? (this.savedSearches().find((q) => q.code === d.savedQuery)?.class ?? '') : d.state.cls;
    return cls || this.data.rootClass();
  }

  /** The fields of the class of the groups, read once (the saved searches may arrive after the form opens). */
  private fieldsOf(d: WidgetDraft): FilterField[] {
    const cls = this.groupClass(d);
    this.data.loadFields(cls);
    return this.data.fields(cls);
  }

  protected groupChoices(d: WidgetDraft): FilterField[] {
    this.rev();
    return groupFields(this.fieldsOf(d));
  }

  protected knownField(d: WidgetDraft): boolean {
    return this.groupChoices(d).some((f) => f.field === d.groupBy);
  }

  protected dateField(d: WidgetDraft): boolean {
    return isDateField(this.fieldsOf(d), d.groupBy);
  }

  protected setGroup(d: WidgetDraft, field: string): void {
    d.groupBy = field;
    if (!isDateField(this.fieldsOf(d), field)) {
      d.chart = 'bars';
    }
    this.changed();
  }

  protected setChart(d: WidgetDraft, value: string): void {
    d.chart = value === 'line' ? 'line' : 'bars';
    this.changed();
  }

  protected numberOf(text: string): number | null {
    return text.trim() === '' ? null : Number(text);
  }

  // --- The numbers, the save and the delete ---------------------------------------------------------------------------

  /** Check every widget; put the problems on them and open the first one. False when one is not complete. */
  private complete(): boolean {
    const errors = new Map<number, string>();
    for (const d of this.drafts) {
      const problem = draftProblem(d);
      if (problem) {
        errors.set(d.key, problem);
      }
    }
    this.widgetErrors.set(errors);
    if (errors.size > 0) {
      const first = this.drafts.findIndex((d) => errors.has(d.key));
      this.formError.set(`Widget ${first + 1} is not complete: ${errors.get(this.drafts[first].key)}`);
      return false;
    }
    return true;
  }

  protected async showNumbers(): Promise<void> {
    this.formError.set(null);
    if (!this.complete()) {
      return;
    }
    this.previewing.set(true);
    try {
      const answer = await this.api.preview(this.drafts.map(widgetOf));
      this.preview.set(answer.widgets);
      setTimeout(() => document.getElementById('preview')?.focus());
    } catch (e) {
      this.formError.set(refusal(e, 'The numbers'));
    } finally {
      this.previewing.set(false);
    }
  }

  protected async save(): Promise<void> {
    if (this.saving()) {
      return;
    }
    this.formError.set(null);
    const name = this.name().trim();
    this.nameError.set(name ? null : 'Give the dashboard a name.');
    if (!name) {
      document.getElementById('d-name')?.focus();
      this.formError.set('Some fields are not complete. See the messages under them.');
      return;
    }
    if (!this.complete()) {
      return;
    }
    const widgets = this.drafts.map(widgetOf);
    const visibility = this.visibility();
    const organization = visibility === 'organization' ? this.organization() : null;
    if (visibility === 'organization' && !organization) {
      this.formError.set('Choose the organization to share the dashboard with.');
      return;
    }
    const description = this.description().trim() || null;
    const change = { actor: this.author.name() };
    this.saving.set(true);
    try {
      const code = this.code();
      let saved: Dashboard;
      if (code) {
        const patch: DashboardPatch = { name, description, widgets, visibility, organization_id: organization, row_version: this.rowVersion };
        saved = await this.api.update(code, patch, change);
      } else {
        const body: DashboardIn = { name, description, widgets, visibility, organization_id: organization };
        saved = await this.api.create(body, change);
      }
      await this.router.navigate(['/dashboards', saved.code]);
    } catch (e) {
      this.formError.set(refusal(e, 'The dashboard'));
    } finally {
      this.saving.set(false);
    }
  }

  protected async remove(): Promise<void> {
    const code = this.code();
    if (!code) {
      return;
    }
    this.formError.set(null);
    try {
      await this.api.remove(code, { actor: this.author.name() });
      await this.router.navigate(['/dashboards']);
    } catch (e) {
      this.confirmDelete.set(false);
      this.formError.set(refusal(e, 'The dashboard'));
    }
  }
}
