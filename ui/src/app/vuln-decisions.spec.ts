import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { CiVulnerabilities, Decision, DecisionCreate, DecisionPage } from './api';
import { Change } from './api.service';
import { countsText } from './ci-vulnerabilities';
import { FakeApi, providers, settled } from './testing';
import { DecisionDraft, DecisionForm, DecisionHistory, decisionText, draftBody, draftProblem, endOfDay, stateWord, statusWord } from './vuln-decisions';
import { VulnTrend, niceMax, pointText, trendGeometry, trendSummary } from './vuln-trend';
import { dismissedText, itemsText } from './vulnerabilities';
import { DecisionQuery, VulnerabilitiesApi } from './vulnerabilities-api';

// Phase 5 step 7: decisions on a vulnerability (not affected, accepted risk...) and the open exposures over time.

function decision(extra: Partial<Decision> = {}): Decision {
  return {
    id: 1,
    code: 'CVE-2021-44228',
    ci: { id: 'c-1', name: 'billing', class_label: 'Application', organization_id: 'o-1', organization_name: 'Retail' },
    status: 'not_affected',
    justification: 'code_not_reachable',
    note: 'The lookup is off.',
    expires_at: null,
    decided_by: 'ada',
    decided_at: '2026-12-10T08:00:00Z',
    revoked_by: null,
    revoked_at: null,
    state: 'in_force',
    may_revoke: true,
    ...extra,
  };
}

function draft(extra: Partial<DecisionDraft> = {}): DecisionDraft {
  return { status: 'not_affected', justification: 'code_not_present', note: 'Not shipped.', until: '', ...extra };
}

describe('Decisions in words', () => {
  it('name the decision, why, and until when', () => {
    expect(statusWord('risk_accepted')).toBe('Risk accepted');
    expect(decisionText({ status: 'not_affected', justification: 'code_not_reachable', expires_at: null })).toBe(
      'Not affected: the vulnerable code is not reachable',
    );
    expect(decisionText({ status: 'risk_accepted', justification: null, expires_at: '2027-03-01T23:59:59Z' })).toBe('Risk accepted until 2027-03-01');
    expect(decisionText({ status: 'false_positive', justification: null, expires_at: null })).toBe('False positive');
  });

  it('say what became of a decision', () => {
    expect(stateWord(decision())).toBe('In force');
    expect(stateWord(decision({ state: 'revoked', revoked_by: 'bob', revoked_at: '2026-12-11T09:00:00Z' }))).toBe('Revoked by bob on 2026-12-11');
    expect(stateWord(decision({ state: 'expired', expires_at: '2026-12-01T23:59:59Z' }))).toBe('Ended on 2026-12-01');
    expect(stateWord(decision({ state: 'replaced' }))).toBe('Replaced by a newer decision, or the item moved');
  });

  it('count the items with an accepted risk and the ones not listed', () => {
    expect(itemsText(3, 0, 2)).toBe('3 items, 2 with an accepted risk or a mitigation.');
    expect(itemsText(1, 1)).toBe('1 item, 1 to check.');
    expect(dismissedText(undefined)).toBe('');
    expect(dismissedText(1)).toBe('1 item decided not affected or false positive is not listed.');
    expect(dismissedText(4)).toBe('4 items decided not affected or false positive are not listed.');
    const counts = { open: 2, to_check: 1, dismissed: 1, decision: 'open' } as CiVulnerabilities;
    expect(countsText(counts)).toBe('2 open, 1 to check. 1 decided not affected or false positive is not listed.');
    expect(countsText({ ...counts, decision: 'all' })).toBe('2 open, 1 to check.');
    expect(countsText({ ...counts, open: 0, to_check: 0, dismissed: 3 })).toBe('No open vulnerability. 3 decided not affected or false positive are not listed.');
  });
});

describe('The decision form, before it sends', () => {
  const today = '2026-12-10';

  it('asks for a decision, a reason for "not affected", a note and an end date', () => {
    expect(draftProblem(draft({ status: '' }), today)).toBe('Choose a decision.');
    expect(draftProblem(draft({ justification: '' }), today)).toBe('Say why the items are not affected.');
    expect(draftProblem(draft({ note: '  ' }), today)).toBe('Write a note: why, in a few words.');
    expect(draftProblem(draft({ status: 'risk_accepted', justification: '' }), today)).toBe('An accepted risk or a mitigation needs an end date.');
    expect(draftProblem(draft({ status: 'mitigated', until: '2026-12-10' }), today)).toBe('The end date must be after today.');
    expect(draftProblem(draft({ status: 'risk_accepted', until: '2027-12-10' }), today)).toBe('The end date is at most one year away.');
    expect(draftProblem(draft({ status: 'risk_accepted', until: '2027-12-09' }), today)).toBeNull();
    expect(draftProblem(draft(), today)).toBeNull();
  });

  it('sends only the fields the decision takes', () => {
    expect(endOfDay('2027-03-01')).toBe('2027-03-01T23:59:59Z');
    expect(draftBody('CVE-1', ['c-1'], draft({ note: ' Not shipped. ' }))).toEqual({
      id: 'CVE-1',
      ci_ids: ['c-1'],
      status: 'not_affected',
      note: 'Not shipped.',
      justification: 'code_not_present',
    });
    expect(draftBody('CVE-1', ['c-1', 'c-2'], draft({ status: 'risk_accepted', justification: 'code_not_present', until: '2027-03-01' }))).toEqual({
      id: 'CVE-1',
      ci_ids: ['c-1', 'c-2'],
      status: 'risk_accepted',
      note: 'Not shipped.',
      expires_at: '2027-03-01T23:59:59Z',
    });
    expect(draftBody('CVE-1', ['c-1'], draft({ status: 'false_positive', justification: '', until: '2027-03-01' }))).toEqual({
      id: 'CVE-1',
      ci_ids: ['c-1'],
      status: 'false_positive',
      note: 'Not shipped.',
    });
  });
});

