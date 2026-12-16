import { Condition, FieldTest, FilterField, LinkCount, LinkTest, Metamodel, SearchQuery, SortKey } from './api';
import { AddressError } from './address-error';
import { atDate } from './at-time';

// The search screen (roadmap 6.1, design section 2.9): the form as a tree of nodes, the query JSON of the filter engine
// (design section 2.1) built from it and read back, the query in the address of the page, and the sentence that reads
// the query back. No Angular here, so the unit tests need no page.

/** How the conditions of a group combine: all must be true (`and`), one (`or`), or none (`not`). */
export type Match = 'all' | 'any' | 'none';

/** A test on one field. `value` is the JSON value of the query, as the controls write it. */
export interface FieldNode {
  kind: 'field';
  key: number;
  field: string;
  /** An operator of the field, or `is_not_set` (the query says `is_set` with the value false). */
  op: string;
  value: unknown;
  /** For `organization`: also the organizations below it. */
  subtree: boolean;
}

export interface GroupNode {
  kind: 'group';
  key: number;
  match: Match;
  items: Node[];
}

/** A test on linked items: the relationship type, its direction, how many, and the conditions on the item there. */
export interface LinkNode {
  kind: 'link';
  key: number;
  rel: string;
  /** Null for a symmetric type: the engine looks at both ends. */
  direction: 'in' | 'out' | null;
  count: LinkCount | null;
  inner: GroupNode;
  /** A filter on the attributes of the relationship, kept as it came in the address (this screen does not edit it). */
  link: Condition | null;
}

export interface ContactNode {
  kind: 'contact';
  key: number;
  role: string;
  /** The person or team; null for anyone. */
  party: string | null;
  /** With a team: a person of the team who has the role matches too. */
  members: boolean;
}

export type Node = FieldNode | GroupNode | LinkNode | ContactNode;

/** Everything the form holds. Null columns or sort: the defaults of the engine. */
export interface SearchState {
  cls: string;
  text: string;
  includeObsolete: boolean;
  /** The `at` of the query (ADR 0057): the CMDB as it was at that time; empty for now. */
  at: string;
  root: GroupNode;
  columns: string[] | null;
  sort: SortKey[] | null;
}

/** The columns of the engine when a query names none. */
export const DEFAULT_COLUMNS: readonly string[] = ['name', 'class', 'lifecycle', 'organization', 'criticality', 'eol_status'];
/** The sort of the engine when a query names none. */
export const DEFAULT_SORT: readonly SortKey[] = [{ field: 'name', dir: 'asc' }];
/** Link tests nest 3 levels deep at most (ADR 0052). */
export const MAX_LINK_DEPTH = 3;
/** Groups nest 5 levels deep at most. */
export const MAX_GROUP_DEPTH = 5;
/** The longest query kept in the address of the page; a longer one is searched but not kept there. */
export const MAX_ADDRESS_LENGTH = 6000;
/** The name of the address parameter that holds the query. */
export const QUERY_PARAM = 'query';

let lastKey = 0;
function nextKey(): number {
  return ++lastKey;
}

export function newField(field = ''): FieldNode {
  return { kind: 'field', key: nextKey(), field, op: '', value: null, subtree: false };
}

export function newGroup(match: Match = 'all', items: Node[] = []): GroupNode {
  return { kind: 'group', key: nextKey(), match, items };
}

export function newLink(rel = '', direction: 'in' | 'out' | null = null): LinkNode {
  return { kind: 'link', key: nextKey(), rel, direction, count: null, inner: newGroup(), link: null };
}

export function newContact(role = ''): ContactNode {
  return { kind: 'contact', key: nextKey(), role, party: null, members: false };
}

export function emptyState(): SearchState {
  return { cls: '', text: '', includeObsolete: false, at: '', root: newGroup(), columns: null, sort: null };
}

// --- From the form to the query --------------------------------------------------------------------------------------

/** Where each node of the form is in the query, as the engine names a place in its errors (`where.and[1].value`). */
export type Places = Map<string, number>;

