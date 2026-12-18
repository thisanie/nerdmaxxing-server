import mimetypes
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dependencies import get_current_user, get_db
from app.models.evidence import EvidenceItem, EvidenceSubmission
from app.models.challenge import Challenge
from app.models.follow import UserFollow
from app.models.integration import ExternalAccountConnection
from app.models.invitation import Notification
from app.models.participation import ChallengeParticipant
from app.models.aura import AuraTransaction
from app.models.skill import UserSkill
from app.models.user import User
from app.models.activity import Activity
from app.schemas.evidence import (
    EvidenceApprovalStatusResponse,
    EvidenceCreatedResponse,
    EvidenceItemResponse,
    EvidenceResponse,
    EvidenceSubmissionListResponse,
    EvidenceSubmissionStatusResponse,
    ChessComEvidenceVerificationRequest,
    TextEvidenceSubmissionRequest,
    EvidenceVerificationRequest,
)
from app.services.blob_storage import (
    MAX_VIDEO_UPLOAD_BYTES,
    VIDEO_CONTENT_TYPES,
    blob_metadata,
    create_upload_url,
    delete_blob,
    private_blob_url,
    upload_blob,
)
from app.services.verification_service import verification_config, verification_kind
from app.services.chess_com import (
    ChessComError,
    ChessComNotFound,
    ChessComRateLimited,
    ChessComUnavailable,
    fetch_profile,
    fetch_rapid_rating,
)
from app.services.aura_service import award_aura, calculate_aura
from app.services.push_notification_service import send_notification_push
from app.services.streak_service import refresh_day_streak


router = APIRouter(prefix="/api/v1/evidence", tags=["Evidence"])


def _video_upload_details(challenge: Challenge) -> tuple[int, set[str]]:
    config = verification_config(challenge)["evidence"]
    maximum = config.get("max_file_size_bytes") or MAX_VIDEO_UPLOAD_BYTES
    allowed_types = set(config.get("allowed_mime_types") or VIDEO_CONTENT_TYPES)
    return maximum, allowed_types


def _chess_com_error(error: ChessComError) -> HTTPException:
    if isinstance(error, ChessComNotFound):
        return HTTPException(status_code=404, detail="Chess.com player was not found.")
    if isinstance(error, ChessComRateLimited):
        return HTTPException(status_code=429, detail="Chess.com is rate limiting requests. Try again later.")
    if isinstance(error, ChessComUnavailable):
        return HTTPException(status_code=503, detail="Chess.com is temporarily unavailable.")
    return HTTPException(status_code=502, detail="Chess.com returned invalid player data.")


def _chess_com_requirements(challenge: Challenge, config: dict) -> list[dict]:
    requirements = config.get("requirements") or challenge.requirements or []
    if not requirements:
        raise HTTPException(status_code=422, detail="This challenge has no Chess.com verification requirements.")
    for requirement in requirements:
        key = requirement.get("key") or requirement.get("metric_key")
        if (
            key != "rapid_rating"
            or requirement.get("operator", "AT_LEAST") not in {"AT_LEAST", "AT_MOST", "EXACTLY"}
            or not isinstance(requirement.get("value"), (int, float))
            or isinstance(requirement.get("value"), bool)
        ):
            raise HTTPException(status_code=422, detail="This challenge has an unsupported Chess.com requirement.")
    return requirements


