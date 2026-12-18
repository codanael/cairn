import { TestBed } from '@angular/core/testing';
import { DateAlert, DateAlertIn, DateAlertPreview, DateAlertPreviewIn, DateAlertList, DateAlertPatch, OrganizationNode } from './api';
import { DateAlertsPage, alertState, dateAlertProblem, parseDays, whoText } from './date-alerts-page';
import { NotifyApi } from './notify-api';
import { FakeApi, openForms, providers, settled } from './testing';

// Phase 7 step 10 (ADR 0076): the page "Alerts before a date".

function alert(extra: Partial<DateAlert> = {}): DateAlert {
  return {
    code: 'end-of-support',
    name: 'End of support of an item',
    description: null,
    class_code: null,
    class_label: null,
    condition: null,
    date_field: 'end_of_support',
    date_field_label: 'End of support',
    days_before: [90, 30, 7],
    organization: null,
    recipients: { people: [], teams: [], contact_roles: [{ code: 'owner', label: 'Owner' }] },
    enabled: false,
    state: 'ok',
    problem: null,
    sent: 0,
    created_by: 'migration 0088',
    created_at: '2026-12-18T10:00:00Z',
    updated_by: 'migration 0088',
    updated_at: '2026-12-18T10:00:00Z',
    row_version: 1,
    ...extra,
  };
}

class FakeNotify {
  items: DateAlert[] = [alert()];
  added: DateAlertIn[] = [];
  changed: [string, DateAlertPatch][] = [];
  previews: DateAlertPreviewIn[] = [];
  previewDateAlert(body: DateAlertPreviewIn): Promise<DateAlertPreview> {
    this.previews.push(body);
    return Promise.resolve({ day: '2026-12-18', items: 3 } as DateAlertPreview);
  }

  dateAlerts(): Promise<DateAlertList> {
    return Promise.resolve({ items: this.items });
  }
  addDateAlert(body: DateAlertIn): Promise<DateAlert> {
    this.added.push(body);
    return Promise.resolve(alert({ code: body.code }));
  }
  updateDateAlert(code: string, body: DateAlertPatch): Promise<DateAlert> {
    this.changed.push([code, body]);
    return Promise.resolve(alert());
  }
}

class FakeParties extends FakeApi {
  override roleList = [
    { code: 'owner', label: 'Owner', sort_order: 10, active: true },
    { code: 'support_team', label: 'Support team', sort_order: 40, active: true },
  ];
  organizationTree(): Promise<OrganizationNode[]> {
    return Promise.resolve([{ id: 'org-a', name: 'Alpha Retail', depth: 0, active: true } as OrganizationNode]);
  }
}

async function render(fake = new FakeNotify()) {
  TestBed.configureTestingModule({ providers: [...providers(new FakeParties()), { provide: NotifyApi, useValue: fake }] });
  const fixture = TestBed.createComponent(DateAlertsPage);
  await settled(fixture);
  return { fixture, fake, el: fixture.nativeElement as HTMLElement };
}

function type(el: Element, selector: string, value: string): void {
  const input = el.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input'));
}

describe('the page "Alerts before a date"', () => {
  it('reads the days, and says why an alert cannot be saved', () => {
    expect(parseDays('7, 30 90 30')).toEqual([90, 30, 7]);
    expect(parseDays('')).toBeNull();
    expect(parseDays('5 days')).toBeNull();
    expect(parseDays('3651')).toBeNull();
    expect(parseDays('1,2,3,4,5,6,7,8,9,10,11')).toBeNull();
    const ok = { code: 'a', name: 'A', days: '30', recipients: 1 };
    expect(dateAlertProblem(ok)).toBeNull();
    expect(dateAlertProblem({ ...ok, recipients: 0 })).toContain('who is told');
    expect(dateAlertProblem({ ...ok, days: 'soon' })).toContain('numbers of days');
    expect(dateAlertProblem({ ...ok, code: 'A b' })).toContain('code');
  });

  it('says the state and who is told', () => {
    expect(alertState(alert())).toBe('Off');
    expect(alertState(alert({ enabled: true }))).toBe('On');
    expect(alertState(alert({ state: 'needs_fix', problem: 'the date field is not a date' }))).toBe('Needs a fix: The date field is not a date');
    expect(whoText(alert().recipients)).toBe('the owner');
  });

  it('lists the seeded alert, off', async () => {
    const { el } = await render();
    const row = el.querySelector('#alerts tbody tr')!.textContent!.replace(/\s+/g, ' ');
    expect(row).toContain('End of support, 90, 30, 7 days before');
    expect(row).toContain('the owner');
    expect(row).toContain('Off');
  });

  it('adds an alert for the owners', async () => {
    const { el, fixture, fake } = await render();
    await openForms(el, fixture);
    type(el, '#aa-code', 'licences');
    type(el, '#aa-name', 'Licences ending');
    type(el, '#aa-days', '60, 14');
    el.querySelector<HTMLInputElement>('#aa-role-owner')!.click();
    el.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.added).toEqual([
      {
        code: 'licences',
        name: 'Licences ending',
        description: null,
        date_field: 'end_of_support',
        days_before: [60, 14],
        organization_id: null,
        class_code: null,
        recipients: { people: [], teams: [], contact_roles: ['owner'] },
      },
    ]);
  });

  it('turns the seeded alert on and keeps its class and condition', async () => {
    const { el, fixture, fake } = await render();
    el.querySelector<HTMLButtonElement>('#change-end-of-support')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    dialog.querySelector<HTMLInputElement>('#ac-enabled')!.click();
    dialog.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit'));
    await settled(fixture);
    expect(fake.changed).toEqual([
      [
        'end-of-support',
        {
          name: 'End of support of an item',
          description: null,
          date_field: 'end_of_support',
          days_before: [90, 30, 7],
          organization_id: null,
          recipients: { people: [], teams: [], contact_roles: ['owner'] },
          enabled: true,
          row_version: 1,
        },
      ],
    ]);
  });

  it('sends the code of the alert to count, and forgets the count when the form changes', async () => {
    const { el, fixture, fake } = await render();
    el.querySelector<HTMLButtonElement>('#change-end-of-support')!.click();
    await settled(fixture);
    const dialog = el.querySelector('dialog')!;
    dialog.querySelector<HTMLButtonElement>('[id$="-preview"]')!.click();
    await settled(fixture);
    expect(fake.previews[0].code).toBe('end-of-support');
    expect(dialog.querySelector('[id$="-count"]')).not.toBeNull();
    const days = dialog.querySelector<HTMLInputElement>('[id$="-days"]')!;
    days.value = '10';
    days.dispatchEvent(new Event('input'));
    await settled(fixture);
    expect(dialog.querySelector('[id$="-count"]')).toBeNull();
  });
});
