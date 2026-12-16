import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, Injector, ViewEncapsulation, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { Ci, CiSources, Claim, FieldSources } from './api';
import { ApiError } from './api.service';
import { handText, itemNames, marked, valueText } from './ci-sources';
import { errorText } from './format';
import { ReconApi } from './recon-api';
import { Drawer } from './ui/drawer';

// "Where does this value come from" on the item page (ADR 0030): a side panel with every claim of one field, the
// shown one first. The item page loads this file on first use (`@defer`), so the first download does not grow.

/** "vCenter DC1 · run 7 · 2026-12-01 09:00", or "Set by hand by olga". The time is written by the template. */
export function claimSource(c: Claim): string {
  if (c.kind === 'manual') {
    return c.actor ? `Set by hand by ${c.actor}` : 'Set by hand';
  }
  return c.run_id === null ? c.source_label : `${c.source_label} · run ${c.run_id}`;
}

/**
 * The fields whose value a source gives, or that are set by hand over a source: those with a claim of a source that
 * is not "by hand". A field only ever set by hand has nothing to explain: it gets no "Where does this value come from".
 */
export function fedBySources(panel: Pick<CiSources, 'fields'>): Set<string> {
  return new Set(panel.fields.filter((f) => f.claims.some((c) => c.kind !== 'manual')).map((f) => f.field));
}

/** The fields of item `id` fed by a source (see `fedBySources`); none when the sources cannot be read. */
export function sourceFields(injector: Injector, id: string): Promise<Set<string>> {
  return injector.get(ReconApi).ciSources(id).then(fedBySources, () => new Set<string>());
}

/** What to do to change the value, in words: unlock a field set by hand that a source claims too, else edit. */
export function changeText(f: FieldSources | null): string {
  if (f && marked(f)) {
    return 'To give the field back to the sources, unlock it in the Sources section of this page.';
  }
  return 'To change the value, edit the item: the field is then set by hand, and the sources no longer change it.';
}

/**
 * The side panel of one field: its value on the item, each claim (the value, the source, the run, when, and why it
 * lost), and what to do to change it. `closed` fires on Escape or the close button.
 */
@Component({
  selector: 'app-value-origin',
  imports: [DatePipe, Drawer],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  template: `
    <dialog appDrawer [heading]="label()" sub="Where this value comes from" (cancelled)="closed.emit()">
      @if (failure(); as message) {
        <p class="message error" role="alert">{{ message }}</p>
      } @else if (loaded()) {
        @if (sources(); as f) {
          <p>On the item: <strong>{{ valueText(f.field, f.value, names()) }}</strong></p>
          @if (f.differs && f.winner) {
            <p>Not on the item yet: {{ f.winner.source_label }} gives {{ valueText(f.field, f.winner.value, names()) }}.</p>
          }
          @if (f.claims.length === 0) {
            <p class="muted">No source claims this value.</p>
          } @else {
            <ul class="c-sources">
              @for (c of f.claims; track c.source) {
                <li class="c-source" [class.is-winner]="c.wins">
                  @if (c.hidden) {
                    <span class="c-source__value">Not shown</span>
                    <span class="c-source__meta">{{ c.source_label }} · written while the item belonged to an organization you cannot see</span>
                  } @else {
                    <span class="c-source__value">{{ valueText(f.field, c.value, names()) }}</span>
                    <span class="c-source__meta">{{ claimSource(c) }}{{ c.observed_at ? ' · ' + (c.observed_at | date: 'yyyy-MM-dd HH:mm') : '' }}</span>
                  }
                  @if (c.why) {
                    <span class="c-source__meta">Lost: {{ c.why }}</span>
                  }
                </li>
              }
            </ul>
          }
          @if (f.set_by_hand; as hand) {
            @if (!hand.wins) {
              <p>{{ handText(hand) }}, but another source wins this field.</p>
            }
          }
        } @else {
          <p class="muted">No source claims this value.</p>
        }
        <p class="muted">{{ changeText(sources()) }}</p>
      } @else {
        <p class="muted" aria-busy="true">Loading…</p>
      }
    </dialog>
  `,
  styles: `
    .c-sources { margin: 0; padding: 0; list-style: none; }
    .c-source { display: grid; gap: var(--space-1); padding: var(--space-3) 0; border-bottom: var(--stroke-1) solid var(--border-subtle); }
    .c-source__value { font-weight: 600; color: var(--text-strong); overflow-wrap: anywhere; }
    .c-source__meta { font-size: 13px; color: var(--text-muted); }
    .c-source.is-winner .c-source__value::after { content: " (shown)"; font-weight: 400; color: var(--text-muted); }
  `,
})
export class ValueOrigin {
  readonly ciId = input.required<string>();
  /** The item as the page shows it: the names of its organization and models. */
  readonly ci = input<Ci | null>(null);
  /** The field, as the sources name it: `name`, `lifecycle`, `attr:cpu_count`. */
  readonly field = input.required<string>();
  /** The label of the field, the title of the panel. */
  readonly label = input.required<string>();
  readonly closed = output<void>();

  private readonly recon = inject(ReconApi);
  protected readonly fields = signal<FieldSources[]>([]);
  protected readonly loaded = signal(false);
  protected readonly failure = signal<string | null>(null);
  protected readonly names = computed(() => itemNames(this.ci()));
  protected readonly sources = computed(() => this.fields().find((f) => f.field === this.field()) ?? null);
  protected readonly valueText = valueText;
  protected readonly handText = handText;
  protected readonly claimSource = claimSource;
  protected readonly changeText = changeText;
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.loaded.set(false);
    this.failure.set(null);
    try {
      const panel = await this.recon.ciSources(id);
      if (ticket === this.latest) {
        this.fields.set(panel.fields);
        this.loaded.set(true);
      }
    } catch (e) {
      if (ticket === this.latest) {
        this.failure.set(errorText(e instanceof ApiError ? e.status : null, 'The sources of this item'));
      }
    }
  }
}
