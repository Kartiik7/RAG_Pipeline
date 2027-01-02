import asyncio
import logging
import sys

from pydantic import ValidationError

from rag_platform.core.config import WorkerSettings
from rag_platform.core.request_context import configure_logging
from rag_platform.db.engine import create_worker_engine
from rag_platform.documents.worker import register_document_jobs
from rag_platform.indexing.publisher import make_qdrant_client
from rag_platform.ingestion.worker import register_ingestion_job
from rag_platform.jobs.registry import JobRegistry
from rag_platform.storage import create_blob_store
from rag_platform.worker.runtime import WorkerRuntime

logger = logging.getLogger("rag_platform.worker")


def _event_loop_factory() -> asyncio.AbstractEventLoop:
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop()
    return asyncio.new_event_loop()


async def run_worker(settings: WorkerSettings) -> None:
    engine = create_worker_engine(settings)
    blob_store = create_blob_store(settings)
    qdrant_client = make_qdrant_client(settings)
    registry = JobRegistry()
    register_document_jobs(registry, blob_store, settings, qdrant_client)
    register_ingestion_job(registry, blob_store, settings, qdrant_client)
    worker = WorkerRuntime(
        settings,
        engine,
        registry=registry,
        blob_store=blob_store,
        index_client=qdrant_client,
    )
    await worker.run()


def main() -> int:
    try:
        settings = WorkerSettings()
    except ValidationError:
        configure_logging("INFO")
        logger.error("worker_configuration_invalid")
        return 2

    configure_logging(settings.log_level)
    try:
        asyncio.run(run_worker(settings), loop_factory=_event_loop_factory)
    except KeyboardInterrupt:
        return 0
    except Exception as exc:
        logger.error("worker_stopped", extra={"exception_class": type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
