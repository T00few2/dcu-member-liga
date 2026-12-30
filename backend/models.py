"""
Domain model types for the DCU liga backend.

All structures are TypedDict so they are compatible with Firestore dicts and
require zero runtime overhead. Use these for static analysis (mypy/pyright)
rather than for runtime validation.

Firestore boundary note: .to_dict() returns dict[str, Any]. Cast or assert
to the appropriate TypedDict at the point where you first access the data.
"""
from __future__ import annotations

from typing import Any, Literal, TypedDict


# ---------------------------------------------------------------------------
# Primitive aliases
# ---------------------------------------------------------------------------

SegmentType = Literal['sprint', 'split']
RaceType = Literal['scratch', 'points', 'time-trial']
RegistrationStatus = Literal['draft', 'complete']
VerificationStatus = Literal['none', 'pending', 'submitted', 'approved', 'rejected']
EventMode = Literal['single', 'multi', 'grouped']
CategoryStatus = Literal['ok', 'grace', 'over']


# ---------------------------------------------------------------------------
# Sprint / segment
# ---------------------------------------------------------------------------

class SprintConfig(TypedDict, total=False):
    """A sprint or split segment as stored in race configuration."""
    id: str | int       # Zwift Segment ID
    key: str            # Computed key used as dict key; derived as f"{id}_{count}" if absent
    count: int          # Lap / crossing iteration (1-based)
    type: SegmentType
    name: str
    lap: int
    marker: str         # jersey marker: sprint, climb, or segment


class SprintDataEntry(TypedDict, total=False):
    """Per-rider, per-segment result stored in RiderResult.sprintData."""
    time: int       # Elapsed duration in milliseconds
    worldTime: int  # Zwift world-epoch timestamp in milliseconds
    avgPower: int
    rank: int       # 1-based crossing rank; 0 means DQ / not ranked


# ---------------------------------------------------------------------------
# Race results
# ---------------------------------------------------------------------------

class RaceSignupDoc(TypedDict, total=False):
    """Stored in races/{raceId}/signups/{zwiftId}."""
    zwiftId: str
    raceId: str
    zwiftUserId: str
    name: str
    club: str
    ligaCategory: str
    status: str  # 'pending' | 'registered' | 'failed'
    signedUpAt: str
    zwiftRegisteredAt: str
    subgroupId: str
    eventId: str
    lastError: str


class StreamRiderRegistration(TypedDict, total=False):
    """One race pen inside a league-wide stream rider."""
    status: str  # 'registered' | 'failed' | 'skipped'
    subgroupId: str
    eventId: str
    publicId: str
    raceName: str
    zwiftRegisteredAt: str
    lastError: str


class StreamRiderDoc(TypedDict, total=False):
    """Stored in streamRiders/{zwiftId}. Registered on every current and upcoming race; not a liga signup."""
    zwiftId: str
    publicId: str
    category: str
    status: str  # 'registered' | 'partial' | 'failed' | 'pending'
    addedAt: str
    registeredCount: int
    raceCount: int
    lastError: str
    registrations: dict[str, StreamRiderRegistration]


class DualRecordingVerification(TypedDict, total=False):
    """Stored in races/{raceId}/dr_verifications/{zwiftId}."""
    status: str           # 'passed' | 'failed' | 'missing_strava' | 'missing_activity' | 'error'
    passed: bool
    verifiedAt: str       # ISO-8601
    zwiftActivityId: str
    stravaActivityId: int | None
    failingMetrics: list[str]    # e.g. ['w1200', 'w300']
    source: str           # 'mandatory' | 'opt_in'
    recordingSource: str  # 'direct' | 'upload' | 'strava'
    comparison: dict[str, Any]  # cpDiff rows + avgPower for display


class RiderResult(TypedDict, total=False):
    """
    A single rider's result within a race category.

    Fields are total=False because the dict is built incrementally:
    ZwiftFetcher creates the base structure, RaceScorer populates the
    points fields, and both are stored in Firestore verbatim.
    """
    zwiftId: str
    name: str
    club: str
    finishTime: int       # Milliseconds; 0 means DNF
    finishRank: int       # 1-based; 0 means DNF or not ranked
    finishPoints: int
    sprintPoints: int
    totalPoints: int
    disqualified: bool
    declassified: bool
    flaggedCheating: bool
    flaggedSandbagging: bool
    criticalP: dict[str, Any]
    sprintData: dict[str, SprintDataEntry]
    sprintDetails: dict[str, int | float]   # points (sprint) or worldTime (split)
    isTestData: bool
    activityId: str                          # Zwift activity ID for this race event
    avgWatts: int                            # race-results sensorData.avgWatts (finishers)
    powerType: str                           # race-results sensorData.powerType
    raceStatus: str                          # FIN | DNF | WC | XFER
    categoryTransfer: bool
    transferFromCategory: str
    transferId: str


