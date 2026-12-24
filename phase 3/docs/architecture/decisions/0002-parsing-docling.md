# ADR 0002: Docling for parsing, one structured chunking path

**Status:** Accepted (21 December 2026); profiles and rules tuned by E2 and E7

## Context
Page-level citations need text with page and section provenance. The host is a 2-core Arm VM.

## Problem
Good structure extraction is expensive, and a fallback that returns a different shape needs a second chunker.

## Decision
Docling with two profiles: standard, and light (pypdfium backend, table structure off). Both produce a Docling document that goes through HybridChunker plus custom rules. PDF only, no OCR.

## Alternatives considered
Unstructured; PyMuPDF; standalone pypdfium2; LlamaParse or another hosted parser.

## Reasons for selection
MIT licensed, structured output with provenance, runs locally. PyMuPDF is AGPL or commercial. Hosted parsers add quotas and send documents to a third party. Raw text extraction loses structure.

## Trade-offs
Large image and high memory. The light profile loses table structure.

## Consequences
Scanned PDFs are rejected. Every document version records parser and chunker versions. Parser and chunker versions are recorded so documents can be re-processed. Validate with experiments E2 and E7.
