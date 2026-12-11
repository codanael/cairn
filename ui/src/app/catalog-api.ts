import { Injectable } from '@angular/core';
import {
  EndOfSupportReport,
  LookupList,
  LookupListIn,
  LookupListPatch,
  LookupValueIn,
  LookupValueOut,
  LookupValuePatch,
  Manufacturer,
  ManufacturerIn,
  ManufacturerPatch,
  ModelRule,
  ModelRuleIn,
  ProductModel,
  ProductModelIn,
  ProductModelPatch,
} from './api';
import { createLookupList } from './api/sdk/createLookupList.gen';
import { createLookupValue } from './api/sdk/createLookupValue.gen';
import { createManufacturer } from './api/sdk/createManufacturer.gen';
import { createModelRule } from './api/sdk/createModelRule.gen';
import { createProductModel } from './api/sdk/createProductModel.gen';
import { deleteLookupList } from './api/sdk/deleteLookupList.gen';
import { deleteManufacturer } from './api/sdk/deleteManufacturer.gen';
import { deleteModelRule } from './api/sdk/deleteModelRule.gen';
import { deleteProductModel } from './api/sdk/deleteProductModel.gen';
import { endOfSupport } from './api/sdk/endOfSupport.gen';
import { listManufacturers } from './api/sdk/listManufacturers.gen';
import { listModelRules } from './api/sdk/listModelRules.gen';
import { updateLookupList } from './api/sdk/updateLookupList.gen';
import { updateLookupValue } from './api/sdk/updateLookupValue.gen';
import { updateManufacturer } from './api/sdk/updateManufacturer.gen';
import { updateProductModel } from './api/sdk/updateProductModel.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/**
 * The calls of the catalog pages only (lists, manufacturers, product models, their rules, the end-of-support report),
 * apart from ApiService so that their code stays in the chunk of those pages, loaded on first use. The list of lists,
 * the product models and the kinds a class takes, which other pages use, stay in ApiService. Writes still go through
 * `unwrap` and `changeHeaders` of api.service.ts.
 */
@Injectable({ providedIn: 'root' })
export class CatalogApi {
  /** Add a list (administrators only). */
  createLookupList(body: LookupListIn, change: Change): Promise<LookupList> {
    return unwrap(() => createLookupList({ body, headers: changeHeaders(change) }));
  }

  /** Change the label or the description of a list (administrators only). */
  updateLookupList(code: string, body: LookupListPatch, change: Change): Promise<LookupList> {
    return unwrap(() => updateLookupList({ path: { code }, body, headers: changeHeaders(change) }));
  }

  /** Delete a list no attribute uses (administrators only). */
  deleteLookupList(code: string, change: Change): Promise<void> {
    return unwrap(() => deleteLookupList({ path: { code }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Add a value to a list (administrators only). */
  createLookupValue(list: string, body: LookupValueIn, change: Change): Promise<LookupValueOut> {
    return unwrap(() => createLookupValue({ path: { code: list }, body, headers: changeHeaders(change) }));
  }

  /** Change the label, the order or the active flag of a value (administrators only). */
  updateLookupValue(list: string, value: string, body: LookupValuePatch, change: Change): Promise<LookupValueOut> {
    return unwrap(() => updateLookupValue({ path: { code: list, value }, body, headers: changeHeaders(change) }));
  }

  /** Every manufacturer, by name. */
  manufacturers(): Promise<Manufacturer[]> {
    return unwrap(() => listManufacturers());
  }

  createManufacturer(body: ManufacturerIn, change: Change): Promise<Manufacturer> {
    return unwrap(() => createManufacturer({ body, headers: changeHeaders(change) }));
  }

  updateManufacturer(id: string, body: ManufacturerPatch, change: Change): Promise<Manufacturer> {
    return unwrap(() => updateManufacturer({ path: { manufacturer_id: id }, body, headers: changeHeaders(change) }));
  }

  deleteManufacturer(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteManufacturer({ path: { manufacturer_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  createProductModel(body: ProductModelIn, change: Change): Promise<ProductModel> {
    return unwrap(() => createProductModel({ body, headers: changeHeaders(change) }));
  }

  /** Change a product model; only the fields given change. `row_version` in the body: 409 if it changed since. */
  updateProductModel(id: string, body: ProductModelPatch, change: Change): Promise<ProductModel> {
    return unwrap(() => updateProductModel({ path: { model_id: id }, body, headers: changeHeaders(change) }));
  }

  deleteProductModel(id: string, change: Change): Promise<void> {
    return unwrap(() => deleteProductModel({ path: { model_id: id }, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** Which kinds of model the items of each class may point to. */
  modelRules(): Promise<ModelRule[]> {
    return unwrap(() => listModelRules());
  }

  createModelRule(body: ModelRuleIn, change: Change): Promise<ModelRule> {
    return unwrap(() => createModelRule({ body, headers: changeHeaders(change) }));
  }

  deleteModelRule(rule: ModelRule, change: Change): Promise<void> {
    const path = { class_code: rule.class, field: rule.field, kind: rule.kind };
    return unwrap(() => deleteModelRule({ path, headers: changeHeaders(change) })).then(() => undefined);
  }

  /** The items whose end of support has passed or comes within `withinDays` days, earliest first. */
  endOfSupport(withinDays = 180, limit = 200, offset = 0): Promise<EndOfSupportReport> {
    return unwrap(() => endOfSupport({ query: { within_days: withinDays, limit, offset } }));
  }
}
