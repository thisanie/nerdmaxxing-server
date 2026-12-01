from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import settings


def _normalized_database_url(database_url: str) -> str:
        """Ensure hosted PostgreSQL providers, including Neon, use TLS."""
        if database_url.startswith("sqlite"):
                return database_url
        parsed = make_url(database_url)
        if parsed.get_backend_name() == "postgresql" and "sslmode" not in parsed.query:
                parsed = parsed.update_query_dict({"sslmode": ["require"]})
        return parsed.render_as_string(hide_password=False)


database_url = _normalized_database_url(settings.database_url)
is_sqlite = database_url.startswith("sqlite")
engine_options = {
        "connect_args": {"check_same_thread": False} if is_sqlite else {},
}

if not is_sqlite:
        engine_options.update(
                pool_pre_ping=True,
                pool_recycle=300,
        )
        engine_options["connect_args"].update(connect_timeout=10)


engine = create_engine(database_url, **engine_options)

# Neon transaction poolers can terminate connections during DDL. Keep pooled
# connections for requests, but use the direct endpoint for startup schema work.
schema_database_url = database_url.replace("-pooler.", ".")
schema_engine = (
        create_engine(schema_database_url, **engine_options)
        if schema_database_url != settings.database_url
        else engine
)


SessionLocal = sessionmaker(
        autocommit = False,
        autoflush = False,
        bind = engine,
        
        )