/** The query of a form. `places`, when given, gets the place of each node. Empty groups are left out. */
export function toQuery(state: SearchState, places?: Places): SearchQuery {
  const query: SearchQuery = { v: 1 };
  if (state.cls) {
    query.class = state.cls;
  }
  const where = groupCondition(state.root, 'where', true, places);
  if (where) {
    query.where = where;
  }
  if (state.text.trim()) {
    query.text = state.text.trim();
  }
  const columns = state.columns && !sameList(state.columns, DEFAULT_COLUMNS) ? state.columns : null;
  if (columns) {
    query.columns = [...columns];
  }
  if (state.sort && state.sort.length > 0) {
    query.sort = state.sort.map((s) => ({ field: s.field, dir: s.dir ?? 'asc' }));
  }
  if (state.includeObsolete) {
    query.include_obsolete = true;
  }
  if (state.at) {
    query.at = state.at;
  }
  return query;
}

function sameList(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

/**
 * The condition of a group, or null when it has none. The top group and the conditions of a linked item give a single
 * condition as it is (and a list as `and`), as people write them by hand; a group inside a group always keeps its own
 * `and` or `or`, so that it comes back as a group from the address.
 */
function groupCondition(group: GroupNode, place: string, top: boolean, places?: Places): Condition | null {
  places?.set(place, group.key);
  const live = group.items.filter((n) => !isEmpty(n));
  if (live.length === 0) {
    return null;
  }
  if (group.match === 'none') {
    if (live.length === 1) {
      return { not: nodeCondition(live[0], `${place}.not`, places) };
    }
    return { not: { or: live.map((n, i) => nodeCondition(n, `${place}.not.or[${i}]`, places)) } };
  }
  if (group.match === 'all' && top && live.length === 1) {
    return nodeCondition(live[0], place, places);
  }
  const word = group.match === 'all' ? 'and' : 'or';
  const items = live.map((n, i) => nodeCondition(n, `${place}.${word}[${i}]`, places));
  return word === 'and' ? { and: items } : { or: items };
}

/** A group with no condition in it, at any depth, adds nothing to the query. */
function isEmpty(node: Node): boolean {
  return node.kind === 'group' && node.items.every(isEmpty);
}

function nodeCondition(node: Node, place: string, places?: Places): Condition {
  switch (node.kind) {
    case 'group':
      return groupCondition(node, place, false, places) as Condition;
    case 'field': {
      places?.set(place, node.key);
      return fieldCondition(node);
    }
    case 'contact': {
      places?.set(place, node.key);
      return {
        contact: node.role,
        ...(node.party ? { party: node.party } : {}),
        ...(node.party && node.party !== ME && node.members ? { members: true } : {}),
      };
    }
    case 'link': {
      places?.set(place, node.key);
      const test: LinkTest = { rel: node.rel };
      if (node.direction) {
        test.direction = node.direction;
      }
      const where = groupCondition(node.inner, `${place}.where`, true, places);
      places?.set(place, node.key); // the link test, not its conditions, owns this place
      if (where) {
        test.where = where;
      }
      if (node.link) {
        test.link = node.link;
      }
      if (node.count) {
        test.count = { op: node.count.op, value: node.count.value };
      }
      return test;
    }
  }
}

function fieldCondition(node: FieldNode): FieldTest {
  if (node.op === 'is_not_set') {
    return { field: node.field, op: 'is_set', value: false };
  }
  const test: FieldTest = { field: node.field, op: node.op as FieldTest['op'] };
  if (needsValue(node.op)) {
    test.value = node.value;
  }
  if (node.field === 'organization' && node.subtree) {
    test.subtree = true;
  }
  return test;
}

/** Every operator takes a value, but `is_set` (true by default). */
export function needsValue(op: string): boolean {
  return op !== 'is_set' && op !== 'is_not_set';
}

// --- From the query to the form --------------------------------------------------------------------------------------

/** The form of a query, as built by `toQuery`, or written by hand in the format of the engine. */
export function fromQuery(query: SearchQuery): SearchState {
  return {
    cls: query.class ?? '',
    text: query.text ?? '',
    includeObsolete: query.include_obsolete === true,
    at: query.at ?? '',
    root: topGroup(query.where ?? null),
    columns: query.columns ? [...query.columns] : null,
    sort: query.sort ? query.sort.map((s) => ({ field: s.field, dir: s.dir ?? 'asc' })) : null,
  };
}

/** The top group (or the conditions of a linked item): `and` and `or` give their list, another condition is alone. */
function topGroup(where: Condition | null): GroupNode {
  if (where === null) {
    return newGroup();
  }
  if ('and' in where) {
    return newGroup('all', where.and.map(toNode));
  }
  if ('or' in where) {
    return newGroup('any', where.or.map(toNode));
  }
  if ('not' in where) {
    return notGroup(where.not);
  }
  return newGroup('all', [toNode(where)]);
}

function notGroup(inner: Condition): GroupNode {
  return 'or' in inner ? newGroup('none', inner.or.map(toNode)) : newGroup('none', [toNode(inner)]);
}

function toNode(c: Condition): Node {
  if ('and' in c) {
    return newGroup('all', c.and.map(toNode));
  }
  if ('or' in c) {
    return newGroup('any', c.or.map(toNode));
  }
  if ('not' in c) {
    return notGroup(c.not);
  }
  if ('rel' in c) {
    return {
      kind: 'link',
      key: nextKey(),
      rel: c.rel,
      direction: c.direction ?? null,
      count: c.count ? { op: c.count.op, value: c.count.value } : null,
      inner: topGroup(c.where ?? null),
      link: c.link ?? null,
    };
  }
  if ('contact' in c) {
    return { kind: 'contact', key: nextKey(), role: c.contact, party: c.party ?? null, members: c.members === true };
  }
  const op = c.op === 'is_set' && c.value === false ? 'is_not_set' : c.op;
  return { kind: 'field', key: nextKey(), field: c.field, op, value: needsValue(op) ? (c.value ?? null) : null, subtree: c.subtree === true };
}

// --- The address of the page -----------------------------------------------------------------------------------------

/** The query as the value of the address parameter: compact JSON. */
export function toAddress(query: SearchQuery): string {
  return JSON.stringify(query);
}

/** The longest address parameter read: twice the largest query of the engine (32 kB). */
export const MAX_ADDRESS_READ = 65_536;
/** The most conditions read from an address: the engine takes 50, so a few more still get its own message. */
const MAX_ADDRESS_NODES = 200;
/** The deepest nesting read from an address: the engine takes 5 levels of groups and 3 of links. */
const MAX_ADDRESS_DEPTH = 12;

const NOT_VALID = 'The search in the address of the page is not valid.';

/**
 * The query of the address parameter, or null when it is missing; throws an `AddressError` with a plain message when
 * it is not a query. The address can hold anything (a link from someone else), so the shape the form reads is checked
 * here: the right types of the keys and a bounded size. The engine checks the rest (fields, operators, values) and
 * says what is wrong.
 */
export function fromAddress(text: string | null): SearchQuery | null {
  if (text === null || text === '') {
    return null;
  }
  if (text.length > MAX_ADDRESS_READ) {
    throw new AddressError(NOT_VALID);
  }
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    throw new AddressError(NOT_VALID);
  }
  if (!isQuery(value)) {
    throw new AddressError(NOT_VALID);
  }
  return value;
}

