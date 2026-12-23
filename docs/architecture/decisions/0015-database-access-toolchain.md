# ADR 0015: Database access toolchain

**Status:** Accepted (23 December 2026)

## Context
The platform needs pooled asynchronous API access, synchronous migrations, transaction-scoped tenant context and a small dependency footprint.

## Problem
Choose a PostgreSQL access layer that supports explicit SQL, tenant isolation and Neon transaction pooling without introducing an ORM abstraction.

## Decision
Use SQLAlchemy 2.x Core with an async psycopg 3 engine in the API and a synchronous psycopg engine for Alembic and scripts. Use Alembic with hand-written SQL migrations and psycopg's binary distribution. Hide SQL parameters and disable psycopg prepared statements for pooled connections.

## Alternatives considered
Direct psycopg throughout; SQLAlchemy ORM; asyncpg; generated migrations.

## Reasons for selection
SQLAlchemy provides one pool and connection API for async runtime use and synchronous migration tooling. Core keeps SQL and RLS boundaries explicit. Psycopg 3 supports both modes and publishes Arm64 wheels.

## Trade-offs
SQLAlchemy and Alembic add dependencies; synchronous migration scripts and asynchronous API code use different engine paths. Hand-written migrations require careful review and downgrade coverage.

## Consequences
Runtime code uses only the typed transaction entry points in `rag_platform.db`. Alembic and provisioning use the direct `DATABASE_ADMIN_URL`; API and worker connections never use the owner role. Every `tenant_id` table gets forced RLS, explicit policies and least-privilege grants in its creating migration.