describe('The open exposures over time', () => {
  it('rounds the top of the scale', () => {
    expect(niceMax(0)).toBe(1);
    expect(niceMax(3)).toBe(5);
    expect(niceMax(12)).toBe(20);
    expect(niceMax(100)).toBe(100);
    expect(niceMax(101)).toBe(200);
  });

  it('draws the first day on the left, the last on the right, and 0 at the bottom', () => {
    const g = trendGeometry([
      { day: '2026-12-08', open: 0 },
      { day: '2026-12-09', open: 5 },
      { day: '2026-12-10', open: 10 },
    ]);
    expect(g.max).toBe(10);
    expect(g.points.map((p) => p.x)).toEqual([48, 340, 632]);
    expect(g.points.map((p) => p.y)).toEqual([136, 72, 8]);
    expect(g.path).toBe('M48,136 L340,72 L632,8');
    expect(g.grid.map((l) => l.value)).toEqual([0, 5, 10]);
    expect(trendGeometry([{ day: '2026-12-10', open: 4 }]).points[0].x).toBe(340);
  });

  it('says the change in words', () => {
    expect(trendSummary([])).toBe('');
    expect(trendSummary([{ day: '2026-12-10', open: 4 }])).toBe('2026-12-10: 4 open.');
    expect(
      trendSummary([
        { day: '2026-12-01', open: 20 },
        { day: '2026-12-10', open: 5 },
      ]),
    ).toBe('From 2026-12-01 to 2026-12-10: 5 open, 15 fewer than at the start.');
    expect(pointText({ day: '2026-12-10', open: 1 })).toBe('1 open exposure on 2026-12-10');
  });

  it('shows the line and a table of the days, newest first', async () => {
    TestBed.configureTestingModule({});
    const fixture = TestBed.createComponent(VulnTrend);
    const severity = { critical: 1, high: 2, medium: 0, low: 0, none: 0, unknown: 1 };
    fixture.componentRef.setInput('days', [
      { day: '2026-12-09', open: 6, kev: 1, severity, dismissed: 0, opened: 6, closed: 0 },
      { day: '2026-12-10', open: 4, kev: 1, severity, dismissed: 1, opened: 0, closed: 1 },
    ]);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('#trend-summary')?.textContent).toContain('4 open, 2 fewer than at the start');
    expect(el.querySelector('svg.trend path')?.getAttribute('d')).toMatch(/^M48,/);
    expect(el.querySelectorAll('svg.trend circle title')[1].textContent).toBe('4 open exposures on 2026-12-10');
    const rows = [...el.querySelectorAll('#trend-table tbody tr')].map((r) => r.querySelector('th')?.textContent);
    expect(rows).toEqual(['2026-12-10', '2026-12-09']);
  });

  it('says when no day is counted yet', async () => {
    TestBed.configureTestingModule({});
    const fixture = TestBed.createComponent(VulnTrend);
    fixture.componentRef.setInput('days', []);
    await settled(fixture);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('No day counted yet');
  });
});

class FakeDecisions {
  made: [DecisionCreate, Change][] = [];
  revoked: number[][] = [];
  queries: DecisionQuery[] = [];
  page: DecisionPage = { total: 1, limit: 50, offset: 0, items: [decision()] };
  fail = false;

  decide(body: DecisionCreate, change: Change): Promise<Decision[]> {
    this.made.push([body, change]);
    return Promise.resolve(body.ci_ids.map((id, i) => decision({ id: 10 + i, ci: { ...decision().ci, id } })));
  }
  revoke(ids: number[]): Promise<Decision[]> {
    this.revoked.push(ids);
    if (this.fail) return Promise.reject(new Error('down'));
    this.page = { ...this.page, items: this.page.items.map((d) => ({ ...d, state: 'revoked', may_revoke: false, revoked_by: 'ada', revoked_at: '2026-12-11T00:00:00Z' })) };
    return Promise.resolve(this.page.items);
  }
  decisions(query: DecisionQuery): Promise<DecisionPage> {
    this.queries.push(query);
    return Promise.resolve(this.page);
  }
}