type Json = Record<string, unknown>;

function isObject(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function optional(v: unknown, test: (x: unknown) => boolean): boolean {
  return v === undefined || v === null || test(v);
}

const isString = (v: unknown): boolean => typeof v === 'string';
const isBool = (v: unknown): boolean => typeof v === 'boolean';
const COUNT_OPS = ['eq', 'ne', 'lt', 'le', 'gt', 'ge'];

function isQuery(v: unknown): v is SearchQuery {
  if (!isObject(v)) {
    return false;
  }
  const sortKey = (s: unknown) => isObject(s) && isString(s['field']) && optional(s['dir'], (d) => d === 'asc' || d === 'desc');
  const budget = { nodes: MAX_ADDRESS_NODES };
  return (
    optional(v['class'], isString) &&
    optional(v['text'], isString) &&
    (v['include_obsolete'] === undefined || isBool(v['include_obsolete'])) &&
    optional(v['at'], (a) => isString(a) && (a as string).length <= 40) &&
    optional(v['columns'], (c) => Array.isArray(c) && c.every(isString)) &&
    optional(v['sort'], (s) => Array.isArray(s) && s.every(sortKey)) &&
    optional(v['where'], (w) => isCondition(w, 0, budget))
  );
}

/** True when the value has the shape of a condition that the form can show; false past the size limits. */
function isCondition(c: unknown, depth: number, budget: { nodes: number }): boolean {
  if (!isObject(c) || depth > MAX_ADDRESS_DEPTH || --budget.nodes < 0) {
    return false;
  }
  const inner = (x: unknown) => isCondition(x, depth + 1, budget);
  if ('and' in c) {
    return Array.isArray(c['and']) && c['and'].every(inner);
  }
  if ('or' in c) {
    return Array.isArray(c['or']) && c['or'].every(inner);
  }
  if ('not' in c) {
    return inner(c['not']);
  }
  if ('rel' in c) {
    const count = c['count'];
    return (
      isString(c['rel']) &&
      optional(c['direction'], (d) => d === 'in' || d === 'out') &&
      optional(c['where'], inner) &&
      optional(c['link'], inner) &&
      optional(count, (n) => isObject(n) && COUNT_OPS.includes(n['op'] as string) && typeof n['value'] === 'number')
    );
  }
  if ('contact' in c) {
    return isString(c['contact']) && optional(c['party'], isString) && optional(c['members'], isBool);
  }
  return isString(c['field']) && isString(c['op']) && optional(c['subtree'], isBool);
}

// --- Checks of the form before the engine sees it --------------------------------------------------------------------

/** What is missing in each condition of the form, by the key of its node: a field, a value, a relationship, a role. */
export function missing(state: SearchState): Map<number, string> {
  const out = new Map<number, string>();
  const visit = (node: Node): void => {
    switch (node.kind) {
      case 'group':
        node.items.forEach(visit);
        return;
      case 'link':
        if (!node.rel) {
          out.set(node.key, 'Choose how the item is linked.');
        } else if (node.count && !(Number.isInteger(node.count.value) && node.count.value >= 0)) {
          out.set(node.key, 'Enter a whole number of links.');
        }
        node.inner.items.forEach(visit);
        return;
      case 'contact':
        if (!node.role) {
          out.set(node.key, 'Choose a role.');
        }
        return;
      case 'field': {
        const why = fieldMissing(node);
        if (why) {
          out.set(node.key, why);
        }
      }
    }
  };
  visit(state.root);
  return out;
}

function fieldMissing(node: FieldNode): string | null {
  if (!node.field) {
    return 'Choose a field.';
  }
  if (!node.op) {
    return 'Choose a test.';
  }
  if (!needsValue(node.op)) {
    return null;
  }
  const v = node.value;
  if (node.op === 'between') {
    return Array.isArray(v) && v.length === 2 && v.every(filled) ? null : 'Enter both values.';
  }
  if (node.op === 'in') {
    return Array.isArray(v) && v.length > 0 && v.every(filled) ? null : 'Choose or enter at least one value.';
  }
  return filled(v) ? null : 'Enter a value.';
}

function filled(v: unknown): boolean {
  return v !== null && v !== undefined && !(typeof v === 'string' && v.trim() === '') && !(typeof v === 'number' && Number.isNaN(v));
}

/** Where an error of the engine goes on the form. */
export interface PlacedError {
  /** The key of the node it is about, or null for the whole query. */
  key: number | null;
  /** `class`, `text`, `at`, `columns` or `sort` for an error on these keys of the query; else null. */
  top: 'class' | 'text' | 'at' | 'columns' | 'sort' | null;
  message: string;
}

/**
 * Place an error of the engine (`where.and[1].value: the value must be a number`): on the node with the longest place
 * that starts it, or on a top key of the query. The message is given without its place, as a sentence.
 */
export function placeError(error: string, places: Places): PlacedError {
  const match = /^([a-z_]+(?:\.[a-z_]+|\[\d+\])*): (.+)$/s.exec(error);
  if (!match) {
    return { key: null, top: null, message: sentenceCase(error) };
  }
  const [, place, text] = match;
  let best: string | null = null;
  for (const p of places.keys()) {
    const inside = place === p || place.startsWith(`${p}.`) || place.startsWith(`${p}[`);
    if (inside && (best === null || p.length > best.length)) {
      best = p;
    }
  }
  if (best !== null) {
    return { key: places.get(best) ?? null, top: null, message: sentenceCase(text) };
  }
  const head = /^[a-z_]+/.exec(place)?.[0] ?? '';
  const top = head === 'class' || head === 'text' || head === 'at' || head === 'columns' || head === 'sort' ? head : null;
  return { key: null, top, message: sentenceCase(top ? text : error) };
}

function sentenceCase(text: string): string {
  const t = text.trim();
  const s = t.charAt(0).toUpperCase() + t.slice(1);
  return /[.!?]$/.test(s) ? s : `${s}.`;
}

// --- Operators and values --------------------------------------------------------------------------------------------

const OPS: Record<string, string> = {
  eq: 'is',
  ne: 'is not',
  in: 'is one of',
  contains: 'contains',
  starts_with: 'starts with',
  ends_with: 'ends with',
  lt: 'is less than',
  le: 'is at most',
  gt: 'is more than',
  ge: 'is at least',
  between: 'is between',
  is_set: 'is set',
  is_not_set: 'is not set',
  older_than: 'is more than … days ago',
  within_next: 'is within the next … days',
  in_subnet: 'is in the network',
};

const DATE_OPS: Record<string, string> = { lt: 'is before', le: 'is on or before', gt: 'is after', ge: 'is on or after', eq: 'is on' };

/** The errors of the engine on a form, placed: on a condition, on a top key of the query, or on the whole form. */
export interface PlacedErrors {
  nodes: Map<number, string>;
  top: Record<string, string>;
  /** The last error that is about the whole form, or null. */
  form: string | null;
}

/**
 * Place the errors of a check of the engine (`POST /search/check`) on the form `root` was built from (`places` from
 * `toQuery`). An error on a group, or on the conditions of a linked item as a whole, is about the whole form.
 */
export function placeErrors(errors: readonly string[], places: Places, root: GroupNode): PlacedErrors {
  const out: PlacedErrors = { nodes: new Map(), top: {}, form: null };
  const groups = groupKeys(root);
  for (const e of errors) {
    const placed = placeError(e, places);
    if (placed.key !== null && !groups.has(placed.key)) {
      out.nodes.set(placed.key, placed.message);
    } else if (placed.top) {
      out.top[placed.top] = placed.message;
    } else {
      out.form = placed.message;
    }
  }
  return out;
}

/** The keys of the groups of a form, the conditions of linked items included. */
function groupKeys(group: GroupNode, out = new Set<number>()): Set<number> {
  out.add(group.key);
  for (const node of group.items) {
    if (node.kind === 'group') {
      groupKeys(node, out);
    } else if (node.kind === 'link') {
      groupKeys(node.inner, out);
    }
  }
  return out;
}

/** The words of an operator for a kind of field, as the operator picker shows them. */
export function opLabel(op: string, kind: string): string {
  if (kind === 'date' || kind === 'timestamp') {
    return DATE_OPS[op] ?? OPS[op] ?? op;
  }
  return OPS[op] ?? op;
}

/** The operators of a field as the picker offers them: `is_set` gives "is set" and "is not set". */
export function pickerOps(field: FilterField): string[] {
  return field.operators.flatMap((op) => (op === 'is_set' ? ['is_set', 'is_not_set'] : [op]));
}

/** The value a condition starts with when its field or operator changes. */
export function startValue(field: FilterField | undefined, op: string): unknown {
  if (op === 'in') {
    return [];
  }
  if (op === 'between') {
    return [null, null];
  }
  if (field?.kind === 'bool') {
    return true;
  }
  return null;
}

/** `P30D` ↔ 30: the relative date tests take a number of days on the screen. */
export function daysOf(value: unknown): string {
  const m = typeof value === 'string' ? /^P(\d+)D$/.exec(value) : null;
  return m ? m[1] : '';
}

export function daysValue(text: string): string | null {
  const n = Number(text);
  return text.trim() !== '' && Number.isInteger(n) && n >= 0 ? `P${n}D` : null;
}

// --- Linked items ----------------------------------------------------------------------------------------------------

/** A way an item can be linked: a relationship type seen from one end, and the classes at the other end. */
export interface LinkOption {
  rel: string;
  direction: 'in' | 'out' | null;
  /** The words of the relationship from this end: "runs on", "hosts". */
  label: string;
  /** The classes at the other end, as the rules allow them. */
  others: string[];
}

/** The class codes of a class and of every class below it. */
function below(mm: Pick<Metamodel, 'classes'>, code: string): Set<string> {
  const out = new Set([code]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const c of mm.classes) {
      if (c.parent && out.has(c.parent) && !out.has(c.code)) {
        out.add(c.code);
        grew = true;
      }
    }
  }
  return out;
}

