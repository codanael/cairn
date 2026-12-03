import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';

@Component({
  selector: 'app-not-found',
  imports: [RouterLink],
  template: `
    <h1>Page not found</h1>
    <p class="message">There is no such page. <a routerLink="/">Go to the list of configuration items.</a></p>
  `,
})
export class NotFound {}
