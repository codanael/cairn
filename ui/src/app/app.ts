import { Component } from '@angular/core';
import { RouterLink, RouterOutlet } from '@angular/router';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink],
  template: `
    <a class="skip" href="#content">Skip to the content</a>
    <header class="top">
      <a routerLink="/" class="brand">Cairn</a>
      <span class="tagline">Configuration items and how they relate</span>
    </header>
    <main id="content" tabindex="-1"><router-outlet /></main>
  `,
})
export class App {}
