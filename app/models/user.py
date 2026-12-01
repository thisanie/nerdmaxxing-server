import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Date, DateTime, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.models.base import Base

if TYPE_CHECKING:
    from app.models.identity import Identity
    from app.models.session import Session





class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("ix_users_public_ranking", "is_deleted", "is_suspended", "is_private", "aura_points"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    username: Mapped[str | None] = mapped_column(String(24), nullable=True)
    username_normalized: Mapped[str | None] = mapped_column(
        String(24), nullable=True, unique=True, index=True
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    avatar_url: Mapped[str | None] = mapped_column(String, nullable=True)
    bio: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_private: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    show_on_leaderboard: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    aura_points: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    day_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    timezone_name: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    last_daily_quest_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_daily_quest_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_streak_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_streak_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_progress_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    identities : Mapped[list["Identity"]] = relationship(
        
        back_populates="user",
        cascade="all, delete-orphan"
    )

    sessions : Mapped[list["Session"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan"
    )
