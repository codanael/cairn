import { provideRouter, withComponentInputBinding } from '@angular/router';
import { Ci, CiClass, CiPage, CiRelationship, Version } from './api';
import { ApiError, ApiService } from './api.service';
import { routes } from './app.routes';

/** An ApiService stand-in; each test overrides what it needs. */
export class FakeApi implements Partial<ApiService> {
  lastQuery: unknown;
  page: CiPage | ApiError = { items: [], total: 0, limit: 50, offset: 0 };
  ci: Ci | ApiError = ci('1', 'demo-app-billing', 'application');
  rels: CiRelationship[] | ApiError = [];
  versions: Version[] | ApiError = [];
  classList: CiClass[] = [
    { code: 'ci', label: 'Configuration item', parent: null, is_abstract: true },
    { code: 'host', label: 'Host', parent: 'ci', is_abstract: true },
    { code: 'server', label: 'Server', parent: 'host', is_abstract: false },
    { code: 'application', label: 'Application', parent: 'ci', is_abstract: false },
  ];

  listCis(query: unknown): Promise<CiPage> {
    this.lastQuery = query;
    return settle(this.page);
  }
  getCi(): Promise<Ci> {
    return settle(this.ci);
  }
  relationships(): Promise<CiRelationship[]> {
    return settle(this.rels);
  }
  history(): Promise<Version[]> {
    return settle(this.versions);
  }
  classes(): Promise<CiClass[]> {
    return Promise.resolve(this.classList);
  }
}

function settle<T>(value: T | ApiError): Promise<T> {
  return value instanceof ApiError ? Promise.reject(value) : Promise.resolve(value);
}

export function ci(id: string, name: string, cls: string, attrs: Record<string, unknown> = {}): Ci {
  return {
    id,
    name,
    class: cls,
    lifecycle: 'active',
    attrs,
    row_version: 1,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-02T11:30:00Z',
    deleted_at: null,
  };
}

export function providers(api: FakeApi) {
  return [provideRouter(routes, withComponentInputBinding()), { provide: ApiService, useValue: api }];
}

export async function settled(fixture: { whenStable(): Promise<unknown>; detectChanges(): void }): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await fixture.whenStable();
    fixture.detectChanges();
  }
}