/** True when one class is the other or above it. */
function related(mm: Pick<Metamodel, 'classes'>, a: string, b: string): boolean {
  return below(mm, a).has(b) || below(mm, b).has(a);
}

/**
 * The ways an item of one of `classes` can be linked, from the rules of the data model: each relationship type in each
 * direction where a rule allows such an item at this end. A symmetric type is one way, with no direction.
 */
export function linkOptions(mm: Metamodel, classes: string[]): LinkOption[] {
  const out = new Map<string, LinkOption>();
  for (const t of mm.rel_types) {
    for (const r of mm.rel_rules.filter((x) => x.rel_type === t.code)) {
      const sides: ['out' | 'in', string, string][] = [
        ['out', r.source_class, r.target_class],
        ['in', r.target_class, r.source_class],
      ];
      for (const [dir, mine, other] of sides) {
        if (!classes.some((c) => related(mm, c, mine))) {
          continue;
        }
        const direction = t.is_symmetric ? null : dir;
        const id = `${t.code}/${direction ?? ''}`;
        const option = out.get(id) ?? {
          rel: t.code,
          direction,
          label: direction === 'in' ? t.reverse_label : t.forward_label,
          others: [],
        };
        if (!option.others.includes(other)) {
          option.others.push(other);
        }
        out.set(id, option);
      }
    }
  }
  return [...out.values()].sort((a, b) => a.label.localeCompare(b.label) || a.rel.localeCompare(b.rel));
}

