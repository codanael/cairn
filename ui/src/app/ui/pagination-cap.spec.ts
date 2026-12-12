import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Pagination } from './pagination';

// A list that pages only up to an offset (the search engine stops at 10,000): the pages count the whole list, and
// there is no Next past the last offset.
@Component({
  imports: [Pagination],
  template: `<nav appPagination [offset]="offset()" [limit]="50" [shown]="50" [total]="60000" [maxOffset]="10000"></nav>`,
})
class Host {
  readonly offset = signal(0);
}

function render() {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  return { host: fixture.componentInstance, nav: el.querySelector('nav') as HTMLElement, detect: () => fixture.detectChanges() };
}

describe('Pagination with a last offset', () => {
  it('counts the pages of the whole list', () => {
    const { nav } = render();
    expect(nav.textContent).toContain('Page 1 of 1200');
    expect(nav.querySelector('a[rel=next]')?.getAttribute('href')).toContain('offset=50');
  });

  it('has a Next up to the page that starts at the last offset, and none past it', () => {
    const { host, nav, detect } = render();
    host.offset.set(9950);
    detect();
    expect(nav.querySelector('a[rel=next]')?.getAttribute('href')).toContain('offset=10000');
    host.offset.set(10000);
    detect();
    expect(nav.querySelector('a[rel=next]')).toBeNull();
    expect(nav.textContent).toContain('Page 201 of 1200');
  });

  it('an offset that is not a multiple of the page size has no Next past the last offset either', () => {
    const { host, nav, detect } = render();
    host.offset.set(9990);
    detect();
    expect(nav.querySelector('a[rel=next]')).toBeNull();
  });
});
