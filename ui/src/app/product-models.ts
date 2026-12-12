import { Component, DestroyRef, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiClass, Manufacturer, ModelRule, ProductModel } from './api';
import { ApiError, ApiService, Change, ProductModelQuery } from './api.service';
import { CatalogApi } from './catalog-api';
import { Auth } from './auth';
import { Author } from './author';
import { catalogSaveError, mayChangeCatalog } from './catalog';
import { ChangeFields } from './change-fields';
import { EOL_STATUSES, MODEL_KINDS, classOptions, eolStatusOf, eolStatusText, errorText, modelKindText } from './format';
import { Rights } from './rights';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Eos } from './ui/status';
import { Table, TableScroll } from './ui/table';
import { TableToolbar } from './ui/table-toolbar';
import { Dialog } from './ui/dialog';

type Editing = { kind: 'none' } | { kind: 'manufacturer' } | { kind: 'delete-manufacturer'; item: Manufacturer } | { kind: 'rule' } | { kind: 'delete-rule'; item: ModelRule };

const FIELDS = [
  { code: 'product_model', label: 'Product model' },
  { code: 'os_model', label: 'Operating system' },
] as const;

/**
 * The product models (`/product-models`): who makes them, their kind and the end of their support, with the number of
 * items that use each. Below, the manufacturers and the rules that say which kind of model an item of a class may have.
 */
