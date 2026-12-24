# ADR 0010: Oracle Always Free VM, frontend served from the same origin

**Status:** Accepted (21 December 2026); deployment depends on E1

## Context
The API keeps models in memory and the worker parses documents. Target is ₹0 a month.

## Problem
Free hosting with enough memory, and a session cookie that works.

## Decision
Docker Compose on an Oracle A1 VM (2 OCPU, 12 GB, Arm64). Caddy provides TLS, serves the built React and TypeScript app and reverse-proxies FastAPI on one origin. No unique state on the VM. Intended home region: Singapore.

## Region constraints
- Chosen at tenancy creation and cannot be changed.
- Always Free compute runs only in the home region.
- A1 capacity is not guaranteed.
- If Singapore is unavailable, stop and get approval. Never substitute another region silently.

## Alternatives considered
| Option | Why not |
| --- | --- |
| Hugging Face Docker Space | Creating one needs a paid plan |
| Google Cloud Run | Can bill; cold starts; worker would need Cloud Run Jobs |
| Render free | Too little memory (not re-checked) |
| Vercel for the frontend | Cross-site cookies, or a proxy layer for streaming and uploads |

## Reasons for selection
The most free memory of the options considered, and an always-on process.

## Trade-offs
Card normally required, neither zero cost nor availability guaranteed, idle reclamation, limits were cut in 2026, you patch the server, and the UI goes down with the VM.

## Consequences
Build Arm64 images in CI and script the rebuild. A hostname is needed for TLS and OAuth. Moving to another host or region needs approval.
