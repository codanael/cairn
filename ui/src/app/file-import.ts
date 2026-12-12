import { Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { CiClass, FileRun, MappingRow, Run, RunItem, Source } from './api';
import { ApiError, ApiService, Change } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { Field } from './ui/field';
import { Form } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Steps } from './ui/steps';
import { Table, TableScroll } from './ui/table';
import { readText } from './csv-import';
import { ReconApi } from './recon-api';
import { mayChangeSources } from './sources-access';
import { Auth } from './auth';

/** The source of a file sent by hand (ADR 0033). */
export const BY_HAND = 'manual-import';
/** The source of the SBOM upload: it takes files on the item page only (ADR 0038). */
const SBOM_UPLOAD = 'sbom-upload';
/** All or nothing takes at most this many rows. */
export const ATOMIC_MAX = 20000;
const SHOWN = 200;
const FINAL: ReadonlySet<Run['state']> = new Set(['done', 'failed', 'cancelled', 'held']);

const ACTIONS: Record<string, string> = {
  create: 'New',
  update: 'Changed',
  unchanged: 'No change',
  link: 'Changed',
  review: 'Waits for a person',
  error: 'Error',
  skip: 'Skipped',
};
const RESULTS: Record<string, string> = {
  created: 'Created',
  updated: 'Changed',
  unchanged: 'No change',
  error: 'Error',
};

/** A column of the file and the field it fills, as the form edits it. */
interface Column {
  name: string;
  /** `name`, `class`, `identifier:serial_number`, an attribute code, or empty: not imported. */
  field: string;
}

/** The field a mapping row fills, as the person types it: attributes without their `attr:` prefix. */
export function fieldText(target: string): string {
  return target.startsWith('attr:') ? target.slice(5) : target;
}

/** The mapping rows of the columns. A class for every row is used when no column gives the class. */
export function mappingRows(columns: Column[], fixedClass: string, createMissing: boolean): MappingRow[] {
  const rows: MappingRow[] = [];
  for (const c of columns) {
    const field = c.field.trim();
    if (field === '') continue;
    const fixed = ['class', 'name', 'lifecycle', 'organization'].includes(field) || field.startsWith('identifier:');
    const target = fixed ? field : `attr:${field}`;
    const transform = field === 'class' || field === 'lifecycle' ? 'lower' : target.startsWith('attr:') ? 'none' : 'trim';
    rows.push({
      record_type: 'row',
      target,
      from_field: c.name,
      transform,
      may_create: field === 'name' && createMissing,
    });
  }
  if (!rows.some((r) => r.target === 'class') && fixedClass) {
    rows.push({ record_type: 'row', target: 'class', from_field: null, transform: 'const', transform_arg: fixedClass });
  }
  return rows;
}

/** The line of the file of a planned record: the key of a file sent by hand is `<run>:<line>`. */
export function lineOf(item: RunItem, byHand: boolean): string {
  return byHand ? item.key.slice(item.key.indexOf(':') + 1) : item.key;
}

/**
 * Import a CSV file through the reconciliation (ADR 0033): send the file, map its columns, check the plan, then
 * import all or nothing, or in batches. The run is in the address (`?run=`), so the page can be opened again.
 */