class FinishAuditIssue(TypedDict, total=False):
    """One derived-vs-official finish discrepancy."""
    type: str
    name: str
    zwiftId: str
    activityId: str
    category: str
    derivedFinishTime: int
    officialDuration: int
    deltaMs: int
    officialRank: int
    detail: str


class FinishAudit(TypedDict, total=False):
    """Audit of derived finish times against official race-results. Not scored."""
    status: str  # aligned | mismatch | unavailable
    summary: str
    checkedAt: str
    comparedCount: int
    alignedCount: int
    officialEntryCount: int
    subgroupCount: int
    issues: list[FinishAuditIssue]


# category label → ordered list of rider results
RaceResults = dict[str, list[RiderResult]]


# ---------------------------------------------------------------------------
# Race configuration (input to RaceScorer)
# ---------------------------------------------------------------------------

class CategoryConfig(TypedDict, total=False):
    """Per-category event source config (single-mode singleModeCategories entry)."""
    category: str
    sprints: list[SprintConfig]
    segmentType: SegmentType
    laps: int


class EventConfig(TypedDict, total=False):
    """Per-category event source config (multi-mode eventConfiguration entry)."""
    eventId: str
    eventSecret: str
    customCategory: str
    sprints: list[SprintConfig]
    segmentType: SegmentType
    laps: int
    startTime: str


class RaceGroupCategoryConfig(TypedDict, total=False):
    """Per-category config within a race group (grouped-mode)."""
    category: str
    sprints: list[SprintConfig]
    segmentType: SegmentType
    laps: int


class RaceGroup(TypedDict, total=False):
    """One group in grouped-mode: one Zwift event covering multiple categories."""
    id: str
    name: str
    eventId: str
    eventSecret: str
    categories: list[RaceGroupCategoryConfig]
    laps: int
    sprints: list[SprintConfig]
    segmentType: SegmentType
    startTime: str


class RaceConfig(TypedDict, total=False):
    """
    The dict passed into RaceScorer.calculate_results and LeagueEngine methods.
    Built by ResultsProcessor._get_category_config.
    """
    manualDQs: list[str]
    manualDeclassifications: list[str]
    manualExclusions: list[str]
    sprints: list[SprintConfig]
    segmentType: SegmentType
    # Segment ids whose first Zwift crossing is the pen lead-in, not race count 1.
    leadinSegmentIds: list[str]
    type: RaceType
    # Included so LeagueEngine can resolve category-specific sprint config
    eventMode: EventMode
    eventConfiguration: list[EventConfig]
    singleModeCategories: list[CategoryConfig]
    raceGroups: list[RaceGroup]
    startTime: str
    date: str


# ---------------------------------------------------------------------------
# League settings and standings
# ---------------------------------------------------------------------------

class SeasonRankPointTable(TypedDict, total=False):
    """One prestige table: exact places + optional place bands."""
    byPlace: list[int]
    ranges: list[dict[str, int]]  # {from, to, points}


class SeasonRankPoints(TypedDict, total=False):
    """league/settings.seasonRankPoints — prestige tables by contribution type."""
    tour_overall: SeasonRankPointTable
    tour_stage: SeasonRankPointTable
    monument: SeasonRankPointTable
    wt_classic: SeasonRankPointTable


class LigaCategoryDef(TypedDict, total=False):
    """One entry in league/settings.ligaCategories."""
    name: str
    upper: int | None
    requiresVerification: bool
    color: str  # Badge hex color, e.g. "#1d4ed8"


class JerseyUnlock(TypedDict, total=False):
    """league/settings.jerseyUnlocks row."""
    jerseySignature: int
    jerseyName: str
    imageName: str
    imageUrl: str | None
    minLevel: int | None
    unlockCode: str | None
    codeStatus: str
    codeCheckedAt: Any


