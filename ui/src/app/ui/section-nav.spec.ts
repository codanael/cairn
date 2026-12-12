import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Section } from './section';
import { SectionNav, sectionsOf } from './section-nav';

@Component({
  imports: [Section, SectionNav],
  template: `
    <nav appSectionNav [root]="main"></nav>
    <div #main>
      <section appSection id="attributes"><h2>Attributes</h2><p>cpu: 4</p></section>
      <section appSection id="quality">
        @if (quality()) {
          <h2>Data quality</h2>
        }
      </section>
      <section appSection id="history"><h2>History</h2><button type="button">After the heading</button></section>
    </div>
  `,
})
class Host {
  readonly quality = signal(false);
}

/** Lets the mutation observer of the navigation run, then draws the page. */
async function settle(fixture: { detectChanges(): void; whenStable(): Promise<unknown> }): Promise<void> {
  fixture.detectChanges();
  await Promise.resolve();
  await fixture.whenStable();
  fixture.detectChanges();
}

async function render() {
  TestBed.configureTestingModule({ providers: [provideRouter([])] });
  const fixture = TestBed.createComponent(Host);
  await settle(fixture);
  const el = fixture.nativeElement as HTMLElement;
  document.body.appendChild(el); // focus needs a document
  const links = () => Array.from(el.querySelectorAll<HTMLAnchorElement>('nav a'));
  return { fixture, el, links };
}

describe('Section', () => {
  it('is a plain section with its id (not a region), and takes no room without a heading', async () => {
    const { el } = await render();
    const section = el.querySelector('#attributes') as HTMLElement;
    expect(section.tagName).toBe('SECTION');
    expect(section.classList).toContain('c-section');
    expect(section.hasAttribute('aria-label') || section.hasAttribute('aria-labelledby')).toBe(false);
  });
});

describe('Section navigation', () => {
  it('is a navigation named "Sections" with one link per section that shows a heading, in page order', async () => {
    const { el, links } = await render();
    const nav = el.querySelector('nav') as HTMLElement;
    expect(nav.getAttribute('aria-label')).toBe('Sections');
    expect(nav.classList).toContain('c-section-nav');
    expect(links().map((a) => a.textContent?.trim())).toEqual(['Attributes section', 'History section']);
    expect(links()[1].getAttribute('href')).toMatch(/#history$/);
  });

  it('adds the link of a section when its heading shows later (a panel that loads on its own)', async () => {
    const { fixture, links } = await render();
    fixture.componentInstance.quality.set(true);
    await settle(fixture);
    expect(links().map((a) => a.textContent?.replace(' section', '').trim())).toEqual(['Attributes', 'Data quality', 'History']);
  });

  it('moves the focus to the heading of the section, without a new address', async () => {
    const { el, links } = await render();
    const click = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    links()[1].dispatchEvent(click);
    const heading = el.querySelector('#history h2') as HTMLElement;
    expect(click.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(heading);
    expect(heading.getAttribute('tabindex')).toBe('-1');
  });

  it('lets a click with a modifier key open the address (a new tab)', async () => {
    const { links } = await render();
    const click = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ctrlKey: true });
    links()[0].dispatchEvent(click);
    expect(click.defaultPrevented).toBe(false);
  });

  it('reads the words of each heading, on one line', () => {
    const root = document.createElement('div');
    root.innerHTML = `<section class="c-section" id="a"><h2>Impact and
      dependencies</h2></section><section class="c-section" id="b"></section><section class="c-section"><h2>No id</h2></section>`;
    expect(sectionsOf(root)).toEqual([{ id: 'a', label: 'Impact and dependencies' }]);
  });
});
