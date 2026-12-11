// Licences of SBOM components (step 10, ADR 0048), in words. Shared by the Software page and the Software section of
// the item page; both load on first use, and this small file goes with whichever comes first.

/** "Apache-2.0, MIT", or "" when the SBOMs say nothing. */
export function licencesText(licences: readonly string[] | null | undefined): string {
  return licences?.length ? licences.join(', ') : '';
}

/** Does one row of a table name a licence? The column "Licences" is shown only then. */
export function anyLicence(rows: readonly { licences?: readonly string[] | null }[]): boolean {
  return rows.some((r) => (r.licences?.length ?? 0) > 0);
}
