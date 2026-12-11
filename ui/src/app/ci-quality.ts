import { DatePipe } from '@angular/common';
import { Component, effect, input, signal, untracked } from '@angular/core';
import { RouterLink } from '@angular/router';
import { CiQuality } from './api';
import { ciQuality } from './api/sdk/ciQuality.gen';
import { ApiError, unwrap } from './api.service';
import { errorText } from './format';

// The "Data quality" section of the item page (roadmap 6.4, design section 3.3): the rules the item broke at the last
// run. Shown only when there is at least one. The item page loads this file on first use (`@defer`), so the first
// download does not grow.

@Component({
  selector: 'app-ci-quality',
  imports: [DatePipe, RouterLink],
  template: `
    @if (loadError(); as message) {
      <h2>Data quality</h2>
      <p class="message error" role="alert">{{ message }}</p>
    } @else if (data(); as d) {
      @if (d.items.length > 0) {
        <section aria-labelledby="ci-quality-title">
          <h2 id="ci-quality-title">Data quality</h2>
          <table id="ci-quality">
            <caption class="visually-hidden">Data quality rules this item breaks</caption>
            <thead>
              <tr>
                <th scope="col">Rule</th>
                <th scope="col">Wrong since</th>
                <th scope="col">How to fix</th>
              </tr>
            </thead>
            <tbody>
              @for (f of d.items; track f.code) {
                <tr>
                  <th scope="row"><a [routerLink]="['/quality/rules', f.code]">{{ f.name }}</a></th>
                  <td>{{ f.since | date: 'yyyy-MM-dd' }}</td>
                  <td>{{ f.description ?? '—' }}</td>
                </tr>
              }
            </tbody>
          </table>
        </section>
      }
    }
  `,
})
export class CiQualityPanel {
  readonly ciId = input.required<string>();

  protected readonly data = signal<CiQuality | null>(null);
  protected readonly loadError = signal<string | null>(null);
  /** The number of the last query asked: an answer for another item is dropped. */
  private asked = 0;

  constructor() {
    effect(() => {
      const id = this.ciId();
      untracked(() => {
        this.data.set(null);
        this.loadError.set(null);
        void this.load(id);
      });
    });
  }

  private async load(id: string): Promise<void> {
    const asked = ++this.asked;
    try {
      const found = await unwrap(() => ciQuality({ path: { ci_id: id } }));
      if (asked === this.asked) {
        this.data.set(found);
      }
    } catch (e) {
      // A 404: the item is gone, and its page says so already.
      if (asked === this.asked && !(e instanceof ApiError && e.status === 404)) {
        this.loadError.set(errorText(e instanceof ApiError ? e.status : null, 'The data quality of this item'));
      }
    }
  }
}