@Component({
  imports: [DecisionForm],
  template: `<app-decision-form code="CVE-2021-44228" [ciIds]="ids" itemName="billing" (decided)="decided.set($event)" />`,
})
class FormHost {
  readonly ids = ['c-1'];
  readonly decided = signal<Decision[] | null>(null);
}

@Component({
  imports: [DecisionHistory],
  template: `<app-decision-history [ciId]="'c-1'" tableId="item-decisions" (revoked)="revoked.set($event)" />`,
})
class HistoryHost {
  readonly revoked = signal<Decision[] | null>(null);
}

function choose(el: HTMLElement, selector: string, value: string): void {
  const select = el.querySelector<HTMLSelectElement>(selector)!;
  select.value = value;
  select.dispatchEvent(new Event('change'));
}

function type(el: HTMLElement, selector: string, value: string): void {
  const field = el.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
  field.value = value;
  field.dispatchEvent(new Event('input'));
}

describe('The decision form', () => {
  it('says what is missing, then records the decision for the item', async () => {
    const fake = new FakeDecisions();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: VulnerabilitiesApi, useValue: fake }] });
    const fixture = TestBed.createComponent(FormHost);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('h3')?.textContent).toBe('Decide on CVE-2021-44228 for billing');

    el.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toBe('Choose a decision.');
    expect(fake.made).toEqual([]);

    choose(el, '#dc-status', 'not_affected');
    await settled(fixture);
    expect(el.querySelector('#dc-until')).toBeNull();
    choose(el, '#dc-why', 'code_not_reachable');
    type(el, '#dc-note', 'The lookup is off.');
    await settled(fixture);
    el.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await settled(fixture);
    expect(fake.made[0][0]).toEqual({
      id: 'CVE-2021-44228',
      ci_ids: ['c-1'],
      status: 'not_affected',
      justification: 'code_not_reachable',
      note: 'The lookup is off.',
    });
    expect(fixture.componentInstance.decided()?.map((d) => d.ci.id)).toEqual(['c-1']);
    expect(el.querySelector('[role=alert]')).toBeNull();
  });

  it('asks for an end date for an accepted risk', async () => {
    const fake = new FakeDecisions();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: VulnerabilitiesApi, useValue: fake }] });
    const fixture = TestBed.createComponent(FormHost);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    choose(el, '#dc-status', 'risk_accepted');
    await settled(fixture);
    expect(el.querySelector('#dc-why')).toBeNull();
    expect(el.querySelector('#dc-until')).not.toBeNull();
    type(el, '#dc-note', 'Patch planned in March.');
    await settled(fixture);
    el.querySelector<HTMLButtonElement>('button[type=submit]')!.click();
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toBe('An accepted risk or a mitigation needs an end date.');
    expect(fake.made).toEqual([]);
  });
});

describe('The history of decisions', () => {
  it('lists the decisions of an item and revokes one', async () => {
    const fake = new FakeDecisions();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: VulnerabilitiesApi, useValue: fake }] });
    const fixture = TestBed.createComponent(HistoryHost);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    expect(fake.queries[0]).toEqual({ code: undefined, ciId: 'c-1', limit: 50 });
    const heads = [...el.querySelectorAll('#item-decisions thead th')].map((h) => h.textContent?.trim());
    expect(heads).toEqual(['Decided', 'Vulnerability', 'Decision', 'Note', 'State']);
    const row = el.querySelector('#item-decisions tbody tr')!;
    expect(row.textContent).toContain('Not affected: the vulnerable code is not reachable');
    expect(row.textContent).toContain('In force');

    [...row.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Revoke')!.click();
    await settled(fixture);
    await settled(fixture);
    expect(fake.revoked).toEqual([[1]]);
    expect(fixture.componentInstance.revoked()?.[0].state).toBe('revoked');
    expect(el.querySelector('#item-decisions tbody tr')?.textContent).toContain('Revoked by ada on 2026-12-11');
    expect(el.querySelector('#item-decisions button')).toBeNull();
  });

  it('says so when a revoke fails, and says when there is no decision', async () => {
    const fake = new FakeDecisions();
    fake.fail = true;
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: VulnerabilitiesApi, useValue: fake }] });
    const fixture = TestBed.createComponent(HistoryHost);
    await settled(fixture);
    const el = fixture.nativeElement as HTMLElement;
    el.querySelector<HTMLButtonElement>('#item-decisions button')!.click();
    await settled(fixture);
    expect(el.querySelector('[role=alert]')?.textContent).toBe('The decision could not be revoked: the server cannot be reached.');

    const empty = new FakeDecisions();
    empty.page = { total: 0, limit: 50, offset: 0, items: [] };
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({ providers: [...providers(new FakeApi()), { provide: VulnerabilitiesApi, useValue: empty }] });
    const other = TestBed.createComponent(HistoryHost);
    await settled(other);
    expect((other.nativeElement as HTMLElement).textContent).toContain('No decision yet.');
  });
});