@Component({
  selector: 'app-product-models',
  imports: [Dialog, RouterLink, ChangeFields, Eos, Loading, Message, PageHeader, Table, TableScroll, TableToolbar],
  host: { class: 'c-page--list' },
  template: `
    <header appPageHeader heading="Product models">
      <ng-container ngProjectAs="[pageActions]">
        <a routerLink="/end-of-support">Items past or near the end of support</a>
        @if (writer()) {
          <a class="c-btn c-btn--primary" routerLink="/product-models/new">New product model</a>
        }
      </ng-container>
    </header>
    @if (done(); as message) {
      <p appMessage kind="success" role="status">{{ message }}</p>
    }
    <div class="filters" role="search">
      <label>
        Name
        <input type="search" #search (input)="onSearch(search.value)" placeholder="Part of a name" />
      </label>
      <label>
        Kind
        <select #kd (change)="setKind(kd.value)">
          <option value="">Any kind</option>
          @for (k of kinds; track k.code) {
            <option [value]="k.code">{{ k.label }}</option>
          }
        </select>
      </label>
      <label>
        Manufacturer
        <select #mf (change)="setFilter({ manufacturer: mf.value || undefined })">
          <option value="">Any manufacturer</option>
          @for (m of manufacturers(); track m.id) {
            <option [value]="m.id">{{ m.name }}</option>
          }
        </select>
      </label>
      <label>
        End of support
        <select #es (change)="setEol(es.value)">
          <option value="">Any</option>
          @for (s of eolStatuses; track s) {
            <option [value]="s">{{ eolStatusText(s) }}</option>
          }
        </select>
      </label>
    </div>

    @if (error(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (models(); as all) {
      <div appTableToolbar [density]="all.length > 0">
        <p class="c-table-toolbar__count" aria-live="polite">
          @if (all.length === 0) {
            No product models match.
          } @else {
            {{ all.length }} product model{{ all.length === 1 ? '' : 's' }}
          }
        </p>
      </div>
      @if (all.length > 0) {
        <div appTableScroll label="Product models">
        <table appTable>
          <caption class="visually-hidden">Product models</caption>
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col">Manufacturer</th>
              <th scope="col">Kind</th>
              <th scope="col">End of sale</th>
              <th scope="col">End of support</th>
              <th scope="col" class="is-num">Items</th>
            </tr>
          </thead>
          <tbody>
            @for (m of all; track m.id) {
              <tr>
                <th scope="row">
                  @if (writer()) {
                    <a class="c-table__primary" [routerLink]="['/product-models', m.id, 'edit']">{{ m.name }}{{ m.version ? ' ' + m.version : '' }}</a>
                  } @else {
                    {{ m.name }}{{ m.version ? ' ' + m.version : '' }}
                  }
                </th>
                <td>{{ m.manufacturer.name }}</td>
                <td>{{ modelKindText(m.kind) }}</td>
                <td>{{ m.end_of_sale ?? '—' }}</td>
                <td [class.eol-ended]="m.eol_status === 'ended'"><span [appEos]="m.eol_status" [date]="m.end_of_support"></span></td>
                <td class="is-num">
                  @if (m.items > 0) {
                    <a routerLink="/" [queryParams]="{ product_model: m.id }">{{ m.items }} item{{ m.items === 1 ? '' : 's' }}</a>
                  } @else {
                    None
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

    <h2>Manufacturers</h2>
    @if (manufacturers().length === 0) {
      <p class="muted">There are no manufacturers.</p>
    } @else {
      <div appTableScroll label="Manufacturers">
      <table appTable>
        <caption class="visually-hidden">Manufacturers</caption>
        <thead>
          <tr>
            <th scope="col">Name</th>
            <th scope="col" class="is-num">Product models</th>
            @if (writer()) {
              <th scope="col"><span class="visually-hidden">Actions</span></th>
            }
          </tr>
        </thead>
        <tbody>
          @for (m of manufacturers(); track m.id) {
            <tr>
              <th scope="row">{{ m.name }}</th>
              <td class="is-num">{{ m.models }}</td>
              @if (writer()) {
                <td>
                  @if (m.models === 0 && editing().kind === 'none') {
                    <button type="button" class="link" (click)="open({ kind: 'delete-manufacturer', item: m })" [attr.aria-label]="'Delete ' + m.name">
                      Delete
                    </button>
                  }
                </td>
              }
            </tr>
          }
        </tbody>
      </table>
      </div>
    }
    @if (writer()) {
      @switch (editing().kind) {
        @case ('manufacturer') {
          <form class="edit confirm" (submit)="addManufacturer($event)" novalidate aria-label="Add a manufacturer">
            @if (failure(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            }
            <div class="field">
              <label for="m-name">Name</label>
              <input id="m-name" #mn aria-required="true" (input)="name.set(mn.value)" />
            </div>
            <app-change-fields prefix="m" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Add the manufacturer</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        }
        @case ('delete-manufacturer') {
          <dialog appDialog label="Delete a manufacturer" (cancelled)="close()">
            <form class="edit confirm" (submit)="deleteManufacturer($event)" novalidate aria-label="Delete a manufacturer">
              <p>Delete the manufacturer {{ editedManufacturer()?.name }}?</p>
              @if (failure(); as message) {
                <p appMessage kind="error" role="alert">{{ message }}</p>
              }
              <app-change-fields prefix="dm" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div class="actions">
                <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                <button type="button" (click)="close()">Cancel</button>
              </div>
            </form>
          </dialog>
        }
        @case ('none') {
          <div class="actions">
            <button type="button" id="add-manufacturer" (click)="open({ kind: 'manufacturer' })">Add a manufacturer</button>
          </div>
        }
      }
    }

    <h2>Which items may have which models</h2>
    <p class="muted">An item may point to a model only when a rule allows the kind of the model for its class, or for a class above it.</p>
    @if (rules().length === 0) {
      <p class="muted">There are no rules: no item may have a model.</p>
    } @else {
      <div appTableScroll label="Rules of product models">
      <table appTable>
        <caption class="visually-hidden">Rules of product models</caption>
        <thead>
          <tr>
            <th scope="col">Class</th>
            <th scope="col">Field</th>
            <th scope="col">Kind of model</th>
            @if (rights.isAdmin()) {
              <th scope="col"><span class="visually-hidden">Actions</span></th>
            }
          </tr>
        </thead>
        <tbody>
          @for (r of rules(); track r.class + r.field + r.kind) {
            <tr>
              <th scope="row">{{ r.class_label }}</th>
              <td>{{ fieldText(r.field) }}</td>
              <td>{{ modelKindText(r.kind) }}</td>
              @if (rights.isAdmin()) {
                <td>
                  @if (editing().kind === 'none') {
                    <button type="button" class="link" (click)="open({ kind: 'delete-rule', item: r })" [attr.aria-label]="'Delete the rule ' + r.class_label + ', ' + fieldText(r.field) + ', ' + modelKindText(r.kind)">
                      Delete
                    </button>
                  }
                </td>
              }
            </tr>
          }
        </tbody>
      </table>
      </div>
    }
    @if (rights.isAdmin()) {
      @switch (editing().kind) {
        @case ('rule') {
          <form class="edit confirm" (submit)="addRule($event)" novalidate aria-label="Add a rule">
            @if (failure(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            }
            <div class="field">
              <label for="r-class">Class</label>
              <select id="r-class" #rc aria-required="true" (change)="ruleClass.set(rc.value)">
                <option value="">Choose a class</option>
                @for (c of classChoices(); track c.code) {
                  <option [value]="c.code" [style.padding-left.em]="c.depth * 1.5">{{ c.label }}</option>
                }
              </select>
            </div>
            <div class="field">
              <label for="r-field">Field</label>
              <select id="r-field" #rf (change)="ruleField.set(rf.value)">
                @for (f of fields; track f.code) {
                  <option [value]="f.code">{{ f.label }}</option>
                }
              </select>
            </div>
            <div class="field">
              <label for="r-kind">Kind of model</label>
              <select id="r-kind" #rk (change)="ruleKind.set(rk.value)">
                @for (k of kinds; track k.code) {
                  <option [value]="k.code">{{ k.label }}</option>
                }
              </select>
            </div>
            <app-change-fields prefix="r" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
            <div class="actions">
              <button type="submit" class="primary" [disabled]="busy()">Add the rule</button>
              <button type="button" (click)="close()">Cancel</button>
            </div>
          </form>
        }
        @case ('delete-rule') {
          <dialog appDialog label="Delete a rule" (cancelled)="close()">
            <form class="edit confirm" (submit)="deleteRule($event)" novalidate aria-label="Delete a rule">
              <p>Delete this rule? Items that need it must change first.</p>
              @if (failure(); as message) {
                <p appMessage kind="error" role="alert">{{ message }}</p>
              }
              <app-change-fields prefix="dr" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
              <div class="actions">
                <button type="submit" class="danger" [disabled]="busy()">Delete</button>
                <button type="button" (click)="close()">Cancel</button>
              </div>
            </form>
          </dialog>
        }
        @case ('none') {
          <div class="actions">
            <button type="button" id="add-rule" (click)="open({ kind: 'rule' })">Add a rule</button>
          </div>
        }
      }
    }
  `,
})
export class ProductModels {
  protected readonly rights = inject(Rights);
  private readonly auth = inject(Auth);
  private readonly api = inject(ApiService);
  private readonly catalog = inject(CatalogApi);
  private readonly writerName = inject(Author);

