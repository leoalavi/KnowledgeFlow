"""Boundary-aware chunking that preserves exact character offsets."""

import re
from dataclasses import dataclass

from knowledgeflow.domain.models import ChunkingOptions

# Preferred places to end a chunk, best first. Each pattern matches the text to keep.
_BOUNDARIES = (
    re.compile(r"\n\n"),
    re.compile(r"[.!?؟。][\"')\]]*(?=\s)"),
    re.compile(r"\n"),
    re.compile(r"\s"),
)


@dataclass(frozen=True)
class Span:
    start: int
    end: int


def chunk_spans(text: str, options: ChunkingOptions) -> list[Span]:
    """Split ``text`` into spans of at most ``max_chars``, overlapping by about ``overlap_chars``.

    Spans never start or end with whitespace, together cover every non-whitespace character,
    and strictly advance, so the loop always terminates.
    """
    spans: list[Span] = []
    start = _skip_space(text, 0)
    while start < len(text):
        limit = start + options.max_chars
        end = len(text) if limit >= len(text) else _find_end(text, start, limit, options)
        while text[end - 1].isspace():
            end -= 1
        spans.append(Span(start, end))
        following = _skip_space(text, end)
        if following >= len(text):
            break
        start = _overlap_start(text, spans[-1], following, options.overlap_chars)
    return spans


def _find_end(text: str, start: int, limit: int, options: ChunkingOptions) -> int:
    # Search only the last half of the part that is not overlap. An earlier boundary could be
    # swallowed by the overlap, and the next chunk would then advance by just a word or two.
    earliest = limit - (options.max_chars - options.overlap_chars) // 2
    # One extra character lets a sentence that ends exactly at the limit see the space after it.
    for pattern in _BOUNDARIES:
        ends = [m.end() for m in pattern.finditer(text, earliest, limit + 1) if m.end() <= limit]
        if ends:
            return ends[-1]
    return limit


def _overlap_start(text: str, previous: Span, following: int, overlap: int) -> int:
    if overlap == 0:
        return following
    # Begin the overlap on a word. If there is no word boundary in range, skip the overlap.
    candidate = max(previous.end - overlap, previous.start + 1)
    while candidate < previous.end and not text[candidate - 1].isspace():
        candidate += 1
    return _skip_space(text, candidate) if candidate < previous.end else following


def _skip_space(text: str, index: int) -> int:
    while index < len(text) and text[index].isspace():
        index += 1
    return index
