import { Injectable } from '@angular/core';
import {
  AttributeIn,
  LifecycleTransition,
  LifecycleTransitions,
  AttributePatch,
  ClassIn,
  ClassPatch,
  MetaAttribute,
  MetaClass,
  MetaRelRule,
  MetaRelType,
  Metamodel,
  MetamodelChange,
  RelAttributeIn,
  RelAttributePatch,
  RelRuleIn,
  RelRulePatch,
  RelTypeIn,
  RelTypePatch,
} from './api';
import { createAttribute } from './api/sdk/createAttribute.gen';
import { createClass } from './api/sdk/createClass.gen';
import { createRelAttribute } from './api/sdk/createRelAttribute.gen';
import { createRelRule } from './api/sdk/createRelRule.gen';
import { createRelType } from './api/sdk/createRelType.gen';
import { deleteClass } from './api/sdk/deleteClass.gen';
import { deleteRelRule } from './api/sdk/deleteRelRule.gen';
import { getMetamodel } from './api/sdk/getMetamodel.gen';
import { listLifecycleTransitions } from './api/sdk/listLifecycleTransitions.gen';
import { metamodelHistory } from './api/sdk/metamodelHistory.gen';
import { setLifecycleTransitions } from './api/sdk/setLifecycleTransitions.gen';
import { updateAttribute } from './api/sdk/updateAttribute.gen';
import { updateClass } from './api/sdk/updateClass.gen';
import { updateRelAttribute } from './api/sdk/updateRelAttribute.gen';
import { updateRelRule } from './api/sdk/updateRelRule.gen';
import { updateRelType } from './api/sdk/updateRelType.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the data model page only, apart from ApiService so that their code stays in the chunk of that page,
 * loaded on first use. Writes still go through `unwrap` and `changeHeaders` of api.service.ts.
 */
@Injectable({ providedIn: 'root' })
export class MetamodelApi {
  /** The whole data model: classes with their own attributes, relationship types and rules, and its version. */
  metamodel(): Promise<Metamodel> {
    return unwrap(() => getMetamodel());
  }

  /** The classes with lifecycle rules of their own, parents first (ADR 0027). */
  lifecycleTransitions(): Promise<LifecycleTransitions[]> {
    return unwrap(() => listLifecycleTransitions());
  }

  /** Set the allowed changes of lifecycle of a class (administrators only); an empty list removes its rules. */
  setLifecycleTransitions(classCode: string, transitions: LifecycleTransition[], change: Change): Promise<LifecycleTransitions> {
    return unwrap(() => setLifecycleTransitions({ path: { code: classCode }, body: { transitions }, headers: changeHeaders(change) }));
  }

  /** The latest changes of the data model, newest first. */
  metamodelHistory(limit = 20): Promise<MetamodelChange[]> {
    return unwrap(() => metamodelHistory({ query: { limit } }));
  }

  /** Add a class (administrators only). */
  createClass(body: ClassIn, change: Change): Promise<MetaClass> {
    return unwrap(() => createClass({ body, headers: changeHeaders(change) }));
  }

  /** Change a class (administrators only); only the fields given change. */
  updateClass(code: string, body: ClassPatch, change: Change): Promise<MetaClass> {
    return unwrap(() => updateClass({ path: { code }, body, headers: changeHeaders(change) }));
  }

  /** Delete a class that was never used (administrators only). */
  deleteClass(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteClass({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Add an attribute to a class (administrators only). */
  createAttribute(classCode: string, body: AttributeIn, change: Change): Promise<MetaAttribute> {
    return unwrap(() => createAttribute({ path: { code: classCode }, body, headers: changeHeaders(change) }));
  }

  /** Change an attribute defined on a class (administrators only); only the fields given change. */
  updateAttribute(classCode: string, code: string, body: AttributePatch, change: Change): Promise<MetaAttribute> {
    const path = { code: classCode, attribute: code };
    return unwrap(() => updateAttribute({ path, body, headers: changeHeaders(change) }));
  }

  /** Add a relationship type (administrators only). */
  createRelType(body: RelTypeIn, change: Change): Promise<MetaRelType> {
    return unwrap(() => createRelType({ body, headers: changeHeaders(change) }));
  }

  /** Change a relationship type (administrators only). */
  updateRelType(code: string, body: RelTypePatch, change: Change): Promise<MetaRelType> {
    return unwrap(() => updateRelType({ path: { rel_type: code }, body, headers: changeHeaders(change) }));
  }

  /** Add an attribute to the relationships of a type (administrators only, ADR 0025). */
  createRelAttribute(relType: string, body: RelAttributeIn, change: Change): Promise<MetaAttribute> {
    return unwrap(() => createRelAttribute({ path: { rel_type: relType }, body, headers: changeHeaders(change) }));
  }

  /** Change an attribute of a relationship type (administrators only); only the fields given change. */
  updateRelAttribute(relType: string, code: string, body: RelAttributePatch, change: Change): Promise<MetaAttribute> {
    const path = { rel_type: relType, attribute: code };
    return unwrap(() => updateRelAttribute({ path, body, headers: changeHeaders(change) }));
  }

  /** Allow a relationship type between two classes (administrators only). */
  createRelRule(body: RelRuleIn, change: Change): Promise<MetaRelRule> {
    return unwrap(() => createRelRule({ body, headers: changeHeaders(change) }));
  }

  /** Change the maximum or the direction of impact of a rule (administrators only). */
  updateRelRule(rule: MetaRelRule, body: RelRulePatch, change: Change): Promise<MetaRelRule> {
    const path = { rel_type: rule.rel_type, source_class: rule.source_class, target_class: rule.target_class };
    return unwrap(() => updateRelRule({ path, body, headers: changeHeaders(change) }));
  }

  /** Delete a rule that no relationship needs (administrators only). */
  deleteRelRule(rule: MetaRelRule, change: Change): Promise<void> {
    const path = { rel_type: rule.rel_type, source_class: rule.source_class, target_class: rule.target_class };
    return unwrap(() => deleteRelRule({ path, headers: changeHeaders(change) })).then(() => undefined);
  }
}
