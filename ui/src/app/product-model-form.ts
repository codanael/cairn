import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { Title } from '@angular/platform-browser';
import { Router, RouterLink } from '@angular/router';
import { Manufacturer, ProductModel, ProductModelPatch } from './api';
import { ApiError, ApiService } from './api.service';
import { CatalogApi } from './catalog-api';
import { Author } from './author';
import { catalogSaveError, dateOrNull, datesProblem } from './catalog';
import { ChangeFields } from './change-fields';
import { MODEL_KINDS, ModelKind, errorText, modelKindText, modelText } from './format';
import { Field, FieldControl, FieldError } from './ui/field';
import { Form, focusFirstError } from './ui/form';
import { FormActions } from './ui/form-actions';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { PageHeader } from './ui/page-header';
import { Dialog } from './ui/dialog';
import { whenDrawn } from './ui/later';

/** The date fields of a model, in the order of its life. */
const DATES = [
  { code: 'end_of_sale', label: 'End of sale' },
  { code: 'end_of_support', label: 'End of support' },
  { code: 'end_of_extended_support', label: 'End of extended support' },
] as const;
type DateField = (typeof DATES)[number]['code'];

/** Create a product model (`/product-models/new`) or change one (`/product-models/:id/edit`). */
@Component({
  selector: 'app-product-model-form',
  imports: [Dialog, RouterLink, ChangeFields, Field, FieldControl, FieldError, Form, FormActions, Loading, Message, PageHeader],
  host: { class: 'c-page--form' },
  template: `
    <p class="c-back"><a routerLink="/product-models">← All product models</a></p>
    @if (id()) {
      <header appPageHeader [heading]="'Edit ' + heading()">
        <ng-container ngProjectAs="[pageMeta]">
          @if (ready() && original(); as m) {
            @if (m.items > 0) {
              <a routerLink="/" [queryParams]="{ product_model: m.id }">{{ m.items }} item{{ m.items === 1 ? '' : 's' }} use this model</a>
            } @else {
              <span>No item uses this model.</span>
            }
          }
        </ng-container>
      </header>
    } @else {
      <header appPageHeader heading="New product model"></header>
    }

    @if (loadError(); as message) {
      <p appMessage kind="error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      <form appForm (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p appMessage kind="error" role="alert">{{ message }}</p>
        }
        <p class="c-form__note">Fields marked * are required.</p>
        <div appField label="Manufacturer" for="p-manufacturer" [required]="true" [error]="errors()['manufacturer']" errorId="e-p-manufacturer">
          <select id="p-manufacturer" appControl #mf (change)="manufacturer.set(mf.value)">
            <option value="" disabled [selected]="!manufacturer()">Choose a manufacturer</option>
            @for (m of manufacturers(); track m.id) {
              <option [value]="m.id" [selected]="m.id === manufacturer()">{{ m.name }}</option>
            }
          </select>
        </div>
        <div class="c-form__row">
          <div appField label="Name" for="p-name" [required]="true" [error]="errors()['name']" errorId="e-p-name">
            <input id="p-name" appControl #nm [value]="name()" (input)="name.set(nm.value)" />
          </div>
          <div appField label="Version" [optional]="true" for="p-version">
            <input id="p-version" appControl #vs [value]="version()" (input)="version.set(vs.value)" />
          </div>
        </div>
        @if (original(); as m) {
          <div appField label="Kind" [value]="modelKindText(m.kind)"></div>
        } @else {
          <div appField label="Kind" for="p-kind" hint="It cannot change later." hintId="h-p-kind">
            <select id="p-kind" appControl #kd (change)="kind.set(kindOf(kd.value))">
              @for (k of kinds; track k.code) {
                <option [value]="k.code" [selected]="k.code === kind()">{{ k.label }}</option>
              }
            </select>
          </div>
        }
        <fieldset class="c-form__section">
          <legend>Dates</legend>
          <div class="c-form__row">
            @for (d of dates; track d.code) {
              <div appField [label]="d.label" [optional]="true" [for]="'p-' + d.code">
                <input type="date" [id]="'p-' + d.code" #dt [value]="dateValues()[d.code]" (input)="setDate(d.code, dt.value)"
                  [attr.aria-invalid]="errors()['dates'] ? 'true' : null" [attr.aria-describedby]="errors()['dates'] ? 'e-p-dates' : null" />
              </div>
            }
          </div>
          @if (errors()['dates']; as e) {
            <p appFieldError id="e-p-dates">{{ e }}</p>
          }
        </fieldset>
        <div appField label="Notes" [optional]="true" for="p-notes">
          <textarea id="p-notes" appControl #nt rows="3" [value]="notes()" (input)="notes.set(nt.value)"></textarea>
        </div>

        <app-change-fields prefix="p" [section]="true" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />

        <div appFormActions [sticky]="true">
          <button type="submit" class="primary" [disabled]="busy()">{{ id() ? 'Save' : 'Create' }}</button>
          <a routerLink="/product-models">Cancel</a>
          @if (original() && !confirmDelete()) {
            <button type="button" id="delete-model" class="danger" (click)="confirmDelete.set(true)">Delete</button>
          }
        </div>
        @if (unchanged()) {
          <p class="message" role="status">There are no changes to save.</p>
        }
      </form>
      @if (confirmDelete() && original(); as m) {
        <dialog appDialog labelledby="del-title" (cancelled)="confirmDelete.set(false)">
          <form class="edit confirm" (submit)="remove($event, m)" novalidate aria-labelledby="del-title">
            <h2 id="del-title">Delete {{ modelText(m) }}?</h2>
            <p>A model that an item uses, or used, cannot be deleted.</p>
            @if (deleteError(); as message) {
              <p appMessage kind="error" role="alert">{{ message }}</p>
            }
            <div class="actions">
              <button type="submit" class="danger" [disabled]="busy()">Delete</button>
              <button type="button" (click)="confirmDelete.set(false)">Cancel</button>
            </div>
          </form>
        </dialog>
      }
    } @else {
      <p appLoading>Loading…</p>
    }
  `,
})
export class ProductModelForm {
  /** The `:id` of the route when editing; empty when creating. */
  readonly id = input<string>();