/** The nearest class above (or equal to) every class of the list: its fields serve the conditions on linked items. */
export function commonClass(mm: Pick<Metamodel, 'classes'>, classes: string[]): string {
  const parent = new Map(mm.classes.map((c) => [c.code, c.parent]));
  const chain = (code: string): string[] => {
    const up: string[] = [];
    for (let c: string | null | undefined = code; c; c = parent.get(c)) {
      up.push(c);
    }
    return up;
  };
  const root = mm.classes.find((c) => c.parent === null)?.code ?? 'ci';
  if (classes.length === 0) {
    return root;
  }
  const first = chain(classes[0]);
  return first.find((c) => classes.every((x) => chain(x).includes(c))) ?? root;
}

/**
 * The value of `party` in a contact test that stands for the signed-in person and their teams (UX plan step U4): one
 * saved search ("My items") gives each person their own items. Not with `members`.
 */
export const ME = 'me';
/** How a sentence and the condition builder name `me`. */
export const ME_WORDS = 'you or one of your teams';

// --- The sentence that reads the query back --------------------------------------------------------------------------

/** What the sentence needs to name things: labels of classes, fields, values, roles, people and teams. */
export interface Names {
  classLabel(code: string): string;
  /** The field of a condition, in the context of its group. */
  field(node: FieldNode): FilterField | undefined;
  link(node: LinkNode): LinkOption | undefined;
  role(code: string): string;
  party(id: string): string;
  organization(id: string): string;
}

