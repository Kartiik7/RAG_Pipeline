from __future__ import annotations

from collections import Counter
from importlib.metadata import version
from typing import Any

from docling_core.transforms.chunker import HybridChunker  # type: ignore[attr-defined]
from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer
from transformers import AutoTokenizer

from rag_platform.core.config import WorkerSettings


class ContextTokenizer(HuggingFaceTokenizer):
    """Counts the exact model input, including special tokens."""

    def count_tokens(self, text: str) -> int:
        return len(self.tokenizer(text, add_special_tokens=True)["input_ids"])


def contextualized_text(section_path: list[str], text: str) -> str:
    """Text Phase 8 must embed: headings followed by chunk text."""
    return "\n".join([*(heading for heading in section_path if heading.strip()), text])


def make_chunker(settings: WorkerSettings) -> HybridChunker:
    tokenizer_path = settings.chunk_tokenizer_path
    tokenizer = AutoTokenizer.from_pretrained(
        tokenizer_path or settings.chunk_tokenizer,
        revision=None if tokenizer_path else settings.chunk_tokenizer_revision,
        local_files_only=bool(tokenizer_path),
    )
    model_tokenizer = ContextTokenizer(tokenizer=tokenizer, max_tokens=settings.chunk_max_tokens)
    return HybridChunker(tokenizer=model_tokenizer, repeat_table_header=True, merge_peers=True)


def chunker_version() -> str:
    return f"hybrid-{version('docling-core')}-rules-1"


def _label(item: Any) -> str:
    label = getattr(item, "label", None)
    value = getattr(label, "value", "")
    if value == "table":
        return "table"
    if value in {"list_item", "enumerated_list", "unordered_list"}:
        return "list"
    if value in {"text", "paragraph", "section_header", "title"}:
        return "paragraph"
    return "unknown"


def _page_span(chunk: Any) -> tuple[int, int]:
    pages = [
        int(prov.page_no)
        for item in chunk.meta.doc_items
        for prov in getattr(item, "prov", [])
        if getattr(prov, "page_no", None) is not None
    ]
    if not pages:
        raise ValueError("Chunk has no page provenance.")
    return min(pages), max(pages)


def _repeated_margin_lines(doc: Any, page_count: int) -> set[str]:
    """Return exact repeated lines seen in the first or last three lines of pages."""
    if page_count < 2:
        return set()
    seen: Counter[str] = Counter()
    for page in range(1, page_count + 1):
        text = doc.export_to_text(page_no=page)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        candidates = set(lines[:3] + lines[-3:])
        for line in candidates:
            if len(line) <= 240:
                seen[line] += 1
    minimum = max(2, (page_count + 1) // 2)
    return {line for line, count in seen.items() if count >= minimum}


def _remove_repeated_margin_lines(text: str, repeated: set[str]) -> str:
    normalized = {line.casefold() for line in repeated}
    kept = [line for line in text.splitlines() if line.strip().casefold() not in normalized]
    return "\n".join(kept).strip()


def create_chunk_records(
    doc: Any,
    chunker: HybridChunker,
    *,
    page_count: int,
    max_chunks: int = 10_000,
) -> list[dict[str, object]]:
    repeated = _repeated_margin_lines(doc, page_count)
    records: list[dict[str, object]] = []
    for index, chunk in enumerate(chunker.chunk(doc)):
        if index >= max_chunks:
            raise ValueError("Chunk count exceeds the permitted limit.")
        text = _remove_repeated_margin_lines(chunk.text, repeated)
        headings = getattr(chunk.meta, "headings", None) or []
        section_path = [str(value).strip() for value in headings if str(value).strip()]
        if not text:
            continue
        page_start, page_end = _page_span(chunk)
        contextual = contextualized_text(section_path, text)
        token_count = chunker.tokenizer.count_tokens(contextual)
        if token_count <= 0 or token_count > chunker.max_tokens:
            raise ValueError("Chunk exceeds its contextual token budget.")
        item_labels = {_label(item) for item in getattr(chunk.meta, "doc_items", [])}
        kind = (
            "table" if "table" in item_labels else "list" if "list" in item_labels else "paragraph"
        )
        records.append(
            {
                "text": text,
                "token_count": token_count,
                "page_start": page_start,
                "page_end": page_end,
                "section_path": section_path,
                "kind": kind,
            }
        )
    return records
