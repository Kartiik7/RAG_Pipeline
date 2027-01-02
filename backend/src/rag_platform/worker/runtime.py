import asyncio
import logging
import signal
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from pydantic import ValidationError
from qdrant_client import QdrantClient
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import purge_expired
from rag_platform.core.config import WorkerSettings
from rag_platform.core.database_logging import log_database_failure
from rag_platform.db.transactions import system_transaction
from rag_platform.indexing.reconcile import reconcile_index
from rag_platform.jobs.enqueue import Job
from rag_platform.jobs.queue import (
    claim_next,
    complete,
    fail_permanent,
    heartbeat,
    next_wakeup_time,
    recover_expired_leases,
    release_on_shutdown,
    schedule_retry,
    utc_now,
)
from rag_platform.jobs.registry import (
    DEFAULT_REGISTRY,
    JobContext,
    JobRegistry,
    PermanentJobError,
    TransientJobError,
    UnknownJobType,
)
from rag_platform.jobs.wake import WAKE_BYTE
from rag_platform.storage.base import BlobStore

logger = logging.getLogger("rag_platform.worker")


def _running_loop_class_name() -> str:
    return asyncio.get_running_loop().__class__.__name__


def _check_event_loop(engine: AsyncEngine | None, loop_name: str) -> None:
    if engine is not None and loop_name == "ProactorEventLoop":
        logger.error(
            "Unsupported ProactorEventLoop; start the worker with "
            "asyncio.run(..., loop_factory=asyncio.SelectorEventLoop)."
        )
        raise RuntimeError("Unsupported Windows event loop for async psycopg.")


def install_shutdown_handlers(
    loop: asyncio.AbstractEventLoop,
    stop_event: asyncio.Event,
    *,
    platform: str | None = None,
) -> Callable[[], None]:
    """Install portable signal handlers; Windows does not use loop.add_signal_handler."""
    del platform  # signal.signal is used on every platform and is Windows-compatible.
    previous: dict[signal.Signals, Any] = {}
    counts: dict[signal.Signals, int] = {signal.SIGINT: 0, signal.SIGTERM: 0}

    def handle(signum: int, frame: Any) -> None:
        del frame
        signal_number = signal.Signals(signum)
        counts[signal_number] += 1
        if counts[signal_number] > 1:
            raise KeyboardInterrupt
        loop.call_soon_threadsafe(stop_event.set)

    for signal_number in counts:
        try:
            previous[signal_number] = signal.signal(signal_number, handle)
        except (OSError, ValueError):
            continue

    def restore() -> None:
        for signal_number, old_handler in previous.items():
            signal.signal(signal_number, old_handler)

    return restore


