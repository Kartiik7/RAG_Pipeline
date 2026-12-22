# Functional Requirements — Citations and Sources

**Document ID:** FR-CITE-001  
**Version:** 0.1  
**Status:** Draft — Under Development  
**Parent:** `../system-requirements.md`

## 1. Purpose and scope

This document specifies how generated answers refer to evidence in uploaded documents. Citations must be traceable to retrieved chunks and the original document's page provenance.

A syntactically valid citation is not proof that the cited passage supports the claim. Citation validity and answer faithfulness are evaluated separately.

## 2. Functional requirements

### CITE-001 — Preserve source provenance
**Priority:** Must

The system shall preserve document and page provenance through parsing, chunking, indexing, retrieval, and answer generation.

**Acceptance criteria**
- Each indexed chunk is associated with a document identifier and tenant identifier.
- Page provenance is retained where available from parsing.
- Chunk provenance remains available after retrieval and reranking.
- Provenance cannot be reassigned by model-generated text.

### CITE-002 — Associate citations with retrieved evidence
**Priority:** Must

The system shall associate citation references with evidence chunks supplied to the answer-generation stage.

**Acceptance criteria**
- The generation layer receives stable source identifiers for context items.
- Citation identifiers map to retrieved source records.
- A model cannot create a valid source by inventing an arbitrary identifier.
- The mapping is tenant- and query-scoped.

### CITE-003 — Validate citation markers
**Priority:** Must

The system shall validate citation markers in a generated answer against the source identifiers supplied for that answer.

**Acceptance criteria**
- Unknown or malformed citation identifiers are detected.
- Valid markers resolve to the correct document and page/source metadata.
- Invalid markers are removed, flagged, or handled through a defined safe correction policy.
- Citation validation occurs before citations are presented as verified to the user.

### CITE-004 — Display source information
**Priority:** Must

The system shall display source information for citations included in an answer.

**Acceptance criteria**
- A user can identify the source document for each citation.
- Page information is displayed when available.
- Source labels are derived from trusted document metadata, not invented model output.
- The UI distinguishes a source reference from a claim that the source fully supports the answer.

### CITE-005 — Open or inspect cited source
**Priority:** Should

The system should allow users to inspect the source associated with a citation.

**Acceptance criteria**
- Source inspection is restricted to the current tenant.
- The source opens at the cited page or relevant location when supported.
- If precise page navigation is unavailable, the UI still identifies the source document and page metadata.
- Deleted or inaccessible documents do not remain accessible through stale citation links.

### CITE-006 — Handle missing provenance
**Priority:** Must

The system shall handle chunks with missing or incomplete source provenance.

**Acceptance criteria**
- Missing page data is represented honestly rather than fabricated.
- A citation is not displayed with an invented page number.
- The system may display document-level provenance when page-level provenance is unavailable.
- Ingestion quality metrics record provenance gaps.

### CITE-007 — Separate citation validity from faithfulness
**Priority:** Must

The system shall treat citation-format validity and semantic support as separate quality dimensions.

**Acceptance criteria**
- Citation validation checks that references resolve to supplied sources.
- Evaluation separately assesses whether cited passages support associated claims.
- A valid citation marker is not automatically classified as a faithful answer.
- Evaluation reports distinguish citation correctness from answer faithfulness.

## 3. Streaming compatibility

If answer streaming is enabled, the platform must define how unvalidated citation markers are displayed. A marker must not be presented as a verified, clickable citation before validation completes. The UI may defer citation rendering until final validation.

## 4. Open decisions

- Citation syntax and source-ID format
- Page and section metadata available from Docling
- Behaviour for invalid markers
- Whether source preview is embedded or opens a separate viewer
- Claim-level versus answer-level citation association
