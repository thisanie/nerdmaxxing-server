from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.exc import IntegrityError
from datetime import datetime, time, timedelta, timezone as datetime_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, or_, select, union_all
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.core.dependencies import get_current_user, get_db, limiter
from app.models.user import User
from app.models.aura import AuraTransaction
from app.models.challenge import Challenge
from app.models.daily_quest import DailyQuestAttempt
from app.models.evidence import EvidenceItem, EvidenceSubmission
from app.models.follow import UserFollow
from app.models.group import Group, GroupMembership
from app.models.invitation import Notification, PushToken
from app.models.milestone import MetricAttempt, ParticipantResourceCompletion
from app.models.participation import ChallengeParticipant
from app.models.progress import ChallengeProgressLog
from app.models.skill import UserSkill
from app.models.participation import ChallengeParticipant
from app.core.time import utcnow
from app.schemas.challenge import ChallengeResponse
from app.schemas.user import (
    AuraTransactionResponse,
    ActivityDayResponse,
    AuraDayResponse,
    FollowStatusResponse,
    LeaderboardPreferenceResponse,
    LeaderboardPreferenceUpdate,
    MyUserProfileResponse,
    UsernameAvailabilityResponse,
    UsernameRequest,
    UsernameResponse,
    UserProfileResponse,
    UserProfileUpdate,
    UserSummaryResponse,
    UserStatsResponse,
)
from app.schemas.invitation import PushTokenCreate, PushTokenResponse
from app.schemas.group import GroupResponse
from app.services.discovery_service import _responses
from app.services.challenge_visibility import public_challenge_conditions
from app.services.user_service import (
    is_username_available,
    is_valid_username,
    normalize_username,
)
from app.services.blob_storage import delete_blob, delete_prefix, upload_blob
from app.services.push_notification_service import send_notification_push
from app.services.rank_service import rank_for_aura


router = APIRouter(
    prefix="/api/v1/users",
    tags=["Users"],
)


def validate_username(username: str) -> None:
    if not is_valid_username(username):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Username must be 3-24 characters using letters, numbers, or underscores.",
        )


def save_username(db: Session, user: User, username: str) -> UsernameResponse:
    validate_username(username)

    normalized_username = normalize_username(username)
    if user.username_normalized == normalized_username:
        return UsernameResponse(username=user.username or username)

    if not is_username_available(db, username=username):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is unavailable.",
        )

    user.username = username
    user.username_normalized = normalized_username

    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username is unavailable.",
        )

    return UsernameResponse(username=user.username)


@router.get("/username-availability", response_model=UsernameAvailabilityResponse)
@limiter.limit(settings.username_availability_rate_limit)
def username_availability(
    request: Request,
    username: str,
    db: Session = Depends(get_db),
) -> UsernameAvailabilityResponse:
    validate_username(username)
    return UsernameAvailabilityResponse(
        username=username,
        available=is_username_available(db, username=username),
    )


@router.post("/me/username", response_model=UsernameResponse, status_code=status.HTTP_201_CREATED)
def create_username(
    payload: UsernameRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UsernameResponse:
    if current_user.username is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A username already exists. Use PATCH to update it.",
        )
    return save_username(db, current_user, payload.username)


