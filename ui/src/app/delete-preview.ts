import { Component, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { DeletePreview } from './api';
import { ApiError } from './api.service';
import { BulkApi } from './bulk-api';
import { criticalityText, errorText } from './format';

// What deleting items will do (roadmap 6.7, ADR 0060): the summary of a preview, shared by the page "Delete items" and
// the confirmation of a delete on the item page. The item page loads this file on first use (`@defer`), so the first
// download does not grow.

/** "1 item", "3 items". */
export function itemCount(n: number): string {
  return n === 1 ? '1 item' : `${n} items`;
}

/** The effects with a count, as "Contacts: 3". Kinds with nothing are left out. */
export function effectLines(preview: DeletePreview): string[] {
  return preview.effects.filter((e) => e.count > 0).map((e) => `${e.label}: ${e.count}`);
}

/** The impact in words, or null when nothing depends on the items. */
export function impactText(preview: DeletePreview): string | null {
  const { items, hidden, highest_criticality } = preview.impact;
  const them = preview.count === 1 ? 'it' : 'them';
  const verb = (n: number) => (n === 1 ? 'depends' : 'depend');
  const level = highest_criticality ? ` (the most critical: ${criticalityText(highest_criticality).toLowerCase()})` : '';
  const others = `${itemCount(hidden)} of organizations you cannot see`;
  if (items > 0 && hidden > 0) {
    return `${itemCount(items)}${level} and ${others} depend on ${them}.`;
  }
  if (items > 0) {
    return `${itemCount(items)} ${verb(items)} on ${them}${level}.`;
  }
  if (hidden > 0) {
    return `${others} ${verb(hidden)} on ${them}.`;
  }
  return null;
}

/** The summary of a preview: what is refused, the relationships, what depends on the items and what else goes. */
@Component({
  selector: 'app-delete-summary',
  imports: [RouterLink],
  styles: `
    ul.compact { margin: 0.25rem 0 0.5rem; }
  `,
  template: `
    @let p = preview();
    @if (p.refused_count > 0) {
      <div class="message error" role="alert" id="delete-refused">
        <p>You may not delete {{ p.refused_count === p.count && p.count === 1 ? 'this item' : itemCount(p.refused_count) + ' of these' }}. Nothing is deleted while {{ p.refused_count === 1 ? 'it is' : 'they are' }} in the list:</p>
        <ul class="compact">
          @for (r of p.refused; track r.id) {
            <li><a [routerLink]="['/cis', r.id]">{{ r.name }}</a>: {{ r.reason }}</li>
          }
        </ul>
        @if (p.refused_count > p.refused.length) {
          <p>And {{ p.refused_count - p.refused.length }} more.</p>
        }
      </div>
    }
    <h3>Relationships deleted with {{ p.count === 1 ? 'it' : 'them' }}</h3>
    @if (p.relationships.total === 0) {
      <p id="delete-rels">None.</p>
    } @else {
      <ul class="compact" id="delete-rels">
        @for (g of p.relationships.groups; track g.rel_type + g.direction) {
          <li>
            {{ g.label }} ({{ g.count }}):
            @for (x of g.items; track x.id; let last = $last) {
              <a [routerLink]="['/cis', x.id]">{{ x.name }}</a>{{ last ? '' : ', ' }}
            }
            @if (g.count > g.items.length) {
              and {{ g.count - g.items.length }} more
            }
          </li>
        }
        @if (p.relationships.within > 0) {
          <li>{{ p.relationships.within }} between two of these items</li>
        }
      </ul>
    }
    @if (p.read_isolated) {
      <p class="muted">Relationships to items you cannot see are deleted too. They are not counted here.</p>
    }
    <h3>What depends on {{ p.count === 1 ? 'it' : 'them' }}</h3>
    <p id="delete-impact">{{ impactText(p) ?? 'Nothing.' }}</p>
    @if (effectLines(p); as lines) {
      @if (lines.length > 0) {
        <h3>Also no longer shown</h3>
        <ul class="compact" id="delete-effects">
          @for (line of lines; track line) {
            <li>{{ line }}</li>
          }
        </ul>
      }
    }
    <p class="muted">A deleted item keeps its history. It can be restored from <a routerLink="/deleted">Deleted items</a>.</p>
  `,
})
export class DeleteSummary {
  readonly preview = input.required<DeletePreview>();
  protected readonly itemCount = itemCount;
  protected readonly impactText = impactText;
  protected readonly effectLines = effectLines;
}

/** The preview of the delete of one item, for its page: loaded when the user asks to delete it. */
@Component({
  selector: 'app-ci-delete-preview',
  imports: [DeleteSummary],
  template: `
    @if (error(); as message) {
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (preview(); as p) {
      <app-delete-summary [preview]="p" />
    } @else {
      <p class="message" role="status">Looking at what this delete does…</p>
    }
  `,
})
export class CiDeletePreview {
  readonly ciId = input.required<string>();
  private readonly api = inject(BulkApi);
  protected readonly preview = signal<DeletePreview | null>(null);
  protected readonly error = signal<string | null>(null);
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.preview.set(null);
    this.error.set(null);
    try {
      const p = await this.api.ciPreview(id);
      if (ticket === this.latest) {
        this.preview.set(p);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'What this delete does'));
      }
    }
  }
}
