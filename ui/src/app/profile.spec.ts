import { PROFILE_OF_ROLE, profilesOf } from './profile';

describe('profilesOf', () => {
  it('gives each Cairn role its profile', () => {
    expect(profilesOf('oidc', ['product-owner'])).toEqual(['editor']);
    expect(profilesOf('oidc', ['operator'])).toEqual(['editor']);
    expect(profilesOf('oidc', ['rssi'])).toEqual(['security']);
    expect(profilesOf('oidc', ['risk-manager'])).toEqual(['security']);
    expect(profilesOf('oidc', ['it-manager'])).toEqual(['reader']);
    expect(profilesOf('oidc', ['importer'])).toEqual(['data-care']);
    expect(profilesOf('oidc', ['admin'])).toEqual(['administrator']);
  });

  it('knows the seven roles of ADR 0007 and ADR 0066', () => {
    expect(Object.keys(PROFILE_OF_ROLE).sort()).toEqual(['admin', 'importer', 'it-manager', 'operator', 'product-owner', 'risk-manager', 'rssi']);
  });

  it('gives "everything" with sign-in off, whatever the roles', () => {
    expect(profilesOf('open', [])).toEqual(['everything']);
    expect(profilesOf('open', null)).toEqual(['everything']);
    expect(profilesOf('open', ['rssi'])).toEqual(['everything']);
  });

  it('gives each profile of a person with several roles, once', () => {
    expect(profilesOf('oidc', ['admin', 'rssi'])).toEqual(['administrator', 'security']);
    expect(profilesOf('oidc', ['rssi', 'risk-manager', 'product-owner'])).toEqual(['security', 'editor']);
  });

  it('gives "everything" when no role is known, and ignores other roles', () => {
    expect(profilesOf('oidc', [])).toEqual(['everything']);
    expect(profilesOf('oidc', undefined)).toEqual(['everything']);
    expect(profilesOf('oidc', ['offline_access', 'toString', 'constructor'])).toEqual(['everything']);
    expect(profilesOf('oidc', ['offline_access', 'importer'])).toEqual(['data-care']);
  });
});
