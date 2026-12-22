# ADR 0008: Thin LLM adapter and validated citation markers

**Status:** Accepted (21 December 2026)

## Context
Zero budget, changing model line-ups, streaming answers.

## Problem
Switch providers without a framework, and never show an invented citation.

## Decision
One streaming interface with Gemini and Ollama adapters. The model cites issued IDs; the server checks each refers to a chunk retrieved and supplied for that request, and takes pages from metadata. Citation validity and faithfulness are reported separately.

## Alternatives considered
LangChain, LlamaIndex or LiteLLM; structured JSON with quotes; buffering the whole answer before display.

## Reasons for selection
Two providers do not justify a framework. Marker validation works with streaming.

## Trade-offs
A valid marker does not prove the source supports the claim. Gemini free-tier content is used to improve Google products.

## Consequences
Evaluate each model separately. Show a data warning. Measure faithfulness offline.