  private readonly api = inject(ApiService);

  private readonly catalog = inject(CatalogApi);
  private readonly router = inject(Router);
  private readonly writer = inject(Author);
  private readonly title = inject(Title);

  protected readonly kinds = MODEL_KINDS;
  protected readonly dates = DATES;
  protected readonly modelText = modelText;
  protected readonly modelKindText = modelKindText;
  protected readonly manufacturers = signal<Manufacturer[]>([]);
  protected readonly original = signal<ProductModel | null>(null);
  protected readonly heading = computed(() => {
    const model = this.original();
    return model ? modelText(model) : 'product model';
  });
  protected readonly manufacturer = signal('');
  protected readonly name = signal('');
  protected readonly version = signal('');
  protected readonly kind = signal<ModelKind>('hardware');
  protected readonly dateValues = signal<Record<DateField, string>>({ end_of_sale: '', end_of_support: '', end_of_extended_support: '' });
  protected readonly notes = signal('');
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly deleteError = signal<string | null>(null);
  protected readonly confirmDelete = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly busy = signal(false);
  protected readonly ready = signal(false);

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  protected kindOf(value: string): ModelKind {
    return MODEL_KINDS.find((k) => k.code === value)?.code ?? 'hardware';
  }

  protected setDate(field: DateField, value: string): void {
    this.dateValues.update((d) => ({ ...d, [field]: value }));
  }

  private async load(id: string | undefined): Promise<void> {
    this.title.setTitle(id ? 'Edit product model · Cairn' : 'New product model · Cairn');
    try {
      const [manufacturers, found] = await Promise.all([this.catalog.manufacturers(), id ? this.api.productModels({ id: [id] }) : Promise.resolve([])]);
      this.manufacturers.set(manufacturers);
      if (id) {
        const model = found.find((m) => m.id === id);
        if (!model) {
          this.loadError.set('This product model was not found. It may have been deleted.');
          return;
        }
        this.original.set(model);
        this.manufacturer.set(model.manufacturer.id);
        this.name.set(model.name);
        this.version.set(model.version);
        this.kind.set(model.kind);
        this.dateValues.set({
          end_of_sale: model.end_of_sale ?? '',
          end_of_support: model.end_of_support ?? '',
          end_of_extended_support: model.end_of_extended_support ?? '',
        });
        this.notes.set(model.notes ?? '');
        this.title.setTitle(`Edit ${modelText(model)} · Cairn`);
      }
      this.ready.set(true);
    } catch (e) {
      this.loadError.set(errorText(e instanceof ApiError ? e.status : null, id ? 'This product model' : 'The form'));
    }
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.failure.set(null);
    this.unchanged.set(false);
    const errors: Record<string, string> = {};
    const name = this.name().trim();
    const d = this.dateValues();
    if (!this.manufacturer()) {
      errors['manufacturer'] = 'Choose a manufacturer.';
    }
    if (!name) {
      errors['name'] = 'Name is required.';
    }
    const problem = datesProblem(d.end_of_sale, d.end_of_support, d.end_of_extended_support);
    if (problem) {
      errors['dates'] = problem;
    }
    this.errors.set(errors);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      const form = event.target as HTMLElement;
      whenDrawn(() => focusFirstError(form));
      return;
    }
    const fields = {
      manufacturer_id: this.manufacturer(),
      name,
      version: this.version().trim(),
      end_of_sale: dateOrNull(d.end_of_sale),
      end_of_support: dateOrNull(d.end_of_support),
      end_of_extended_support: dateOrNull(d.end_of_extended_support),
      notes: this.notes().trim() || null,
    };
    const original = this.original();
    const change = { actor: this.author(), reason: this.reason(), ticket: this.ticket() };
    this.writer.remember(this.author());
    this.busy.set(true);
    try {
      if (original) {
        const before: Record<keyof typeof fields, string | null> = {
          manufacturer_id: original.manufacturer.id,
          name: original.name,
          version: original.version,
          end_of_sale: original.end_of_sale,
          end_of_support: original.end_of_support,
          end_of_extended_support: original.end_of_extended_support,
          notes: original.notes,
        };
        const patch: ProductModelPatch = Object.fromEntries(Object.entries(fields).filter(([k, v]) => before[k as keyof typeof fields] !== v));
        if (Object.keys(patch).length === 0) {
          this.unchanged.set(true);
          return;
        }
        await this.catalog.updateProductModel(original.id, { ...patch, row_version: original.row_version }, change);
      } else {
        await this.catalog.createProductModel({ ...fields, kind: this.kind() }, change);
      }
      await this.router.navigateByUrl('/product-models');
    } catch (e) {
      this.failure.set(catalogSaveError(e, original ? 'The product model' : 'The new product model', 'this manufacturer has a model with this name and version already.'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async remove(event: Event, model: ProductModel): Promise<void> {
    event.preventDefault();
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.deleteError.set(null);
    try {
      await this.catalog.deleteProductModel(model.id, { actor: this.author(), reason: this.reason(), ticket: this.ticket() });
      await this.router.navigateByUrl('/product-models');
    } catch (e) {
      this.deleteError.set(catalogSaveError(e, 'The product model', '').replace('could not be saved', 'could not be deleted'));
    } finally {
      this.busy.set(false);
    }
  }
}