@Component({
  selector: 'app-file-import',
  imports: [RouterLink, ChangeFields, Field, Form, FormActions, Message, PageHeader, Steps, Table, TableScroll],
  host: { class: 'c-page--form' },
  styles: `
    .c-file-import__state { margin: 0 0 var(--space-4); }
    .c-file-import__state:focus { outline: none; }
    .c-file-import__map .c-table input { box-sizing: border-box; width: 100%; min-width: 10rem; }
    .c-file-import__map .c-table tbody th { white-space: normal; overflow-wrap: anywhere; min-width: 12ch; }
  `,
  template: `
    <p class="c-back"><a routerLink="/">← All configuration items</a></p>
    <header appPageHeader heading="Import a CSV file with a column mapping"></header>
    <ol appSteps [steps]="steps" [current]="step()"></ol>

    @if (failure(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    }

    @if (!file()) {
      <form appForm (submit)="send($event)" novalidate>
        <p class="muted">
          Send the file, choose the field of each column, check what the import would change, then import it. A file
          with the columns <code>class</code>, <code>name</code> and attribute codes needs no mapping.
        </p>
        @if (sources().length > 1) {
          <div appField>
            <label class="c-field__label" for="f-source">Source of the file</label>
            <select id="f-source" #src (change)="source.set(src.value)">
              @for (s of sources(); track s.code) {
                <option [value]="s.code" [selected]="s.code === source()">{{ s.label }}</option>
              }
            </select>
          </div>
        }
        <div appField>
          <label class="c-field__label" for="f-file">File</label>
          <input id="f-file" type="file" accept=".csv,text/csv" #fl (change)="choose(fl.files)" />
        </div>
        @if (source() !== byHand) {
          <div appField>
            <label class="c-field__label" for="f-key">Key column (optional)</label>
            <input id="f-key" aria-describedby="f-key-help" #ky [value]="key()" (input)="key.set(ky.value)" />
            <p class="c-field__hint" id="f-key-help">The column that names each row the same way in every file, for example a serial number.</p>
          </div>
          <label class="check c-check">
            <input type="checkbox" #fu [checked]="full()" (change)="full.set(fu.checked)" />
            The file holds every item of this source: items missing from it are missing at the source
          </label>
        }
        <app-change-fields prefix="f" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="busy()">Send the file</button>
        </div>
      </form>
    } @else {
      @let f = file()!;
      <p role="status" id="f-state" class="c-file-import__state" tabindex="-1">{{ stateText() }}</p>

      @if (f.run.state === 'open' || editing()) {
        <form appForm class="c-file-import__map" (submit)="check($event)" novalidate aria-labelledby="f-map">
          <h2 id="f-map">Columns of the file</h2>
          <div appTableScroll label="Columns of the file">
            <table appTable>
              <thead>
                <tr>
                  <th scope="col">Column</th>
                  <th scope="col">First values</th>
                  <th scope="col">Field of the item</th>
                </tr>
              </thead>
              <tbody>
                @for (c of columns(); track c.name; let i = $index) {
                  <tr>
                    <th scope="row">{{ c.name }}</th>
                    <td class="is-wrap">{{ samples(c.name) }}</td>
                    <td>
                      <input
                        [attr.aria-label]="'Field of column ' + c.name"
                        list="f-fields"
                        [value]="c.field"
                        #fd
                        (input)="setField(i, fd.value)"
                      />
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          <datalist id="f-fields">
            @for (o of fieldOptions(); track o) {
              <option [value]="o"></option>
            }
          </datalist>
          <p class="muted">
            Leave the field empty to skip a column. Fields: <code>class</code>, <code>name</code>, <code>lifecycle</code>,
            <code>organization</code>, <code>identifier:</code> and a kind, or the code of an attribute.
          </p>
          @if (!hasClassColumn()) {
            <div appField>
              <label class="c-field__label" for="f-class">Class of every row</label>
              <select id="f-class" #cl (change)="fixedClass.set(cl.value)">
                <option value="">Choose a class</option>
                @for (c of classes(); track c.code) {
                  <option [value]="c.code" [selected]="c.code === fixedClass()">{{ c.label }}</option>
                }
              </select>
            </div>
          }
          <div appField>
            <label class="check c-check">
              <input type="checkbox" #cm [checked]="createMissing()" (change)="createMissing.set(cm.checked)" />
              Create the items that are not found
            </label>
          </div>
          @if (mayKeep()) {
            <div appField>
              <label class="check c-check">
                <input type="checkbox" #kp [checked]="keep()" (change)="keep.set(kp.checked)" />
                Keep this mapping for the next files of this source
              </label>
            </div>
          }
          <div appFormActions [sticky]="true">
            <button type="submit" class="primary" [disabled]="busy()">Check the file</button>
            <button type="button" [disabled]="busy()" (click)="cancel()">Give up this file</button>
          </div>
        </form>
      } @else {
        @if (items().length > 0) {
          <h2 id="f-plan">{{ applied() ? 'Result' : 'What the import changes' }}</h2>
          <div appTableScroll label="Rows of the file">
            <table appTable>
              <caption class="visually-hidden">
                Rows of the file
              </caption>
              <thead>
                <tr>
                  <th scope="col" class="is-num">Line</th>
                  <th scope="col">Item</th>
                  <th scope="col">{{ applied() ? 'Result' : 'Change' }}</th>
                </tr>
              </thead>
              <tbody>
                @for (row of items(); track row.record_id) {
                  <tr>
                    <td class="is-num">{{ line(row) }}</td>
                    <td>
                      @if (row.item && applied()) {
                        <a [routerLink]="['/cis', row.item.id]">{{ row.item.name }}</a>
                      } @else {
                        {{ row.class_code ?? '' }} {{ row.name ?? '' }}
                      }
                    </td>
                    <td class="is-wrap">
                      <span [class.field-error]="isError(row)">{{ change(row) }}</span>
                      @for (m of row.messages; track $index) {
                        <div class="field-error">{{ m }}</div>
                      }
                    </td>
                  </tr>
                }
              </tbody>
            </table>
          </div>
          @if (more()) {
            <p class="muted">More rows are not shown: the first {{ items().length }} rows are listed, errors first.</p>
          }
        }

        @if (f.run.state === 'planned') {
          <form appForm (submit)="approve($event)" novalidate aria-label="Import the file">
            <fieldset class="choices c-choices">
              <legend class="label">How to import</legend>
              <label class="c-check">
                <input type="radio" name="how" value="atomic" [checked]="atomic()" [disabled]="tooLarge()" (change)="atomic.set(true)" />
                All or nothing: one refused row stops the whole file
              </label>
              <label class="c-check">
                <input type="radio" name="how" value="batches" [checked]="!atomic()" (change)="atomic.set(false)" />
                In batches: the good rows are imported, refused rows are listed
              </label>
            </fieldset>
            <app-change-fields prefix="f" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div appFormActions [sticky]="true">
              <button type="submit" class="primary" [disabled]="busy() || errors() > 0 || changes() === 0">
                Import {{ changes() }} {{ changes() === 1 ? 'row' : 'rows' }}
              </button>
              <button type="button" [disabled]="busy()" (click)="editing.set(true)">Change the mapping</button>
              <button type="button" [disabled]="busy()" (click)="cancel()">Give up this file</button>
            </div>
          </form>
        }
        @if (finished()) {
          <p><a routerLink="/import/file" [queryParams]="{}" (click)="restart()">Import another file</a></p>
        }
      }
    }
  `,
})
export class FileImport {
  private readonly api = inject(ApiService);
  private readonly recon = inject(ReconApi);
  private readonly router = inject(Router);
  private readonly auth = inject(Auth);
  private readonly writer = inject(Author);

