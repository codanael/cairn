import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Crit, Eos, HiddenItem, OrgTag, Pill, PillKind } from './status';

@Component({
  imports: [Crit, Eos, HiddenItem, OrgTag, Pill],
  template: `
    <span id="pill" appPill [kind]="kind()">Matches a CVE</span>
    <span id="crit" [appCrit]="crit()"></span>
    <span id="eos" [appEos]="eos()" [date]="date()"></span>
    <span id="org" [appOrg]="org()" [shared]="shared()"></span>
    <span id="hidden" [appHiddenItem]="hidden()"></span>
  `,
})
class Host {
  readonly kind = signal<PillKind>('error');
  readonly crit = signal<string | null>('critical');
  readonly eos = signal<string | null>('ended');
  readonly date = signal<string | null>('2026-01-31');
  readonly org = signal('Demo Finance');
  readonly shared = signal(false);
  readonly hidden = signal(1);
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const get = (id: string) => el.querySelector('#' + id) as HTMLElement;
  return { host: fixture.componentInstance, get, detect: () => fixture.detectChanges() };
}

const text = (el: Element) => (el.textContent ?? '').trim();

describe('Status marks', () => {
  it('a pill says the state in words; the icon only repeats it', () => {
    const { host, get, detect } = render();
    const pill = get('pill');
    expect(pill.classList).toContain('c-pill');
    expect(text(pill)).toBe('Matches a CVE');
    expect(pill.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
    host.kind.set('warning');
    detect();
    expect(pill.classList).toContain('c-pill--warning');
    expect(pill.classList).toContain('c-pill');
  });

  it('criticality: the word and four bars, as many filled as the level', () => {
    const { host, get, detect } = render();
    const crit = get('crit');
    expect(crit.getAttribute('data-level')).toBe('4');
    expect(text(crit)).toBe('Critical');
    expect(crit.querySelector('.c-crit__meter')?.getAttribute('aria-hidden')).toBe('true');
    expect(crit.querySelectorAll('.c-crit__meter i').length).toBe(4);
    for (const [code, level, word] of [
      ['low', '1', 'Low'],
      ['medium', '2', 'Medium'],
      ['high', '3', 'High'],
    ]) {
      host.crit.set(code);
      detect();
      expect(crit.getAttribute('data-level')).toBe(level);
      expect(text(crit)).toBe(word);
    }
    host.crit.set(null);
    detect();
    expect(crit.getAttribute('data-level')).toBe('0');
    expect(crit.classList).toContain('c-crit--none');
    expect(text(crit)).toBe('Not set');
  });

  it('end of support: plain words and the date; only "Ended" is marked', () => {
    const { host, get, detect } = render();
    const eos = get('eos');
    expect(text(eos)).toBe('Ended (2026-01-31)');
    expect(eos.classList).toContain('c-eos--ended');
    expect(eos.querySelector('time')?.getAttribute('datetime')).toBe('2026-01-31');
    host.eos.set('ending_soon');
    detect();
    expect(text(eos)).toBe('Ends soon (2026-01-31)');
    expect(eos.classList).not.toContain('c-eos--ended');
    host.eos.set(null);
    host.date.set(null);
    detect();
    expect(text(eos)).toBe('Not known');
    expect(eos.classList).toContain('c-eos--unknown');
    expect(eos.querySelector('time')).toBeNull();
  });

  it('organization tag: the name, in full in the tooltip; shared infrastructure says it is read only', () => {
    const { host, get, detect } = render();
    const org = get('org');
    expect(org.classList).toContain('c-org');
    expect(text(org)).toBe('Demo Finance');
    expect(org.getAttribute('title')).toBe('Demo Finance');
    expect(org.querySelector('svg')).toBeNull();
    host.shared.set(true);
    detect();
    expect(org.querySelector('svg')).not.toBeNull();
    expect(org.querySelector('.u-sr-only')?.textContent).toBe(' (read only)');
  });

  it('hidden item: no name, not a link, not focusable; counts several', () => {
    const { host, get, detect } = render();
    const hidden = get('hidden');
    expect(text(hidden)).toBe('Hidden item');
    expect(hidden.querySelector('a')).toBeNull();
    expect(hidden.hasAttribute('tabindex')).toBe(false);
    host.hidden.set(3);
    detect();
    expect(text(hidden)).toBe('3 hidden items');
  });
});