  protected readonly writer = computed(() => mayChangeCatalog(this.auth));
  protected readonly models = signal<ProductModel[] | null>(null);
  protected readonly manufacturers = signal<Manufacturer[]>([]);
  protected readonly rules = signal<ModelRule[]>([]);
  protected readonly classChoices = signal<{ code: string; label: string; depth: number }[]>([]);
  protected readonly error = signal<string | null>(null);
  private readonly query = signal<ProductModelQuery>({});
  protected readonly editing = signal<Editing>({ kind: 'none' });
  protected readonly editedManufacturer = computed(() => {
    const e = this.editing();
    return e.kind === 'delete-manufacturer' ? e.item : null;
  });
  protected readonly name = signal('');
  protected readonly ruleClass = signal('');
  protected readonly ruleField = signal('product_model');
  protected readonly ruleKind = signal('hardware');
  protected readonly author = signal(this.writerName.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly failure = signal<string | null>(null);
  protected readonly done = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly kinds = MODEL_KINDS;
  protected readonly fields = FIELDS;
  protected readonly eolStatuses = EOL_STATUSES;
  protected readonly eolStatusText = eolStatusText;
  protected readonly modelKindText = modelKindText;
  private latest = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor() {
    inject(DestroyRef).onDestroy(() => clearTimeout(this.timer));
    void this.loadModels();
    void this.loadOthers();
    this.api.classes().then(
      (classes: CiClass[]) => this.classChoices.set(classOptions(classes)),
      () => undefined,
    );
  }

  protected fieldText(field: string): string {
    return FIELDS.find((f) => f.code === field)?.label ?? field;
  }

  protected onSearch(value: string): void {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.setFilter({ q: value.trim() || undefined }), 250);
  }

