from datetime import datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class EvidenceItemResponse(BaseModel):
    id: str
    evidence_type: str
    text_content: str | None = None
    content_type: str | None
    file_size: int | None
    video_url: str | None


class EvidenceSubmissionStatusResponse(BaseModel):
    has_submitted: bool


class EvidenceCreatedResponse(BaseModel):
    id: str
    status: str


class TextEvidenceSubmissionRequest(BaseModel):
    text_content: str = Field(min_length=1, max_length=20000)
    explanation: str | None = Field(default=None, max_length=5000)


class ChessComEvidenceVerificationRequest(BaseModel):
    chess_com_user_id: str = Field(
        min_length=3,
        max_length=25,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{2,24}$",
    )


class EvidenceApprovalStatusResponse(BaseModel):
    is_approved: bool
    note: str | None = None
    aura_rewarded: int = 0
    day_streak: int | None = None


class EvidenceVerificationRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT"]
    note: str | None = Field(default=None, max_length=5000)


class EvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    challenge_id: str
    participant_id: str
    user_id: str
    status: str
    explanation: str | None
    submitted_at: datetime
    reviewed_at: datetime | None
    items: list[EvidenceItemResponse] = Field(default_factory=list)
    verification_kind: str = "SELF_REPORTED"
    provider_id: str | None = None
    provider_metric: str | None = None
    provider_value: int | None = None
    provider_observed_at: datetime | None = None
    file_url: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    review_reason: str | None = None
    day_streak: int | None = None
    aura_rewarded: int = 0


class EvidenceSubmissionListResponse(BaseModel):
    items: list[EvidenceResponse]
    total: int
    limit: int
    offset: int