from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.challenge import ChallengeResponse
from app.schemas.group import GroupResponse


class UsernameRequest(BaseModel):
    username: str


class UsernameResponse(BaseModel):
    username: str


class UsernameAvailabilityResponse(BaseModel):
    username: str
    available: bool


class ProfileSkillResponse(BaseModel):
    id: str
    name: str
    unlocked_at: datetime


class UserProfileResponse(BaseModel):
    id: str
    username: str | None
    name: str | None
    bio: str | None
    avatar_url: str | None
    aura_points: int
    rank: str
    follower_count: int
    following_count: int
    skills_count: int
    completed_challenges_count: int
    created_challenges_count: int
    skills: list[ProfileSkillResponse] = Field(default_factory=list)
    completed_challenges: list[ChallengeResponse] = Field(default_factory=list)
    groups: list[GroupResponse] = Field(default_factory=list)
    is_following: bool = False


class MyUserProfileResponse(UserProfileResponse):
    is_admin: bool
    show_on_leaderboard: bool = True


class LeaderboardPreferenceUpdate(BaseModel):
    show_on_leaderboard: bool


class LeaderboardPreferenceResponse(BaseModel):
    show_on_leaderboard: bool


class UserProfileUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    bio: str | None = Field(default=None, max_length=500)
    avatar_url: str | None = Field(default=None, max_length=2048)


class UserSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str | None
    name: str | None = Field(validation_alias="display_name")
    avatar_url: str | None


class FollowStatusResponse(BaseModel):
    is_following: bool


class ActivityDayResponse(BaseModel):
    date: date
    active: bool


class AuraDayResponse(BaseModel):
    date: date
    aura_points: int


class UserStatsResponse(BaseModel):
    active_challenge_count: int
    completed_challenge_count: int
    day_streak: int
    aura_points: int
    activity_days: list[ActivityDayResponse]
    aura_by_day: list[AuraDayResponse]
    rank: str
    rank_progress: int
    next_rank: str | None
    aura_to_next_rank: int


class AuraTransactionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    user_id: str
    amount: int
    reason: str
    reference_type: str | None
    reference_id: str | None
    created_at: datetime
