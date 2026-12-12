import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Empty } from './empty';
import { Facts } from './facts';
import { Loading } from './loading';
import { Message, MessageKind } from './message';

@Component({
  imports: [Empty, Facts, Loading, Message],
  template: `
    <p id="message" appMessage [kind]="kind()" [heading]="heading()" role="alert">The list could not be loaded.</p>
    <div id="empty" appEmpty [heading]="emptyTitle()"><p class="c-empty__text">Change the filters.</p></div>
    <p id="loading" appLoading>Loading…</p>
    <dl id="facts" appFacts [stack]="stack()">
      <dt>Class</dt>
      <dd>Server</dd>
    </dl>
  `,
})
class Host {
  readonly kind = signal<MessageKind>('error');
  readonly heading = signal<string | null>(null);
  readonly emptyTitle = signal<string | null>(null);
  readonly stack = signal(false);
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const get = (id: string) => el.querySelector('#' + id) as HTMLElement;
  return { host: fixture.componentInstance, get, detect: () => fixture.detectChanges() };
}

describe('Message', () => {
  it('keeps the element and the role of the page, with the words and an icon of its kind', () => {
    const { host, get, detect } = render();
    const message = get('message');
    expect(message.tagName).toBe('P');
    expect(message.getAttribute('role')).toBe('alert');
    expect(message.classList).toContain('c-message');
    expect(message.classList).toContain('c-message--error');
    expect(message.textContent?.trim()).toBe('The list could not be loaded.');
    expect(message.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
    host.kind.set('success');
    host.heading.set('Saved');
    detect();
    expect(message.classList).toContain('c-message--success');
    expect(message.classList).not.toContain('c-message--error');
    expect(message.querySelector('.c-message__title')?.textContent).toBe('Saved');
  });
});

describe('Empty state', () => {
  it('says what is missing, with a title only when the page gives one', () => {
    const { host, get, detect } = render();
    const empty = get('empty');
    expect(empty.classList).toContain('c-empty');
    expect(empty.querySelector('h2')).toBeNull();
    expect(empty.textContent).toContain('Change the filters.');
    host.emptyTitle.set('No relationships yet');
    detect();
    expect(empty.querySelector('h2.c-empty__title')?.textContent).toBe('No relationships yet');
  });
});

describe('Loading', () => {
  it('is a status with a spinner and words, delayed by its class so a fast load shows nothing', () => {
    const { get } = render();
    const loading = get('loading');
    expect(loading.getAttribute('role')).toBe('status');
    expect(loading.classList).toContain('c-loading');
    expect(loading.classList).toContain('c-delayed');
    expect(loading.textContent).toBe('Loading…');
    expect(loading.querySelector('.c-spinner')?.getAttribute('aria-hidden')).toBe('true');
  });
});

describe('Fact list', () => {
  it('keeps the class "facts" that pages and tests use, and stacks on demand', () => {
    const { host, get, detect } = render();
    const facts = get('facts');
    expect(facts.tagName).toBe('DL');
    expect(facts.classList).toContain('facts');
    expect(facts.classList).toContain('c-facts');
    expect(facts.querySelector('dt')?.textContent).toBe('Class');
    host.stack.set(true);
    detect();
    expect(facts.classList).toContain('c-facts--stack');
    expect(facts.classList).toContain('facts');
  });
});
