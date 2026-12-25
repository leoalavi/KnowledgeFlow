# 5. Chunks measured in characters

**Status:** accepted, December 2026

## Context

Embedding models count tokens, and each model counts differently. KnowledgeFlow does not know which model a consumer uses.

## Decision

- Sizes are Unicode characters, configurable for each job (default 1,200 with an overlap of 150).
- A chunk ends at the best boundary available: paragraph, sentence, line, word, then a hard cut.
- Offsets are exact: `text[char_start:char_end]` always equals the chunk text.
- Page ranges are calculated from offsets, so a chunk can span pages.

## Consequences

- The output is deterministic and independent of any model.
- Consumers with a strict token limit should choose a conservative size. Languages differ greatly in characters per token.
- JavaScript strings count UTF-16 units, so offsets differ after characters such as emoji. Consumers can use the `text` field of each chunk instead of slicing.
- The defaults are a reasonable starting point and have not been evaluated. That needs a real retrieval pipeline (Phase 4).
