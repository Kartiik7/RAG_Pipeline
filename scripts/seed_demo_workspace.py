"""Create the read-only demo workspace using the application database role."""

import asyncio
import sys
from pathlib import Path
from uuid import UUID

DEMO_WORKSPACE_ID = UUID("f2f087d5-3460-45dd-a1fd-04f6d8da12a2")


async def seed() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "src"))
    from rag_platform.core.config import Settings
    from rag_platform.db.engine import create_database_engine
    from rag_platform.db.transactions import tenant_transaction

    repo_root = Path(__file__).resolve().parents[1]
    settings = Settings(_env_file=(repo_root / ".env", repo_root / ".env.local"))
    engine = create_database_engine(settings)
    if engine is None:
        raise RuntimeError("DATABASE_URL is required.")
    try:
        async with tenant_transaction(engine, DEMO_WORKSPACE_ID) as connection:
            await connection.execute(
                """INSERT INTO workspaces(id, kind, name)
                   VALUES (:id, 'demo', 'Demo workspace')
                   ON CONFLICT (id) DO NOTHING""",
                {"id": DEMO_WORKSPACE_ID},
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(seed(), loop_factory=asyncio.SelectorEventLoop)