class ClubKit(TypedDict, total=False):
    """league/settings.clubKits row."""
    club: str
    jerseySignature: int
    jerseyName: str
    imageName: str
    imageUrl: str | None
    assignment: str
    source: str
    minLevel: int | None
    unlockCode: str | None
    codeStatus: str | None
    notes: str | None


class LeagueSettings(TypedDict, total=False):
    """Document: league/settings."""
    schemaVersion: int
    name: str
    seasonStart: str        # ISO date string, e.g. "2025-03-01"
    gracePeriod: int        # Points above upper boundary before rider must move up (default 35)
    finishPoints: list[int]
    sprintPoints: list[int]
    leagueRankPoints: list[int]
    bestRacesCount: int  # Legacy flat-league best-X only
    seasonRankPoints: SeasonRankPoints
    seasonBestResultsCount: int  # Season best-X lines; 0/omit = all
    ligaCategories: list[LigaCategoryDef]
    jerseyUnlocks: list[JerseyUnlock]
    clubKits: list[ClubKit]
    classificationJerseys: dict[str, Any]


SeasonClass = Literal['tour', 'monument', 'wt_classic', 'special']
DivisionRating = Literal['league', 'velo2']
ResultsPhase = Literal['provisional', 'finalized']


class LeagueRaceResult(TypedDict, total=False):
    """One contribution line on a rider's standings entry."""
    raceId: str | None
    stageRaceId: str | None
    source: Literal['stage', 'gc']
    points: int


class ClassificationResultLine(TypedDict, total=False):
    """Sprint or KOM points from one race. Sum of all races, not best-X."""
    raceId: str
    points: int
    lastBannerPoints: int  # points on the last sprint or KOM banner of this race


class LeagueEntry(TypedDict, total=False):
    """A rider's aggregated entry in the league standings for one category."""
    zwiftId: str
    name: str
    totalPoints: int
    raceCount: int
    results: list[LeagueRaceResult]
    lastRacePoints: int
    lastRaceDate: Any   # datetime | None at runtime
    sprintPoints: int
    komPoints: int
    sprintResults: list[ClassificationResultLine]
    komResults: list[ClassificationResultLine]


# category label → ordered list of league entries
LeagueStandings = dict[str, list[LeagueEntry]]


class StageRaceDoc(TypedDict, total=False):
    """Document: stageRaces/{id} — season event (1…N stages)."""
    schemaVersion: int
    name: str
    seasonClass: SeasonClass
    divisionRating: DivisionRating  # special events only; default 'league'
    bestRacesCount: int
    resultsPhase: ResultsPhase
    standings: LeagueStandings  # Event GC (inner map)
    updatedAt: Any
    finalizedAt: Any


# ---------------------------------------------------------------------------
# User / participant
# ---------------------------------------------------------------------------

class StravaConnection(TypedDict, total=False):
    athlete_id: int


class PolicyConsent(TypedDict, total=False):
    version: str
    acceptedAt: Any     # Firestore Timestamp


class Registration(TypedDict, total=False):
    status: RegistrationStatus
    cocAccepted: bool
    dataPolicy: PolicyConsent
    publicResultsConsent: PolicyConsent


class VerificationRequest(TypedDict, total=False):
    requestId: str
    requestedAt: str    # ISO 8601
    type: Literal['weight']
    status: VerificationStatus
    deadline: Any       # datetime
    videoLink: str
    submittedAt: str
    reviewedAt: str
    reviewerId: str
    rejectionReason: str


class Verification(TypedDict, total=False):
    status: VerificationStatus
    currentRequest: VerificationRequest
    history: list[VerificationRequest]


class AutoAssignedDoc(TypedDict, total=False):
    """
    The nightly-updated (fluid) category sub-document.
    Updated every night until the rider's first race.
    """
    season: str             # ISO date of season start, e.g. "2025-03-01"
    category: str           # "Diamond" | "Ruby" | ... | "Copper"
    upperBoundary: int      # Exclusive upper vELO limit (None for Diamond)
    graceLimit: int         # upperBoundary + gracePeriod (None for Diamond)
    assignedAt: Any         # Firestore Timestamp – original assignment time
    assignedRating: int     # max30Rating at original assignment
    status: CategoryStatus  # 'ok' | 'grace' | 'over'
    lastCheckedRating: int  # max30Rating at last nightly check
    lastCheckedAt: Any      # Firestore Timestamp