  protected setKind(value: string): void {
    this.setFilter({ kind: MODEL_KINDS.find((k) => k.code === value)?.code });
  }

  protected setEol(value: string): void {
    const status = eolStatusOf(value);
    this.setFilter({ eol_status: status ? [status] : undefined });
  }

  protected setFilter(part: ProductModelQuery): void {
    this.query.update((q) => ({ ...q, ...part }));
    void this.loadModels();
  }

  protected open(editing: Editing): void {
    this.name.set('');
    this.ruleClass.set('');
    this.ruleField.set('product_model');
    this.ruleKind.set('hardware');
    this.failure.set(null);
    this.done.set(null);
    this.editing.set(editing);
  }

  protected close(): void {
    this.editing.set({ kind: 'none' });
    this.failure.set(null);
  }

  protected async addManufacturer(event: Event): Promise<void> {
    event.preventDefault();
    const name = this.name().trim();
    if (!name) {
      this.failure.set('Give a name.');
      return;
    }
    await this.run(() => this.catalog.createManufacturer({ name }, this.change()), 'The manufacturer is added.', 'The manufacturer', 'a manufacturer with this name exists already.');
  }

  protected async deleteManufacturer(event: Event): Promise<void> {
    event.preventDefault();
    const e = this.editing();
    if (e.kind === 'delete-manufacturer') {
      await this.run(() => this.catalog.deleteManufacturer(e.item.id, this.change()), 'The manufacturer is deleted.', 'The manufacturer', '');
    }
  }

  protected async addRule(event: Event): Promise<void> {
    event.preventDefault();
    const field = FIELDS.find((f) => f.code === this.ruleField())?.code;
    const kind = MODEL_KINDS.find((k) => k.code === this.ruleKind())?.code;
    if (!this.ruleClass() || !field || !kind) {
      this.failure.set('Choose a class.');
      return;
    }
    const body = { class: this.ruleClass(), field, kind };
    await this.run(() => this.catalog.createModelRule(body, this.change()), 'The rule is added.', 'The rule', 'this rule exists already.');
  }

  protected async deleteRule(event: Event): Promise<void> {
    event.preventDefault();
    const e = this.editing();
    if (e.kind === 'delete-rule') {
      await this.run(() => this.catalog.deleteModelRule(e.item, this.change()), 'The rule is deleted.', 'The rule', '');
    }
  }

  private change(): Change {
    this.writerName.remember(this.author());
    return { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
  }

  private async run(write: () => Promise<unknown>, done: string, what: string, taken: string): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.failure.set(null);
    try {
      await write();
      this.editing.set({ kind: 'none' });
      this.done.set(done);
      await this.loadOthers();
    } catch (e) {
      this.failure.set(catalogSaveError(e, what, taken));
    } finally {
      this.busy.set(false);
    }
  }

  private async loadModels(): Promise<void> {
    const ticket = ++this.latest;
    try {
      const models = await this.api.productModels(this.query());
      if (ticket === this.latest) {
        this.models.set(models);
        this.error.set(null);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.models.set(null);
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The product models'));
      }
    }
  }

  /** The manufacturers and the rules: a failure leaves them empty, the models are still shown. */
  private async loadOthers(): Promise<void> {
    const [manufacturers, rules] = await Promise.all([this.catalog.manufacturers().catch(() => []), this.catalog.modelRules().catch(() => [])]);
    this.manufacturers.set(manufacturers);
    this.rules.set(rules);
  }
}