/** The query read back in plain words: "Items of the class Server where Lifecycle is Active and …". */
export function sentence(state: SearchState, names: Names): string {
  let out = state.cls ? `Items of the class ${names.classLabel(state.cls)}` : 'All items';
  if (state.text.trim()) {
    out += ` that hold the words “${state.text.trim()}”`;
  }
  const where = groupWords(state.root, names, true);
  if (where) {
    out += `${state.text.trim() ? ',' : ''} where ${where}`;
  }
  if (state.includeObsolete) {
    out += ', retired and disposed items included';
  }
  if (state.at) {
    out += `, as they were on ${asOfWords(state.at)}`;
  }
  return `${out}.`;
}

/** The time of an `at` in words, in local time: "2026-06-01 08:00"; the text itself when it cannot be read. */
export function asOfWords(at: string): string {
  const t = atDate(at);
  if (t === null) {
    return at;
  }
  const two = (n: number) => String(n).padStart(2, '0');
  return `${t.getFullYear()}-${two(t.getMonth() + 1)}-${two(t.getDate())} ${two(t.getHours())}:${two(t.getMinutes())}`;
}

/** The conditions of a group in plain words, without the class: "Lifecycle is Active and someone has the role Owner". */
export function conditionWords(group: GroupNode, names: Names): string {
  return groupWords(group, names, true);
}

