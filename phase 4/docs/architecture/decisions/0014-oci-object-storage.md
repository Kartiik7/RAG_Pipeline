# ADR 0014: OCI Object Storage for original files

**Status:** Accepted (21 December 2026)

## Context
Containers and the VM are disposable; originals are needed for re-indexing and citation viewing.

## Problem
Durable private file storage at no cost.

## Decision
A private OCI Object Storage bucket in the home region, behind a blob store interface. Local filesystem in development.

## Alternatives considered
Cloudflare R2; VM block volume; Supabase Storage.

## Reasons for selection
Same account as the VM. Always Free allows 20 GB and 50,000 requests a month (10 GB per tier on paid or trial accounts).

## Trade-offs
Losing the Oracle account loses the originals along with the host.

## Consequences
The API authorizes and caches file reads. Daily orphan reconciliation with safeguards. Separate buckets per environment.
