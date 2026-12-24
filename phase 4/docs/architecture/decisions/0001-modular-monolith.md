# ADR 0001: Modular monolith with separate API and worker

**Status:** Accepted (21 December 2026)

## Context
One developer, low traffic, one small VM.

## Problem
Parsing is slow and memory hungry and must not stall queries.

## Decision
One Python codebase (FastAPI, Pydantic) run as two processes: API and worker.

## Alternatives considered
Single process with background tasks; microservices; Flask or Django.

## Reasons for selection
A process boundary isolates the one workload that needs isolation. FastAPI gives typed validation and streaming.

## Trade-offs
Both processes release together. CPU-bound model calls inside the API must be moved off the event loop.

## Consequences
No service mesh or broker. A module can be split out later if measurements justify it.
