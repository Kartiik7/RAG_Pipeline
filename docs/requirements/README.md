# RAG Document Intelligence Platform - SRS Document Pack

| Attribute | Details |
|---|---|
| Version | 0.1 |
| Status | Draft - Under Development |
| Last updated | 2026-12-22 |

## Purpose

This index describes the requirements documents currently assembled under `docs/requirements`. These documents are coordinated drafts and are not approved specifications.

## Document structure

### Parent and product scope

- `system-requirements.md` - parent SRS and system-level baseline. A repository copy was not present when this pack was consolidated.
- `product-scope-and-user-roles.md` - product boundary, user roles, and workspace ownership.

### Functional requirements

- `functional-requirements/authentication-and-user-management.md`
- `functional-requirements/guest-workspaces.md`
- `functional-requirements/document-management.md`
- `functional-requirements/document-ingestion.md`
- `functional-requirements/retrieval-and-search.md`
- `functional-requirements/answer-generation.md`
- `functional-requirements/citations-and-sources.md`
- `functional-requirements/administration.md`
- `functional-requirements/usage-and-limits.md`

### Non-functional requirements

- `non-functional-requirements/performance-and-scalability.md`
- `non-functional-requirements/reliability-and-availability.md`
- `non-functional-requirements/security-and-privacy.md`
- `non-functional-requirements/usability-and-accessibility.md`
- `non-functional-requirements/maintainability-and-observability.md`

### Evaluation and acceptance

- `evaluation/retrieval-evaluation.md`
- `evaluation/answer-quality-evaluation.md`
- `acceptance/acceptance-criteria.md`
- `acceptance/requirements-traceability-matrix.md`

## Status and change control

1. Requirements remain Draft until explicitly approved.
2. `TBD` values must not be replaced with arbitrary implementation defaults.
3. Keep requirement identifiers stable and unique across the pack.
4. Update the parent SRS and traceability matrix when an approved scope or requirement changes.
5. Review the documents against approved architecture decisions before implementation.
6. Email/password authentication remains a proposed scope addition pending resolution of the conflict recorded in `functional-requirements/authentication-and-user-management.md`.
