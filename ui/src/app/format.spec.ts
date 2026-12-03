import { Version } from './api';
import { attributeList, classOptions, describeChange, groupRelationships, show, words } from './format';

describe('format', () => {
  it('turns codes into words', () => {
    expect(words('virtual_machine')).toBe('Virtual machine');
  });

  it('shows values as plain text', () => {
    expect(show(null)).toBe('—');
    expect(show(true)).toBe('true');
    expect(show(5432)).toBe('5432');
    expect(show({ a: 1 })).toBe('{"a":1}');
  });

  it('lists attributes sorted by key', () => {
    expect(attributeList({ port: 5432, engine: 'PostgreSQL' }).map((a) => a.key)).toEqual(['engine', 'port']);
  });

  it('groups relationships by label and direction', () => {
    const rel = (id: string, label: string, direction: 'outgoing' | 'incoming') => ({
      id,
      label,
      direction,
      rel_type: 'x',
      ci: { id, name: id, class: 'server' },
    });
    const groups = groupRelationships([rel('a', 'runs on', 'outgoing'), rel('b', 'hosts', 'incoming'), rel('c', 'runs on', 'outgoing')]);
    expect(groups.map((g) => [g.label, g.items.length])).toEqual([
      ['runs on', 2],
      ['hosts', 1],
    ]);
  });

  it('describes an update as old → new', () => {
    const v: Version = {
      kind: 'ci',
      entity_id: '1',
      version: 2,
      op: 'U',
      at: '2026-12-02T10:00:00Z',
      rel_type: null,
      diff: { lifecycle: ['planned', 'active'] },
      change_set: { id: 1, actor: 'ann', reason: null, ticket_ref: null, request_id: null },
    };
    expect(describeChange(v)).toEqual(['Changed: CI', 'lifecycle: planned → active']);
  });

  it('lists classes below the root with their depth', () => {
    const options = classOptions([
      { code: 'ci', label: 'CI', parent: null, is_abstract: true },
      { code: 'host', label: 'Host', parent: 'ci', is_abstract: true },
      { code: 'server', label: 'Server', parent: 'host', is_abstract: false },
    ]);
    expect(options).toEqual([
      { code: 'host', label: 'Host', depth: 0 },
      { code: 'server', label: 'Server', depth: 1 },
    ]);
  });
});
