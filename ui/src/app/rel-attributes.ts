import { Component, OnInit, inject, input, model, output, signal } from '@angular/core';
import { AttributeDefinition, CiRelationship } from './api';
import { ApiError, ApiService } from './api.service';
import { Author } from './author';
import { ChangeFields } from './change-fields';
import { attributeChanges, choicesFor, controlFor, exampleFor, fieldText, inputTypeFor, saveErrorText } from './edit';

/**
 * The fields of the attributes of a relationship (ADR 0025), one per definition, with the controls and checks of the
 * attributes of items. `prefix` makes the ids unique on the page.
 */
@Component({
  selector: 'app-attr-fields',
  template: `
    @for (d of defs(); track d.code) {
      <div class="field">
        <label [for]="id(d)">
          {{ d.label }}
          @if (!d.is_required) {
            <span class="muted">(optional)</span>
          }
        </label>
        @switch (control(d)) {
          @case ('select') {
            <select [id]="id(d)" #sel (change)="set(d.code, sel.value)" [attr.aria-invalid]="!!errors()[d.code]"
              [attr.aria-required]="d.is_required || null" [attr.aria-describedby]="describedBy(d)">
              <option value="" [selected]="!texts()[d.code]">Not set</option>
              @for (c of choices(d, texts()[d.code] ?? ''); track c.value) {
                <option [value]="c.value" [selected]="c.value === texts()[d.code]">{{ c.label }}</option>
              }
            </select>
          }
          @case ('textarea') {
            <textarea [id]="id(d)" #ta rows="3" [value]="texts()[d.code] ?? ''" (input)="set(d.code, ta.value)"
              [attr.aria-invalid]="!!errors()[d.code]" [attr.aria-required]="d.is_required || null"
              [attr.aria-describedby]="describedBy(d)"></textarea>
          }
          @default {
            <input [id]="id(d)" #tx [attr.type]="control(d) === 'date' ? 'date' : inputType(d)" [value]="texts()[d.code] ?? ''"
              [attr.placeholder]="example(d) || null"
              [attr.inputmode]="d.data_type === 'int' || d.data_type === 'decimal' ? 'decimal' : null"
              (input)="set(d.code, tx.value)" [attr.aria-invalid]="!!errors()[d.code]"
              [attr.aria-required]="d.is_required || null" [attr.aria-describedby]="describedBy(d)" />
          }
        }
        @if (d.help_text) {
          <p class="muted hint" [id]="prefix() + '-h-' + d.code">{{ d.help_text }}</p>
        }
        @if (errors()[d.code]; as e) {
          <p class="field-error" [id]="prefix() + '-e-' + d.code">{{ e }}</p>
        }
      </div>
    }
  `,
})
export class AttrFields {
  readonly prefix = input.required<string>();
  readonly defs = input.required<AttributeDefinition[]>();
  readonly texts = model<Record<string, string>>({});
  readonly errors = input<Record<string, string>>({});
  protected readonly control = controlFor;
  protected readonly choices = choicesFor;
  protected readonly example = exampleFor;
  protected readonly inputType = inputTypeFor;

  protected id(d: AttributeDefinition): string {
    return `${this.prefix()}-a-${d.code}`;
  }

  protected set(code: string, value: string): void {
    this.texts.update((t) => ({ ...t, [code]: value }));
  }

  protected describedBy(d: AttributeDefinition): string | null {
    const p = this.prefix();
    const ids = [this.errors()[d.code] ? `${p}-e-${d.code}` : '', d.help_text ? `${p}-h-${d.code}` : ''].filter((x) => x);
    return ids.length > 0 ? ids.join(' ') : null;
  }
}

/** Change the attributes of one relationship of an item: only the changed values are sent, with its version. */
@Component({
  selector: 'app-rel-edit',
  imports: [AttrFields, ChangeFields],
  template: `
    <form class="edit" (submit)="save($event)" novalidate [attr.aria-labelledby]="'rel-edit-' + rel().id">
      <h3 [id]="'rel-edit-' + rel().id" tabindex="-1">Change "{{ title() }}"</h3>
      @if (failure(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      }
      <app-attr-fields [prefix]="'re-' + rel().id" [defs]="defs()" [(texts)]="texts" [errors]="errors()" />
      <app-change-fields [prefix]="'re-' + rel().id" [(author)]="author" [(reason)]="reason" [(ticket)]="ticket" />
      <div class="actions">
        <button type="submit" class="primary" [disabled]="saving()">Save</button>
        <button type="button" (click)="cancelled.emit()">Cancel</button>
      </div>
      @if (unchanged()) {
        <p class="message" role="status">There are no changes to save.</p>
      }
    </form>
  `,
})
export class RelEdit implements OnInit {
  readonly rel = input.required<CiRelationship>();
  readonly defs = input.required<AttributeDefinition[]>();
  /** The relationship in words, e.g. `runs on srv-1`. */
  readonly title = input.required<string>();
  readonly saved = output<void>();
  readonly cancelled = output<void>();

  private readonly api = inject(ApiService);
  private readonly writer = inject(Author);
  protected readonly texts = signal<Record<string, string>>({});
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly failure = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly unchanged = signal(false);
  protected readonly author = signal(this.writer.name());
  protected readonly reason = signal('');
  protected readonly ticket = signal('');

  ngOnInit(): void {
    const attrs = this.rel().attrs ?? {};
    this.texts.set(Object.fromEntries(this.defs().map((d) => [d.code, fieldText(d, attrs[d.code])])));
    setTimeout(() => document.getElementById(`rel-edit-${this.rel().id}`)?.focus());
  }

  protected async save(event: Event): Promise<void> {
    event.preventDefault();
    if (this.saving()) {
      return;
    }
    const rel = this.rel();
    const { attrs, errors } = attributeChanges(this.defs(), this.texts(), rel.attrs ?? {});
    this.errors.set(errors);
    this.unchanged.set(false);
    if (Object.keys(errors).length > 0) {
      this.failure.set('Some fields need a fix before saving.');
      return;
    }
    if (Object.keys(attrs).length === 0) {
      this.failure.set(null);
      this.unchanged.set(true);
      return;
    }
    this.writer.remember(this.author());
    this.saving.set(true);
    this.failure.set(null);
    try {
      await this.api.updateRelationship(
        rel.id,
        { attrs, row_version: rel.row_version },
        { actor: this.author(), reason: this.reason(), ticket: this.ticket() },
      );
      this.saved.emit();
    } catch (e) {
      const status = e instanceof ApiError ? e.status : null;
      this.failure.set(saveErrorText(status, e instanceof ApiError ? e.message : '', 'The relationship'));
    } finally {
      this.saving.set(false);
    }
  }
}
