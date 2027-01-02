from __future__ import annotations

import unicodedata


class InvalidQuery(ValueError):
    code = "invalid_query"

    def __init__(self) -> None:
        super().__init__(self.code)


def normalize_query(query: str, max_chars: int) -> str:
    if max_chars < 1:
        raise ValueError("Query limit must be positive.")
    normalized = " ".join(unicodedata.normalize("NFKC", query).split())
    if not normalized or len(normalized) > max_chars:
        raise InvalidQuery()
    return normalized
