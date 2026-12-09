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
  imports: [RouterLink, ChangeFields],
  template: `
    <p><a routerLink="/product-models">← All product models</a></p>
    @if (id()) {
      <h1>Edit {{ heading() }}</h1>
    } @else {
      <h1>New product model</h1>
    }

    @if (loadError(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (ready()) {
      @if (original(); as m) {
        <p>
          @if (m.items > 0) {
            <a routerLink="/" [queryParams]="{ product_model: m.id }">{{ m.items }} item{{ m.items === 1 ? '' : 's' }} use this model</a>
          } @else {
            No item uses this model.
          }
        </p>
      }
      <form class="edit" (submit)="save($event)" novalidate>
        @if (failure(); as message) {
          <p class="message error" role="alert">{{ message }}</p>
        }
        <div class="field">
          <label for="p-manufacturer">Manufacturer</label>
          <select id="p-manufacturer" #mf aria-required="true" (change)="manufacturer.set(mf.value)" [attr.aria-invalid]="!!errors()['manufacturer']"
            [attr.aria-describedby]="errors()['manufacturer'] ? 'e-p-manufacturer' : null">
            <option value="" disabled [selected]="!manufacturer()">Choose a manufacturer</option>
            @for (m of manufacturers(); track m.id) {
              <option [value]="m.id" [selected]="m.id === manufacturer()">{{ m.name }}</option>
            }
          </select>
          @if (errors()['manufacturer']; as e) {
            <p class="field-error" id="e-p-manufacturer">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="p-name">Name</label>
          <input id="p-name" #nm aria-required="true" [value]="name()" (input)="name.set(nm.value)" [attr.aria-invalid]="!!errors()['name']"
            [attr.aria-describedby]="errors()['name'] ? 'e-p-name' : null" />
          @if (errors()['name']; as e) {
            <p class="field-error" id="e-p-name">{{ e }}</p>
          }
        </div>
        <div class="field">
          <label for="p-version">Version <span class="muted">(optional)</span></label>
          <input id="p-version" #vs [value]="version()" (input)="version.set(vs.value)" />
        </div>
        <div class="field">
          @if (original(); as m) {
            <span class="label">Kind</span>
            <p class="value">{{ modelKindText(m.kind) }}</p>
          } @else {
            <label for="p-kind">Kind</label>
            <select id="p-kind" #kd aria-describedby="h-p-kind" (change)="kind.set(kindOf(kd.value))">
              @for (k of kinds; track k.code) {
                <option [value]="k.code" [selected]="k.code === kind()">{{ k.label }}</option>
              }
            </select>
            <p class="muted hint" id="h-p-kind">It cannot change later.</p>
          }
        </div>
        @for (d of dates; track d.code) {
          <div class="field">
            <label [for]="'p-' + d.code">{{ d.label }} <span class="muted">(optional)</span></label>
            <input type="date" [id]="'p-' + d.code" #dt [value]="dateValues()[d.code]" (input)="setDate(d.code, dt.value)"
              [attr.aria-invalid]="!!errors()['dates']" [attr.aria-describedby]="errors()['dates'] ? 'e-p-dates' : null" />
          </div>
        }
        @if (errors()['dates']; as e) {
          <p class="field-error" id="e-p-dates">{{ e }}</p>
        }
        <div class="field">
          <label for="p-notes">Notes <span class="muted">(optional)</span></label>
          <textarea id="p-notes" #nt rows="3" [value]="notes()" (input)="notes.set(nt.value)"></textarea>
        </div>

        <h2>About this change</h2>
        <app-change-fields prefix="p" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />

        <div class="actions">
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
        <form class="edit confirm" (submit)="remove($event, m)" novalidate aria-labelledby="del-title">
          <h2 id="del-title">Delete {{ modelText(m) }}?</h2>
          <p>A model that an item uses, or used, cannot be deleted.</p>
          @if (deleteError(); as message) {
            <p class="message error" role="alert">{{ message }}</p>
          }
          <div class="actions">
            <button type="submit" class="danger" [disabled]="busy()">Delete</button>
            <button type="button" (click)="confirmDelete.set(false)">Cancel</button>
          </div>
        </form>
      }
    } @else {
      <p class="message" role="status">Loading…</p>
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
