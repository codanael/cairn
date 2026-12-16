import { Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Rights } from './rights';
import { Menu, MenuItem } from './ui/menu';

/**
 * "More" of the item list (UX plan idea 5, step U9): the actions after "New configuration item", with the names they
 * had on the page. The item list loads it after itself (`@defer`), and draws it only when one action is allowed.
 */
@Component({
  selector: 'app-items-more',
  imports: [Menu, MenuItem, RouterLink],
  template: `
    <app-menu label="More">
      @if (rights.canWriteOrg() && rights.can('import')) {
        <a appMenuItem routerLink="/import">Import from a CSV file</a>
        <a appMenuItem routerLink="/import/file">Import with a column mapping</a>
      }
      @if (rights.can('delete')) {
        <a appMenuItem routerLink="/deleted">Deleted items</a>
      }
    </app-menu>
  `,
})
export class ItemsMore {
  protected readonly rights = inject(Rights);
}
