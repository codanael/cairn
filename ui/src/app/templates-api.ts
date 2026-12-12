import { Injectable } from '@angular/core';
import { Template, TemplateIn, TemplateList, TemplatePatch, TemplateValues } from './api';
import { createTemplate } from './api/sdk/createTemplate.gen';
import { deleteTemplate } from './api/sdk/deleteTemplate.gen';
import { getTemplate } from './api/sdk/getTemplate.gen';
import { listTemplates } from './api/sdk/listTemplates.gen';
import { updateTemplate } from './api/sdk/updateTemplate.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of templates of items (roadmap 6.7, ADR 0063), apart from ApiService so that their code stays in the
 * chunks of the pages that use them, loaded on first use: the page "Templates" and the form of a new item.
 */
@Injectable({ providedIn: 'root' })
export class TemplatesApi {
  /** The templates the user may use; with `cls`, only those of that class. */
  list(cls?: string): Promise<TemplateList> {
    return unwrap(() => listTemplates({ query: { class: cls || undefined, limit: 500 } }));
  }

  get(code: string): Promise<Template> {
    return unwrap(() => getTemplate({ path: { code } }));
  }

  create(body: TemplateIn, change: Change): Promise<Template> {
    return unwrap(() => createTemplate({ body, headers: changeHeaders(change) }));
  }

  update(code: string, body: TemplatePatch, change: Change): Promise<Template> {
    return unwrap(() => updateTemplate({ path: { code }, body, headers: changeHeaders(change) }));
  }

  remove(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteTemplate({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }
}

/** The values of a template that are set: the answer gives null for the others. */
export function setValues(values: TemplateValues): TemplateValues {
  const out: TemplateValues = {};
  if (values.lifecycle) {
    out.lifecycle = values.lifecycle;
  }
  if (values.criticality) {
    out.criticality = values.criticality;
  }
  if (values.product_model_id) {
    out.product_model_id = values.product_model_id;
  }
  if (values.os_model_id) {
    out.os_model_id = values.os_model_id;
  }
  const attrs = Object.entries(values.attrs ?? {}).filter(([, v]) => v !== null && v !== undefined);
  if (attrs.length > 0) {
    out.attrs = Object.fromEntries(attrs);
  }
  return out;
}

/** Who a template is for, in words. */
export function templateFor(t: Pick<Template, 'organization'>): string {
  return t.organization ? (t.organization.name ?? 'An organization') : 'Every organization';
}
