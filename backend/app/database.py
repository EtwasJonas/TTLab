from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy import text
from app.models import Base
import os
from dotenv import load_dotenv

load_dotenv()

# Absolute Default-Pfade (abgeleitet von diesem Modul, backend/app ->
# Projektstamm/data), damit der Server nicht vom Arbeitsverzeichnis des
# Prozesses abhaengt. .env kann weiterhin ueberschreiben.
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
# SQLite kann die Datei nicht anlegen, wenn der Ordner fehlt (frischer Checkout).
os.makedirs(os.path.join(_PROJECT_ROOT, "data", "db"), exist_ok=True)
_DEFAULT_DB = "sqlite+aiosqlite:///" + os.path.join(_PROJECT_ROOT, "data", "db", "ttlab.db").replace("\\", "/")

DATABASE_URL = os.getenv("DATABASE_URL", _DEFAULT_DB)

engine = create_async_engine(DATABASE_URL, echo=False)
async_session_maker = async_sessionmaker(engine, expire_on_commit=False)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # SQLite create_all does not add columns to an existing database.
        columns = await conn.execute(text("PRAGMA table_info(matches)"))
        existing = {row[1] for row in columns.fetchall()}
        if "progress" not in existing:
            await conn.execute(text("ALTER TABLE matches ADD COLUMN progress FLOAT NOT NULL DEFAULT 0"))
        if "progress_message" not in existing:
            await conn.execute(text("ALTER TABLE matches ADD COLUMN progress_message VARCHAR"))
        for column, sql_type in {
            "match_date": "DATETIME",
            "player_name": "VARCHAR",
            "opponent_name": "VARCHAR",
            "result": "VARCHAR",
            "score": "VARCHAR",
            "notes": "TEXT",
            "table_points": "TEXT",
            "custom_title": "VARCHAR",
        }.items():
            if column not in existing:
                await conn.execute(text(f"ALTER TABLE matches ADD COLUMN {column} {sql_type}"))

        rally_columns = await conn.execute(text("PRAGMA table_info(rallies)"))
        existing_rally = {row[1] for row in rally_columns.fetchall()}
        for column, sql_type in {
            "validation_status": "VARCHAR DEFAULT 'accepted'",
            "confidence": "FLOAT DEFAULT 0",
            "impact_count": "INTEGER DEFAULT 0",
            "user_marked_highlight": "BOOLEAN DEFAULT FALSE",
            "notes": "TEXT",
            "model_version": "VARCHAR(50)",
            "core_start": "FLOAT",
            "core_end": "FLOAT",
            "start_offset": "FLOAT",
            "end_offset": "FLOAT",
            "clip_start": "FLOAT",
            "clip_end": "FLOAT",
        }.items():
            if column not in existing_rally:
                await conn.execute(text(f"ALTER TABLE rallies ADD COLUMN {column} {sql_type}"))

        # Existing clips were built with the legacy 0.8 s lead-in and 0.3 s
        # follow-through; backfilling the core keeps them unchanged under the
        # default offsets.
        await conn.execute(
            text(
                "UPDATE rallies SET "
                "core_start = ROUND(start_time + 0.8, 2), "
                "core_end = MAX(ROUND(start_time + 0.8, 2) + 0.01, ROUND(end_time - 0.3, 2)) "
                "WHERE core_start IS NULL OR core_end IS NULL"
            )
        )
        await conn.execute(
            text(
                "UPDATE rallies SET clip_start = start_time, clip_end = end_time "
                "WHERE clip_filename IS NOT NULL AND (clip_start IS NULL OR clip_end IS NULL)"
            )
        )

        # Rallies created before V0.3 have no validation status. They were
        # already visible and should remain accepted after the migration.
        await conn.execute(
            text("UPDATE rallies SET validation_status = 'accepted' "
                 "WHERE validation_status IS NULL OR validation_status = ''")
        )
        await conn.execute(
            text("UPDATE rallies SET user_marked_highlight = 0 "
                 "WHERE user_marked_highlight IS NULL")
        )


async def get_db():
    async with async_session_maker() as session:
        yield session
