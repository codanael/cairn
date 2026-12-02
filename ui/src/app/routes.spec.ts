import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { FakeApi, providers, settled } from './testing';

describe('routes', () => {
  it('AC8 opens a detail page directly from its URL', async () => {
    TestBed.configureTestingModule({ providers: providers(new FakeApi()) });
    const harness = await RouterTestingHarness.create('/cis/019aaaaa-0000-7000-8000-000000000000');
    await settled(harness.fixture);
    expect((harness.routeNativeElement as HTMLElement).querySelector('h1')?.textContent).toBe('demo-app-billing');
  });

  it('AC9 shows a message for an unknown page', async () => {
    TestBed.configureTestingModule({ providers: providers(new FakeApi()) });
    const harness = await RouterTestingHarness.create('/nothing/here');
    await settled(harness.fixture);
    expect((harness.routeNativeElement as HTMLElement).textContent).toContain('Page not found');
  });
});
