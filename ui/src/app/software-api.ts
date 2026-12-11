import { Injectable } from '@angular/core';
import { CiSoftware, InstallPage, LicencePage, PackagePage, PackageVersions, UploadedList } from './api';
import { ciSoftware } from './api/sdk/ciSoftware.gen';
import { listSoftware } from './api/sdk/listSoftware.gen';
import { softwareInstalls } from './api/sdk/softwareInstalls.gen';
import { softwareLicences } from './api/sdk/softwareLicences.gen';
import { softwareVersions } from './api/sdk/softwareVersions.gen';
import { uploadSbom } from './api/sdk/uploadSbom.gen';
import { Change, changeHeaders, unwrap } from './api.service';

/** A search of the packages of the estate. */
export interface PackageQuery {
  q?: string;
  ecosystem?: string;
  /** Only the packages with a component of this licence (step 10, ADR 0048). */
  licence?: string;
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

  /** The licences the SBOMs on the items the user may read name, most packages first. */
  licences(): Promise<LicencePage> {
    return unwrap(() => softwareLicences());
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
