import { Injectable, computed, inject, signal } from '@angular/core';
import { CiClass, ContactRole, FilterField, Metamodel } from './api';
import { ApiService } from './api.service';
import { classOptions, words } from './format';
import { OrganizationChoice, organizationChoices } from './party';
import { PartyApi } from './party-api';
import { SearchApi } from './search-api';
import { GroupNode, LinkNode, LinkOption, ME, ME_WORDS, MAX_LINK_DEPTH, Names, commonClass, linkOptions } from './search-query';

// What the conditions of a filter need to show themselves: the classes, the data model, the fields of each class, the
// roles, the organizations and the names of the people and teams they name. Shared by the search screen and the editor
// of a data quality rule (they both use the condition builder of `condition-builder.ts`). Each page that uses it gives
// its own instance (`providers: [FilterData]`), so the data is read once per page.

/** Groups inside groups: the engine takes 5 levels, the top group and the links count too. */
export const MAX_INNER_GROUPS = 3;

/** What a group of conditions knows: the class of its fields, the classes of its items and how they can be linked. */
export interface GroupContext {
  fieldClass: string;
  options: LinkOption[];
  links: number;
  groups: number;
}

export interface Choice {
  code: string;
  label: string;
}

@Injectable()
export class FilterData {
  private readonly api = inject(ApiService);
  private readonly party = inject(PartyApi);
  private readonly searchApi = inject(SearchApi);

  readonly classes = signal<CiClass[]>([]);
  readonly metamodel = signal<Metamodel | null>(null);
  private readonly fieldLists = signal<Record<string, FilterField[]>>({});
  private readonly asked = new Set<string>();
  readonly roles = signal<ContactRole[]>([]);
  readonly orgs = signal<OrganizationChoice[]>([]);
  private readonly parties = signal<Record<string, string>>({});
  private readonly partiesAsked = new Set<string>();

  readonly classChoices = computed(() => classOptions(this.classes()));
  readonly rootClass = computed(() => this.classes().find((c) => c.parent === null)?.code ?? 'ci');

  constructor() {
    this.api.classes().then(
      (list) => this.classes.set(list),
      () => undefined,
    );
    this.searchApi.metamodel().then(
      (mm) => this.metamodel.set(mm),
      () => undefined,
    );
    this.api.contactRoles().then(
      (list) => this.roles.set(list.filter((r) => r.active)),
      () => undefined,
    );
    void organizationChoices(this.api).then((list) => this.orgs.set(list));
  }

  /** The context of every group of a filter, by the key of the group. `cls` is the class of the filter (or none). */
  contexts(root: GroupNode, cls: string): Map<number, GroupContext> {
    const mm = this.metamodel();
    const top = this.rootClass();
    const out = new Map<number, GroupContext>();
    const options = (classes: string[]) => (mm ? linkOptions(mm, classes) : []);
    const walk = (group: GroupNode, ctx: GroupContext): void => {
      out.set(group.key, ctx);
      for (const node of group.items) {
        if (node.kind === 'group') {
          walk(node, { ...ctx, groups: ctx.groups + 1 });
        } else if (node.kind === 'link') {
          const option = this.optionOf(ctx, node);
          const others = option?.others ?? [top];
          const fieldClass = mm ? commonClass(mm, others) : top;
          walk(node.inner, { fieldClass, options: options(others), links: ctx.links + 1, groups: ctx.groups });
        }
      }
    };
    const start = cls || top;
    walk(root, { fieldClass: start, options: options([start]), links: 0, groups: 0 });
    return out;
  }

  /** The context of a group, or a closed one (no link, no group) when it is not known yet. */
  context(contexts: Map<number, GroupContext>, key: number, cls: string): GroupContext {
    return contexts.get(key) ?? { fieldClass: cls || this.rootClass(), options: [], links: MAX_LINK_DEPTH, groups: MAX_INNER_GROUPS };
  }

  optionOf(ctx: GroupContext, node: LinkNode): LinkOption | undefined {
    const match = (o: LinkOption) => o.rel === node.rel && o.direction === node.direction;
    const mm = this.metamodel();
    return ctx.options.find(match) ?? (mm ? linkOptions(mm, [this.rootClass()]).find(match) : undefined);
  }

  /** The class whose fields each field test uses, by the key of the test. */
  fieldClasses(root: GroupNode, contexts: Map<number, GroupContext>): Map<number, string> {
    const out = new Map<number, string>();
    const walk = (group: GroupNode): void => {
      const ctx = contexts.get(group.key);
      for (const node of group.items) {
        if (node.kind === 'field' && ctx) {
          out.set(node.key, ctx.fieldClass);
        } else if (node.kind === 'group') {
          walk(node);
        } else if (node.kind === 'link') {
          walk(node.inner);
        }
      }
    };
    walk(root);
    return out;
  }

