import { Injectable } from '@angular/core';
import {
  CiSoftware,
  InstallPage,
  PackagePage,
  PackageVersions,
  UploadedList,
  ciSoftware,
  listSoftware,
  softwareInstalls,
  softwareVersions,
  uploadSbom,
} from './api';
import { Change, changeHeaders, unwrap } from './api.service';

/** A search of the packages of the estate. */
export interface PackageQuery {
  q?: string;
  ecosystem?: string;
  limit?: number;
  offset?: number;
}

/**
 * The calls of the software pages (ADR 0038): the software of an item, the SBOM upload, and the packages of the
 * estate, their versions and where they are. Only the item section and the Software page use it, so it is not in the
 * first download.
 */
@Injectable({ providedIn: 'root' })
export class SoftwareApi {
  /** The software lists that reach an item, and a page of their components. */
  ciSoftware(ciId: string, q = '', limit = 100, offset = 0): Promise<CiSoftware> {
    return unwrap(() => ciSoftware({ path: { ci_id: ciId }, query: { limit, offset, ...(q.trim() ? { q: q.trim() } : {}) } }));
  }

  /** Upload a CycloneDX SBOM (the parsed JSON) on an item: it replaces the list an earlier upload gave it. */
  uploadSbom(ciId: string, doc: Record<string, unknown>, change: Change): Promise<UploadedList> {
    return unwrap(() => uploadSbom({ path: { ci_id: ciId }, body: doc, headers: changeHeaders(change) }));
  }

  /** The packages on the items the user may read. */
  packages(query: PackageQuery): Promise<PackagePage> {
    return unwrap(() => listSoftware({ query }));
  }

  /** The versions of a package on the items the user may read. */
  versions(purl: string): Promise<PackageVersions> {
    return unwrap(() => softwareVersions({ query: { purl } }));
  }

  /** The items that have a package; with `below`, only the versions lower than it (and those to check). */
  installs(purl: string, below = '', limit = 100, offset = 0): Promise<InstallPage> {
    return unwrap(() => softwareInstalls({ query: { purl, limit, offset, ...(below.trim() ? { below: below.trim() } : {}) } }));
  }
}
