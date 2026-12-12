import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Auth } from '../auth';
import { Author } from '../author';
import { DetailLayout } from './detail-layout';
import { PrintLine, printLineText } from './print-line';

@Component({
  imports: [DetailLayout, PrintLine],
  template: `
    <p appPrintLine></p>
    <div appDetailLayout>
      <aside class="c-detail__side" aria-label="Key facts"><dl><dt>Lifecycle</dt><dd>Active</dd></dl></aside>
      <div class="c-detail__main"><h2>Attributes</h2></div>
    </div>
  `,
})
class Host {}

function render(name: string, author = '') {
  TestBed.configureTestingModule({
    providers: [
      { provide: Auth, useValue: { displayName: signal(name) } },
      { provide: Author, useValue: { name: signal(author) } },
    ],
  });
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  return fixture.nativeElement as HTMLElement;
}

describe('Detail layout', () => {
  it('puts the side facts first in the page, then the main column', () => {
    const el = render('Ada');
    const layout = el.querySelector('.c-detail') as HTMLElement;
    expect(layout.tagName).toBe('DIV');
    expect(Array.from(layout.children).map((c) => c.className)).toEqual(['c-detail__side', 'c-detail__main']);
    expect(layout.querySelector('aside')?.getAttribute('aria-label')).toBe('Key facts');
  });
});

describe('Print line', () => {
  it('says where, when and by whom the page was printed, as an attribute that only the print style shows', () => {
    const el = render('Ada Lovelace');
    const line = el.querySelector('p.c-print-line') as HTMLElement;
    expect(line.textContent).toBe('');
    expect(line.getAttribute('data-line')).toMatch(/^Printed from Cairn on \d{4}-\d{2}-\d{2} \d{2}:\d{2} by Ada Lovelace$/);
  });

  it('uses the name the person writes changes with when nobody is signed in', () => {
    const el = render('', 'olga');
    expect(el.querySelector('p.c-print-line')?.getAttribute('data-line')).toMatch(/ by olga$/);
  });

  it('takes the time of the print', () => {
    const el = render('Ada');
    window.dispatchEvent(new Event('beforeprint'));
    const line = el.querySelector('p.c-print-line')?.getAttribute('data-line') ?? '';
    expect(line.startsWith(printLineText(new Date(), '').slice(0, 'Printed from Cairn on 2026-12-12'.length))).toBe(true);
  });

  it('has no "by" without a name', () => {
    expect(printLineText(new Date(2026, 11, 12, 10, 30), ' ')).toBe('Printed from Cairn on 2026-12-12 10:30');
    expect(printLineText(new Date(2026, 11, 12, 10, 30), 'Ada')).toBe('Printed from Cairn on 2026-12-12 10:30 by Ada');
  });
});
