"""PostgreSQL connection pool and a minimal forward-only migration runner."""

from importlib import resources

import asyncpg

MIGRATIONS_PACKAGE = "echolens.migrations"
# Any constant works; it only has to be the same for every EchoLens process.
_MIGRATION_LOCK_ID = 0x45434F4C


async def create_pool(database_url: str) -> asyncpg.Pool:
    pool = await asyncpg.create_pool(database_url, min_size=1, max_size=10)
    await migrate(pool)
    return pool


async def migrate(pool: asyncpg.Pool) -> None:
    """Apply every `NNNN_*.sql` migration not yet recorded, each in its own transaction.

    An advisory lock serializes concurrent starters (API and worker booting together).
    """
    scripts = sorted(
        (entry.name, entry.read_text(encoding="utf-8"))
        for entry in resources.files(MIGRATIONS_PACKAGE).iterdir()
        if entry.name.endswith(".sql")
    )
    async with pool.acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", _MIGRATION_LOCK_ID)
        try:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                " name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            rows = await conn.fetch("SELECT name FROM schema_migrations")
            applied = {row["name"] for row in rows}
            for name, sql in scripts:
                if name in applied:
                    continue
                async with conn.transaction():
                    await conn.execute(sql)
                    await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", name)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", _MIGRATION_LOCK_ID)
