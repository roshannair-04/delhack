"""
Tables for vehicle plate recognition, created on API startup if missing.

    vehicle.vehicles     known plates: REGISTERED (owner, type) or BLACKLISTED
    vehicle.plate_reads  every plate read from an uploaded photo / video

Plain CREATE ... IF NOT EXISTS, so it's safe to run on every start and
needs no migration tool. Plates are stored canonical ("MH12AB1234");
`display` keeps the spaced form ("MH12 AB 1234").
"""

from sqlalchemy import text

from app.db.session import engine

STATEMENTS = [
    "CREATE SCHEMA IF NOT EXISTS vehicle",
    """
    CREATE TABLE IF NOT EXISTS vehicle.vehicles (
        plate         TEXT PRIMARY KEY,
        display       TEXT NOT NULL,
        owner         TEXT,
        vehicle_type  TEXT,
        status        TEXT NOT NULL DEFAULT 'REGISTERED'
                      CHECK (status IN ('REGISTERED', 'BLACKLISTED')),
        created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vehicle.plate_reads (
        id            BIGSERIAL PRIMARY KEY,
        plate         TEXT NOT NULL,
        display       TEXT NOT NULL,
        raw_text      TEXT,
        confidence    REAL,
        source        TEXT NOT NULL CHECK (source IN ('image', 'video')),
        filename      TEXT,
        frames_seen   INTEGER NOT NULL DEFAULT 1,
        video_time_s  REAL,
        read_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
    )
    """,
    "CREATE INDEX IF NOT EXISTS plate_reads_plate_idx ON vehicle.plate_reads (plate, read_at DESC)",
    "CREATE INDEX IF NOT EXISTS plate_reads_read_at_idx ON vehicle.plate_reads (read_at DESC)",
]


async def ensure_vehicle_schema() -> None:
    # One statement per execute(): asyncpg won't run several in one call.
    async with engine.begin() as conn:
        for stmt in STATEMENTS:
            await conn.execute(text(stmt))
