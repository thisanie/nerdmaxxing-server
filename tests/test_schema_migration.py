from sqlalchemy import create_engine, inspect

from scripts.migrate_schema import migrate_schema


def test_migration_command_creates_schema_and_indexes():
    engine = create_engine("sqlite://")

    migrate_schema(engine)

    inspector = inspect(engine)
    assert "users" in inspector.get_table_names()
    assert "ix_users_public_ranking" in {
        index["name"] for index in inspector.get_indexes("users")
    }