"""
Pydantic request models for API boundary validation.

Use `parse_body` to validate incoming JSON payloads at route boundaries.
Models use `extra='ignore'` so forward-compatible: unknown fields are
silently ignored rather than causing validation errors.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from flask import Response, jsonify
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


def parse_body(
    cls: type[BaseModel],
    payload: dict[str, Any],
) -> tuple[BaseModel, None] | tuple[None, tuple[Response, int]]:
    """Validate *payload* against *cls*.

    Returns ``(model_instance, None)`` on success, or
    ``(None, (json_response, 400))`` on validation failure.
    """
    try:
        return cls.model_validate(payload), None
    except ValidationError as exc:
        msgs = '; '.join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
            for e in exc.errors()
        )
        return None, (jsonify({'error': msgs}), 400)


class SeasonRankPointTableRequest(BaseModel):
    byPlace: list[int] = Field(default_factory=list)
    ranges: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {'extra': 'ignore'}


class SeasonRankPointsRequest(BaseModel):
    tour_overall: SeasonRankPointTableRequest | None = None
    tour_stage: SeasonRankPointTableRequest | None = None
    monument: SeasonRankPointTableRequest | None = None
    wt_classic: SeasonRankPointTableRequest | None = None

    model_config = {'extra': 'ignore'}


class DefaultCategoryRowRequest(BaseModel):
    category: str = ''
    laps: int | None = None

    model_config = {'extra': 'ignore'}


class DefaultEventConfigRowRequest(BaseModel):
    customCategory: str = ''
    laps: int | None = None

    model_config = {'extra': 'ignore'}


class DefaultRaceGroupCategoryRequest(BaseModel):
    category: str = ''

    model_config = {'extra': 'ignore'}


class DefaultRaceGroupRequest(BaseModel):
    id: str = ''
    name: str = ''
    categories: list[DefaultRaceGroupCategoryRequest] = Field(default_factory=list)
    laps: int | None = None

    model_config = {'extra': 'ignore'}


class LeagueSettingsRequest(BaseModel):
    name: str | None = None
    finishPoints: list[int] = Field(default_factory=list)
    sprintPoints: list[int] = Field(default_factory=list)
    leagueRankPoints: list[int] = Field(default_factory=list)
    bestRacesCount: int = 5
    gracePeriod: int | None = None
    seasonStart: str | None = None
    seasonRankPoints: SeasonRankPointsRequest | None = None
    seasonBestResultsCount: int | None = None
    weightVerificationValidDays: int | None = None
    # Season race defaults (template only; race docs unchanged)
    defaultEventMode: Literal['single', 'multi', 'grouped'] | None = None
    defaultSingleCategories: list[DefaultCategoryRowRequest] | None = None
    defaultEventConfiguration: list[DefaultEventConfigRowRequest] | None = None
    defaultRaceGroups: list[DefaultRaceGroupRequest] | None = None

    model_config = {'extra': 'ignore'}


class JerseyUnlockRequest(BaseModel):
    jerseySignature: int
    jerseyName: str = ''
    imageName: str = ''
    imageUrl: str | None = None
    minLevel: int | None = None
    unlockCode: str | None = None
    codeStatus: Literal['working', 'expired', 'unverified'] | None = None
    codeCheckedAt: str | None = None
    notes: str | None = None

    model_config = {'extra': 'ignore'}


class ClassificationJerseyRequest(BaseModel):
    jerseySignature: int
    jerseyName: str = ''
    imageName: str = ''
    imageUrl: str | None = None

    model_config = {'extra': 'ignore'}


class ClassificationJerseysSaveRequest(BaseModel):
    individual: ClassificationJerseyRequest | None = None
    sprint: ClassificationJerseyRequest | None = None
    kom: ClassificationJerseyRequest | None = None

    model_config = {'extra': 'ignore'}


class JerseyUnlocksSaveRequest(BaseModel):
    jerseyUnlocks: list[JerseyUnlockRequest] = Field(default_factory=list)

    model_config = {'extra': 'ignore'}


class ClubKitPinRequest(BaseModel):
    club: str
    jerseySignature: int
    jerseyName: str = ''
    imageName: str = ''
    imageUrl: str | None = None
    notes: str | None = None

    @field_validator('club')
    @classmethod
    def _club_non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('club is required')
        return v

    model_config = {'extra': 'ignore'}


class ClubKitUnpinRequest(BaseModel):
    club: str

    @field_validator('club')
    @classmethod
    def _club_non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('club is required')
        return v

    model_config = {'extra': 'ignore'}


class StageRaceCreateRequest(BaseModel):
    name: str
    seasonClass: Literal['tour', 'monument', 'wt_classic', 'special']
    divisionRating: Literal['league', 'velo2'] = 'league'
    bestRacesCount: int = 1

    @field_validator('name')
    @classmethod
    def _name_non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('name is required')
        return v

    @field_validator('bestRacesCount')
    @classmethod
    def _best_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError('bestRacesCount must be >= 1')
        return v

    model_config = {'extra': 'ignore'}


class StageRaceUpdateRequest(BaseModel):
    name: str | None = None
    seasonClass: Literal['tour', 'monument', 'wt_classic', 'special'] | None = None
    divisionRating: Literal['league', 'velo2'] | None = None
    bestRacesCount: int | None = None

    @field_validator('bestRacesCount')
    @classmethod
    def _best_positive(cls, v: int | None) -> int | None:
        if v is not None and v < 1:
            raise ValueError('bestRacesCount must be >= 1')
        return v

    model_config = {'extra': 'ignore'}


class StageRaceStagesRequest(BaseModel):
    """Replace stage attachment/order for an event."""
    stages: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {'extra': 'ignore'}


class SendEmailRequest(BaseModel):
    userIds: list[str] = Field(default_factory=list)
    zwiftIds: list[str] = Field(default_factory=list)
    subject: str
    message: str
    sendMode: Literal['individual', 'campaign', 'group'] = 'individual'
    recipientMode: Literal['to', 'cc', 'bcc'] = 'bcc'
    manualTo: str = ''
    manualCc: str = ''
    manualBcc: str = ''

    @field_validator('subject')
    @classmethod
    def _subject_single_line(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('subject is required')
        if '\r' in v or '\n' in v:
            raise ValueError('subject must be a single line')
        return v

    @field_validator('message')
    @classmethod
    def _message_non_empty(cls, v: str) -> str:
        if not v:
            raise ValueError('message is required')
        return v

    model_config = {'extra': 'ignore'}


# ── users_profile_routes models ───────────────────────────────────────────────

class SignupRequest(BaseModel):
    name: str | None = None
    zwiftId: str | None = None
    club: str = ''
    trainer: str = ''
    draft: bool = False
    acceptedCoC: bool = False
    acceptedDataPolicy: bool = False
    acceptedPublicResults: bool = False
    dataPolicyVersion: str | None = None
    publicResultsConsentVersion: str | None = None

    model_config = ConfigDict(extra='ignore')


class UpdateConsentsRequest(BaseModel):
    acceptedDataPolicy: bool = False
    acceptedPublicResults: bool = False
    dataPolicyVersion: str | None = None
    publicResultsConsentVersion: str | None = None

    model_config = ConfigDict(extra='ignore')


class DualRecordingOptInRequest(BaseModel):
    enabled: bool

    model_config = ConfigDict(extra='ignore')


class DualRecordingMethodRequest(BaseModel):
    method: str

    @field_validator('method')
    @classmethod
    def _method_known(cls, value: str) -> str:
        if value not in {'direct', 'strava', 'upload'}:
            raise ValueError('method must be direct, strava, or upload')
        return value

    model_config = ConfigDict(extra='ignore')


class WeightValidDaysRequest(BaseModel):
    days: int = 30

    @field_validator('days')
    @classmethod
    def _days_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError('days must be >= 1')
        return v

    model_config = ConfigDict(extra='ignore')


class SelectCategoryRequest(BaseModel):
    category: str = ''

    model_config = ConfigDict(extra='ignore')


class MarkNewsReadRequest(BaseModel):
    postId: str = ''

    @field_validator('postId')
    @classmethod
    def _post_id_non_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError('postId is required')
        return v

    model_config = ConfigDict(extra='ignore')


# ── admin_trainers models ─────────────────────────────────────────────────────

class CreateTrainerRequest(BaseModel):
    name: str
    status: str = 'approved'
    dualRecordingRequired: bool = False

    model_config = ConfigDict(extra='ignore')


class UpdateTrainerRequest(BaseModel):
    name: str | None = None
    status: str | None = None
    dualRecordingRequired: bool | None = None

    model_config = ConfigDict(extra='ignore')


class RequestTrainerRequest(BaseModel):
    trainerName: str
    requesterName: str = ''

    model_config = ConfigDict(extra='ignore')


class ApproveTrainerRequest(BaseModel):
    dualRecordingRequired: bool = False

    model_config = ConfigDict(extra='ignore')


# ── verification models ───────────────────────────────────────────────────────

class TriggerVerificationRequest(BaseModel):
    percentage: int = 5
    deadlineDays: int = 2
    raceId: str | None = None

    model_config = ConfigDict(extra='ignore')


class SubmitVerificationRequest(BaseModel):
    videoLink: str
    weighInDate: str

    @field_validator('weighInDate')
    @classmethod
    def _weigh_in_date_iso(cls, v: str) -> str:
        v = (v or '').strip()
        if len(v) < 10:
            raise ValueError('weighInDate is required (YYYY-MM-DD)')
        try:
            date.fromisoformat(v[:10])
        except ValueError as exc:
            raise ValueError('weighInDate must be YYYY-MM-DD') from exc
        return v[:10]

    model_config = ConfigDict(extra='ignore')


class ReviewVerificationRequest(BaseModel):
    userId: str
    action: Literal['approve', 'reject']
    reason: str = ''
    weighInDate: str | None = None

    @field_validator('weighInDate')
    @classmethod
    def _optional_weigh_in_date(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        try:
            date.fromisoformat(v[:10])
        except ValueError as exc:
            raise ValueError('weighInDate must be YYYY-MM-DD') from exc
        return v[:10]

    model_config = ConfigDict(extra='ignore')
