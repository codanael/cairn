import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { Form } from './form';
import { FormActions } from './form-actions';

@Component({
  imports: [Form, FormActions],
  template: `
    <form appForm aria-label="Item" novalidate>
      <div class="c-form__section"><h2>Attributes</h2></div>
      <div appFormActions [sticky]="sticky()">
        <button type="submit" class="primary">Save</button>
        <a href="#">Cancel</a>
      </div>
    </form>
  `,
})
class Host {
  readonly sticky = signal(true);
}

describe('Form and form actions', () => {
  it('keeps the form of the page, with its name, and the buttons in its action bar', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    const form = el.querySelector('form') as HTMLFormElement;
    expect(form.classList).toContain('c-form');
    expect(form.getAttribute('aria-label')).toBe('Item');
    const bar = form.querySelector('.c-form__actions') as HTMLElement;
    expect(Array.from(bar.children).map((c) => c.textContent)).toEqual(['Save', 'Cancel']);
    expect(bar.classList).toContain('c-form__actions--sticky');
  });

  it('is sticky only when asked (a form page, not a small form inside a page)', () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.sticky.set(false);
    fixture.detectChanges();
    const bar = (fixture.nativeElement as HTMLElement).querySelector('.c-form__actions') as HTMLElement;
    expect(bar.classList).not.toContain('c-form__actions--sticky');
  });
});
