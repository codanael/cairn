import { DatePipe } from '@angular/common';
import { Component, effect, inject, input, output, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Ci } from './api';
import { ApiError, ApiService } from './api.service';
import { AttributeRow, attributeRows, eolText, errorText, words } from './format';
import { Drawer } from './ui/drawer';
import { Facts } from './ui/facts';
import { Loading } from './ui/loading';
import { Message } from './ui/message';
import { Crit } from './ui/status';

/** The attributes shown in the summary, at most; the item page shows them all. */
const SHOWN = 8;

/**
 * "Peek" of the item list (UX plan section 5.2, step U10): the summary of an item in a Drawer, so the person goes down
 * the list without leaving it. The key facts, the first attributes and a link to the item page. Escape and the close
 * button close it; the list stays as it was. The item list loads it on the first peek.
 */
@Component({
  selector: 'app-items-peek',
  imports: [Crit, DatePipe, Drawer, Facts, Loading, Message, RouterLink],
  template: `
    <dialog appDrawer [heading]="ci()?.name ?? 'Configuration item'" [sub]="classLabel()" (cancelled)="closed.emit()">
      @if (error(); as e) {
        <p appMessage kind="error" role="alert">{{ e }}</p>
      } @else if (ci(); as c) {
        <dl appFacts>
          @if (c.organization_name) {
            <dt>Organization</dt>
            <dd>{{ c.organization_name }}</dd>
          }
          <dt>Criticality</dt>
          <dd><span [appCrit]="c.criticality"></span></dd>
          <dt>Lifecycle</dt>
          <dd>{{ words(c.lifecycle) }}</dd>
          @if (c.product_model || c.os_model) {
            <dt>End of support</dt>
            <dd>{{ eolText(c.eol_status, c.end_of_support) }}</dd>
          }
          <dt>Last update</dt>
          <dd>{{ c.updated_at | date: 'yyyy-MM-dd HH:mm' }}</dd>
          @for (a of attributes(); track a.key) {
            <dt>{{ a.label }}</dt>
            <dd>{{ a.value }}</dd>
          }
        </dl>
        @if (more() > 0) {
          <p class="muted">{{ more() }} more {{ more() === 1 ? 'attribute' : 'attributes' }} on the item page.</p>
        }
        <p><a [routerLink]="['/cis', c.id]">Open the item</a></p>
      } @else {
        <p appLoading>Loading…</p>
      }
    </dialog>
  `,
})
export class ItemsPeek {
  /** The item to show. */
  readonly id = input.required<string>();
  /** The label of its class, known by the list. */
  readonly classLabel = input('');
  /** The drawer was closed. */
  readonly closed = output();

  private readonly api = inject(ApiService);
  protected readonly ci = signal<Ci | null>(null);
  protected readonly attributes = signal<AttributeRow[]>([]);
  protected readonly more = signal(0);
  protected readonly error = signal<string | null>(null);
  protected readonly words = words;
  protected readonly eolText = eolText;
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.ci.set(null);
    this.error.set(null);
    try {
      const ci = await this.api.getCi(id);
      const defs = await this.api.attributes(ci.class).catch(() => []);
      if (ticket === this.latest) {
        const rows = attributeRows(ci.attrs, defs);
        this.ci.set(ci);
        this.attributes.set(rows.slice(0, SHOWN));
        this.more.set(Math.max(0, rows.length - SHOWN));
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.error.set(errorText(e instanceof ApiError ? e.status : null, 'The item'));
      }
    }
  }
}
