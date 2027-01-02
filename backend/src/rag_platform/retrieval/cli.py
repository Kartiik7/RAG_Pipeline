from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import replace
from typing import Any
from uuid import UUID

from rag_platform.api.dependencies import TenantContext
from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.retrieval.service import RetrievalService, options_from_settings


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Search local indexed documents.")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("query")
    parser.add_argument("--mode", choices=("hybrid", "dense", "bm25"), default="hybrid")
    parser.add_argument("--fusion", choices=("rrf", "dbsf"))
    parser.add_argument("--reranker", choices=("minilm", "none"))
    parser.add_argument("--show-text", action="store_true")
    return parser


async def _run(args: argparse.Namespace) -> None:
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise SystemExit("database_unavailable")
    service = RetrievalService(engine, settings)
    context = TenantContext(args.tenant, UUID(int=0), "own", False)
    options = replace(
        options_from_settings(settings),
        mode=args.mode,
        fusion_method=args.fusion or settings.fusion_method,
        reranker=args.reranker or settings.reranker,
    )
    try:
        result = await service.retrieve(context, args.query, options)
        for chunk in result.chunks:
            item: dict[str, Any] = {
                "chunk_id": str(chunk.chunk_id),
                "document_id": str(chunk.document_id),
                "pages": [chunk.page_start, chunk.page_end],
                "section_path": chunk.section_path,
                "dense_rank": chunk.dense_rank,
                "dense_score": chunk.dense_score,
                "bm25_rank": chunk.bm25_rank,
                "bm25_score": chunk.bm25_score,
                "fused_score": chunk.fused_score,
                "rerank_score": chunk.rerank_score,
            }
            if args.show_text:
                item["text"] = chunk.text
            print(json.dumps(item, ensure_ascii=False))
        print(json.dumps({"diagnostics": result.diagnostics.__dict__}, ensure_ascii=False))
    finally:
        service.client.close()
        await engine.dispose()


def main() -> None:
    args = _parser().parse_args()
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(_run(args))
    else:
        asyncio.run(_run(args))


if __name__ == "__main__":
    main()
