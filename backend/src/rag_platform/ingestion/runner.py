from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterable
from pathlib import Path

from pydantic import ValidationError

from rag_platform.core.config import WorkerSettings
from rag_platform.ingestion.contracts import ChildError, ChildResult

MAX_RESULT_BYTES = 16 * 1024 * 1024
MAX_CHUNKS = 10_000
RETRYABLE_CODES = frozenset({"parse_timeout", "parse_failed", "resource_limit"})


class IngestionFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        self.retryable = code in RETRYABLE_CODES
        super().__init__(code)


def _child_environment(settings: WorkerSettings, temp_dir: Path, page_limit: int) -> dict[str, str]:
    package_root = Path(__file__).resolve().parents[2]
    interpreter_dir = str(Path(sys.executable).resolve().parent)
    inherited_path = os.environ.get("PATH", "")
    child_path = os.pathsep.join((interpreter_dir, inherited_path))
    env = {
        "PATH": child_path,
        "PYTHONPATH": str(package_root),
        "HOME": str(temp_dir),
        "USERPROFILE": str(temp_dir),
        "TMP": str(temp_dir),
        "TEMP": str(temp_dir),
        "HF_HOME": settings.docling_artifacts_path or str(temp_dir),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "OMP_NUM_THREADS": str(settings.ingest_num_threads),
        "MKL_NUM_THREADS": str(settings.ingest_num_threads),
        "OPENBLAS_NUM_THREADS": str(settings.ingest_num_threads),
        "INGEST_NUM_THREADS": str(settings.ingest_num_threads),
        "INGEST_MAX_PAGES": str(page_limit),
        "CHUNK_MAX_TOKENS": str(settings.chunk_max_tokens),
        "CHUNK_TOKENIZER": settings.chunk_tokenizer,
        "CHUNK_TOKENIZER_REVISION": settings.chunk_tokenizer_revision,
    }
    if settings.chunk_tokenizer_path:
        env["CHUNK_TOKENIZER_PATH"] = settings.chunk_tokenizer_path
    if settings.docling_artifacts_path:
        env["DOCLING_ARTIFACTS_PATH"] = settings.docling_artifacts_path
    if sys.platform == "win32":
        # Torch/Transformers use getpass for cache paths; without USERNAME, getpass
        # falls through to the Unix-only pwd module in this scrubbed environment.
        env["USERNAME"] = "rag-worker"
        for name in ("SYSTEMROOT", "WINDIR"):
            value = os.environ.get(name)
            if value:
                env[name] = value
    return env


async def _kill_process_tree(process: subprocess.Popen[bytes]) -> None:
    if process.returncode is not None:
        return
    if sys.platform == "win32":
        try:
            await asyncio.to_thread(
                subprocess.run,
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        await asyncio.to_thread(process.wait, timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        await asyncio.to_thread(process.wait)


async def run_child(
    input_path: Path,
    *,
    profile: str,
    page_limit: int,
    settings: WorkerSettings,
    child_command: tuple[str, ...] | None = None,
) -> ChildResult:
    with tempfile.TemporaryDirectory(prefix="rag-ingest-") as temporary:
        temp_dir = Path(temporary)
        output_path = temp_dir / "result.json"
        creationflags = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform == "win32" else 0
        )
        command = child_command or (
            sys.executable,
            "-m",
            "rag_platform.ingestion.child",
        )
        process = await asyncio.to_thread(
            subprocess.Popen,
            (*command, str(input_path), str(output_path), profile),
            cwd=Path(__file__).resolve().parents[3],
            env=_child_environment(settings, temp_dir, page_limit),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=sys.platform != "win32",
            creationflags=creationflags,
        )
        try:
            await asyncio.wait_for(
                asyncio.to_thread(process.wait), timeout=settings.ingest_parse_timeout_seconds
            )
        except TimeoutError as exc:
            await _kill_process_tree(process)
            raise IngestionFailure("parse_timeout") from exc
        if process.returncode != 0:
            raise IngestionFailure(
                "resource_limit" if process.returncode in {-9, 137} else "parse_failed"
            )
        try:
            size = output_path.stat().st_size
            if size <= 0 or size > MAX_RESULT_BYTES:
                raise IngestionFailure("parse_failed")
            raw = output_path.read_bytes()
            decoded = json.loads(raw)
            if isinstance(decoded, dict) and "error_code" in decoded:
                error = ChildError.model_validate(decoded)
                raise IngestionFailure(error.error_code)
            result = ChildResult.model_validate(decoded)
        except IngestionFailure:
            raise
        except (OSError, ValueError, ValidationError, json.JSONDecodeError) as exc:
            raise IngestionFailure("parse_failed") from exc
    if result.page_count > page_limit or len(result.chunks) > MAX_CHUNKS:
        raise IngestionFailure("parse_failed")
    for chunk in result.chunks:
        if (
            chunk.page_start > chunk.page_end
            or chunk.page_end > result.page_count
            or chunk.token_count > settings.chunk_max_tokens
        ):
            raise IngestionFailure("parse_failed")
    return result


async def copy_and_run(
    blob_stream: AsyncIterable[bytes],
    *,
    expected_size: int,
    expected_sha256: bytes,
    page_limit: int,
    profile: str,
    settings: WorkerSettings,
) -> ChildResult:
    with tempfile.TemporaryDirectory(prefix="rag-ingest-input-") as temporary:
        path = Path(temporary) / "source.pdf"
        digest = hashlib.sha256()
        size = 0
        with path.open("wb") as output:
            async for chunk in blob_stream:
                size += len(chunk)
                if size > expected_size:
                    raise IngestionFailure("corrupt_pdf")
                digest.update(chunk)
                output.write(chunk)
        if size != expected_size or digest.digest() != expected_sha256:
            raise IngestionFailure("corrupt_pdf")
        if os.name != "nt":
            path.chmod(0o600)
        return await run_child(
            path,
            profile=profile,
            page_limit=page_limit,
            settings=settings,
        )