  /** The run of the file, from the address. */
  readonly run = input<string>();

  protected readonly byHand = BY_HAND;
  protected readonly sources = signal<Source[]>([]);
  protected readonly source = signal(BY_HAND);
  protected readonly classes = signal<CiClass[]>([]);
  protected readonly kinds = signal<string[]>([]);
  protected readonly attrs = signal<string[]>([]);
  protected readonly chosen = signal<File | null>(null);
  protected readonly key = signal('');
  protected readonly full = signal(false);
  protected readonly file = signal<FileRun | null>(null);
  protected readonly columns = signal<Column[]>([]);
  protected readonly fixedClass = signal('');
  protected readonly createMissing = signal(true);
  protected readonly keep = signal(false);
  protected readonly editing = signal(false);
  protected readonly items = signal<RunItem[]>([]);
  protected readonly more = signal(false);
  protected readonly atomic = signal(true);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  /** Time between two reads of a run that is being worked on. */
  protected pollMs = 1000;
  /** The current reading of a run: a newer one, or leaving the page, stops the older one. */
  private following = 0;

  protected readonly hasClassColumn = computed(() => this.columns().some((c) => c.field.trim() === 'class'));
  protected readonly fieldOptions = computed(() => [
    'class',
    'name',
    'lifecycle',
    'organization',
    ...this.kinds().map((k) => `identifier:${k}`),
    ...this.attrs(),
  ]);
  protected readonly mayKeep = computed(() => mayChangeSources(this.auth) && this.file()?.run.source !== BY_HAND);
  protected readonly counts = computed(() => this.file()?.run.counts ?? {});
  protected readonly errors = computed(() => (this.counts()['error'] ?? 0) + (this.counts()['review'] ?? 0));
  protected readonly changes = computed(() => {
    const c = this.counts();
    return (c['create'] ?? 0) + (c['update'] ?? 0) + (c['link'] ?? 0);
  });
  protected readonly tooLarge = computed(() => (this.file()?.run.received['row'] ?? 0) > ATOMIC_MAX);
  /** The rows show what was written, not the plan. */
  protected readonly applied = computed(() => {
    const r = this.file()?.run;
    return !!r && (r.state === 'done' || (r.state === 'failed' && !!r.approved_at));
  });
  protected readonly steps = ['Send the file', 'Choose the fields', 'Import the rows'];
  /** The step the person is at: send, map, then import; all done once the rows are imported. */
  protected readonly step = computed(() => {
    const f = this.file();
    if (!f) return 0;
    if (f.run.state === 'done') return 3;
    // A file given up, refused or held stops at its step (the mapping, or the import once approved), not done.
    if (FINAL.has(f.run.state)) return f.run.approved_at ? 2 : 1;
    return f.run.state === 'open' || this.editing() ? 1 : 2;
  });
  protected readonly finished = computed(() => FINAL.has(this.file()?.run.state ?? 'open'));
  protected readonly stateText = computed(() => {
    const f = this.file();
    if (!f) return '';
    const r = f.run;
    const rows = r.received['row'] ?? 0;
    const lines = `${rows} ${rows === 1 ? 'row' : 'rows'}`;
    switch (r.state) {
      case 'open':
        return `${lines} received. Choose the field of each column, then check the file.`;
      case 'loaded':
      case 'matching':
      case 'applying':
        return r.approved_at ? `${lines}: importing…` : `${lines}: checking…`;
      case 'planned':
        if (this.errors() > 0) {
          return `${lines}, ${this.errors()} with errors. Nothing was imported. Fix the file or the mapping and send it again.`;
        }
        if (this.changes() === 0) return `${lines}: nothing to change.`;
        return `${lines}: ${this.c('create')} new, ${this.c('update')} changed, ${this.c('unchanged')} without change. Nothing is imported yet.`;
      case 'done':
        return `Imported. ${lines}: ${this.c('create')} new, ${this.c('update')} changed, ${this.c('unchanged')} without change${this.c('error') ? `, ${this.c('error')} refused` : ''}.`;
      case 'failed':
        return `Nothing more was imported: ${r.message ?? 'the import failed'}.`;
      case 'cancelled':
        return 'This file was given up. Nothing more of it is imported.';
      default:
        return `The import is ${r.state}.`;
    }
  });