class WorkerRuntime:
    def __init__(
        self,
        settings: WorkerSettings,
        engine: AsyncEngine,
        *,
        registry: JobRegistry = DEFAULT_REGISTRY,
        clock: Callable[[], datetime] = utc_now,
        blob_store: BlobStore | None = None,
        index_client: QdrantClient | None = None,
    ) -> None:
        self.settings = settings
        self.engine = engine
        self.registry = registry
        self.clock = clock
        self.blob_store = blob_store
        self.index_client = index_client
        self.lease_owner = uuid4().hex
        self.stop_event = asyncio.Event()
        self.wake_event = asyncio.Event()
        self._server: asyncio.AbstractServer | None = None
        self._active_job: Job | None = None
        self._active_handler: asyncio.Task[None] | None = None
        self._last_blob_listing_sweep: datetime | None = None
        self._last_index_sweep: datetime | None = None

    async def verify_role(self) -> None:
        async with system_transaction(self.engine) as connection:
            result = await connection.execute(
                """SELECT r.rolname, r.rolsuper, r.rolbypassrls
                   FROM pg_roles AS r WHERE r.rolname=current_user"""
            )
            row = result.one()
        if row != ("rag_worker", False, False):
            raise RuntimeError("Worker requires the restricted rag_worker database role.")

    async def start_listener(self, *, host: str | None = None, port: int | None = None) -> None:
        self._server = await asyncio.start_server(
            self._accept_wake,
            host or self.settings.worker_wake_host,
            self.settings.worker_wake_port if port is None else port,
            limit=16,
        )

    async def _accept_wake(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            data = await asyncio.wait_for(reader.read(2), timeout=0.25)
            if data == WAKE_BYTE:
                self.wake_event.set()
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), timeout=0.25)
            except Exception:
                pass

    async def _wait_for_activity(self, timeout: float) -> str:
        if self.stop_event.is_set():
            return "stop"
        if self.wake_event.is_set():
            self.wake_event.clear()
            return "wake"
        try:
            await asyncio.wait_for(self.wake_event.wait(), timeout=max(0, timeout))
        except TimeoutError:
            return "timeout"
        self.wake_event.clear()
        return "stop" if self.stop_event.is_set() else "wake"

    async def recover(self) -> None:
        recovered = await recover_expired_leases(self.engine, now=self.clock())
        logger.info("worker_recovery_sweep", extra={"recovered_jobs": recovered})

    async def maintain(self) -> None:
        try:
            purged = await purge_expired(self.engine, now=self.clock())
        except Exception as exc:
            logger.warning(
                "scheduled_purge_failed",
                extra={"exception_class": type(exc).__name__},
            )
            return
        logger.info("scheduled_purge_completed", extra={"expired_guests_purged": purged})
        if self.blob_store is not None:
            try:
                from rag_platform.documents.reconcile import reconcile_blobs

                listing_due = (
                    self._last_blob_listing_sweep is None
                    or self.clock() - self._last_blob_listing_sweep >= timedelta(days=7)
                )
                counts = await reconcile_blobs(
                    self.engine,
                    self.blob_store,
                    now=self.clock(),
                    grace_seconds=self.settings.blob_orphan_grace_seconds,
                    deletion_ceiling=self.settings.blob_reconcile_delete_ceiling,
                    listing_sweep=listing_due,
                )
            except Exception as exc:
                logger.warning(
                    "blob_reconciliation_failed", extra={"exception_class": type(exc).__name__}
                )
            else:
                if listing_due and not counts["report_only"] and not counts["ceiling_exceeded"]:
                    self._last_blob_listing_sweep = self.clock()
                logger.info("blob_reconciliation_completed", extra=counts)
        if self.index_client is not None:
            listing_due = (
                self._last_index_sweep is None
                or self.clock() - self._last_index_sweep
                >= timedelta(days=self.settings.index_reconcile_days)
            )
            if listing_due:
                try:
                    collection_rows = await asyncio.to_thread(self.index_client.get_collections)
                    collection_names = [
                        collection.name
                        for collection in collection_rows.collections
                        if collection.name.startswith("chunks-")
                    ]
                    counts = await reconcile_index(
                        self.engine,
                        self.index_client,
                        collection_names,
                        now=self.clock(),
                        grace_hours=self.settings.index_orphan_grace_hours,
                        deletion_ceiling=self.settings.index_reconcile_max_deletes,
                    )
                    counts["collections_checked"] = len(collection_names)
                except Exception as exc:
                    logger.warning(
                        "index_reconciliation_failed",
                        extra={"exception_class": type(exc).__name__},
                    )
                else:
                    if not counts["report_only"] and not counts["ceiling_exceeded"]:
                        self._last_index_sweep = self.clock()
                    logger.info("index_reconciliation_completed", extra=counts)

    async def drain(self) -> None:
        while not self.stop_event.is_set():
            job = await claim_next(
                self.engine,
                self.lease_owner,
                now=self.clock(),
                lease_seconds=self.settings.worker_lease_seconds,
            )
            if job is None:
                return
            await self.execute(job)

    async def _heartbeat_loop(self, job: Job, lease_lost: asyncio.Event) -> None:
        while not self.stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self.stop_event.wait(), timeout=self.settings.worker_heartbeat_seconds
                )
                return
            except TimeoutError:
                pass
            try:
                renewed = await heartbeat(
                    self.engine,
                    job,
                    self.lease_owner,
                    now=self.clock(),
                    lease_seconds=self.settings.worker_lease_seconds,
                )
            except Exception as exc:
                log_database_failure(exc)
                lease_lost.set()
                return
            if not renewed:
                lease_lost.set()
                return

    async def execute(self, job: Job) -> None:
        details = {
            "job_id": str(job.id),
            "job_type": job.type,
            "attempt": job.attempts,
            "request_id": job.request_id,
        }
        try:
            definition = self.registry.get(job.type)
        except UnknownJobType:
            await fail_permanent(
                self.engine, job, self.lease_owner, "unknown_job_type", now=self.clock()
            )
            logger.warning("job_type_unknown", extra=details)
            return
        if definition.handler is None:
            await fail_permanent(
                self.engine, job, self.lease_owner, "unknown_job_type", now=self.clock()
            )
            logger.warning("job_handler_missing", extra=details)
            return
        try:
            payload = definition.payload_model.model_validate(job.payload)
        except ValidationError:
            await fail_permanent(
                self.engine, job, self.lease_owner, "invalid_payload", now=self.clock()
            )
            logger.warning("job_payload_invalid", extra=details)
            return

        context = JobContext(
            self.engine,
            job.id,
            job.tenant_id,
            job.attempts,
            job.request_id,
        )
        self._active_job = job
        handler_task = asyncio.create_task(
            asyncio.wait_for(
                definition.handler(context, payload), timeout=definition.timeout_seconds
            )
        )
        self._active_handler = handler_task
        lease_lost = asyncio.Event()
        heartbeat_task = asyncio.create_task(self._heartbeat_loop(job, lease_lost))
        stop_task = asyncio.create_task(self.stop_event.wait())
        lease_lost_task = asyncio.create_task(lease_lost.wait())
        try:
            done, _ = await asyncio.wait(
                {handler_task, stop_task, lease_lost_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if stop_task in done and self.stop_event.is_set():
                await self._cancel_task(handler_task)
                await self._cancel_task(heartbeat_task)
                released = await release_on_shutdown(
                    self.engine, job, self.lease_owner, now=self.clock()
                )
                logger.info("job_released_on_shutdown", extra={**details, "released": released})
                return
            if lease_lost_task in done and lease_lost.is_set():
                await self._cancel_task(handler_task)
                await self._cancel_task(heartbeat_task)
                logger.warning("job_lease_lost", extra=details)
                return

            await self._cancel_task(stop_task)
            await self._cancel_task(lease_lost_task)
            await self._cancel_task(heartbeat_task)
            try:
                await handler_task
            except PermanentJobError as exc:
                await fail_permanent(self.engine, job, self.lease_owner, exc.code, now=self.clock())
                logger.warning("job_failed_permanently", extra={**details, "error_code": exc.code})
            except TransientJobError as exc:
                await self._retry(job, exc.code, details)
            except TimeoutError:
                await self._retry(job, "timeout", details)
            except Exception as exc:
                await self._retry(
                    job, "unexpected_error", {**details, "exception_class": type(exc).__name__}
                )
            else:
                changed = await complete(self.engine, job, self.lease_owner, now=self.clock())
                logger.info("job_completed", extra={**details, "finalized": changed})
        finally:
            for task in (stop_task, lease_lost_task, heartbeat_task, handler_task):
                await self._cancel_task(task)
            self._active_handler = None
            self._active_job = None

    async def _retry(self, job: Job, code: str, details: dict[str, Any]) -> None:
        changed = await schedule_retry(
            self.engine,
            job,
            self.lease_owner,
            code,
            now=self.clock(),
        )
        logger.warning(
            "job_retry_scheduled", extra={**details, "error_code": code, "finalized": changed}
        )

    @staticmethod
    async def _cancel_task(task: asyncio.Task[Any]) -> None:
        if task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def run(self) -> None:
        _check_event_loop(self.engine, _running_loop_class_name())
        await self.verify_role()
        loop = asyncio.get_running_loop()
        restore_signals = install_shutdown_handlers(loop, self.stop_event)
        await self.start_listener()
        logger.info(
            "worker_started",
            extra={
                "wake_host": self.settings.worker_wake_host,
                "wake_port": self.settings.worker_wake_port,
            },
        )
        now = self.clock()
        next_sweep = now + timedelta(seconds=self.settings.worker_sweep_seconds)
        next_maintenance = now + timedelta(seconds=self.settings.worker_maintenance_seconds)
        try:
            await self.recover()
            await self.maintain()
            self.wake_event.clear()
            await self.drain()
            while not self.stop_event.is_set():
                next_job = await next_wakeup_time(self.engine)
                now = self.clock()
                if next_job is not None and next_job <= now:
                    self.wake_event.clear()
                    await self.drain()
                    continue
                deadlines = [next_sweep, next_maintenance]
                if next_job is not None:
                    deadlines.append(next_job)
                timeout = max(0.0, (min(deadlines) - now).total_seconds())
                outcome = await self._wait_for_activity(timeout)
                if outcome == "stop":
                    break
                now = self.clock()
                if now >= next_sweep:
                    await self.recover()
                    next_sweep = now + timedelta(seconds=self.settings.worker_sweep_seconds)
                if now >= next_maintenance:
                    await self.maintain()
                    next_maintenance = now + timedelta(
                        seconds=self.settings.worker_maintenance_seconds
                    )
                await self.drain()
        finally:
            if self._active_job is not None:
                if self._active_handler is not None:
                    await self._cancel_task(self._active_handler)
                await release_on_shutdown(
                    self.engine, self._active_job, self.lease_owner, now=self.clock()
                )
            if self._server is not None:
                self._server.close()
                await self._server.wait_closed()
            restore_signals()
            await self.engine.dispose()
