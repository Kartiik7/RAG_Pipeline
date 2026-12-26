import random
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.db.transactions import system_transaction
from rag_platform.jobs.enqueue import Job, _job
from rag_platform.jobs.registry import PERMANENT_ERROR_CODES, TRANSIENT_ERROR_CODES

JOB_COLUMNS = (
    "job.id, job.tenant_id, job.type, job.payload, job.attempts, job.max_attempts, "
    "job.run_after, job.lease_owner, job.request_id"
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def retry_delay_seconds(attempt: int, *, jitter: float | None = None) -> float:
    if attempt < 1:
        raise ValueError("Attempt number must be positive.")
    base_delays = (30.0, 120.0, 480.0)
    base = base_delays[min(attempt - 1, len(base_delays) - 1)]
    adjustment = random.uniform(-0.2, 0.2) if jitter is None else jitter
    if not -0.2 <= adjustment <= 0.2:
        raise ValueError("Retry jitter must be within 20 percent.")
    return base * (1 + adjustment)


async def claim_next(
    engine: AsyncEngine,
    lease_owner: str,
    *,
    now: datetime | None = None,
    lease_seconds: int = 120,
) -> Job | None:
    instant = now or utc_now()
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            f"""WITH candidate AS (
                    SELECT id FROM jobs
                    WHERE status IN ('queued', 'retry_wait') AND run_after <= :now
                      AND attempts < max_attempts
                    ORDER BY run_after, created_at, id
                    FOR UPDATE SKIP LOCKED LIMIT 1
                )
                UPDATE jobs AS job
                SET status='running', attempts=job.attempts + 1,
                    lease_owner=:owner,
                    lease_expires_at=:lease_expires_at,
                    heartbeat_at=:now,
                    started_at=COALESCE(job.started_at, :now),
                    updated_at=:now
                FROM candidate WHERE job.id=candidate.id
                RETURNING {JOB_COLUMNS}""",
            {
                "now": instant,
                "owner": lease_owner,
                "lease_expires_at": instant + timedelta(seconds=lease_seconds),
            },
        )
        row = result.mappings().one_or_none()
        return _job(row) if row is not None else None


async def recover_expired_leases(
    engine: AsyncEngine,
    *,
    now: datetime | None = None,
) -> int:
    instant = now or utc_now()
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """WITH expired AS (
                    SELECT id, attempts, lease_owner FROM jobs
                    WHERE status='running' AND lease_expires_at <= :now
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE jobs AS job
                SET status=CASE
                        WHEN job.attempts >= job.max_attempts THEN 'failed'
                        ELSE 'queued'
                    END,
                    run_after=:now,
                    lease_owner=NULL, lease_expires_at=NULL, heartbeat_at=NULL,
                    last_error_kind='transient', last_error_code='unexpected_error',
                    finished_at=CASE WHEN job.attempts >= job.max_attempts THEN :now ELSE NULL END,
                    updated_at=:now
                FROM expired
                WHERE job.id=expired.id AND job.attempts=expired.attempts
                  AND job.lease_owner=expired.lease_owner""",
            {"now": instant},
        )
        return max(0, result.rowcount or 0)


async def next_wakeup_time(engine: AsyncEngine) -> datetime | None:
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            "SELECT min(run_after) FROM jobs WHERE status IN ('queued', 'retry_wait')"
        )
        return cast(datetime | None, result.scalar_one())


async def heartbeat(
    engine: AsyncEngine,
    job: Job,
    lease_owner: str,
    *,
    now: datetime | None = None,
    lease_seconds: int = 120,
) -> bool:
    instant = now or utc_now()
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """UPDATE jobs SET heartbeat_at=:now, lease_expires_at=:expires, updated_at=:now
               WHERE id=:id AND attempts=:attempt AND lease_owner=:owner AND status='running'
                 AND lease_expires_at > :now""",
            {
                "now": instant,
                "expires": instant + timedelta(seconds=lease_seconds),
                "id": job.id,
                "attempt": job.attempts,
                "owner": lease_owner,
            },
        )
        return bool(result.rowcount == 1)


