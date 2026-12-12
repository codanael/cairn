import { Component, inject } from '@angular/core';
import { ActivatedRoute, RouterLink } from '@angular/router';

@Component({
  selector: 'app-not-found',
  imports: [RouterLink],
  template: `
    <div class="c-empty">
      <h1>Page not found</h1>
      <p class="c-empty__text">There is no page at <span class="u-mono">{{ path }}</span>. Check the address, or start again from the list.</p>
      <p><a routerLink="/">Go to the list of configuration items.</a></p>
      <p class="muted">Looking for an item? Use “Find an item” at the top of the page, or press /.</p>
    </div>
  `,
})
export class NotFound {
  /** The address asked for, as the route matched it. */
  protected readonly path = '/' + inject(ActivatedRoute).snapshot.url.map((s) => s.path).join('/');
}