  constructor() {
    inject(DestroyRef).onDestroy(() => (this.following = -1));
    void this.load();
    effect(() => {
      const id = Number(this.run() ?? '');
      if (id > 0 && this.file()?.run.id !== id) {
        void this.open(id);
      }
    });
  }

  private c(action: string): number {
    return this.counts()[action] ?? 0;
  }

  private async load(): Promise<void> {
    try {
      const [sources, classes, kinds] = await Promise.all([this.recon.sources(), this.api.classes(), this.api.identifierKinds()]);
      const files = sources.filter((s) => s.kind === 'file' && s.enabled && s.code !== SBOM_UPLOAD);
      this.sources.set([...files.filter((s) => s.code === BY_HAND), ...files.filter((s) => s.code !== BY_HAND)]);
      this.classes.set(classes.filter((c) => !c.is_abstract));
      this.kinds.set(kinds.map((k) => k.code));
    } catch {
      // The lists only help: the file can still be sent to the import by hand.
    }
  }

  private changeInfo(): Change {
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  protected choose(files: FileList | null): void {
    this.failure.set(null);
    this.chosen.set(files?.item(0) ?? null);
  }

  protected setField(i: number, value: string): void {
    this.columns.update((cs) => cs.map((c, j) => (j === i ? { ...c, field: value } : c)));
  }

  protected samples(column: string): string {
    const values = (this.file()?.samples ?? []).map((s) => s.cells[column]).filter((v) => v !== null && v !== undefined && v !== '');
    return values.slice(0, 3).map(String).join(', ');
  }

  protected line(item: RunItem): string {
    return lineOf(item, this.file()?.run.source === BY_HAND);
  }

  protected isError(item: RunItem): boolean {
    return item.action === 'error' || item.result === 'error';
  }

  protected change(item: RunItem): string {
    if (this.applied() && item.result) return RESULTS[item.result] ?? item.result;
    return ACTIONS[item.action ?? ''] ?? item.action ?? '';
  }

  protected restart(): void {
    this.file.set(null);
    this.items.set([]);
    this.editing.set(false);
    this.failure.set(null);
  }

  /** Send the file: a run that waits for its mapping. */
  protected async send(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) return;
    const chosen = this.chosen();
    if (chosen === null) {
      this.failure.set('Choose a file first.');
      return;
    }
    const csv = await readText(chosen);
    if (typeof csv !== 'string') {
      this.failure.set(csv.problem);
      return;
    }
    await this.act(async () => {
      this.writer.remember(this.author());
      const run = await this.recon.uploadFile(this.source(), csv, { key: this.key().trim(), full: this.full() }, this.changeInfo());
      this.show(run);
      await this.router.navigate([], { queryParams: { run: run.run.id }, replaceUrl: true });
    });
  }

