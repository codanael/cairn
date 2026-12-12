import { TestBed } from '@angular/core/testing';
import { PREFS_KEY, Prefs, themeAttribute } from './prefs';

function prefs(): Prefs {
  TestBed.resetTestingModule();
  return TestBed.inject(Prefs);
}

describe('Prefs', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => localStorage.clear());

  it('starts light, compact, with every group open, and writes nothing', () => {
    const p = prefs();
    expect(p.theme()).toBe('light');
    expect(p.density()).toBe('compact');
    expect(p.closedGroups()).toEqual([]);
    expect(p.isGroupOpen('Security')).toBe(true);
    expect(localStorage.length).toBe(0);
  });

  it('writes only when the person changes a value', () => {
    const p = prefs();
    p.setTheme('light');
    p.setDensity('compact');
    p.setGroupOpen('Security', true);
    expect(localStorage.length).toBe(0);

    p.setDensity('comfortable');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY)!)).toEqual({ theme: 'light', density: 'comfortable', closedGroups: [] });
    p.setGroupOpen('Security', false);
    p.setTheme('dark');
    expect(JSON.parse(localStorage.getItem(PREFS_KEY)!)).toEqual({ theme: 'dark', density: 'comfortable', closedGroups: ['Security'] });
    expect(localStorage.length).toBe(1);
  });

  it('reads the saved choices again, without writing them', () => {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: 'system', density: 'comfortable', closedGroups: ['People', 'Sources'] }));
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    try {
      const p = prefs();
      expect(p.theme()).toBe('system');
      expect(p.density()).toBe('comfortable');
      expect(p.isGroupOpen('People')).toBe(false);
      expect(p.isGroupOpen('Reports')).toBe(true);
      expect(setItem).not.toHaveBeenCalled();
      p.setGroupOpen('People', true);
      expect(p.closedGroups()).toEqual(['Sources']);
      expect(setItem).toHaveBeenCalledTimes(1);
    } finally {
      setItem.mockRestore();
    }
  });

  it('keeps the defaults for a value it does not know', () => {
    localStorage.setItem(PREFS_KEY, JSON.stringify({ theme: 'purple', density: 3, closedGroups: ['People', 4] }));
    let p = prefs();
    expect(p.theme()).toBe('light');
    expect(p.density()).toBe('compact');
    expect(p.closedGroups()).toEqual(['People']);
    localStorage.setItem(PREFS_KEY, '{not json');
    p = prefs();
    expect(p.theme()).toBe('light');
  });

  it('keeps a choice for the page when storage is off', () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('storage is off');
    });
    try {
      const p = prefs();
      p.setTheme('dark');
      expect(p.theme()).toBe('dark');
    } finally {
      setItem.mockRestore();
    }
  });
});

describe('themeAttribute', () => {
  it('follows the operating system only for "System"', () => {
    expect(themeAttribute('light', true)).toBe('light');
    expect(themeAttribute('dark', false)).toBe('dark');
    expect(themeAttribute('system', true)).toBe('dark');
    expect(themeAttribute('system', false)).toBe('light');
  });
});
