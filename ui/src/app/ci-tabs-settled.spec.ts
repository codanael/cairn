import { ApplicationRef, PendingTasks } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { CiOverview } from './ci-overview';
import { exploitedToAct } from './ci-pills';
import { trackApiCalls, unwrap } from './api.service';
import { whenSettled } from './ui/later';
import type { Exposure } from './api';

// The review fixes of the item page (UX plan step U11): print and the scroll to a section wait for the whole page,
// the Overview says when its lists load or fail, and the pill counts only the exploited CVEs that call for action.

afterEach(() => trackApiCalls(null));

describe('waiting for the whole page', () => {
  it('unwrap tells Angular of each API call, and whenSettled waits for the answer', async () => {
    const app = TestBed.inject(ApplicationRef);
    trackApiCalls(TestBed.inject(PendingTasks));
    let answer: (value: { data: string; response: Response }) => void = () => undefined;
    const call = unwrap(() => new Promise<{ data: string; response: Response }>((resolve) => (answer = resolve)));
    let settled = false;
    const waiting = whenSettled(app).then(() => (settled = true));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(settled).toBe(false);
    answer({ data: 'ok', response: new Response('{}', { status: 200 }) });
    expect(await call).toBe('ok');
    await waiting;
    expect(settled).toBe(true);
  });

  it('whenSettled waits again when a new task starts once the first one ended', async () => {
    const app = TestBed.inject(ApplicationRef);
    const tasks = TestBed.inject(PendingTasks);
    const first = tasks.add();
    let settled = false;
    const waiting = whenSettled(app).then(() => (settled = true));
    // The first task ends and the next one starts right after it, as a chunk loaded and its part drawn.
    first();
    const second = tasks.add();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(settled).toBe(false);
    second();
    await waiting;
    expect(settled).toBe(true);
  });
});

describe('Overview lists', () => {
  function overview(state: 'loading' | 'error') {
    const fixture = TestBed.createComponent(CiOverview);
    const value = state === 'loading' ? { state } : { state, message: 'The server cannot be reached.' };
    fixture.componentRef.setInput('relationships', value);
    fixture.componentRef.setInput('history', value);
    fixture.componentRef.setInput('groups', []);
    fixture.componentRef.setInput('versions', []);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('says Loading… while the relationships and the history load, not that there are none', () => {
    const el = overview('loading');
    expect(el.querySelector('#overview-relationships [role="status"]')?.textContent).toBe('Loading…');
    expect(el.querySelector('#overview-history [role="status"]')?.textContent).toBe('Loading…');
    expect(el.textContent).not.toContain('no relationships');
    expect(el.textContent).not.toContain('No history');
  });

  it('says the error when a list cannot be read', () => {
    const el = overview('error');
    expect(el.querySelector('#overview-relationships [role="alert"]')?.textContent).toBe('The server cannot be reached.');
    expect(el.querySelector('#overview-history [role="alert"]')?.textContent).toBe('The server cannot be reached.');
    expect(el.textContent).not.toContain('no relationships');
  });
});

describe('the pill of exploited CVEs', () => {
  const exposure = (decision: string | null, kev: string | null = '2021-12-10') =>
    ({ closed_at: null, vulnerability: { kev_added: kev }, decision: decision ? { status: decision } : null }) as unknown as Exposure;

  it('counts an open exploited CVE with no decision, or confirmed', () => {
    expect(exploitedToAct(exposure(null))).toBe(true);
    expect(exploitedToAct(exposure('confirmed'))).toBe(true);
  });

  it('does not count one whose risk is accepted, mitigated or dismissed, nor one off the CISA list', () => {
    for (const status of ['risk_accepted', 'mitigated', 'not_affected', 'false_positive']) {
      expect(exploitedToAct(exposure(status))).toBe(false);
    }
    expect(exploitedToAct(exposure(null, null))).toBe(false);
  });
});
