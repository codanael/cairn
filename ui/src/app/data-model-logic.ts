import { MetaAttribute, MetaClass, MetaRelRule, MetaRelType, Metamodel, MetamodelChange } from './api';
import { show } from './format';

export type DataType = MetaAttribute['data_type'];
export type ImpactFlow = MetaRelType['impact_flows'];

/** The attribute types, in the order a person picks them, with what they mean. */
export const DATA_TYPES: { code: DataType; label: string }[] = [
  { code: 'string', label: 'Short text' },
  { code: 'text', label: 'Long text' },
  { code: 'markdown', label: 'Markdown text' },
  { code: 'int', label: 'Whole number' },
  { code: 'decimal', label: 'Number' },
  { code: 'bool', label: 'Yes or no' },
  { code: 'date', label: 'Date' },
  { code: 'timestamp', label: 'Date and time' },
  { code: 'duration', label: 'Duration' },
  { code: 'enum', label: 'List of values' },
  { code: 'lookup', label: 'Value from a list' },
  { code: 'url', label: 'Web address' },
  { code: 'email', label: 'Email address' },
  { code: 'phone', label: 'Phone number' },
  { code: 'ip', label: 'IP address' },
  { code: 'cidr', label: 'Network' },
  { code: 'mac', label: 'MAC address' },
  { code: 'ci_ref', label: 'Link to an item' },
  { code: 'json', label: 'JSON' },
];

export function typeLabel(code: string): string {
  return DATA_TYPES.find((t) => t.code === code)?.label ?? code;
}

/** Which way a failure travels along a relationship. */
export const IMPACT_FLOWS: { code: ImpactFlow; label: string }[] = [
  { code: 'to_source', label: 'To the source: if the target fails, the source is impacted' },
  { code: 'to_target', label: 'To the target: if the source fails, the target is impacted' },
  { code: 'both', label: 'Both ways' },
  { code: 'none', label: 'No impact' },
];

export function impactLabel(code: string | null): string {
  if (code === null) {
    return 'As the relationship type';
  }
  return { to_source: 'To the source', to_target: 'To the target', both: 'Both ways', none: 'No impact' }[code] ?? code;
}

/** The classes above `code`, from the root down, without the class itself. */
export function ancestors(model: Metamodel, code: string): MetaClass[] {
  const byCode = new Map(model.classes.map((c) => [c.code, c]));
  const found: MetaClass[] = [];
  for (let c = byCode.get(byCode.get(code)?.parent ?? ''); c; c = byCode.get(c.parent ?? '')) {
    found.unshift(c);
  }
  return found;
}

/** The attributes a class gets from the classes above it, each with the class that defines it. */
export function inheritedAttributes(model: Metamodel, code: string): { attribute: MetaAttribute; from: MetaClass }[] {
  return ancestors(model, code).flatMap((c) => c.attributes.map((attribute) => ({ attribute, from: c })));
}

/** The classes directly under `code`. */
export function childrenOf(model: Metamodel, code: string): MetaClass[] {
  return model.classes.filter((c) => c.parent === code);
}

/** The rules that concern a class: those whose source or target is the class or a class above it. */
export function rulesOf(model: Metamodel, code: string): MetaRelRule[] {
  const line = new Set([...ancestors(model, code).map((c) => c.code), code]);
  return model.rel_rules.filter((r) => line.has(r.source_class) || line.has(r.target_class));
}

/** Classes in tree order, for a drop-down, with their depth for indenting. */
export function classChoices(model: Metamodel): { code: string; label: string }[] {
  return model.classes.map((c) => ({ code: c.code, label: `${'  '.repeat(c.depth)}${c.label}` }));
}

const KINDS: Record<string, string> = { class: 'Class', attribute: 'Attribute', rel_type: 'Relationship type', rel_rule: 'Relationship rule', rel_attribute: 'Relationship attribute', lifecycle_transition: 'Lifecycle transition' };
const OPS: Record<string, string> = { I: 'added', U: 'changed', D: 'deleted' };

/** A change of the data model in words: `Attribute added: server.docs`, then one line per field. */
export function describeMetaChange(change: MetamodelChange): string[] {
  const head = `${KINDS[change.kind] ?? change.kind} ${OPS[change.op] ?? change.op}: ${change.item}`;
  const lines = Object.entries(change.diff).map(([field, value]) => {
    const [before, after] = Array.isArray(value) ? value : [null, value];
    const label = field.replaceAll('_', ' ');
    return change.op === 'U' ? `${label}: ${show(before)} → ${show(after)}` : `${label}: ${show(after ?? before)}`;
  });
  return [head, ...lines];
}