async def complete(
    engine: AsyncEngine,
    job: Job,
    lease_owner: str,
    *,
    now: datetime | None = None,
) -> bool:
    instant = now or utc_now()
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """UPDATE jobs SET status='succeeded', lease_owner=NULL, lease_expires_at=NULL,
                      heartbeat_at=NULL, last_error_kind=NULL, last_error_code=NULL,
                      finished_at=:now, updated_at=:now
               WHERE id=:id AND attempts=:attempt AND lease_owner=:owner AND status='running'
                 AND lease_expires_at > :now""",
            {"now": instant, "id": job.id, "attempt": job.attempts, "owner": lease_owner},
        )
        return bool(result.rowcount == 1)


async def fail_permanent(
    engine: AsyncEngine,
    job: Job,
    lease_owner: str,
    code: str,
    *,
    now: datetime | None = None,
) -> bool:
    instant = now or utc_now()
    safe_code = code if code in PERMANENT_ERROR_CODES else "permanent_error"
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """UPDATE jobs SET status='failed', lease_owner=NULL, lease_expires_at=NULL,
                      heartbeat_at=NULL, last_error_kind='permanent', last_error_code=:code,
                      finished_at=:now, updated_at=:now
               WHERE id=:id AND attempts=:attempt AND lease_owner=:owner AND status='running'
                 AND lease_expires_at > :now""",
            {
                "now": instant,
                "code": safe_code,
                "id": job.id,
                "attempt": job.attempts,
                "owner": lease_owner,
            },
        )
        return bool(result.rowcount == 1)


async def schedule_retry(
    engine: AsyncEngine,
    job: Job,
    lease_owner: str,
    code: str,
    *,
    now: datetime | None = None,
    delay_seconds: float | None = None,
) -> bool:
    instant = now or utc_now()
    safe_code = code if code in TRANSIENT_ERROR_CODES else "unexpected_error"
    exhausted = job.attempts >= job.max_attempts
    status = "failed" if exhausted else "retry_wait"
    delay = retry_delay_seconds(job.attempts) if delay_seconds is None else delay_seconds
    if delay < 0:
        raise ValueError("Retry delay must not be negative.")
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """UPDATE jobs SET status=:status, run_after=:run_after, lease_owner=NULL,
                      lease_expires_at=NULL, heartbeat_at=NULL,
                      last_error_kind='transient', last_error_code=:code,
                      finished_at=CASE WHEN :status='failed' THEN :now ELSE NULL END,
                      updated_at=:now
               WHERE id=:id AND attempts=:attempt AND lease_owner=:owner AND status='running'
                 AND lease_expires_at > :now""",
            {
                "status": status,
                "run_after": instant + timedelta(seconds=delay),
                "now": instant,
                "code": safe_code,
                "id": job.id,
                "attempt": job.attempts,
                "owner": lease_owner,
            },
        )
        return bool(result.rowcount == 1)


async def release_on_shutdown(
    engine: AsyncEngine,
    job: Job,
    lease_owner: str,
    *,
    now: datetime | None = None,
) -> bool:
    instant = now or utc_now()
    async with system_transaction(engine) as connection:
        result = await connection.execute(
            """UPDATE jobs SET status='queued', attempts=GREATEST(attempts - 1, 0),
                      run_after=:now, lease_owner=NULL, lease_expires_at=NULL,
                      heartbeat_at=NULL, updated_at=:now
               WHERE id=:id AND attempts=:attempt AND lease_owner=:owner AND status='running'
                 AND lease_expires_at > :now""",
            {"now": instant, "id": job.id, "attempt": job.attempts, "owner": lease_owner},
        )
        return bool(result.rowcount == 1)
