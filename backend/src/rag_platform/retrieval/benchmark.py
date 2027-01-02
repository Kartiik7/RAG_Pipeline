from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID

from rag_platform.api.dependencies import TenantContext
from rag_platform.core.config import Settings
from rag_platform.db.engine import create_database_engine
from rag_platform.retrieval.service import RetrievalService
from rag_platform.retrieval.types import RetrievalUnavailable


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((len(ordered) - 1) * fraction + 0.5)))
    return ordered[index]


def _memory_peak_bytes() -> int:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        process = ctypes.windll.kernel32.GetCurrentProcess()
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
            process, ctypes.byref(counters), counters.cb
        ):
            return 0
        return int(counters.PeakWorkingSetSize)
    import resource

    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024)


def _load_queries(path: Path) -> list[str]:
    queries: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        value = json.loads(line)
        query = value.get("query") if isinstance(value, dict) else None
        if not isinstance(query, str):
            raise ValueError("Query file entries must contain a query string.")
        queries.append(query)
    if not queries:
        raise ValueError("Query file is empty.")
    return queries


def _stage_summary(results: list[Any]) -> dict[str, dict[str, float | None]]:
    stage_values: dict[str, list[float]] = {}
    for result in results:
        if result is None:
            continue
        for name, seconds in result.diagnostics.timings_seconds.items():
            stage_values.setdefault(name, []).append(seconds)
    return {
        name: {
            "p50": _percentile(values, 0.50),
            "p95": _percentile(values, 0.95),
            "max": max(values) if values else None,
        }
        for name, values in sorted(stage_values.items())
    }


async def _run(args: argparse.Namespace) -> None:
    os.environ["EMBEDDING_THREADS"] = "2"
    settings = Settings()
    engine = create_database_engine(settings)
    if engine is None:
        raise SystemExit("database_unavailable")
    tenant = TenantContext(args.tenant, UUID(int=0), "own", False)
    queries = _load_queries(args.query_file)
    baseline = RetrievalService(engine, settings)
    baseline_results: list[Any] = []
    started = time.perf_counter()
    try:
        for query in queries:
            try:
                baseline_results.append(await baseline.retrieve(tenant, query))
            except RetrievalUnavailable:
                baseline_results.append(None)
        sequential_seconds = time.perf_counter() - started
        concurrency_results: dict[str, dict[str, float | int]] = {}
        for concurrency in (1, 2, 4):
            parallel_settings = settings.model_copy(
                update={"retrieval_concurrency": concurrency, "embedding_threads": 2}
            )
            service = RetrievalService(
                engine,
                parallel_settings,
                client=baseline.client,
                embedder=baseline.embedder,
                reranker=baseline.reranker,
            )
            parallel_started = time.perf_counter()
            outcomes = await asyncio.gather(
                *(service.retrieve(tenant, query) for query in queries), return_exceptions=True
            )
            elapsed = time.perf_counter() - parallel_started
            concurrency_results[str(concurrency)] = {
                "queries": len(queries),
                "seconds": round(elapsed, 4),
                "successful": sum(not isinstance(item, BaseException) for item in outcomes),
                "busy_or_failed": sum(isinstance(item, BaseException) for item in outcomes),
            }
        report = {
            "queries": len(queries),
            "embedding_threads": 2,
            "sequential_seconds": round(sequential_seconds, 4),
            "stage_seconds": _stage_summary(baseline_results),
            "concurrency": concurrency_results,
            "peak_memory_bytes": _memory_peak_bytes(),
        }
        print(json.dumps(report, sort_keys=True))
    finally:
        baseline.client.close()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark local retrieval without printing text.")
    parser.add_argument("--tenant", required=True, type=UUID)
    parser.add_argument("query_file", type=Path)
    args = parser.parse_args()
    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            runner.run(_run(args))
    else:
        asyncio.run(_run(args))


if __name__ == "__main__":
    main()