@router.post(
    "/participation/{participant_id}/text",
    response_model=EvidenceCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_text_evidence(
    participant_id: str,
    request: TextEvidenceSubmissionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceCreatedResponse:
    participant = get_owned_participation(participant_id, db, current_user)
    challenge = db.get(Challenge, participant.challenge_id)
    if challenge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found.")

    kind = verification_kind(challenge)
    evidence_config = verification_config(challenge)["evidence"]
    allowed_types = set(evidence_config.get("allowed_types") or [])
    if kind == "EXTERNAL_ACCOUNT" or "TEXT" not in allowed_types or evidence_config.get("requires_file"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This challenge does not accept text evidence.",
        )
    if participant.status not in {"ACCEPTED", "IN_PROGRESS", "PAUSED"} and not (
        kind == "SELF_REPORTED" and participant.completion_status == "READY_FOR_PROOF"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence can only be submitted for an active challenge attempt.",
        )
    if db.scalar(
        select(EvidenceSubmission.id).where(
            EvidenceSubmission.participant_id == participant.id,
            EvidenceSubmission.status.in_(("PENDING", "PROCESSING", "VERIFIED")),
        )
    ) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence was already submitted.")
    if not request.text_content.strip():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Text evidence is required.")
    explanation = request.explanation
    if evidence_config.get("requires_explanation") and not explanation:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="An explanation is required for this challenge.")

    submission = EvidenceSubmission(
        challenge_id=participant.challenge_id,
        participant_id=participant.id,
        user_id=current_user.id,
        explanation=explanation,
        verification_kind=kind,
        status="PENDING",
    )
    db.add(submission)
    db.flush()
    db.add(
        EvidenceItem(
            submission_id=submission.id,
            evidence_type="TEXT",
            text_content=request.text_content.strip(),
        )
    )
    participant.status = "SUBMITTED"
    participant.completion_status = "NOT_COMPLETED"
    participant.verification_status = "PENDING"
    participant.completed_at = None
    participant.last_activity_at = datetime.utcnow()
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(submission)
    return EvidenceCreatedResponse(id=submission.id, status=submission.status)


@router.post(
    "/participation/{participant_id}/chess_com/verify",
    response_model=bool,
)
def verify_chess_com_evidence(
    participant_id: str,
    request: ChessComEvidenceVerificationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> bool:
    participant = db.scalar(
        select(ChallengeParticipant)
        .where(
            ChallengeParticipant.id == participant_id,
            ChallengeParticipant.user_id == current_user.id,
        )
        .with_for_update()
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participation not found.")
    challenge = db.get(Challenge, participant.challenge_id)
    if challenge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found.")

    config = verification_config(challenge)
    provider = config.get("provider") or {}
    if verification_kind(challenge) != "EXTERNAL_ACCOUNT" or provider.get("id") != "chess_com":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="This challenge does not use Chess.com verification.")

    existing_submission = db.scalar(
        select(EvidenceSubmission)
        .where(EvidenceSubmission.participant_id == participant.id)
        .order_by(EvidenceSubmission.submitted_at.desc())
    )
    if existing_submission is not None:
        if existing_submission.status == "VERIFIED":
            return True
        if existing_submission.status in {"PENDING", "PROCESSING"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence is already awaiting review.")
    if participant.status not in {"ACCEPTED", "IN_PROGRESS", "PAUSED"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence can only be submitted for an active challenge attempt.",
        )

    requirements = _chess_com_requirements(challenge, config)
    try:
        profile = fetch_profile(request.chess_com_user_id)
    except ChessComError as error:
        raise _chess_com_error(error) from error
    account = db.scalar(
        select(ExternalAccountConnection)
        .where(
            ExternalAccountConnection.user_id == current_user.id,
            ExternalAccountConnection.provider_id == "chess_com",
        )
        .with_for_update()
    )
    already_linked = account is not None and account.provider_user_id == profile.player_id
    expected_location = current_user.username_normalized
    location_matches = (
        expected_location is not None
        and (profile.location or "").strip().casefold() == expected_location.casefold()
    )
    if not location_matches and not already_linked:
        return False

    existing_owner = db.scalar(
        select(ExternalAccountConnection)
        .where(
            ExternalAccountConnection.provider_id == "chess_com",
            ExternalAccountConnection.provider_user_id == profile.player_id,
        )
        .with_for_update()
    )
    if existing_owner is not None and existing_owner.user_id != current_user.id:
        return False

    try:
        rating = fetch_rapid_rating(profile.username)
    except ChessComError as error:
        raise _chess_com_error(error) from error

    requirement_results = []
    for requirement in requirements:
        expected = requirement["value"]
        operator = requirement.get("operator", "AT_LEAST")
        requirement_results.append(
            rating.value >= expected if operator == "AT_LEAST"
            else rating.value <= expected if operator == "AT_MOST"
            else rating.value == expected
        )
    if not all(requirement_results):
        return False

    owner = db.get(User, current_user.id)
    if owner is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence owner not found.")
    now = datetime.utcnow()
    if account is None:
        account = ExternalAccountConnection(
            user_id=current_user.id,
            provider_id="chess_com",
            provider_user_id=profile.player_id,
            username=profile.username,
            avatar_url=profile.avatar_url,
            verified_at=now,
            rapid_rating=rating.value,
            rapid_rating_observed_at=rating.observed_at,
            refreshed_at=now,
        )
        db.add(account)
    else:
        account.provider_user_id = profile.player_id
        account.username = profile.username
        account.avatar_url = profile.avatar_url
        account.verified_at = now
        account.rapid_rating = rating.value
        account.rapid_rating_observed_at = rating.observed_at
        account.refreshed_at = now

    submission = EvidenceSubmission(
        challenge_id=challenge.id,
        participant_id=participant.id,
        user_id=current_user.id,
        verification_kind="EXTERNAL_ACCOUNT",
        provider_id="chess_com",
        provider_account_id=profile.player_id,
        provider_metric="rapid_rating",
        provider_value=rating.value,
        provider_observed_at=rating.observed_at,
        status="PENDING",
    )
    db.add(submission)
    db.flush()
    db.add(
        EvidenceItem(
            submission_id=submission.id,
            evidence_type="ACCOUNT_CONNECTION",
            text_content=profile.username,
        )
    )
    submission.reviewed_at = now
    submission.review_reason = "Automatically verified by Chess.com."
    notifications = _complete_evidence_submission(
        db,
        submission,
        participant,
        challenge,
        owner,
        actor=None,
    )
    purge_evidence_content(db, submission)
    db.add_all(notifications)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_owner = db.scalar(
            select(ExternalAccountConnection).where(
                ExternalAccountConnection.provider_id == "chess_com",
                ExternalAccountConnection.provider_user_id == profile.player_id,
                ExternalAccountConnection.user_id != current_user.id,
            )
        )
        if existing_owner is not None:
            return False
        raise
    except SQLAlchemyError:
        db.rollback()
        raise
    for notification in notifications:
        send_notification_push(db, notification)
    return True


@router.post("/participation/{participant_id}/upload-url")
def create_evidence_upload_url(
    participant_id: str,
    file_name: str,
    content_type: str,
    file_size: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, str | int]:
    participant = get_owned_participation(participant_id, db, current_user)
    challenge = db.get(Challenge, participant.challenge_id)
    if challenge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found.")
    if verification_kind(challenge) != "VIDEO_UPLOAD":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="This challenge does not accept video uploads.")
    if participant.status not in {"ACCEPTED", "IN_PROGRESS", "PAUSED"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence can only be submitted for an active challenge attempt.")
    if db.scalar(
        select(EvidenceSubmission.id).where(
            EvidenceSubmission.participant_id == participant.id,
            EvidenceSubmission.status.in_(("PENDING", "PROCESSING", "VERIFIED")),
        )
    ) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence was already submitted.")
    maximum, allowed_types = _video_upload_details(challenge)
    if file_size <= 0 or file_size > maximum:
        raise HTTPException(status_code=422, detail="The uploaded file exceeds the challenge size limit.")
    if content_type not in allowed_types:
        raise HTTPException(status_code=422, detail="The uploaded file type is not allowed for this challenge.")
    extension = PurePosixPath(file_name).suffix.lower()
    key = f"challenges/{challenge.id}/users/{current_user.id}/{uuid.uuid4().hex}{extension}"
    return {
        "upload_url": create_upload_url(
            key,
            settings.r2_evidence_bucket,
            content_type,
        ),
        "storage_key": key,
        "expires_in": 900,
        "max_file_size_bytes": maximum,
    }


def get_owned_participation(
    participant_id: str, db: Session, current_user: User
) -> ChallengeParticipant:
    participant = db.scalar(
        select(ChallengeParticipant).where(
            ChallengeParticipant.id == participant_id,
            ChallengeParticipant.user_id == current_user.id,
        )
    )
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participation not found.")
    return participant


def get_submission(submission_id: str, db: Session, current_user: User) -> EvidenceSubmission:
    submission = db.get(EvidenceSubmission, submission_id)
    if submission is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence submission not found.",
        )
    if not current_user.is_admin and submission.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence submission not found.",
        )
    return submission


def evidence_reward_values(
    submission: EvidenceSubmission,
    db: Session,
) -> tuple[int, int | None]:
    aura_rewarded = submission.aura_rewarded
    day_streak = submission.day_streak_at_completion
    if submission.status == "VERIFIED":
        if aura_rewarded == 0:
            aura_rewarded = db.scalar(
                select(AuraTransaction.amount).where(
                    AuraTransaction.reference_type == "EVIDENCE_SUBMISSION",
                    AuraTransaction.reference_id == submission.id,
                )
            ) or 0
        if day_streak is None:
            owner = db.get(User, submission.user_id)
            day_streak = owner.day_streak if owner else None
    return aura_rewarded, day_streak


def evidence_response(
    submission: EvidenceSubmission,
    db: Session,
    include_text_content: bool = False,
) -> EvidenceResponse:
    items = list(
        db.scalars(
            select(EvidenceItem)
            .where(EvidenceItem.submission_id == submission.id)
            .order_by(EvidenceItem.created_at.asc())
        ).all()
    )
    item = items[0] if items else None
    aura_rewarded, day_streak = evidence_reward_values(submission, db)
    file_url = None
    if item:
        file_url = (
            private_blob_url(item.storage_key, settings.r2_evidence_bucket)
            if item.storage_key
            else item.external_url
        )
    return EvidenceResponse(
        id=submission.id,
        challenge_id=submission.challenge_id,
        participant_id=submission.participant_id,
        user_id=submission.user_id,
        status=submission.status,
        explanation=submission.explanation,
        submitted_at=submission.submitted_at,
        reviewed_at=submission.reviewed_at,
        items=[
            EvidenceItemResponse(
                id=item.id,
                evidence_type=item.evidence_type,
                text_content=item.text_content if include_text_content else None,
                content_type=item.content_type,
                file_size=item.file_size,
                video_url=(
                    private_blob_url(item.storage_key, settings.r2_evidence_bucket)
                    if item.storage_key
                    else None
                ),
            )
            for item in items
        ],
        verification_kind=submission.verification_kind,
        provider_id=submission.provider_id,
        provider_metric=submission.provider_metric,
        provider_value=submission.provider_value,
        provider_observed_at=submission.provider_observed_at,
        file_url=file_url,
        file_name=item.file_name if item else None,
        mime_type=item.content_type if item else None,
        review_reason=submission.review_reason,
        day_streak=day_streak,
        aura_rewarded=aura_rewarded,
    )


def purge_evidence_content(db: Session, submission: EvidenceSubmission) -> None:
    items = list(
        db.scalars(
            select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)
        ).all()
    )
    try:
        for item in items:
            if item.storage_key:
                delete_blob(item.storage_key, settings.r2_evidence_bucket)
    except HTTPException:
        db.rollback()
        raise

    for item in items:
        db.delete(item)
    submission.explanation = None
    submission.provider_account_id = None
    submission.provider_metric = None
    submission.provider_value = None
    submission.provider_observed_at = None


