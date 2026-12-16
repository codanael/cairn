import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';
import { PageHeader } from './ui/page-header';

/** The two imports of a file, in the order of the choice. Their pages keep their addresses (`/import`, `/import/file`). */
export const IMPORT_CHOICES = [
  {
    label: 'A file with our column names',
    url: '/import',
    help: 'Columns class, name, then one column per field, as Cairn names them. You check the file, then import it.',
  },
  {
    label: 'A file with other columns',
    url: '/import/file',
    help: 'A file from another tool, or with columns named differently. You choose the field of each column, check the plan, then import all or nothing.',
  },
] as const;

/** One entry "Import" (UX plan idea 6, step U16): the first step asks what the file is, then opens one of the two imports. */
@Component({
  selector: 'app-import-start',
  imports: [PageHeader, RouterLink],
  host: { class: 'c-page--form' },
  styles: `
    .c-import-start { display: grid; gap: var(--space-3); margin: 0; padding: 0; list-style: none; }
    .c-import-start__choice { display: block; padding: var(--space-3) var(--space-4); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-md); }
    .c-import-start__choice > a { font-weight: 600; }
    .c-import-start__choice > p { margin: var(--space-1) 0 0; color: var(--text-muted); }
  `,
  template: `
    <p class="c-back"><a routerLink="/">← All configuration items</a></p>
    <header appPageHeader heading="Import">
      <ng-container ngProjectAs="[pageMeta]">
        <span>Import items or relationships from a CSV file.</span>
      </ng-container>
    </header>
    <h2 id="import-what">What do you have?</h2>
    <ul class="c-import-start" aria-labelledby="import-what">
      @for (c of choices; track c.url) {
        <li class="c-import-start__choice">
          <a [routerLink]="c.url">{{ c.label }}</a>
          <p>{{ c.help }}</p>
        </li>
      }
    </ul>
  `,
})
export class ImportStart {
  protected readonly choices = IMPORT_CHOICES;
}
