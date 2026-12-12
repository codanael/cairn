import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Pagination } from './pagination';

@Component({
  imports: [Pagination],
  template: `<nav appPagination [offset]="offset()" [limit]="50" [shown]="shown()" [total]="total()"></nav>`,
})
class Host {
  readonly offset = signal(0);
  readonly shown = signal(50);
  readonly total = signal(120);
}

function render() {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return { host: fixture.componentInstance, nav: el.querySelector('nav') as HTMLElement, detect: () => fixture.detectChanges() };
}

describe('Pagination', () => {
  it('is a navigation named "Pages" with Previous and Next', () => {
    const { nav } = render();
    expect(nav.getAttribute('aria-label')).toBe('Pages');
    expect(nav.classList).toContain('c-pagination');
    expect(nav.textContent).toContain('Previous');
    expect(nav.textContent).toContain('Next');
  });

  it('on the first page, Next is a link to the next offset and Previous is not a link', () => {
    const { nav } = render();
    expect(nav.querySelector('a[rel=prev]')).toBeNull();
    expect(nav.querySelector('[aria-disabled=true]')?.textContent).toBe('Previous');
    expect(nav.querySelector('a[rel=next]')?.getAttribute('href')).toContain('offset=50');
    expect(nav.textContent).toContain('Page 1 of 3');
  });

  it('in the middle, both are links; back to the first page drops the offset', () => {
    const { host, nav, detect } = render();
    host.offset.set(50);
    detect();
    expect(nav.querySelector('a[rel=prev]')?.getAttribute('href')).not.toContain('offset');
    expect(nav.querySelector('a[rel=next]')?.getAttribute('href')).toContain('offset=100');
    expect(nav.textContent).toContain('Page 2 of 3');
  });

  it('on the last page, Next is not a link', () => {
    const { host, nav, detect } = render();
    host.offset.set(100);
    host.shown.set(20);
    detect();
    expect(nav.querySelector('a[rel=prev]')?.getAttribute('href')).toContain('offset=50');
    expect(nav.querySelector('a[rel=next]')).toBeNull();
    expect(nav.textContent).toContain('Page 3 of 3');
  });

  it('with one page, says no page number and has no link', () => {
    const { host, nav, detect } = render();
    host.shown.set(3);
    host.total.set(3);
    detect();
    expect(nav.querySelectorAll('a').length).toBe(0);
    expect(nav.textContent).not.toContain('Page');
  });
});