async def _file_size(file: UploadFile, maximum: int) -> int:
    if file.size is not None:
        return file.size
    content = await file.read(maximum + 1)
    await file.seek(0)
    return len(content)


async def _video_duration_seconds(file: UploadFile) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    content = await file.read()
    await file.seek(0)
    try:
        with tempfile.NamedTemporaryFile(suffix=".video") as temporary:
            temporary.write(content)
            temporary.flush()
            result = subprocess.run(
                [
                    ffprobe,
                    "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    temporary.name,
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if result.returncode != 0:
        return None
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


@router.post(
    "/participation/{participant_id}",
    response_model=EvidenceCreatedResponse,
    status_code=status.HTTP_201_CREATED,
)
async def submit_evidence(
    participant_id: str,
    explanation: str | None = Form(default=None, max_length=5000),
    text_content: str | None = Form(default=None, max_length=20000),
    external_url: str | None = Form(default=None, max_length=2048),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    uploaded_key: str | None = Form(default=None),
    uploaded_file_name: str | None = Form(default=None),
    uploaded_content_type: str | None = Form(default=None),
    uploaded_file_size: int | None = Form(default=None),
) -> EvidenceCreatedResponse:
    if not isinstance(uploaded_key, str):
        uploaded_key = None
    if not isinstance(uploaded_file_name, str):
        uploaded_file_name = None
    if not isinstance(uploaded_content_type, str):
        uploaded_content_type = None
    if not isinstance(uploaded_file_size, int):
        uploaded_file_size = None
    participant = get_owned_participation(participant_id, db, current_user)
    challenge = db.get(Challenge, participant.challenge_id)
    if challenge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Challenge not found.")
    kind = verification_kind(challenge)
    config = verification_config(challenge)
    if participant.status not in {"ACCEPTED", "IN_PROGRESS", "PAUSED"} and not (
        kind == "SELF_REPORTED" and participant.completion_status == "READY_FOR_PROOF"
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence can only be submitted for an active challenge attempt.",
        )
    if db.scalar(
        select(EvidenceSubmission.id).where(
            EvidenceSubmission.participant_id == participant.id,
            EvidenceSubmission.status.in_(("PENDING", "PROCESSING", "VERIFIED")),
        )
    ) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence was already submitted.")

    evidence_config = config["evidence"]
    requires_file = evidence_config.get("requires_file", False)
    requires_explanation = evidence_config.get("requires_explanation", False)
    if requires_file and file is None and uploaded_key is None:
        raise HTTPException(status_code=422, detail="A video file is required for this challenge.")
    if requires_explanation and not explanation:
        raise HTTPException(status_code=422, detail="An explanation is required for this challenge.")
    if kind == "SELF_REPORTED" and not (explanation or text_content or external_url or file):
        raise HTTPException(status_code=422, detail="Provide evidence or an explanation.")

    connection = None
    provider_id = None
    provider_account_id = None
    provider_metric = None
    provider_value = None
    provider_observed_at = None
    if kind == "EXTERNAL_ACCOUNT":
        provider_id = config["provider"]["id"]
        connection = db.scalar(
            select(ExternalAccountConnection).where(
                ExternalAccountConnection.user_id == current_user.id,
                ExternalAccountConnection.provider_id == provider_id,
            )
        )
        if connection is None:
            raise HTTPException(status_code=409, detail="Connect the required external account first.")
        provider_account_id = connection.provider_user_id
        requirements = config.get("requirements") or challenge.requirements or []
        requires_rapid_rating = any(
            requirement.get("metric_key", requirement.get("key")) == "rapid_rating"
            for requirement in requirements
        )
        if requires_rapid_rating:
            now = datetime.utcnow()
            cache_valid = (
                connection.rapid_rating is not None
                and connection.rapid_rating_observed_at is not None
                and connection.refreshed_at is not None
                and connection.refreshed_at >= now - timedelta(
                    minutes=settings.chess_com_rating_cache_minutes
                )
            )
            if cache_valid:
                provider_value = connection.rapid_rating
                provider_observed_at = connection.rapid_rating_observed_at
            else:
                try:
                    rating = fetch_rapid_rating(connection.username)
                except ChessComError as error:
                    raise HTTPException(
                        status_code=502,
                        detail="Chess.com rapid rating could not be verified.",
                    ) from error
                provider_value = rating.value
                provider_observed_at = rating.observed_at
                connection.rapid_rating = rating.value
                connection.rapid_rating_observed_at = rating.observed_at
                connection.refreshed_at = now
            provider_metric = "rapid_rating"
            for requirement in requirements:
                if requirement.get("metric_key", requirement.get("key")) != "rapid_rating":
                    continue
                expected = requirement.get("value")
                operator = requirement.get("operator", "AT_LEAST")
                passes = (
                    provider_value >= expected if operator == "AT_LEAST"
                    else provider_value <= expected if operator == "AT_MOST"
                    else provider_value == expected if operator == "EXACTLY"
                    else False
                )
                if not passes:
                    raise HTTPException(
                        status_code=409,
                        detail="The verified Chess.com rating does not satisfy this challenge.",
                    )

    storage_key = None
    file_size = None
    normalized_content_type = None
    file_name = None
    if uploaded_key is not None:
        expected_prefix = f"challenges/{challenge.id}/users/{current_user.id}/"
        if not uploaded_key.startswith(expected_prefix):
            raise HTTPException(status_code=422, detail="The uploaded file is invalid.")
        if kind != "VIDEO_UPLOAD" or not uploaded_file_name or not uploaded_content_type:
            raise HTTPException(status_code=422, detail="Video upload metadata is required.")
        maximum = evidence_config.get("max_file_size_bytes") or MAX_VIDEO_UPLOAD_BYTES
        allowed_mime_types = set(evidence_config.get("allowed_mime_types") or VIDEO_CONTENT_TYPES)
        if uploaded_content_type not in allowed_mime_types:
            raise HTTPException(status_code=422, detail="The uploaded file type is not allowed for this challenge.")
        actual_size, actual_content_type = blob_metadata(uploaded_key, settings.r2_evidence_bucket)
        if actual_size <= 0 or actual_size > maximum or (
            uploaded_file_size is not None and actual_size != uploaded_file_size
        ):
            raise HTTPException(status_code=422, detail="The uploaded file exceeds the challenge size limit.")
        if actual_content_type and actual_content_type != uploaded_content_type:
            raise HTTPException(status_code=422, detail="The uploaded file type is not allowed for this challenge.")
        storage_key = uploaded_key
        file_name = uploaded_file_name
        file_size = actual_size
        normalized_content_type = uploaded_content_type
    elif file is not None:
        file_name = file.filename
        normalized_content_type = file.content_type or mimetypes.guess_type(file.filename or "")[0]
        allowed_mime_types = set(evidence_config.get("allowed_mime_types") or [])
        allowed_types = allowed_mime_types or (VIDEO_CONTENT_TYPES if kind == "VIDEO_UPLOAD" else None)
        if allowed_types and normalized_content_type not in allowed_types:
            raise HTTPException(status_code=422, detail="The uploaded file type is not allowed for this challenge.")
        maximum = evidence_config.get("max_file_size_bytes") or MAX_VIDEO_UPLOAD_BYTES
        file_size = await _file_size(file, maximum)
        if file_size > maximum:
            raise HTTPException(status_code=422, detail="The uploaded file exceeds the challenge size limit.")
        if kind == "VIDEO_UPLOAD":
            duration = await _video_duration_seconds(file)
            max_duration = evidence_config.get("max_duration_seconds")
            if duration is not None and max_duration is not None and duration > max_duration:
                raise HTTPException(status_code=422, detail="The uploaded video exceeds the duration limit.")
        if kind == "VIDEO_UPLOAD":
            storage_key = await upload_blob(
                file,
                f"challenges/{challenge.id}/users/{current_user.id}",
                bucket=settings.r2_evidence_bucket,
                public_url="",
                return_key=True,
                max_upload_bytes=maximum,
                allowed_content_types=allowed_types or VIDEO_CONTENT_TYPES,
            )
        else:
            storage_key = await upload_blob(
                file,
                f"challenges/{challenge.id}/users/{current_user.id}",
                bucket=settings.r2_evidence_bucket,
                public_url="",
                return_key=True,
            )

    submission_status = "PENDING"
    submission = EvidenceSubmission(
        challenge_id=participant.challenge_id,
        participant_id=participant.id,
        user_id=current_user.id,
        explanation=explanation,
        verification_kind=kind,
        provider_id=provider_id,
        provider_account_id=provider_account_id,
        provider_metric=provider_metric,
        provider_value=provider_value,
        provider_observed_at=provider_observed_at,
        status=submission_status,
    )
    db.add(submission)
    db.flush()
    db.add(
        EvidenceItem(
            submission_id=submission.id,
            evidence_type="VIDEO" if kind == "VIDEO_UPLOAD" else (
                "ACCOUNT_CONNECTION" if kind == "EXTERNAL_ACCOUNT" else "TEXT"
            ),
            text_content=text_content,
            external_url=external_url,
            storage_key=storage_key,
            file_name=file_name,
            content_type=normalized_content_type,
            file_size=file_size,
        )
    )
    participant.status = "SUBMITTED"
    participant.completion_status = "NOT_COMPLETED"
    participant.verification_status = "PENDING"
    participant.completed_at = None
    participant.last_activity_at = datetime.utcnow()
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise
    db.refresh(submission)
    return EvidenceCreatedResponse(id=submission.id, status=submission.status)


@router.get(
    "/status/{challenge_id}",
    response_model=EvidenceSubmissionStatusResponse,
)
def get_evidence_submission_status(
    challenge_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceSubmissionStatusResponse:
    submission_exists = db.scalar(
        select(EvidenceSubmission.id)
        .join(
            ChallengeParticipant,
            ChallengeParticipant.id == EvidenceSubmission.participant_id,
        )
        .where(
            ChallengeParticipant.user_id == current_user.id,
            ChallengeParticipant.challenge_id == challenge_id,
            EvidenceSubmission.user_id == current_user.id,
            EvidenceSubmission.status.in_(("PENDING", "PROCESSING", "VERIFIED")),
        )
    ) is not None
    return EvidenceSubmissionStatusResponse(has_submitted=submission_exists)


@router.get("/admin/active", response_model=EvidenceSubmissionListResponse)
def get_active_evidence_submissions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceSubmissionListResponse:
    if not current_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    active_statuses = ("PENDING", "PROCESSING")
    filters = (EvidenceSubmission.status.in_(active_statuses),)
    total = db.scalar(
        select(func.count()).select_from(EvidenceSubmission).where(*filters)
    ) or 0
    submissions = list(
        db.scalars(
            select(EvidenceSubmission)
            .where(*filters)
            .order_by(EvidenceSubmission.submitted_at.asc(), EvidenceSubmission.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return EvidenceSubmissionListResponse(
        items=[evidence_response(submission, db, include_text_content=True) for submission in submissions],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{submission_id}", response_model=EvidenceResponse)
def get_evidence(
    submission_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceResponse:
    submission = get_submission(submission_id, db, current_user)
    return evidence_response(submission, db, include_text_content=current_user.is_admin)


@router.get(
    "/{submission_id}/is-approved",
    response_model=EvidenceApprovalStatusResponse,
)
def get_evidence_approval_status(
    submission_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceApprovalStatusResponse:
    statement = select(EvidenceSubmission).where(EvidenceSubmission.id == submission_id)
    if not current_user.is_admin:
        statement = statement.where(EvidenceSubmission.user_id == current_user.id)
    submission = db.scalar(statement)
    if submission is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence submission not found.")
    aura_rewarded, day_streak = evidence_reward_values(submission, db)
    return EvidenceApprovalStatusResponse(
        is_approved=submission.status == "VERIFIED",
        note=submission.review_reason,
        aura_rewarded=aura_rewarded,
        day_streak=day_streak,
    )


def _complete_evidence_submission(
    db: Session,
    submission: EvidenceSubmission,
    participant: ChallengeParticipant,
    challenge: Challenge,
    owner: User,
    actor: User | None,
) -> list[Notification]:
    now = datetime.utcnow()
    submission.status = "VERIFIED"
    challenge.status = "PUBLISHED"
    challenge.visibility = "PUBLIC"
    if challenge.published_at is None:
        challenge.published_at = now
    participant.status = "COMPLETED"
    participant.completion_status = "COMPLETED"
    participant.verification_status = "VERIFIED"
    participant.completed_at = now
    participant.last_activity_at = now
    db.flush()
    refresh_day_streak(db, owner)
    submission.day_streak_at_completion = owner.day_streak
    db.add(Activity(user_id=submission.user_id, action="COMPLETED_CHALLENGE", challenge_id=challenge.id))
    if db.scalar(
        select(UserSkill).where(
            UserSkill.user_id == submission.user_id,
            UserSkill.source_challenge_id == challenge.id,
        )
    ) is None:
        db.add(
            UserSkill(
                user_id=submission.user_id,
                source_challenge_id=challenge.id,
                skill_name=challenge.title,
                verification_status="VERIFIED",
            )
        )

    existing_reward = db.scalar(
        select(AuraTransaction).where(
            AuraTransaction.reference_type == "EVIDENCE_SUBMISSION",
            AuraTransaction.reference_id == submission.id,
        )
    )
    if existing_reward is None:
        amount = calculate_aura(challenge)
        award_aura(
            db,
            owner,
            amount,
            "Approved challenge evidence",
            reference_type="EVIDENCE_SUBMISSION",
            reference_id=submission.id,
        )
        submission.aura_rewarded = amount
        db.add(Activity(user_id=submission.user_id, action="EARNED_AURA", challenge_id=challenge.id))
    else:
        submission.aura_rewarded = existing_reward.amount

    notifications = [
        Notification(
            user_id=owner.id,
            notification_type="EVIDENCE_APPROVED",
            title="Evidence approved",
            body=f"Your evidence for {challenge.title} was approved.",
            actor_id=actor.id if actor else None,
            actor_username=actor.username if actor else "NerdMaxxing",
            actor_name=actor.display_name if actor else "NerdMaxxing",
            challenge_id=challenge.id,
            challenge_slug=challenge.slug,
            challenge_title=challenge.title,
            submission_id=submission.id,
            aura_rewarded=submission.aura_rewarded,
            day_streak=submission.day_streak_at_completion,
        )
    ]
    follower_ids = db.scalars(
        select(UserFollow.follower_id).where(UserFollow.following_id == owner.id)
    ).all()
    actor_name = owner.username or owner.display_name or "Someone"
    notifications.extend(
        Notification(
            user_id=follower_id,
            notification_type="FOLLOWING_CHALLENGE_COMPLETED",
            title="Challenge completed",
            body=f"{actor_name} completed {challenge.title}.",
            actor_id=owner.id,
            actor_username=owner.username,
            actor_name=owner.display_name,
            challenge_id=challenge.id,
            challenge_slug=challenge.slug,
            challenge_title=challenge.title,
        )
        for follower_id in follower_ids
        if follower_id != owner.id
    )
    return notifications


@router.post("/{submission_id}/verify", response_model=EvidenceResponse)
def verify_evidence(
    submission_id: str,
    request: EvidenceVerificationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> EvidenceResponse:
    if not current_user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
    submission = db.scalar(
        select(EvidenceSubmission)
        .where(EvidenceSubmission.id == submission_id)
        .with_for_update()
    )
    if submission is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence submission not found.")
    if submission.status not in {"PENDING", "PROCESSING"}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Evidence is no longer awaiting review.")
    participant = db.get(ChallengeParticipant, submission.participant_id)
    challenge = db.get(Challenge, submission.challenge_id)
    if participant is None or challenge is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence submission context not found.")

    submission.reviewed_at = datetime.utcnow()
    submission.review_reason = request.note
    owner = db.get(User, submission.user_id)
    if owner is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence owner not found.")
    if request.decision == "APPROVE":
        notifications = _complete_evidence_submission(
            db,
            submission,
            participant,
            challenge,
            owner,
            actor=current_user,
        )
    else:
        notifications = []
        submission.status = "REJECTED"
        participant.status = "IN_PROGRESS"
        participant.completion_status = "INCOMPLETE"
        participant.verification_status = "REJECTED"
        participant.completed_at = None
        participant.last_activity_at = datetime.utcnow()
        notifications.append(
            Notification(
                user_id=owner.id,
                notification_type="EVIDENCE_REJECTED",
                title="Evidence rejected",
                body=f"Your evidence for {challenge.title} was rejected. See the review note for details.",
                actor_id=current_user.id,
                actor_username=current_user.username,
                actor_name=current_user.display_name,
                challenge_id=challenge.id,
                challenge_slug=challenge.slug,
                challenge_title=challenge.title,
            )
        )

    purge_evidence_content(db, submission)
    db.add_all(notifications)
    db.commit()
    db.refresh(submission)
    for notification in notifications:
        send_notification_push(db, notification)
    return evidence_response(submission, db, include_text_content=True)


@router.delete("/{submission_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_evidence(
    submission_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    submission = db.get(EvidenceSubmission, submission_id)
    if submission is None or (submission.user_id != current_user.id and not current_user.is_admin):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence submission not found.")
    items = list(db.scalars(select(EvidenceItem).where(EvidenceItem.submission_id == submission.id)).all())
    for item in items:
        if item.storage_key:
            delete_blob(item.storage_key, settings.r2_evidence_bucket)
        db.delete(item)
    participant = db.get(ChallengeParticipant, submission.participant_id)
    if participant and participant.status == "SUBMITTED":
        participant.status = "IN_PROGRESS"
        participant.verification_status = "NOT_SUBMITTED"
    db.delete(submission)
    db.commit()