@router.patch("/me/username", response_model=UsernameResponse)
def update_username(
    payload: UsernameRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UsernameResponse:
    return save_username(db, current_user, payload.username)


def profile_response(
    db: Session,
    user: User,
    viewer_id: str | None = None,
    public_only: bool = False,
) -> UserProfileResponse:
    follower_count = db.scalar(
        select(func.count()).select_from(UserFollow).where(UserFollow.following_id == user.id)
    ) or 0
    following_count = db.scalar(
        select(func.count()).select_from(UserFollow).where(UserFollow.follower_id == user.id)
    ) or 0
    skills = list(
        db.scalars(
            select(UserSkill).where(UserSkill.user_id == user.id).order_by(UserSkill.earned_at.desc())
        ).all()
    )
    completed_conditions = [
        ChallengeParticipant.user_id == user.id,
        ChallengeParticipant.completion_status == "COMPLETED",
    ]
    completed_statement = select(Challenge).join(ChallengeParticipant).where(*completed_conditions)
    if public_only:
        completed_statement = completed_statement.where(*public_challenge_conditions())
    completed_challenges = db.scalars(
        completed_statement
        .options(selectinload(Challenge.categories), selectinload(Challenge.resources))
        .order_by(ChallengeParticipant.completed_at.desc(), Challenge.created_at.desc())
    ).unique().all()
    completed_count = len(completed_challenges)
    created_count = db.scalar(
        select(func.count())
        .select_from(Challenge)
        .where(
            Challenge.creator_id == user.id,
            *(
                list(public_challenge_conditions())
                if public_only
                else []
            ),
        )
    ) or 0
    is_following = False
    if viewer_id is not None:
        is_following = db.scalar(
            select(UserFollow).where(
                UserFollow.follower_id == viewer_id,
                UserFollow.following_id == user.id,
            )
        ) is not None
    return UserProfileResponse(
        id=user.id,
        username=user.username,
        name=user.display_name,
        bio=user.bio,
        avatar_url=user.avatar_url,
        aura_points=user.aura_points,
        rank=rank_for_aura(user.aura_points).rank,
        follower_count=follower_count,
        following_count=following_count,
        skills_count=len(skills),
        completed_challenges_count=completed_count,
        created_challenges_count=created_count,
        skills=[
            {"id": skill.id, "name": skill.skill_name, "unlocked_at": skill.earned_at}
            for skill in skills
        ],
        completed_challenges=_responses(list(completed_challenges), db),
        groups=[
            GroupResponse(
                id=group.id,
                name=group.name,
                description=group.description,
                visibility=group.visibility,
                creator_id=group.creator_id,
                member_count=db.scalar(
                    select(func.count())
                    .select_from(GroupMembership)
                    .where(
                        GroupMembership.group_id == group.id,
                        GroupMembership.status == "ACTIVE",
                    )
                ) or 0,
                membership_status="ACTIVE",
                created_at=group.created_at,
            )
            for group in db.scalars(
                select(Group)
                .join(GroupMembership, GroupMembership.group_id == Group.id)
                .where(
                    GroupMembership.user_id == user.id,
                    GroupMembership.status == "ACTIVE",
                    *([Group.visibility == "PUBLIC"] if public_only else []),
                )
                .order_by(Group.created_at.desc())
            ).all()
        ],
        is_following=is_following,
    )


@router.get("/me/profile", response_model=MyUserProfileResponse)
def get_my_profile(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MyUserProfileResponse:
    profile = profile_response(db, current_user, current_user.id)
    return MyUserProfileResponse(
        **profile.model_dump(),
        is_admin=current_user.is_admin,
        show_on_leaderboard=current_user.show_on_leaderboard,
    )


@router.patch("/me/leaderboard-preference", response_model=LeaderboardPreferenceResponse)
def update_leaderboard_preference(
    payload: LeaderboardPreferenceUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> LeaderboardPreferenceResponse:
    current_user.show_on_leaderboard = payload.show_on_leaderboard
    db.commit()
    db.refresh(current_user)
    return LeaderboardPreferenceResponse(show_on_leaderboard=current_user.show_on_leaderboard)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_my_account(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    owned_challenges = list(
        db.scalars(
            select(Challenge).where(Challenge.creator_id == current_user.id)
        ).all()
    )
    owned_groups = list(
        db.scalars(
            select(Group).where(Group.creator_id == current_user.id)
        ).all()
    )
    owned_challenge_ids = {challenge.id for challenge in owned_challenges}
    participation_challenge_ids = set(
        db.scalars(
            select(ChallengeParticipant.challenge_id).where(
                ChallengeParticipant.user_id == current_user.id
            )
        ).all()
    )
    evidence_keys = set(
        db.scalars(
            select(EvidenceItem.storage_key)
            .join(EvidenceSubmission, EvidenceSubmission.id == EvidenceItem.submission_id)
            .where(
                EvidenceItem.storage_key.is_not(None),
                or_(
                    EvidenceSubmission.user_id == current_user.id,
                    EvidenceSubmission.challenge_id.in_(owned_challenge_ids),
                ),
            )
        ).all()
    )

    if settings.r2_endpoint_url and settings.r2_access_key_id and settings.r2_secret_access_key:
        if settings.r2_bucket:
            delete_prefix(f"users/{current_user.id}/", settings.r2_bucket)
        for key in evidence_keys:
            delete_blob(key, settings.r2_evidence_bucket)
        evidence_prefixes = {
            f"challenges/{challenge_id}/users/{current_user.id}/"
            for challenge_id in participation_challenge_ids
        }
        evidence_prefixes.update(
            f"challenges/{challenge_id}/" for challenge_id in owned_challenge_ids
        )
        for prefix in evidence_prefixes:
            delete_prefix(prefix, settings.r2_evidence_bucket)

    for challenge in owned_challenges:
        db.delete(challenge)
    for group in owned_groups:
        db.delete(group)
    db.delete(current_user)
    db.commit()


@router.post("/me/push-tokens", response_model=PushTokenResponse)
def register_push_token(
    payload: PushTokenCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PushTokenResponse:
    push_token = db.scalar(select(PushToken).where(PushToken.token == payload.token))
    if push_token is None:
        push_token = PushToken(
            user_id=current_user.id,
            token=payload.token,
            platform=payload.platform,
        )
        db.add(push_token)
    else:
        push_token.user_id = current_user.id
        push_token.platform = payload.platform
        push_token.is_active = True
        push_token.last_seen_at = utcnow()
    db.commit()
    db.refresh(push_token)
    return PushTokenResponse(
        id=push_token.id,
        platform=push_token.platform,
        is_active=push_token.is_active,
        last_seen_at=push_token.last_seen_at,
    )


@router.delete("/me/push-tokens/{token}", status_code=status.HTTP_204_NO_CONTENT)
def unregister_push_token(
    token: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    push_token = db.scalar(
        select(PushToken).where(
            PushToken.token == token,
            PushToken.user_id == current_user.id,
        )
    )
    if push_token is not None:
        db.delete(push_token)
        db.commit()


@router.get("/me/stats", response_model=UserStatsResponse)
def get_my_stats(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    timezone_name: str | None = Query(default=None, alias="timezone", min_length=1, max_length=64),
) -> UserStatsResponse:
    rank_summary = rank_for_aura(current_user.aura_points)
    now = utcnow()
    timezone_name = timezone_name or current_user.timezone_name
    try:
        user_timezone = ZoneInfo(timezone_name)
    except (ValueError, ZoneInfoNotFoundError):
        raise HTTPException(status_code=422, detail="timezone must be a valid IANA timezone.")

    active_count = db.scalar(
        select(func.count())
        .select_from(ChallengeParticipant)
        .where(
            ChallengeParticipant.user_id == current_user.id,
            ChallengeParticipant.status.in_(("ACCEPTED", "IN_PROGRESS")),
        )
    ) or 0
    completed_count = db.scalar(
        select(func.count())
        .select_from(ChallengeParticipant)
        .where(
            ChallengeParticipant.user_id == current_user.id,
            ChallengeParticipant.completion_status == "COMPLETED",
        )
    ) or 0
    local_today = now.replace(tzinfo=datetime_timezone.utc).astimezone(user_timezone).date()
    last_streak_date = current_user.last_streak_date or current_user.last_daily_quest_date
    if (
        last_streak_date is None
        or (local_today - last_streak_date).days > 1
    ) and current_user.day_streak != 0:
        current_user.day_streak = 0
        db.commit()
    first_day = local_today - timedelta(days=6)
    start_at = datetime.combine(first_day, time.min, tzinfo=user_timezone)
    end_at = datetime.combine(local_today + timedelta(days=1), time.min, tzinfo=user_timezone)
    start_utc = start_at.astimezone(datetime_timezone.utc).replace(tzinfo=None)
    end_utc = end_at.astimezone(datetime_timezone.utc).replace(tzinfo=None)

    resource_activity = (
        select(ParticipantResourceCompletion.completed_at.label("activity_at"))
        .join(
            ChallengeParticipant,
            ChallengeParticipant.id == ParticipantResourceCompletion.participant_id,
        )
        .where(ChallengeParticipant.user_id == current_user.id)
    )
    metric_activity = (
        select(MetricAttempt.created_at.label("activity_at"))
        .join(
            ChallengeParticipant,
            ChallengeParticipant.id == MetricAttempt.participant_id,
        )
        .where(ChallengeParticipant.user_id == current_user.id)
    )
    daily_quest_activity = select(DailyQuestAttempt.completed_at.label("activity_at")).where(
        DailyQuestAttempt.user_id == current_user.id,
        DailyQuestAttempt.completed_at.is_not(None),
    )
    challenge_completion_activity = select(ChallengeParticipant.completed_at.label("activity_at")).where(
        ChallengeParticipant.user_id == current_user.id,
        ChallengeParticipant.completion_status == "COMPLETED",
        ChallengeParticipant.completed_at.is_not(None),
    )
    activity_timestamps = union_all(
        select(ChallengeProgressLog.created_at.label("activity_at")).where(
            ChallengeProgressLog.user_id == current_user.id
        ),
        resource_activity,
        metric_activity,
        challenge_completion_activity,
        daily_quest_activity,
    ).subquery()
    timestamps = db.scalars(
        select(activity_timestamps.c.activity_at).where(
            activity_timestamps.c.activity_at >= start_utc,
            activity_timestamps.c.activity_at < end_utc,
        )
    )
    active_dates = {
        timestamp.replace(tzinfo=datetime_timezone.utc).astimezone(user_timezone).date()
        for timestamp in timestamps
    }
    activity_days = [
        ActivityDayResponse(
            date=first_day + timedelta(days=offset),
            active=first_day + timedelta(days=offset) in active_dates,
        )
        for offset in range(7)
    ]

    aura_rows = db.execute(
        select(AuraTransaction.created_at, AuraTransaction.amount).where(
            AuraTransaction.user_id == current_user.id,
            AuraTransaction.created_at >= start_utc,
            AuraTransaction.created_at < end_utc,
        )
    )
    aura_totals: dict = {}
    for created_at, amount in aura_rows:
        local_date = created_at.replace(tzinfo=datetime_timezone.utc).astimezone(user_timezone).date()
        aura_totals[local_date] = aura_totals.get(local_date, 0) + amount
    aura_by_day = [
        AuraDayResponse(
            date=first_day + timedelta(days=offset),
            aura_points=aura_totals.get(first_day + timedelta(days=offset), 0),
        )
        for offset in range(7)
    ]

    return UserStatsResponse(
        active_challenge_count=active_count,
        completed_challenge_count=completed_count,
        day_streak=current_user.day_streak,
        aura_points=current_user.aura_points,
        activity_days=activity_days,
        aura_by_day=aura_by_day,
        rank=rank_summary.rank,
        rank_progress=rank_summary.progress,
        next_rank=rank_summary.next_rank,
        aura_to_next_rank=rank_summary.aura_to_next_rank,
    )


@router.patch("/me/profile", response_model=MyUserProfileResponse)
async def update_my_profile(
    name: str | None = Form(default=None, max_length=100),
    bio: str | None = Form(default=None, max_length=500),
    avatar: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> MyUserProfileResponse:
    current_user.display_name = name
    current_user.bio = bio
    if avatar:
        current_user.avatar_url = await upload_blob(avatar, f"users/{current_user.id}/avatars")
    db.commit()
    db.refresh(current_user)
    profile = profile_response(db, current_user, current_user.id)
    return MyUserProfileResponse(
        **profile.model_dump(),
        is_admin=current_user.is_admin,
        show_on_leaderboard=current_user.show_on_leaderboard,
    )


def list_user_challenges(
    db: Session,
    current_user: User,
    mode: str,
    limit: int,
    offset: int,
) -> list:
    if mode == "active":
        conditions = [
            ChallengeParticipant.user_id == current_user.id,
            ChallengeParticipant.status.in_(("ACCEPTED", "IN_PROGRESS")),
        ]
        statement = select(Challenge).join(ChallengeParticipant)
    elif mode == "completed":
        conditions = [
            ChallengeParticipant.user_id == current_user.id,
            ChallengeParticipant.completion_status == "COMPLETED",
        ]
        statement = select(Challenge).join(ChallengeParticipant)
    else:
        conditions = [Challenge.creator_id == current_user.id]
        statement = select(Challenge)
    statement = (
        statement.where(*conditions)
        .options(selectinload(Challenge.categories), selectinload(Challenge.resources))
        .order_by(Challenge.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    return _responses(list(db.scalars(statement).unique().all()), db)


@router.get("/me/challenges/active", response_model=list[ChallengeResponse])
def get_my_active_challenges(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list:
    return list_user_challenges(db, current_user, "active", limit, offset)


@router.get("/me/challenges/completed", response_model=list[ChallengeResponse])
def get_my_completed_challenges(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list:
    return list_user_challenges(db, current_user, "completed", limit, offset)


@router.get("/me/challenges/created", response_model=list[ChallengeResponse])
def get_my_created_challenges(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list:
    return list_user_challenges(db, current_user, "created", limit, offset)


@router.get("/{username}", response_model=UserProfileResponse)
def get_profile(
    username: str,
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    user = db.scalar(select(User).where(User.username_normalized == username.lower()))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return profile_response(db, user, public_only=True)


@router.get("/me/aura/transactions", response_model=list[AuraTransactionResponse])
def list_my_aura_transactions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[AuraTransaction]:
    return list(
        db.scalars(
            select(AuraTransaction)
            .where(AuraTransaction.user_id == current_user.id)
            .order_by(AuraTransaction.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )


@router.post("/{user_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
def follow_user(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    if user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot follow yourself.")
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    if db.get(UserFollow, {"follower_id": current_user.id, "following_id": user_id}) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already following this user.")
    if not current_user.username:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Set a username before following another user.",
        )
    db.add(UserFollow(follower_id=current_user.id, following_id=user_id))
    actor_username = current_user.username
    notification = Notification(
        user_id=user_id,
        actor_id=current_user.id,
        actor_username=actor_username,
        actor_name=current_user.display_name,
        notification_type="FOLLOW",
        title="New follower",
        body=f"{actor_username} started following you.",
    )
    db.add(notification)
    db.commit()
    send_notification_push(db, notification)


@router.get("/{user_id}/follow-status", response_model=FollowStatusResponse)
def get_follow_status(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> FollowStatusResponse:
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    is_following = db.get(
        UserFollow,
        {"follower_id": current_user.id, "following_id": user_id},
    ) is not None
    return FollowStatusResponse(is_following=is_following)


@router.delete("/{user_id}/follow", status_code=status.HTTP_204_NO_CONTENT)
def unfollow_user(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    follow = db.get(UserFollow, {"follower_id": current_user.id, "following_id": user_id})
    if follow is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Follow not found.")
    db.delete(follow)
    db.query(Notification).filter(
        Notification.user_id == user_id,
        Notification.actor_id == current_user.id,
        Notification.notification_type == "FOLLOW",
    ).delete(synchronize_session=False)
    db.commit()


def list_user_connections(
    db: Session, user_id: str, following: bool, limit: int, offset: int
) -> list[User]:
    user_column = UserFollow.following_id if following else UserFollow.follower_id
    filter_column = UserFollow.follower_id if following else UserFollow.following_id
    return list(
        db.scalars(
            select(User)
            .join(UserFollow, User.id == user_column)
            .where(filter_column == user_id)
            .order_by(UserFollow.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )


@router.get("/me/followers", response_model=list[UserSummaryResponse])
def list_my_followers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[User]:
    statement = (
        select(User)
        .join(UserFollow, User.id == UserFollow.follower_id)
        .where(UserFollow.following_id == current_user.id)
    )
    if search:
        term = f"%{search.strip().lower()}%"
        statement = statement.where(
            func.lower(User.username).like(term)
            | func.lower(User.display_name).like(term)
        )
    return list(
        db.scalars(
            statement.order_by(UserFollow.created_at.desc()).offset(offset).limit(limit)
        ).all()
    )


@router.get("/{user_id}/followers", response_model=list[UserSummaryResponse])
def list_followers(
    user_id: str,
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[User]:
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return list_user_connections(db, user_id, following=False, limit=limit, offset=offset)


@router.get("/{user_id}/following", response_model=list[UserSummaryResponse])
def list_following(
    user_id: str,
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> list[User]:
    if db.get(User, user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    return list_user_connections(db, user_id, following=True, limit=limit, offset=offset)
