import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { MultiOption, MultiSelect } from './multi-select';

@Component({
  imports: [MultiSelect],
  template: `<app-multi-select label="Organizations shown" [options]="options" [(value)]="value" [allLabel]="all()" allHint="3 organizations you read" />`,
})
class Host {
  readonly options: MultiOption[] = [
    { value: 'a', label: 'Retail' },
    { value: 'b', label: 'Health' },
    { value: 'c', label: 'Energy' },
  ];
  readonly value = signal<readonly string[]>(['b']);
  readonly all = signal('All my organizations');
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const boxes = () => [...el.querySelectorAll<HTMLInputElement>('input[type=checkbox]')];
  const click = (n: number) => {
    boxes()[n].click();
    fixture.detectChanges();
  };
  return { fixture, el, boxes, click, host: fixture.componentInstance };
}

describe('MultiSelect', () => {
  it('is a group of named tick boxes, "All" first, half ticked while some values are chosen', () => {
    const { el, boxes } = render();
    expect(el.querySelector('fieldset legend')?.textContent).toBe('Organizations shown');
    const labels = [...el.querySelectorAll('label')].map((l) => l.textContent?.replace(/\s+/g, ' ').trim());
    expect(labels).toEqual(['All my organizations', 'Retail', 'Health', 'Energy']);
    const hint = boxes()[0].getAttribute('aria-describedby') ?? '';
    expect(el.querySelector(`#${hint}`)?.textContent).toBe('3 organizations you read');
    expect(boxes().map((b) => b.checked)).toEqual([false, false, true, false]);
    expect(boxes()[0].indeterminate).toBe(true);
    const list = boxes()[0].getAttribute('aria-controls') ?? '';
    expect(el.querySelector(`#${list}`)?.querySelectorAll('input').length).toBe(3);
  });

  it('keeps the chosen values in the order of the options', () => {
    const { host, click } = render();
    click(3);
    click(1);
    expect(host.value()).toEqual(['a', 'b', 'c']);
    click(2);
    expect(host.value()).toEqual(['a', 'c']);
  });

  it('"All" ticks every value, or clears them when every one is ticked', () => {
    const { host, boxes, click } = render();
    click(0);
    expect(host.value()).toEqual(['a', 'b', 'c']);
    expect(boxes()[0].checked).toBe(true);
    expect(boxes()[0].indeterminate).toBe(false);
    click(0);
    expect(host.value()).toEqual([]);
    expect(boxes().map((b) => b.checked)).toEqual([false, false, false, false]);
    expect(boxes()[0].indeterminate).toBe(false);
  });

  it('has no "All" box without its words', () => {
    const { fixture, boxes } = render();
    fixture.componentInstance.all.set('');
    fixture.detectChanges();
    expect(boxes().length).toBe(3);
  });
});
