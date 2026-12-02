# Product owners declare their application

Intent #9 (depends on #8). A product owner declares an application, its environments, the servers it runs on
and the software components it embeds, so a later intent can match vulnerabilities to it.

## What changes

- `POST /applications`: creates the application, its business service and one instance per environment.
- `POST /application-instances/{id}/servers`: `runs on` links to existing servers; unknown ones give 422.
- `POST /application-instances/{id}/sbom`: a CycloneDX 1.5 or 1.6 JSON SBOM becomes software CIs (one per purl)
  linked to the instance; re-uploading changes nothing; dropped components have their link ended.
- `GET /applications/{id}`: environments, instances, servers and components.
- Migration 0006: attributes `owner`, `business_criticality` (1 to 4, guarded by a trigger) and `purl`, and the SQL
  functions behind the endpoints.

## Defaults taken

- CycloneDX 1.5 and 1.6 are accepted (the intent's recommendation).
- The owner is free text until sign-in exists (#12).
- Components without a purl are not recorded; the response counts them.

## Out of scope

Vulnerability matching, UI, authentication and per-owner permissions (#12).
