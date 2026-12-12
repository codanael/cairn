import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Steps } from './steps';

@Component({
  imports: [Steps],
  template: `<ol appSteps [steps]="['Choose the file', 'Check the file', 'Import the rows']" [current]="current()"></ol>`,
})
class Host {
  readonly current = signal(1);
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  return { fixture, el: fixture.nativeElement as HTMLElement };
}

describe('Steps', () => {
  it('numbers the steps and marks the one the person is at, the ones before done', () => {
    const { el } = render();
    const list = el.querySelector('ol') as HTMLOListElement;
    expect(list.getAttribute('aria-label')).toBe('Steps');
    const items = [...list.querySelectorAll('li')];
    expect(items.map((i) => i.querySelector('.c-steps__label')?.textContent)).toEqual(['Choose the file', 'Check the file', 'Import the rows']);
    expect(items.map((i) => i.querySelector('.c-steps__number')?.textContent)).toEqual(['1', '2', '3']);
    expect(items.map((i) => i.getAttribute('aria-current'))).toEqual([null, 'step', null]);
    expect(items[0].textContent).toContain('(done)');
    expect(items[2].textContent).not.toContain('(done)');
  });

  it('marks every step done when the task is over, and has no link or button', () => {
    const { fixture, el } = render();
    fixture.componentInstance.current.set(3);
    fixture.detectChanges();
    expect(el.querySelectorAll('[aria-current]').length).toBe(0);
    expect(el.querySelectorAll('.c-steps__step--done').length).toBe(3);
    expect(el.querySelectorAll('a, button').length).toBe(0);
  });
});
