# ADR 0016: Authentication and session design

**Status:** Accepted (23 December 2026)

## Context

The API needs stable identities and tenant context while keeping a small deployment footprint and avoiding stored passwords or provider tokens.

## Problem

Provide browser sign-in, restricted guest access, and authorization that remains safe across pooled PostgreSQL connections.

## Decision

- Use Google and GitHub authorization-code flows with `state` and PKCE S256. Use exact callback URIs and request only `openid profile` from Google and GitHub's default public profile.
- Store provider and immutable provider subject only; never request or store email. Do not link identities by email.
- Issue opaque 256-bit server-side session cookies and store only their SHA-256 hashes. Store a per-session CSRF token, use `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` outside local development.
- Derive the tenant from the authenticated principal and its workspace membership. Clients never submit tenant identifiers. The demo workspace is readable by authenticated principals and is write-protected in the authorization resolver.
- Use bounded in-process rate limiters for IP and session limits and PostgreSQL atomic counters for daily quotas.
- Treat `users`, `identities`, `sessions`, `auth_flows` and `quota_usage` as the explicit non-tenant identity tables. All tenant-owned data remains under forced RLS.
- Expire guest identity data through an explicit purge function. Do not schedule it until the worker phase.

## Alternatives considered

Passwords, JWT sessions, account linking by email, a hosted authentication service, and Redis-backed rate limits.

## Reasons for selection

Provider identities avoid credential storage, opaque server-side sessions support revocation, and the existing PostgreSQL database can enforce the needed transaction and quota boundaries without adding a service.

## Trade-offs

In-process limits reset at restart and assume one API instance. Guest cleanup is not automatic until a later worker phase. Provider credentials must be configured for real browser sign-in.

## Consequences

Tests must cover CSRF, one-time OAuth flows, session fixation, tenant derivation, quota atomicity and purge behavior. Provider tokens are used only for the profile request and then discarded.
