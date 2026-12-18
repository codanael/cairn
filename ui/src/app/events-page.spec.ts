import { Component } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Router, convertToParamMap, provideRouter } from '@angular/router';
import { RouterTestingHarness } from '@angular/router/testing';
import { NotifyEvent, NotifyEventPage } from './api';
import { ApiError } from './api.service';
import { AREA_ITEMS } from './admin-items';
import { routes } from './app.routes';
import { EVENT_TYPES, EventsPage, detailOf, filtersOf, originLabel, queryOf, typeLabel } from './events-page';
import { NAV_ITEMS } from './nav-items';
import { EventQuery, NotifyApi } from './notify-api';
import { settled } from './testing';

@Component({ selector: 'app-stub', template: 'item' })
class Stub {}

function event(id: number, extra: Partial<NotifyEvent> = {}): NotifyEvent {
  return {
    id,
    type: 'ci.updated',
    at: '2026-12-17T10:15:30Z',
    collected_at: '2026-12-17T10:15:40Z',
    organization: { id: 'org-a', name: 'Alpha Retail' },
    item: { id: '0193-app', name: 'billing', class: 'application' },
    changed: ['attrs.cpu_count', 'name'],
    origin: 'ui',
    actor: 'ana',
    change_set_id: 77,
    data: {},
    ...extra,
  };
}

class FakeNotifyApi {
  answer: NotifyEventPage | ApiError = {
    limit: 50,
    offset: 0,
    more: true,
    items: [
      event(3, { type: 'ci.moved_out', item: { id: '0193-old', name: 'old-name', class: 'application' }, changed: [] }),
      event(2, { type: 'ci.lifecycle_changed', changed: ['lifecycle'], data: { from: 'active', to: 'retired' } }),
      event(1),
    ],
  };
  queries: EventQuery[] = [];

  events(query: EventQuery): Promise<NotifyEventPage> {
    this.queries.push(query);
    return this.answer instanceof ApiError ? Promise.reject(this.answer) : Promise.resolve(this.answer);
  }
}

async function open(url = '/events', api = new FakeNotifyApi()) {
  TestBed.configureTestingModule({
    providers: [
      provideRouter([
        { path: 'events', component: EventsPage },
        { path: 'cis/:id', component: Stub },
      ]),
      { provide: NotifyApi, useValue: api },
    ],
  });
  const harness = await RouterTestingHarness.create();
  await harness.navigateByUrl(url);
  await settled(harness.fixture);
  return { harness, api, el: harness.routeNativeElement as HTMLElement };
}

function rows(el: HTMLElement): string[][] {
  return Array.from(el.querySelectorAll('tbody tr')).map((tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent?.trim() ?? ''));
}

