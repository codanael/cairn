import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Menu, MenuItem } from './menu';

@Component({
  imports: [Menu, MenuItem],
  template: `
    <app-menu>
      <button type="button" appMenuItem (click)="ran.push('copy')">Copy</button>
      <button type="button" appMenuItem (click)="ran.push('print')">Print</button>
      <button type="button" appMenuItem [danger]="true" (click)="ran.push('delete')">Delete</button>
    </app-menu>
    <button type="button" id="elsewhere">Elsewhere</button>
  `,
})
class Host {
  readonly ran: string[] = [];
}

function render() {
  const fixture = TestBed.createComponent(Host);
  document.body.appendChild(fixture.nativeElement);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const trigger = el.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!;
  const menu = el.querySelector<HTMLElement>('[role="menu"]')!;
  const items = Array.from(el.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'));
  const key = (target: HTMLElement, k: string) => {
    target.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    fixture.detectChanges();
  };
  return { fixture, el, trigger, menu, items, key };
}

afterEach(() => {
  document.body.innerHTML = '';
});

describe('Menu', () => {
  it('is a button named "More actions" that controls a closed menu of actions', () => {
    const { trigger, menu, items } = render();
    expect(trigger.textContent?.trim()).toBe('More actions');
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(trigger.getAttribute('aria-controls')).toBe(menu.id);
    expect(menu.hidden).toBe(true);
    expect(items.map((i) => i.textContent)).toEqual(['Copy', 'Print', 'Delete']);
    // Only the button is in the tab order; the actions are reached with the arrow keys.
    expect(items.every((i) => i.getAttribute('tabindex') === '-1')).toBe(true);
    expect(items[2].classList).toContain('c-menu__item--danger');
  });

  it('opens on Down on the first action, and on Up on the last', () => {
    const { trigger, menu, items, key } = render();
    trigger.focus();
    key(trigger, 'ArrowDown');
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    expect(menu.hidden).toBe(false);
    expect(document.activeElement).toBe(items[0]);
    key(document.activeElement as HTMLElement, 'Escape');
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(trigger);
    key(trigger, 'ArrowUp');
    expect(document.activeElement).toBe(items[2]);
  });

  it('moves with the arrow keys, wraps, and jumps with Home and End', () => {
    const { trigger, items, key } = render();
    trigger.focus();
    key(trigger, 'Enter');
    expect(document.activeElement).toBe(items[0]);
    key(items[0], 'ArrowDown');
    expect(document.activeElement).toBe(items[1]);
    key(items[1], 'ArrowUp');
    expect(document.activeElement).toBe(items[0]);
    key(items[0], 'ArrowUp');
    expect(document.activeElement).toBe(items[2]); // wraps
    key(items[2], 'ArrowDown');
    expect(document.activeElement).toBe(items[0]);
    key(items[0], 'End');
    expect(document.activeElement).toBe(items[2]);
    key(items[2], 'Home');
    expect(document.activeElement).toBe(items[0]);
  });

  it('closes on Escape and gives the focus back to the button; Tab closes it too', () => {
    const { trigger, items, key } = render();
    trigger.focus();
    key(trigger, ' ');
    key(items[0], 'ArrowDown');
    key(items[1], 'Escape');
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(trigger);
    key(trigger, 'ArrowDown');
    key(items[0], 'Tab');
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
  });

  it('runs an action and closes', async () => {
    const { fixture, trigger, items } = render();
    trigger.click();
    fixture.detectChanges();
    expect(trigger.getAttribute('aria-expanded')).toBe('true');
    items[1].click();
    fixture.detectChanges();
    expect(fixture.componentInstance.ran).toEqual(['print']);
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
    await new Promise((resolve) => setTimeout(resolve));
    expect(document.activeElement).toBe(trigger);
  });

  it('closes on a click outside', () => {
    const { fixture, el, trigger } = render();
    trigger.click();
    fixture.detectChanges();
    el.querySelector<HTMLButtonElement>('#elsewhere')!.click();
    fixture.detectChanges();
    expect(trigger.getAttribute('aria-expanded')).toBe('false');
  });
});
