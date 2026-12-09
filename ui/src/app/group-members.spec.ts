import { TestBed } from '@angular/core/testing';
import { RouterTestingHarness } from '@angular/router/testing';
import { CiRelationship } from './api';
import { groupMembers } from './group-members';
import { FakeApi, ci, providers, settled } from './testing';

function member(id: string, name: string, cls: string): CiRelationship {
  return { id: `r-${id}`, rel_type: 'in_group', direction: 'incoming', label: 'has member', ci: { id, name, class: cls }, attrs: {}, row_version: 1 };
}

const RELS: CiRelationship[] = [
  member('v-2', 'vm-b', 'virtual_machine'),
  member('s-1', 'srv-1', 'server'),
  member('v-1', 'vm-a', 'virtual_machine'),
  { id: 'r-up', rel_type: 'in_group', direction: 'outgoing', label: 'is in group', ci: { id: 'g-0', name: 'all', class: 'ci_group' }, attrs: {}, row_version: 1 },
  { id: 'r-x', rel_type: 'depends_on', direction: 'incoming', label: 'is used by', ci: { id: 'a-1', name: 'app', class: 'application' }, attrs: {}, row_version: 1 },
];

describe('members of a group', () => {
  it('lists the members by class, the largest class first, each sorted by name', () => {
    expect(groupMembers(RELS).map((g) => [g.class, g.members.map((m) => m.name)])).toEqual([
      ['virtual_machine', ['vm-a', 'vm-b']],
      ['server', ['srv-1']],
    ]);
  });

  it('has no class when nothing is in the group', () => {
    expect(groupMembers(RELS.slice(3))).toEqual([]);
  });
});

describe('Members on the page of a group', () => {
  async function open(api: FakeApi, url: string) {
    TestBed.configureTestingModule({ providers: providers(api) });
    const harness = await RouterTestingHarness.create();
    await harness.navigateByUrl(url);
    await settled(harness.fixture);
    return harness.routeNativeElement as HTMLElement;
  }

  it('shows the count and the members of each class, with links', async () => {
    const api = new FakeApi();
    api.ci = ci('g-1', 'patch-1', 'ci_group');
    api.rels = RELS;
    const el = await open(api, '/cis/g-1');
    expect(el.querySelector('#group-count')?.textContent?.trim()).toBe('3 members');
    const rows = Array.from(el.querySelectorAll('#group-members tbody tr'));
    expect(rows.map((r) => r.querySelector('td')?.textContent?.trim())).toEqual(['2', '1']);
    expect(rows[0].querySelector('a')?.getAttribute('href')).toBe('/cis/v-1');
  });

  it('is shown on a subclass of ci_group too (class tree of the metamodel)', async () => {
    const api = new FakeApi();
    api.classList = [
      ...api.classList,
      { code: 'ci_group', label: 'CI group', parent: 'ci', is_abstract: false },
      { code: 'patch_group', label: 'Patch group', parent: 'ci_group', is_abstract: false },
    ];
    api.ci = ci('g-1', 'patch-1', 'patch_group');
    api.rels = RELS;
    const el = await open(api, '/cis/g-1');
    expect(el.querySelector('#group-count')?.textContent?.trim()).toBe('3 members');
  });

  it('says when the group is empty, and is not shown on other items', async () => {
    const api = new FakeApi();
    api.ci = ci('g-1', 'patch-1', 'ci_group');
    let el = await open(api, '/cis/g-1');
    expect(el.querySelector('#group-count')?.textContent).toContain('This group has no members yet.');
    TestBed.resetTestingModule();
    el = await open(new FakeApi(), '/cis/1');
    expect(el.querySelector('#group-members')).toBeNull();
  });
});
