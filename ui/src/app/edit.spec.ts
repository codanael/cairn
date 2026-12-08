import { AttributeDefinition } from './api';
import { attributeChanges, concreteClasses, fieldText, headerSafe, parseField, saveErrorText } from './edit';

const def = (code: string, data_type: AttributeDefinition['data_type'], extra: Partial<AttributeDefinition> = {}): AttributeDefinition => ({
  code,
  label: code,
  data_type,
  enum_values: null,
  ref_class: null,
  is_required: false,
  ...extra,
});

describe('edit helpers', () => {
  it('reads typed values and refuses bad ones', () => {
    expect(parseField(def('n', 'int'), ' 42 ')).toEqual({ ok: true, value: 42 });
    expect(parseField(def('n', 'int'), '4.2').ok).toBe(false);
    expect(parseField(def('d', 'decimal'), '12.5')).toEqual({ ok: true, value: 12.5 });
    expect(parseField(def('d', 'decimal'), 'abc').ok).toBe(false);
    expect(parseField(def('b', 'bool'), 'false')).toEqual({ ok: true, value: false });
    expect(parseField(def('e', 'enum', { enum_values: ['linux'] }), 'linux')).toEqual({ ok: true, value: 'linux' });
    expect(parseField(def('e', 'enum', { enum_values: ['linux'] }), 'bsd').ok).toBe(false);
    expect(parseField(def('j', 'json'), '{"a": 1}')).toEqual({ ok: true, value: { a: 1 } });
    expect(parseField(def('j', 'json'), '{a').ok).toBe(false);
    expect(parseField(def('s', 'string'), '  web01 ')).toEqual({ ok: true, value: 'web01' });
  });

  it('treats an empty field as not set, unless the attribute is required', () => {
    expect(parseField(def('s', 'string'), '  ')).toEqual({ ok: true, value: null });
    expect(parseField(def('s', 'string', { is_required: true }), '')).toEqual({ ok: false, error: 's is required.' });
  });

  it('keeps every set attribute for a new item', () => {
    const defs = [def('fqdn', 'string'), def('cpu_count', 'int'), def('os_family', 'enum', { enum_values: ['linux'] })];
    const result = attributeChanges(defs, { fqdn: 'web01.example', cpu_count: '4', os_family: '' });
    expect(result).toEqual({ attrs: { fqdn: 'web01.example', cpu_count: 4 }, errors: {} });
  });

  it('keeps only the changes for an edit, and null removes an attribute', () => {
    const defs = [def('fqdn', 'string'), def('cpu_count', 'int'), def('memory_mb', 'int')];
    const stored = { fqdn: 'web01', cpu_count: 4, memory_mb: 2048 };
    const result = attributeChanges(defs, { fqdn: 'web01', cpu_count: '8', memory_mb: '' }, stored);
    expect(result).toEqual({ attrs: { cpu_count: 8, memory_mb: null }, errors: {} });
  });

  it('reports field errors by attribute', () => {
    const result = attributeChanges([def('cpu_count', 'int')], { cpu_count: 'four' });
    expect(Object.keys(result.errors)).toEqual(['cpu_count']);
  });

  it('shows stored values as field text', () => {
    expect(fieldText(def('b', 'bool'), true)).toBe('true');
    expect(fieldText(def('n', 'int'), 4)).toBe('4');
    expect(fieldText(def('s', 'string'), undefined)).toBe('');
    expect(fieldText(def('j', 'json'), { a: 1 })).toContain('"a": 1');
  });

  it('offers only classes that can hold items', () => {
    const classes = [
      { code: 'host', label: 'Host', parent: 'ci', is_abstract: true },
      { code: 'server', label: 'Server', parent: 'host', is_abstract: false },
    ];
    expect(concreteClasses(classes)).toEqual([{ code: 'server', label: 'Server' }]);
  });

  it('explains failed saves in words', () => {
    expect(saveErrorText(409, '', 'The item')).toContain('changed by someone else');
    expect(saveErrorText(422, 'class server does not define attribute(s): x', 'The item')).toContain('does not define');
    expect(saveErrorText(null, '', 'The item')).toContain('cannot be reached');
    expect(headerSafe('Anaël')).toBe(true);
    expect(headerSafe('Łukasz')).toBe(false);
  });
});