function groupWords(group: GroupNode, names: Names, top: boolean): string {
  const parts = group.items.filter((n) => !isEmpty(n)).map((n) => nodeWords(n, names));
  if (parts.length === 0) {
    return '';
  }
  if (group.match === 'none') {
    return parts.length === 1 ? `not (${parts[0]})` : `none of these is true: (${parts.join('; ')})`;
  }
  const joined = parts.join(group.match === 'all' ? ' and ' : ' or ');
  return top || parts.length === 1 ? joined : `(${joined})`;
}

function nodeWords(node: Node, names: Names): string {
  switch (node.kind) {
    case 'group':
      return groupWords(node, names, false);
    case 'contact': {
      const role = node.role ? names.role(node.role) : '(a role)';
      if (!node.party) {
        return `someone has the role ${role}`;
      }
      const who = names.party(node.party);
      return node.members ? `${who} or one of its members has the role ${role}` : `${who} has the role ${role}`;
    }
    case 'link': {
      const option = names.link(node);
      const verb = option?.label ?? (node.rel ? node.rel.replace(/_/g, ' ') : 'is linked to');
      const inner = groupWords(node.inner, names, true);
      return `the item ${verb} ${countWords(node.count)}${inner ? ` (where ${inner})` : ''}`;
    }
    case 'field':
      return fieldWords(node, names);
  }
}

function countWords(count: LinkCount | null): string {
  if (!count) {
    return 'at least one item';
  }
  const n = count.value;
  const items = n === 1 ? 'item' : 'items';
  switch (count.op) {
    case 'eq':
      return n === 0 ? 'no item' : `exactly ${n} ${items}`;
    case 'ne':
      return `a number of items other than ${n}`;
    case 'lt':
      return `fewer than ${n} ${items}`;
    case 'le':
      return `at most ${n} ${items}`;
    case 'gt':
      return `more than ${n} ${items}`;
    case 'ge':
      return `at least ${n} ${items}`;
  }
}

function fieldWords(node: FieldNode, names: Names): string {
  const field = names.field(node);
  const label = field?.label ?? (node.field || '(a field)');
  if (!node.op) {
    return label;
  }
  const kind = field?.kind ?? '';
  const value = (v: unknown) => valueWords(v, field, names);
  switch (node.op) {
    case 'is_set':
    case 'is_not_set':
      return `${label} ${OPS[node.op]}`;
    case 'older_than':
      return `${label} is more than ${daysOf(node.value) || '…'} days ago`;
    case 'within_next':
      return `${label} is within the next ${daysOf(node.value) || '…'} days`;
    case 'between': {
      const [a, b] = Array.isArray(node.value) ? node.value : [null, null];
      return `${label} is between ${value(a)} and ${value(b)}`;
    }
    case 'in': {
      const list = Array.isArray(node.value) ? node.value.map(value) : [];
      return `${label} is one of ${list.length ? list.join(', ') : '…'}`;
    }
    default: {
      const sub = node.field === 'organization' && node.subtree ? ' or below it' : '';
      const quoted = kind === 'text' || kind === 'identifier' ? `“${String(node.value ?? '…')}”` : value(node.value);
      return `${label} ${opLabel(node.op, kind)} ${quoted}${sub}`;
    }
  }
}

function valueWords(v: unknown, field: FilterField | undefined, names: Names): string {
  if (v === null || v === undefined || v === '') {
    return '…';
  }
  const choice = field?.values?.find((c) => c.code === v);
  if (choice) {
    return choice.label;
  }
  if (field?.kind === 'class' && typeof v === 'string') {
    return names.classLabel(v);
  }
  if (field?.kind === 'org' && typeof v === 'string') {
    return names.organization(v);
  }
  if (typeof v === 'boolean') {
    return v ? 'Yes' : 'No';
  }
  return String(v);
}

/** The sort after a click on the header of a column: the same column turns around; another one sorts up. */
export function nextSort(current: SortKey[] | null, column: string): SortKey[] {
  const first = (current ?? DEFAULT_SORT)[0];
  if (first?.field === column) {
    return [{ field: column, dir: (first.dir ?? 'asc') === 'asc' ? 'desc' : 'asc' }];
  }
  return [{ field: column, dir: 'asc' }];
}
