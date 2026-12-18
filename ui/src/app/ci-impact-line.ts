import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiService } from './api.service';
import { SERVICE_CLASS, impactSentenceOfCounts } from './impact-groups';

/**
 * The impact of the item in one sentence with numbers, on the Overview (UX plan step U13): "If this item stops:
 * 2 business services, 5 items in all." It links to the tab Relations, part Impact, which lists them. The numbers are
 * those of the list there (the same call). The page loads this file on first use (`@defer`).
 */
@Component({
  selector: 'app-ci-impact-line',
  imports: [RouterLink],
  template: `
    @if (sentence(); as text) {
      <p id="impact-line">
        {{ text }}
        <a id="impact-line-link" [routerLink]="[]" [queryParams]="{ tab: 'relations', view: 'impact' }" fragment="impact">See the impact</a>
      </p>
    }
  `,
})
export class CiImpactLine {
  readonly ciId = input.required<string>();
  /** Is a class the business service or under it (the class tree of the metamodel)? */
  readonly isService = input<(code: string) => boolean>((code) => code === SERVICE_CLASS);

  private readonly api = inject(ApiService);
  /** The impact, once read; nothing while it loads or when it cannot be read (the tab Relations says why). */
  private readonly answer = signal<{ counts: Record<string, number>; hidden: number } | null>(null);
  protected readonly sentence = computed(() => {
    const a = this.answer();
    return a ? impactSentenceOfCounts(a.counts, a.hidden, this.isService()) : null;
  });
  private latest = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => void this.load(id));
    });
  }

  private async load(id: string): Promise<void> {
    const ticket = ++this.latest;
    this.answer.set(null);
    try {
      const a = await this.api.impact(id, true); // only the counts: the full list of a datacenter is 1.4 MB
      if (ticket === this.latest) {
        this.answer.set({ counts: a.counts ?? {}, hidden: a.hidden ?? 0 });
      }
    } catch {
      // No sentence: the tab Relations shows the error.
    }
  }
}
