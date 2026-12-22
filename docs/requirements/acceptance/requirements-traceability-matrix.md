# Requirements Traceability Matrix

**Document ID:** RTM-001  
**Version:** 0.1  
**Status:** Draft — Under Development

This matrix links requirement domains to implementation areas and verification evidence. Detailed one-to-one test-case mapping should be added during technical design and test planning.

| Requirement domain | Requirement ID range | Primary components | Verification evidence |
|---|---|---|---|
| Authentication and user management | FR-AUTH-001 onward | Auth API, identity store, session service | Registration/login/OAuth tests, session tests |
| Guest workspaces | GUEST-001–008 | Guest session service, tenant service | Guest lifecycle and isolation tests |
| Document management | DOC-001–008 | Document API, metadata repository, object storage | Upload/list/select/delete integration tests |
| Document ingestion | ING-001–010 | Ingestion API, PostgreSQL job queue, workers, Docling, embeddings, Qdrant | Pipeline, retry, recovery, idempotency tests |
| Retrieval and search | RETR-001–009 | Query API, embedding service, Qdrant, RRF, reranker | Retrieval benchmark and tenant-filter tests |
| Answer generation | ANSWER-001–007 | LLM provider adapters, context builder, generation service | Provider contract and answer-quality tests |
| Citations and sources | CITE-001–007 | Provenance store, citation validator, source API/UI | Citation resolution and source-support tests |
| Administration | ADMIN-001–006 | Admin authorization, operational tooling, audit log | RBAC and audit tests |
| Usage and limits | LIMIT-001–006 | Quota/usage service, upload/query APIs | Boundary and concurrency tests |
| Performance and scalability | PERF-001–005 | API, workers, retrieval, generation, infrastructure | Load tests and stage latency metrics |
| Reliability and availability | REL-001–007 | Job queue, persistence, storage, recovery tooling | Failure injection, restore, retry tests |
| Security and privacy | SEC-001–011 | All services and infrastructure | Threat-model review, security tests |
| Usability and accessibility | UX-001–006 | React frontend | Workflow tests, keyboard/accessibility review |
| Maintainability and observability | MAINT-001–008 | Backend, frontend, CI/CD, monitoring | Automated tests, deployment checks, telemetry review |
| Retrieval evaluation | EVAL-RETR-001–006 | Evaluation harness, dataset, retrieval pipeline | Versioned benchmark reports |
| Answer evaluation | EVAL-ANS-001–007 | Evaluation harness, generation/citation pipeline | Versioned quality reports |

## Traceability rules

1. Every approved requirement must map to one or more implementation components.
2. Every Must requirement must map to at least one verification method.
3. Security and tenant-isolation requirements require explicit negative tests.
4. A requirement change must trigger review of dependent requirements, tests, and architecture decisions.
5. TBD requirements must not be marked complete until their values or behaviours are approved.
6. Test identifiers should be added when the test suite is created; do not invent test IDs before that work exists.

## Known dependencies

- Authentication and tenant identity underpin guest, document, retrieval, administration, and quota requirements.
- Document ingestion depends on document management, object storage, PostgreSQL job state, and Qdrant.
- Retrieval depends on verified ingestion artifacts and tenant/document filtering.
- Answer generation depends on retrieval context and citation provenance.
- Deletion spans PostgreSQL, Qdrant, object storage, and background processing.
- Evaluation depends on versioned datasets and recorded model/index configuration.
