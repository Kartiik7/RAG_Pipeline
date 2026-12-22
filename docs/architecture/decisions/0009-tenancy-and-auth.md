# ADR 0009: Shared stores with enforced tenant context

**Status:** Accepted (21 December 2026)

## Context
Many small workspaces and anonymous visitors on free tiers.

## Problem
Prevent any cross-tenant access.

## Decision
Shared PostgreSQL and one Qdrant collection. Tenant derived from a server-side session, mandatory filters, row-level security, result recheck. Google and GitHub OAuth plus restricted, expiring guest access. No automatic account linking by email. RLS is forced on tenant-owned tables.

## Alternatives considered
A database or collection per tenant; application filters only; a hosted auth service; own password auth.

## Reasons for selection
Fits free-tier limits. Layers mean one missed check is not automatically a leak in PostgreSQL. OAuth avoids storing passwords.

## Trade-offs
Qdrant has only the application filter and the PostgreSQL recheck, not row-level security. RLS adds care around pooled connections and worker roles.

## Consequences
Cross-tenant negative tests are a release requirement. Guest data expires.