def ensure_local_schema(database_engine= schema_engine) -> None:
        """Apply additive schema changes until a versioned migration system exists."""
        with database_engine.begin() as connection:
                inspector = inspect(connection)
                user_columns = {column["name"] for column in inspector.get_columns("users")}
                timestamp_type = "DATETIME" if connection.dialect.name == "sqlite" else "TIMESTAMP"
                user_additions = {
                        "bio": "VARCHAR(500)",
                        "password_hash": "VARCHAR(255)",
                        "aura_points": "INTEGER NOT NULL DEFAULT 0",
                        "day_streak": "INTEGER NOT NULL DEFAULT 0",
                        "last_progress_at": timestamp_type,
                        "is_deleted": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "is_suspended": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "is_admin": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "is_private": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "show_on_leaderboard": "BOOLEAN NOT NULL DEFAULT TRUE",
                        "timezone_name": "VARCHAR(64) NOT NULL DEFAULT 'UTC'",
                        "last_daily_quest_date": "DATE",
                        "last_daily_quest_at": timestamp_type,
                        "last_streak_date": "DATE",
                        "last_streak_at": timestamp_type,
                }
                for name, definition in user_additions.items():
                        if user_columns and name not in user_columns:
                                connection.execute(text(f"ALTER TABLE users ADD COLUMN {name} {definition}"))
                connection.execute(text(
                        "UPDATE users SET last_streak_date = last_daily_quest_date "
                        "WHERE last_streak_date IS NULL AND last_daily_quest_date IS NOT NULL"
                ))
                connection.execute(text(
                        "UPDATE users SET last_streak_at = last_daily_quest_at "
                        "WHERE last_streak_at IS NULL AND last_daily_quest_at IS NOT NULL"
                ))
                connection.execute(text(
                        "CREATE INDEX IF NOT EXISTS ix_users_public_ranking "
                        "ON users (is_deleted, is_suspended, is_private, aura_points)"
                ))
                connection.execute(text(
                        "CREATE INDEX IF NOT EXISTS ix_aura_transactions_created_user "
                        "ON aura_transactions (created_at, user_id)"
                ))
                connection.execute(text(
                        "CREATE INDEX IF NOT EXISTS ix_challenge_participants_completion_period "
                        "ON challenge_participants (completion_status, completed_at, user_id)"
                ))

                inspector = inspect(connection)
                columns = {column["name"] for column in inspector.get_columns("challenges")}
                additions = {
                        "image_url": "VARCHAR(2048) NOT NULL DEFAULT ''",
                        "estimated_duration_minutes": "INTEGER",
                        "image_key": "TEXT",
                        "featured": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "legendary": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "verification_config": "JSON",
                }
                for name, definition in additions.items():
                        if columns and name not in columns:
                                connection.execute(text(f"ALTER TABLE challenges ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                milestone_columns = {column["name"] for column in inspector.get_columns("challenge_milestones")}
                if milestone_columns and "resources" not in milestone_columns:
                        connection.execute(text("ALTER TABLE challenge_milestones ADD COLUMN resources JSON"))

                inspector = inspect(connection)
                notification_columns = {column["name"] for column in inspector.get_columns("notifications")}
                for name, definition in {
                        "discussion_id": "VARCHAR(36)",
                        "reply_id": "VARCHAR(36)",
                        "group_invitation_id": "VARCHAR(36)",
                        "challenge_id": "VARCHAR(36)",
                        "challenge_slug": "VARCHAR(180)",
                        "submission_id": "VARCHAR(36)",
                        "aura_rewarded": "INTEGER",
                        "day_streak": "INTEGER",
                        "actor_username": "VARCHAR(24)",
                        "actor_name": "VARCHAR(100)",
                        "group_id": "VARCHAR(36)",
                        "group_message_id": "VARCHAR(36)",
                        "challenge_title": "VARCHAR(160)",
                        "daily_quest_id": "VARCHAR(36)",
                        "daily_quest_local_date": "DATE",
                        "daily_quest_attempt_id": "VARCHAR(36)",
                        "deep_link": "VARCHAR(2048)",
                        "dedupe_key": "VARCHAR(300)",
                }.items():
                        if notification_columns and name not in notification_columns:
                                connection.execute(text(f"ALTER TABLE notifications ADD COLUMN {name} {definition}"))

                if notification_columns:
                        connection.execute(text(
                                "CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedupe_key "
                                "ON notifications (dedupe_key)"
                        ))

                inspector = inspect(connection)
                evidence_columns = {column["name"] for column in inspector.get_columns("evidence_submissions")}
                for name, definition in {
                        "aura_rewarded": "INTEGER NOT NULL DEFAULT 0",
                        "day_streak_at_completion": "INTEGER",
                }.items():
                        if evidence_columns and name not in evidence_columns:
                                connection.execute(text(f"ALTER TABLE evidence_submissions ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                daily_attempt_columns = {column["name"] for column in inspector.get_columns("daily_quest_attempts")}
                for name, definition in {
                        "aura_awarded": "INTEGER NOT NULL DEFAULT 0",
                        "day_streak_at_completion": "INTEGER",
                }.items():
                        if daily_attempt_columns and name not in daily_attempt_columns:
                                connection.execute(text(f"ALTER TABLE daily_quest_attempts ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                daily_quest_columns = {column["name"] for column in inspector.get_columns("daily_quests")}
                if daily_quest_columns and "aura_reward" in daily_quest_columns:
                        connection.execute(text(
                                "UPDATE daily_quests SET aura_reward = 200 WHERE aura_reward != 200"
                        ))

                inspector = inspect(connection)
                quiz_session_columns = {
                        column["name"] for column in inspector.get_columns("daily_quest_quiz_sessions")
                }
                for name, definition in {
                        "last_question_index": "INTEGER",
                        "last_timed_out": "BOOLEAN NOT NULL DEFAULT FALSE",
                        "result": "JSON",
                }.items():
                        if quiz_session_columns and name not in quiz_session_columns:
                                connection.execute(
                                        text(f"ALTER TABLE daily_quest_quiz_sessions ADD COLUMN {name} {definition}")
                                )

                if (
                        connection.dialect.name != "sqlite"
                        and notification_columns
                        and "group_invitation_id" not in notification_columns
                ):
                        connection.execute(text(
                                "ALTER TABLE notifications ADD CONSTRAINT "
                                "notifications_group_invitation_id_fkey FOREIGN KEY "
                                "(group_invitation_id) REFERENCES group_challenge_invitations(id) ON DELETE CASCADE"
                        ))

                inspector = inspect(connection)
                daily_attempt_columns = {column["name"] for column in inspector.get_columns("daily_quest_attempts")}
                for name, definition in {
                        "aura_awarded": "INTEGER NOT NULL DEFAULT 0",
                        "day_streak_at_completion": "INTEGER",
                }.items():
                        if daily_attempt_columns and name not in daily_attempt_columns:
                                connection.execute(text(f"ALTER TABLE daily_quest_attempts ADD COLUMN {name} {definition}"))

                if connection.dialect.has_table(connection, "aura_transactions"):
                        connection.execute(text(
                                "CREATE UNIQUE INDEX IF NOT EXISTS uq_aura_transactions_reference "
                                "ON aura_transactions (reference_type, reference_id)"
                        ))

                inspector = inspect(connection)
                evidence_columns = {column["name"] for column in inspector.get_columns("evidence_items")}
                for name, definition in {
                        "storage_key": "TEXT",
                        "file_name": "VARCHAR(255)",
                        "content_type": "VARCHAR(100)",
                        "file_size": "BIGINT",
                }.items():
                        if evidence_columns and name not in evidence_columns:
                                connection.execute(text(f"ALTER TABLE evidence_items ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                submission_columns = {column["name"] for column in inspector.get_columns("evidence_submissions")}
                for name, definition in {
                        "verification_kind": "VARCHAR(30) NOT NULL DEFAULT 'SELF_REPORTED'",
                        "provider_id": "VARCHAR(100)",
                        "provider_account_id": "VARCHAR(200)",
                        "provider_metric": "VARCHAR(100)",
                        "provider_value": "INTEGER",
                        "provider_observed_at": timestamp_type,
                        "review_reason": "TEXT",
                }.items():
                        if submission_columns and name not in submission_columns:
                                connection.execute(text(f"ALTER TABLE evidence_submissions ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                group_message_columns = {column["name"] for column in inspector.get_columns("group_messages")}
                for name, definition in {
                        "type": "VARCHAR(40) NOT NULL DEFAULT 'TEXT'",
                        "challenge_invitation_id": "VARCHAR(36)",
                }.items():
                        if group_message_columns and name not in group_message_columns:
                                connection.execute(text(f"ALTER TABLE group_messages ADD COLUMN {name} {definition}"))

                inspector = inspect(connection)
                integration_columns = {
                        column["name"] for column in inspector.get_columns("external_account_connections")
                }
                for name, definition in {
                        "rapid_rating": "INTEGER",
                        "rapid_rating_observed_at": timestamp_type,
                        "refreshed_at": timestamp_type,
                }.items():
                        if integration_columns and name not in integration_columns:
                                connection.execute(text(f"ALTER TABLE external_account_connections ADD COLUMN {name} {definition}"))
                if integration_columns:
                        connection.execute(text(
                                "CREATE UNIQUE INDEX IF NOT EXISTS "
                                "uq_external_account_connections_provider_user "
                                "ON external_account_connections (provider_id, provider_user_id)"
                        ))
