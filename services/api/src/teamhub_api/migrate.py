"""Apply ``migrations/NNNN_*.sql`` in order, once each. Every migration is safe to run twice anyway.

Local: runs at API start-up when ``TEAMHUB_AUTO_MIGRATE`` is true (the default).
Production: run as a deploy step: ``python -m teamhub_api.migrate``.
"""

import asyncio
import logging
from pathlib import Path

from psycopg import AsyncConnection
from teamhub_shared.config import get_settings

log = logging.getLogger(__name__)


async def migrate(conn: AsyncConnection, directory: Path) -> list[str]:
    """Apply pending migrations. Returns the names applied."""
    await conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
    )
    rows = await (await conn.execute("SELECT name FROM schema_migrations")).fetchall()
    done = {r[0] if isinstance(r, tuple) else r["name"] for r in rows}
    applied = []
    # Start-up only, a handful of small files: blocking reads are fine here.
    paths = sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))  # noqa: ASYNC240
    for path in paths:
        if path.name in done:
            continue
        async with conn.transaction():
            await conn.execute(path.read_text(), prepare=False)  # noqa: ASYNC240  # type: ignore[arg-type]
            await conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
        log.info("applied migration %s", path.name)
        applied.append(path.name)
    return applied


async def _main() -> None:
    settings = get_settings()
    if not settings.database_url:
        raise SystemExit("TEAMHUB_DATABASE_URL is not set")
    async with await AsyncConnection.connect(settings.database_url, autocommit=True) as conn:
        applied = await migrate(conn, Path(settings.migrations_dir))
    print("\n".join(applied) or "up to date")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(_main())
