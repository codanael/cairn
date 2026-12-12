import { Component, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { ActivatedRoute, RouterLink } from '@angular/router';

@Component({
  selector: 'app-not-found',
  imports: [RouterLink],
  template: `
    <div class="c-empty">
      <h1>Page not found</h1>
      <p class="c-empty__text">There is no page at <span class="u-mono">{{ path() }}</span>. Check the address, or start again from the list.</p>
      <p><a routerLink="/">Go to the list of configuration items.</a></p>
      <p class="muted">Looking for an item? Use “Find an item” at the top of the page, or press /.</p>
    </div>
  `,
})
export class NotFound {
  /** The address asked for, as the route matched it (the page stays when the person goes to another unknown address). */
  protected readonly path = signal('/');

  constructor() {
    inject(ActivatedRoute)
      .url.pipe(takeUntilDestroyed())
      .subscribe((url) => this.path.set('/' + url.map((s) => s.path).join('/')));
  }
}