describe('Events page', () => {
  it('reads its filters from the address and asks the API for one page', () => {
    expect(filtersOf(convertToParamMap({ type: 'note.added', ci: '01936f00-0000-7000-8000-000000000001', offset: '50' }))).toEqual({
      type: 'note.added',
      ci: '01936f00-0000-7000-8000-000000000001',
      offset: 50,
    });
    expect(filtersOf(convertToParamMap({ type: 'nothing', ci: 'x', offset: '-3' }))).toEqual({ type: '', offset: 0 });
    expect(queryOf({ type: 'ci.created', ci: 'abc', offset: 0 })).toEqual({ limit: 50, offset: 0, type: ['ci.created'], ci_id: 'abc' });
    expect(queryOf({ type: '', offset: 100 })).toEqual({ limit: 50, offset: 100 });
  });

  it('names each type, each origin and the details of a change in plain words', () => {
    expect(EVENT_TYPES.map((t) => t.value)).toContain('ticket.linked');
    expect(EVENT_TYPES.map((t) => t.value)).toContain('date.approaching');
    expect(new Set(EVENT_TYPES.map((t) => t.label)).size).toBe(EVENT_TYPES.length);
    expect(typeLabel('ci.moved_out')).toBe('Item moved out');
    expect(originLabel('csv')).toBe('CSV import');
    expect(originLabel(null)).toBe('—');
    expect(detailOf(event(1))).toBe('cpu_count, name');
    expect(detailOf(event(1, { type: 'ci.lifecycle_changed', data: { from: 'active', to: 'retired' } }))).toBe('From active to retired');
    expect(detailOf(event(1, { type: 'rel.created', data: { rel_type: 'runs_on', other_organization: true } }))).toBe(
      'runs_on, with an item of another organization',
    );
    expect(detailOf(event(1, { type: 'ticket.linked', data: { ticket_id: 't', system: 'jira', ref: 'OPS-12' } }))).toBe('jira OPS-12');
    expect(detailOf(event(1, { type: 'note.added', data: { note_id: 'n' } }))).toBe('');
  });

  it('lists the events newest first, an item that moved out without a link to it', async () => {
    const { el, api } = await open();
    expect(api.queries).toEqual([{ limit: 50, offset: 0 }]);
    expect(el.querySelector('h1')?.textContent).toContain('Events');
    const found = rows(el);
    expect(found.map((r) => r[1])).toEqual(['Item moved out', 'Lifecycle changed', 'Item changed']);
    expect(found[1][3]).toBe('From active to retired');
    expect(found[2]).toEqual(['2026-12-17 10:15:30', 'Item changed', 'billing', 'cpu_count, name', 'Alpha Retail', 'ana', 'Web UI', '77']);
    const links = Array.from(el.querySelectorAll('tbody a')).map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/cis/0193-app', '/cis/0193-app']);
    expect(el.textContent).toContain('Events 1–3');
    expect(el.querySelector<HTMLButtonElement>('nav[aria-label=Pages] button:last-child')?.disabled).toBe(false);
  });

  it('filters by type and pages through the address', async () => {
    const { el, api, harness } = await open();
    const select = el.querySelector<HTMLSelectElement>('select[name=type]');
    expect(select).not.toBeNull();
    select!.value = 'note.added';
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(harness.fixture);
    expect(TestBed.inject(Router).url).toBe('/events?type=note.added');
    expect(api.queries.at(-1)).toEqual({ limit: 50, offset: 0, type: ['note.added'] });
    el.querySelector<HTMLButtonElement>('nav[aria-label=Pages] button:last-child')!.click();
    await settled(harness.fixture);
    expect(api.queries.at(-1)).toEqual({ limit: 50, offset: 50, type: ['note.added'] });
  });

  it('says when nothing matches, and says why a page could not be read', async () => {
    const empty = new FakeNotifyApi();
    empty.answer = { limit: 50, offset: 0, more: false, items: [] };
    const first = await open('/events', empty);
    expect(first.el.textContent).toContain('No events match.');
    expect(first.el.querySelector('table')).toBeNull();
    TestBed.resetTestingModule();
    const failing = new FakeNotifyApi();
    failing.answer = new ApiError(503, 'down');
    const second = await open('/events?ci=01936f00-0000-7000-8000-000000000001', failing);
    expect(second.el.querySelector('[role=alert]')?.textContent).toContain('The events could not be loaded');
    expect(second.el.querySelector('#events-item')?.textContent).toContain('Only the events of one item.');
    expect(failing.queries).toEqual([{ limit: 50, offset: 0, ci_id: '01936f00-0000-7000-8000-000000000001' }]);
  });

  it('is a lazy page of the Administration area, for administrators', () => {
    const route = routes.find((r) => r.path === 'events');
    expect(route?.loadComponent).toBeDefined();
    expect(route?.component).toBeUndefined();
    expect(route?.title).toBe('Events · Cairn');
    expect(AREA_ITEMS.find((i) => i.route === 'events')).toMatchObject({ label: 'Events', group: 'System', profiles: ['administrator'] });
    expect(NAV_ITEMS.find((i) => i.route === 'events')).toMatchObject({ label: 'Events', group: 'Administration', profiles: ['administrator'] });
  });
});
