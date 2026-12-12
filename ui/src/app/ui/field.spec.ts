import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Field, FieldControl, FieldError } from './field';

@Component({
  imports: [Field, FieldControl, FieldError],
  template: `
    <div appField label="Name" for="f-name" [required]="true" [hint]="hint()" [error]="error()" errorId="e-name">
      <input id="f-name" [appControl]="more()" />
    </div>
    <div appField label="Ticket" [optional]="true" for="f-ticket">
      <input id="f-ticket" appControl />
    </div>
    <div appField label="Class" [value]="cls()"></div>
    <p appFieldError id="e-alone">Choose a field.</p>
  `,
})
class Host {
  readonly hint = signal<string | null>(null);
  readonly error = signal<string | null>(null);
  readonly more = signal<string | null>(null);
  readonly cls = signal<string | null>('Server');
}

function render() {
  const fixture = TestBed.createComponent(Host);
  fixture.detectChanges();
  const el = fixture.nativeElement as HTMLElement;
  const input = el.querySelector('#f-name') as HTMLInputElement;
  return { host: fixture.componentInstance, el, input, detect: () => fixture.detectChanges() };
}

describe('Field', () => {
  it('puts the label above the control, named by the words of the label alone', () => {
    const { el, input } = render();
    const label = el.querySelector('label[for="f-name"]') as HTMLLabelElement;
    expect(label.textContent).toBe('Name');
    expect(label.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // The required mark is beside the label, not in it, and hidden from screen readers.
    const mark = el.querySelector('.c-field__req') as HTMLElement;
    expect(mark.getAttribute('aria-hidden')).toBe('true');
    expect(label.contains(mark)).toBe(false);
    expect(input.getAttribute('aria-required')).toBe('true');
    expect(el.querySelector('label[for="f-ticket"]')?.textContent).toBe('Ticket (optional)');
    expect(el.querySelector('#f-ticket')?.getAttribute('aria-required')).toBeNull();
  });

  it('shows an error under the control, with aria-invalid and aria-describedby', () => {
    const { host, el, input, detect } = render();
    expect(input.getAttribute('aria-invalid')).toBeNull();
    expect(input.getAttribute('aria-describedby')).toBeNull();
    expect(el.querySelector('#e-name')).toBeNull();
    host.error.set('Name is required.');
    detect();
    const error = el.querySelector('#e-name') as HTMLElement;
    expect(error.classList).toContain('field-error');
    expect(error.textContent).toBe('Name is required.');
    expect(input.getAttribute('aria-invalid')).toBe('true');
    expect(input.getAttribute('aria-describedby')).toBe('e-name');
    host.error.set(null);
    detect();
    expect(input.getAttribute('aria-invalid')).toBeNull();
    expect(el.querySelector('#e-name')).toBeNull();
  });

  it('names the error, the hint and the ids of the page in aria-describedby, in that order', () => {
    const { host, el, input, detect } = render();
    host.hint.set('As in the DNS.');
    host.more.set('m-name');
    detect();
    expect(el.querySelector('#f-name-hint')?.textContent).toBe('As in the DNS.');
    expect(input.getAttribute('aria-describedby')).toBe('f-name-hint m-name');
    host.error.set('Name is required.');
    detect();
    expect(input.getAttribute('aria-describedby')).toBe('e-name f-name-hint m-name');
  });

  it('shows a value that cannot be changed here as text, "Not set" when empty', () => {
    const { host, el, detect } = render();
    const field = el.querySelectorAll('.c-field')[2];
    expect(field.querySelector('label')).toBeNull();
    expect(field.querySelector('input, select, textarea')).toBeNull();
    expect(field.querySelector('.c-field__label')?.textContent).toBe('Class');
    expect(field.querySelector('.c-field__value')?.textContent).toBe('Server');
    host.cls.set(null);
    detect();
    expect(field.querySelector('.c-field__value')?.textContent).toBe('Not set');
    expect(field.querySelector('.c-field__value--empty')).not.toBeNull();
  });

  it('gives an error alone the icon and the class field-error, and only its words as text', () => {
    const { el } = render();
    const error = el.querySelector('#e-alone') as HTMLElement;
    expect(error.classList).toContain('field-error');
    expect(error.textContent).toBe('Choose a field.');
    expect(error.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });
});
