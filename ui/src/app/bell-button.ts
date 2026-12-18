import { ChangeDetectionStrategy, Component, inject, input, output } from '@angular/core';
import { Bell } from './bell';
import { BellPanel } from './notifications-panel';
import { Icon } from './ui/icon';
import { bell } from './ui/icons/bell';

/**
 * The bell of the top bar (ADR 0073, `docs/design-screens/Topbar-menus.dc.html`): a small button with the count of
 * the person's unread notifications, and its panel. The top bar loads it in a `@defer (on idle)` block, only when a
 * person signed in, so none of it is in the first download; the panel loads when it opens. With no person of Cairn
 * for the sign-in, it shows nothing. The top bar keeps the state of its panels (one open at a time, Escape, a click
 * outside) and the order of the Tab key: `open`, `tabStop`, and the outputs.
 */
@Component({
  selector: 'app-bell',
  imports: [BellPanel, Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { class: 'c-topbar__pop', '[style.display]': "bell.unread() === null ? 'none' : null" },
  styles: `
    :host .c-topbar__bell, :host .c-topbar__bell:hover { width: auto; min-width: var(--control-md); gap: var(--space-1); padding: 0 var(--space-1); }
    :host .c-topbar__count { font-variant-numeric: tabular-nums; font-size: 13px; }
    :host .c-topbar__panel { width: 360px; }
    @media (max-width: 639px) {
      :host .c-topbar__panel { width: auto; }
    }
  `,
  template: `
    @if (bell.unread() !== null) {
      <button type="button" class="c-topbar__icon-btn c-topbar__bell c-topbar__tool" data-tool="bell" [attr.tabindex]="tabStop()" aria-controls="c-bell" [attr.aria-expanded]="open()" [attr.aria-label]="'Notifications, ' + bell.unread() + ' unread'" (click)="toggled.emit()" (focus)="focused.emit()">
        <app-icon [icon]="icon" /><span class="c-topbar__count" aria-hidden="true">{{ bell.unread() }}</span>
      </button>
      @if (open()) {
        <div id="c-bell" class="c-topbar__panel" role="group" aria-label="Notifications">
          @defer (on immediate) {
            <app-bell-panel (done)="done.emit()" />
          }
        </div>
      }
    }
  `,
})
export class BellButton {
  /** Its panel is open. */
  readonly open = input(false);
  /** The tabindex the toolbar gives its button (one stop of the Tab key for the whole toolbar). */
  readonly tabStop = input<number | null>(null);
  readonly toggled = output();
  readonly focused = output();
  /** A link of the panel was followed: the panel may close. */
  readonly done = output();
  protected readonly bell = inject(Bell);
  protected readonly icon = bell;
}
