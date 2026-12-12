import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { PREFS_KEY } from './prefs';
import { SortDirection, SortHeader, Table, TableScroll } from './table';
import { TableToolbar } from './table-toolbar';

@Component({
  imports: [SortHeader, Table, TableScroll, TableToolbar],
  template: `
    <div appTableToolbar [density]="rows().length > 0"><p class="c-table-toolbar__count">{{ rows().length }} items</p></div>
    <div appTableScroll label="Servers" [top]="page()">
      <table appTable>
        <caption>Servers</caption>
        <thead>
          <tr>
            <th scope="col" appSort [sorted]="sorted()" (sortChange)="asked.set($event)">Name</th>
            <th scope="col" class="is-num">CPUs</th>
          </tr>
        </thead>
        <tbody>
          @for (r of rows(); track r) {
            <tr><th scope="row"><a class="c-truncate" href="#">{{ r }}</a></th><td class="is-num">4</td></tr>
          }
        </tbody>
      </table>
    </div>
  `,
})
class Host {
  readonly rows = signal(['web01', 'web02']);
  readonly sorted = signal<SortDirection | null>(null);
  readonly asked = signal<SortDirection | null>(null);
  readonly page = signal(0);
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  return { host: fixture.componentInstance, el: fixture.nativeElement as HTMLElement, detect: () => fixture.detectChanges() };
}

describe('Data table', () => {
  beforeEach(() => localStorage.clear());

  it('keeps the native table, its caption and its rows, with the class of the design system', () => {
    const { el } = render();
    const table = el.querySelector('table') as HTMLTableElement;
    expect(table.classList).toContain('c-table');
    expect(table.querySelector('caption')?.textContent).toBe('Servers');
    expect(table.querySelectorAll('tr').length).toBe(3);
    expect(Array.from(table.querySelectorAll('th[scope=col]')).map((h) => h.textContent?.trim())).toEqual(['Name', 'CPUs']);
  });

  it('sits in a named, focusable scroll region, so the header row stays in view and the keyboard can scroll it', () => {
    const { el } = render();
    const region = el.querySelector('.c-table-scroll') as HTMLElement;
    expect(region.getAttribute('role')).toBe('region');
    expect(region.getAttribute('aria-label')).toBe('Servers');
    expect(region.getAttribute('tabindex')).toBe('0');
    expect(region.querySelector('table')).not.toBeNull();
  });

  it('goes back to the first row when the page of the list changes', () => {
    const { host, el, detect } = render();
    const region = el.querySelector('.c-table-scroll') as HTMLElement;
    region.scrollTop = 120;
    host.page.set(50);
    detect();
    expect(region.scrollTop).toBe(0);
  });

  it('has compact rows by default and writes nothing to the storage until the person changes the row height', () => {
    const { el, detect } = render();
    const table = el.querySelector('table') as HTMLElement;
    expect(table.getAttribute('data-density')).toBe('compact');
    expect(localStorage.length).toBe(0);
    const radios = Array.from(el.querySelectorAll<HTMLInputElement>('.c-density input[type=radio]'));
    expect(radios.map((r) => r.parentElement?.textContent?.trim())).toEqual(['Compact', 'Comfortable']);
    expect(radios[0].checked).toBe(true);
    expect(el.querySelector('.c-density legend')?.textContent).toBe('Row height');

    radios[1].checked = true;
    radios[1].dispatchEvent(new Event('change'));
    detect();
    expect(table.getAttribute('data-density')).toBe('comfortable');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}')).toEqual(expect.objectContaining({ density: 'comfortable' }));
  });

  it('offers no row height without a table, and adds no button to the page', () => {
    const { host, el, detect } = render();
    expect(el.querySelectorAll('button').length).toBe(1); // the sort button of "Name", nothing else
    host.rows.set([]);
    detect();
    expect(el.querySelector('.c-density')).toBeNull();
    expect(el.querySelector('.c-table-toolbar__count')?.textContent).toBe('0 items');
  });

  it('sorts: the header says how the column is sorted, and a click asks for the other way', () => {
    const { host, el, detect } = render();
    const th = el.querySelector('th[scope=col]') as HTMLElement;
    const button = th.querySelector('button.c-table__sort') as HTMLButtonElement;
    expect(th.hasAttribute('aria-sort')).toBe(false);
    expect(button.textContent?.trim()).toBe('Name');
    expect(button.getAttribute('type')).toBe('button');
    button.click();
    expect(host.asked()).toBe('ascending');
    host.sorted.set('ascending');
    detect();
    expect(th.getAttribute('aria-sort')).toBe('ascending');
    button.click();
    expect(host.asked()).toBe('descending');
    // The arrow is an icon: no words of its own.
    expect(button.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('keeps the classes of numbers and of long values for their style', () => {
    const { el } = render();
    expect(el.querySelector('td.is-num')).not.toBeNull();
    expect(el.querySelector('a.c-truncate')?.textContent).toBe('web01');
  });
});
