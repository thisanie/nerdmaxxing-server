from sqlalchemy import text

import app.models
from app.core.database import ensure_local_schema, schema_engine
from app.models.base import Base


_POSTGRES_SCHEMA_MIGRATION_LOCK = 731904226184


def _apply_schema(database_engine) -> None:
    Base.metadata.create_all(bind=database_engine)
    ensure_local_schema(database_engine)


def migrate_schema(database_engine=schema_engine) -> None:
    if database_engine.dialect.name != "postgresql":
        _apply_schema(database_engine)
        return

    with database_engine.connect() as lock_connection:
        lock_connection.execute(
            text("SELECT pg_advisory_lock(:lock_id)"),
            {"lock_id": _POSTGRES_SCHEMA_MIGRATION_LOCK},
        )
        lock_connection.commit()
        try:
            _apply_schema(database_engine)
        finally:
            lock_connection.execute(
                text("SELECT pg_advisory_unlock(:lock_id)"),
                {"lock_id": _POSTGRES_SCHEMA_MIGRATION_LOCK},
            )
            lock_connection.commit()


if __name__ == "__main__":
    migrate_schema()
    print("Database schema migration completed.")