  /** What the sentence of a filter needs to name things. */
  names(root: GroupNode, contexts: Map<number, GroupContext>): Names {
    const fieldClassOf = this.fieldClasses(root, contexts);
    const linkOf = new Map<number, LinkOption | undefined>();
    const walk = (group: GroupNode): void => {
      const ctx = contexts.get(group.key);
      for (const node of group.items) {
        if (node.kind === 'link') {
          linkOf.set(node.key, ctx ? this.optionOf(ctx, node) : undefined);
          walk(node.inner);
        } else if (node.kind === 'group') {
          walk(node);
        }
      }
    };
    walk(root);
    return {
      classLabel: (code) => this.classLabel(code),
      field: (node) => this.fields(fieldClassOf.get(node.key) ?? '').find((f) => f.field === node.field),
      link: (node) => linkOf.get(node.key),
      role: (code) => this.roles().find((r) => r.code === code)?.label ?? words(code),
      party: (id) => this.partyName(id),
      organization: (id) => this.orgs().find((o) => o.id === id)?.label.trim() ?? 'an organization',
    };
  }

  /** The fields of a class, once read (`loadFields`); empty before. */
  fields(classCode: string): FilterField[] {
    return this.fieldLists()[classCode] ?? [];
  }

  /** Read the fields of a class, once. */
  loadFields(classCode: string): void {
    if (!classCode || this.asked.has(classCode)) {
      return;
    }
    this.asked.add(classCode);
    this.searchApi.fields(classCode).then(
      (list) => this.fieldLists.update((all) => ({ ...all, [classCode]: list })),
      () => this.asked.delete(classCode),
    );
  }

  /** Read the fields of every class the groups of a filter use. */
  loadFieldsOf(root: GroupNode, cls: string): void {
    for (const ctx of this.contexts(root, cls).values()) {
      this.loadFields(ctx.fieldClass);
    }
  }

  /** The fields of a class, read now when they are not known yet. */
  async fieldsNow(classCode: string): Promise<FilterField[]> {
    const known = this.fieldLists()[classCode];
    if (known) {
      return known;
    }
    const list = await this.searchApi.fields(classCode);
    this.fieldLists.update((all) => ({ ...all, [classCode]: list }));
    return list;
  }

  /** Read the names of the people and teams a filter names, once each. */
  loadParties(group: GroupNode): void {
    for (const node of group.items) {
      if (node.kind === 'group') {
        this.loadParties(node);
      } else if (node.kind === 'link') {
        this.loadParties(node.inner);
      } else if (node.kind === 'contact' && node.party && node.party !== ME && !this.partiesAsked.has(node.party)) {
        const id = node.party;
        this.partiesAsked.add(id);
        this.party
          .getTeam(id)
          .then(
            (t) => t.name,
            () => this.party.getPerson(id).then((p) => p.name),
          )
          .then(
            (name) => this.parties.update((all) => ({ ...all, [id]: name })),
            () => undefined,
          );
      }
    }
  }

  partyName(id: string): string {
    if (id === ME) {
      return ME_WORDS;
    }
    return this.parties()[id] ?? 'the person or team chosen';
  }

  classLabel(code: string): string {
    return this.classes().find((c) => c.code === code)?.label ?? words(code);
  }

  knownRole(code: string): boolean {
    return this.roles().some((r) => r.code === code);
  }

  /** The choices of a value: the values of a list, the classes, or the organizations. Null for a typed value. */
  choicesOf(field: FilterField | undefined): Choice[] | null {
    if (!field) {
      return null;
    }
    if (field.values) {
      return field.values;
    }
    if (field.kind === 'class') {
      return this.classChoices().map((c) => ({ code: c.code, label: c.label }));
    }
    if (field.kind === 'org') {
      return this.orgs().map((o) => ({ code: o.id, label: o.label }));
    }
    return null;
  }
}

/**
 * After a change of the class of a filter: the conditions on a field the class does not have start again, and the
 * links it cannot have lose their type (when `links` is known). The conditions on linked items keep their own fields.
 */
export function clearUnknown(root: GroupNode, fields: readonly FilterField[], links: readonly LinkOption[] | null): void {
  const known = new Set(fields.map((f) => f.field));
  const clear = (group: GroupNode): void => {
    for (const node of group.items) {
      if (node.kind === 'field' && node.field && !known.has(node.field)) {
        node.field = '';
        node.op = '';
        node.value = null;
        node.subtree = false;
      } else if (node.kind === 'group') {
        clear(node);
      } else if (node.kind === 'link' && node.rel && links && !links.some((o) => o.rel === node.rel && o.direction === node.direction)) {
        node.rel = '';
        node.direction = null;
      }
    }
  };
  clear(root);
}