class SelfSelectedDoc(TypedDict, total=False):
    """Optional sub-document written when a rider picks their own category."""
    category: str           # "Diamond" | "Ruby" | ... | "Copper"
    selfSelectedAt: Any     # Firestore Timestamp


class ManualAssignedDoc(TypedDict, total=False):
    """Admin/predictor hold. Survives nightly auto-assign until released."""
    category: str
    assignedFrom: str       # "predicted" | "admin"
    predictedVelo: float
    assignedRating: int
    assignedAt: Any
    upperBoundary: int
    graceLimit: int
    status: CategoryStatus
    lastCheckedRating: int


class LigaCategoryDoc(TypedDict, total=False):
    """
    Liga category assignment for a rider.
    Stored at users/{zwiftId}.ligaCategory.

    Before the rider's first race:
      - autoAssigned  is updated nightly based on current max30 vELO.
      - manualAssigned is an admin hold (e.g. predictor) that nightly will not replace.
      - selfSelected  is set if the rider voluntarily picks a same/higher category.
      - Effective category = max(manual or autoAssigned, selfSelected).

    After the rider's first race (locked == True):
      - category holds the frozen effective category (written at lock time).
      - autoAssigned.status / lastCheckedRating / lastCheckedAt are still updated
        nightly to track grace-period compliance.
    """
    autoAssigned: AutoAssignedDoc   # always present once assigned
    manualAssigned: ManualAssignedDoc  # present only while an admin hold is active
    selfSelected: SelfSelectedDoc   # present only if rider chose a category
    locked: bool                    # True after first completed race
    lockedAt: Any                   # Firestore Timestamp – when locked
    category: str                   # frozen effective category (only set when locked)


class ZwiftPowerProfile(TypedDict, total=False):
    category: str
    ftp: str | int
    updatedAt: Any


class ZwiftRacingProfile(TypedDict, total=False):
    currentRating: str | int
    max30Rating: str | int  # stored as max(ZR max30, currentRating)
    max90Rating: str | int
    phenotype: str
    velo2Rating: float | None          # ZR velo.race (vELO2, 0-1000 scale)
    velo2Category: str | None          # ZR velo.category.name
    velo2CategoryNumber: int | None    # ZR velo.category.number (1 = Diamond)
    velo2Max30Rating: float | None     # ZR velo.max30.rating
    velo2Max30Category: str | None     # ZR velo.max30.open.name
    velo2WomensCategory: str | None    # ZR velo.max30.womens.name
    updatedAt: Any


class ZwiftGameProfile(TypedDict, total=False):
    ftp: int
    zftp: int
    zmap: int
    weight: int
    weightInGrams: int
    height: int
    racingScore: int
    powerCompoundScore: int
    vo2max: int
    category: str
    categoryWomen: str
    male: bool
    powerSourceType: str
    powerSourceModel: str
    achievementLevel: int
    dropLevel: int
    totalExperiencePoints: int
    imageSrc: str | None
    updatedAt: Any


class RelevantCpEffort(TypedDict, total=False):
    duration: int
    watts: int
    wkg: float


class ZwiftPowerCurve(TypedDict, total=False):
    zftp: int
    zmap: int
    vo2max: int
    category: str
    categoryWomen: str
    validPowerProfile: bool
    metricsTimestamp: str
    cpBestEfforts: list[dict[str, Any]]
    relevantCpEfforts: list[RelevantCpEffort]
    activityCountInRange: int
    updatedAt: Any


class UserDoc(TypedDict, total=False):
    """
    Firestore document shape for the 'users' collection.
    All fields optional because documents are built incrementally across
    the registration flow.
    """
    schemaVersion: int
    authUid: str
    email: str
    name: str
    zwiftId: str
    club: str
    registration: Registration
    verification: Verification
    connections: dict[str, Any]     # {'strava': StravaConnection, ...}
    equipment: dict[str, str]       # {'trainer': str}
    zwiftPower: ZwiftPowerProfile
    zwiftRacing: ZwiftRacingProfile
    zwiftProfile: ZwiftGameProfile
    zwiftPowerCurve: ZwiftPowerCurve
    stravaSummary: dict[str, Any]
    ligaCategory: LigaCategoryDoc
    welcomeSeen: bool
    updatedAt: Any
    createdAt: Any
    isTestData: bool