  /** Save the mapping and plan the run; the plan waits for the person. */
  protected async check(event: Event): Promise<void> {
    event.preventDefault();
    const f = this.file();
    if (!f || this.busy()) return;
    const rows = mappingRows(this.columns(), this.fixedClass(), this.createMissing());
    if (!rows.some((r) => r.target === 'class')) {
      this.failure.set('Choose the class of the rows: a column with the field "class", or a class for every row.');
      return;
    }
    if (!rows.some((r) => r.target === 'name')) {
      this.failure.set('Choose the column that holds the name of the item (field "name").');
      return;
    }
    await this.act(async () => {
      this.show(await this.recon.setFileMapping(f.run.id, rows, this.keep(), this.changeInfo()));
      this.editing.set(false);
      if (this.file()?.run.state === 'open') {
        await this.recon.planFile(f.run.id, this.changeInfo());
      }
      await this.follow(f.run.id);
    });
  }

  /** Import the planned file. */
  protected async approve(event: Event): Promise<void> {
    event.preventDefault();
    const f = this.file();
    if (!f || this.busy()) return;
    await this.act(async () => {
      this.writer.remember(this.author());
      await this.recon.approveRun(f.run.id, this.changeInfo(), this.atomic() && !this.tooLarge());
      await this.follow(f.run.id);
    });
  }

  protected async cancel(): Promise<void> {
    const f = this.file();
    if (!f || this.busy()) return;
    await this.act(async () => {
      await this.recon.cancelRun(f.run.id, this.changeInfo());
      this.editing.set(false);
      await this.follow(f.run.id);
    });
  }

  private async open(id: number): Promise<void> {
    await this.act(async () => {
      this.show(await this.recon.fileRun(id));
      await this.follow(id);
    });
  }

  /** Read the run until a person must act or it is finished, then read its rows. */
  private async follow(id: number): Promise<void> {
    if (this.following < 0) return;
    const mine = ++this.following;
    for (;;) {
      if (mine !== this.following) return;
      const f = await this.recon.fileRun(id);
      if (mine !== this.following) return;
      this.file.set(f);
      const state = f.run.state;
      if (state === 'open' || state === 'planned' || FINAL.has(state)) break;
      await new Promise((r) => setTimeout(r, this.pollMs));
    }
    const f = this.file();
    if (f && f.run.state !== 'open') {
      await this.readItems(f.run.id);
    }
    setTimeout(() => document.getElementById('f-state')?.focus());
  }

  private async readItems(id: number): Promise<void> {
    const page = await this.recon.runItems(id, SHOWN, 0);
    const bad = (i: RunItem) => this.isError(i) || i.action === 'review';
    this.items.set([...page.items.filter(bad), ...page.items.filter((i) => !bad(i))]);
    this.more.set(page.more);
  }

  /** Show a run of a file, and its mapping as columns. */
  private show(f: FileRun): void {
    this.file.set(f);
    const byColumn = new Map(f.rows.filter((r) => r.from_field).map((r) => [r.from_field as string, r]));
    this.columns.set(f.header.map((name) => ({ name, field: fieldText(byColumn.get(name)?.target ?? '') })));
    const fixed = f.rows.find((r) => r.target === 'class' && r.transform === 'const');
    this.fixedClass.set(typeof fixed?.transform_arg === 'string' ? fixed.transform_arg : '');
    const name = f.rows.find((r) => r.target === 'name');
    this.createMissing.set(name ? (name.may_create ?? false) : true);
    void this.loadAttrs();
  }

  /** Suggest the attributes of the class of every row, or of the class in the first rows. */
  private async loadAttrs(): Promise<void> {
    const f = this.file();
    const cls = this.fixedClass() || String(f?.samples[0]?.cells['class'] ?? '').toLowerCase();
    if (!cls) return;
    try {
      this.attrs.set((await this.api.attributes(cls)).map((a) => a.code));
    } catch {
      this.attrs.set([]);
    }
  }

  private async act(work: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.failure.set(null);
    try {
      await work();
    } catch (e) {
      this.failure.set(errorText(e));
    } finally {
      this.busy.set(false);
    }
  }
}

function errorText(e: unknown): string {
  if (!(e instanceof ApiError) || e.status === null) {
    return 'The server cannot be reached. Try again.';
  }
  if (e.status === 413) {
    return 'The file is too large. Split it into smaller files.';
  }
  if (e.status === 404) {
    return 'This file is not found, or you may not see it.';
  }
  if ((e.status === 409 || e.status === 422 || e.status === 403) && e.message) {
    return `The file could not be imported: ${e.message}.`;
  }
  return `The file could not be imported: the server answered with an error (${e.status}).`;
}
