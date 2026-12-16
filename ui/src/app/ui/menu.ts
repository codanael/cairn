import { ChangeDetectionStrategy, Component, Directive, ElementRef, ViewEncapsulation, inject, input, signal } from '@angular/core';
import { Icon } from './icon';
import { chevronDown } from './icons/chevron-down';
import { whenDrawn } from './later';

let next = 0;

/** One action of a menu: `<button appMenuItem (click)="…">Print</button>`. Add `danger` for a destructive one. */
@Directive({
  selector: 'button[appMenuItem], a[appMenuItem]',
  host: { class: 'c-menu__item', role: 'menuitem', tabindex: '-1', '[class.c-menu__item--danger]': 'danger()' },
})
export class MenuItem {
  readonly danger = input(false);
}

/**
 * A short list of actions behind a button (docs/design-system/components/Menu): "More actions" on a page with more
 * than two secondary actions. The page puts its own buttons or links inside, each with `appMenuItem`.
 *
 * Keyboard: Enter, Space or Down opens on the first action, Up on the last; Up and Down move, Home and End jump;
 * Enter runs; Escape closes and the focus goes back to the button; Tab closes. A click outside closes it.
 *
 * `<app-menu label="More actions"><button appMenuItem (click)="print()">Print</button></app-menu>`
 */
@Component({
  selector: 'app-menu',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'c-menu-anchor', '(document:click)': 'outside($event)', '(focusout)': 'focusOut($event)' },
  template: `
    <button
      #trigger
      type="button"
      class="c-menu__trigger"
      aria-haspopup="menu"
      [attr.aria-expanded]="open()"
      [attr.aria-controls]="id"
      (click)="toggle()"
      (keydown)="onTriggerKey($event)"
    >
      {{ label() }} <app-icon [icon]="chevronDown" size="sm" />
    </button>
    <div class="c-menu" role="menu" tabindex="-1" [id]="id" [attr.aria-label]="label()" [hidden]="!open()" [class.c-menu--start]="align() === 'start'" (keydown)="onMenuKey($event)" (click)="onMenuClick($event)">
      <ng-content />
    </div>
  `,
  styles: `
    .c-menu-anchor { position: relative; display: inline-flex; }
    .c-menu__trigger { display: inline-flex; align-items: center; gap: var(--space-1); }
    .c-menu { position: absolute; top: calc(100% + 4px); right: 0; z-index: var(--z-dropdown); display: grid; min-width: 200px; max-width: 320px; margin: 0; padding: var(--space-1); background: var(--bg-raised); border: var(--stroke-1) solid var(--border); border-radius: var(--radius-lg); box-shadow: var(--shadow-1); }
    .c-menu[hidden] { display: none; }
    .c-menu--start { right: auto; left: 0; }
    .c-menu__item { display: flex; align-items: center; gap: var(--space-2); width: 100%; min-height: var(--control-md); padding: 6px var(--space-2); border: 0; border-radius: var(--radius-md); background: none; color: var(--text); font-weight: 400; text-align: left; text-decoration: none; cursor: pointer; }
    .c-menu__item:hover, .c-menu__item:focus-visible { background: var(--bg-hover); color: var(--text-strong); text-decoration: none; }
    .c-menu__item:focus-visible { outline-offset: -2px; }
    .c-menu__item--danger, .c-menu__item--danger:hover { color: var(--error-text); }
    .c-menu__line { width: 100%; margin: var(--space-1) 0; border: 0; border-top: var(--stroke-1) solid var(--border); }
    .c-menu__item[aria-disabled="true"] { color: var(--text-disabled); cursor: not-allowed; background: none; }
    @media print { .c-menu-anchor { display: none !important; } }
  `,
})
export class Menu {
  /** The words of the button, also the name of the menu. */
  readonly label = input('More actions');
  /** `end` (default) lines the menu up with the right edge of the button, `start` with its left edge. */
  readonly align = input<'start' | 'end'>('end');

  protected readonly open = signal(false);
  protected readonly id = `c-menu-${++next}`;
  protected readonly chevronDown = chevronDown;
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected toggle(): void {
    if (this.open()) {
      this.close(true);
    } else {
      this.show(0);
    }
  }

  protected onTriggerKey(event: KeyboardEvent): void {
    if (event.key === 'ArrowDown' || ((event.key === 'Enter' || event.key === ' ') && !this.open())) {
      event.preventDefault();
      this.show(0);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      this.show(-1);
    } else if (event.key === 'Escape' && this.open()) {
      event.preventDefault();
      this.close(true);
    }
  }

  protected onMenuKey(event: KeyboardEvent): void {
    const items = this.items();
    const at = items.indexOf(this.host.ownerDocument.activeElement as HTMLElement);
    const go: Record<string, number> = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 };
    if (event.key in go) {
      event.preventDefault();
      const i = (go[event.key] + items.length) % items.length;
      items[i]?.focus();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      this.close(true);
    } else if (event.key === 'Tab') {
      this.close(false);
    }
  }

  /** An action ran: the menu closes, and the focus goes back to the button unless the action moved it. */
  protected onMenuClick(event: Event): void {
    const item = (event.target as HTMLElement).closest('[role="menuitem"]');
    if (item && item.getAttribute('aria-disabled') !== 'true') {
      this.close(false);
      whenDrawn(() => {
        const active = this.host.ownerDocument.activeElement;
        if (!active || active === this.host.ownerDocument.body || this.host.contains(active)) {
          this.trigger()?.focus();
        }
      });
    }
  }

  protected outside(event: Event): void {
    if (this.open() && !this.host.contains(event.target as Node)) {
      this.close(false);
    }
  }

  protected focusOut(event: FocusEvent): void {
    if (this.open() && event.relatedTarget && !this.host.contains(event.relatedTarget as Node)) {
      this.close(false);
    }
  }

  private show(index: number): void {
    this.open.set(true);
    // The menu is drawn already (only hidden): its actions take the focus now.
    const items = this.items();
    this.host.querySelector<HTMLElement>('.c-menu')?.removeAttribute('hidden');
    items[index < 0 ? items.length + index : index]?.focus();
  }

  private close(focusButton: boolean): void {
    this.open.set(false);
    if (focusButton) {
      this.trigger()?.focus();
    }
  }

  private items(): HTMLElement[] {
    return Array.from(this.host.querySelectorAll<HTMLElement>('.c-menu [role="menuitem"]')).filter((el) => el.getAttribute('aria-disabled') !== 'true');
  }

  private trigger(): HTMLButtonElement | null {
    return this.host.querySelector<HTMLButtonElement>('.c-menu__trigger');
  }
}
