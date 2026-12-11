import type { EventMode, ResultsPhase, RaceType, SegmentType } from './enums';
export type { EventMode, ResultsPhase, RaceType, SegmentType } from './enums';
import type { StickyWattsResult } from '@/lib/stickyWatts';
import type { GhostWattsResult } from '@/lib/ghostWatts';

export interface Sprint {
    id: string;
    name: string;
    count: number;
    key?: string;
    lap?: number;
    direction?: string;
    type?: 'sprint' | 'split';
}

export interface CategoryConfig {
    category: string;
    laps?: number;
    sprints?: Sprint[];
    segmentType?: 'sprint' | 'split';
}

export interface EventCategoryConfig {
    eventId: string;
    eventSecret?: string;
    subgroupId?: string;
    customCategory: string;
    laps?: number;
    sprints?: Sprint[];
    segmentType?: 'sprint' | 'split';
    startTime?: string;
}

/** Zwift live-data rider enriched by backend for /live-race map overlay. */
export interface LiveRider {
    userId: string;
    zwiftId?: string | null;
    name?: string | null;
    club?: string | null;
    lap: number;
    distanceCovered: number;
    totalDistanceInMeters?: number | null;
    routeDistanceInCentimeters?: number | null;
    powerOutputInWatts?: number | null;
    heartRateInBpm?: number | null;
    speedInMillimetersPerHour?: number | null;
    draftSavings?: number | null;
    registered: boolean;
}

export interface LiveRidersResponse {
    asOf: number;
    riders: LiveRider[];
}

export interface LiveRaceGroupCategory {
    category: string;
    laps?: number;
    sprints?: Sprint[];
    segmentType?: 'sprint' | 'split';
}

export interface LiveRaceGroup {
    id?: string;
    name?: string;
    eventId?: string;
    laps?: number;
    sprints?: Sprint[];
    segmentType?: 'sprint' | 'split';
    categories: LiveRaceGroupCategory[];
}

/** Summary returned by GET /live-race/current */
export interface CurrentLiveRace {
    id: string;
    name: string;
    routeId?: string;
    routeName?: string;
    map?: string;
    laps?: number;
    totalDistance?: number;
    totalElevation?: number;
    date?: string;
    eventMode?: EventMode;
    eventConfiguration?: EventCategoryConfig[];
    singleModeCategories?: CategoryConfig[];
    raceGroups?: LiveRaceGroup[];
    sprints?: Sprint[];
    selectedSegments?: string[];
    subgroupId?: string;
    activatedAt?: unknown;
    resultsPhase?: import('./admin').ResultsPhase;
    resultsAutomation?: {
        automationEnabled?: boolean;
        pollingIntervalSeconds?: number;
        windowStart?: string;
        windowEnd?: string;
        windowDurationMinutes?: number;
        finalizeDelayMinutes?: number;
    };
}

export type DualRecordingStatus = 'passed' | 'failed' | 'missing_strava' | 'missing_activity' | 'error' | 'sw_only' | 'awaiting_file';
export type PublicWeightVerificationStatus = 'pending' | 'submitted' | 'approved' | 'rejected' | 'revoked' | 'none';

export interface DualRecordingVerification {
    status: DualRecordingStatus;
    passed?: boolean;
    verifiedAt?: string;
    swVerifiedAt?: string;
    gwVerifiedAt?: string;
    activityId?: string;
    zwiftActivityId?: string;
    stravaActivityId?: number | null;
    failingMetrics?: string[];
    source?: 'mandatory' | 'opt_in' | string;
    comparison?: {
        cpDiff: Array<{
            label: string; key: string;
            zwift: number | null; strava: number | null;
            diffW: number; diffPct: number | null;
        }>;
        avgPower: {
            zwift: number | null; strava: number | null;
            diffW: number | null; diffPct: number | null;
        };
        similarity?: {
            overlapSec: number;
            meanAbsDiffW?: number;
            stdDiffW?: number;
            stdDeltaDiffW?: number;
        };
    };
    stickyWatts?: StickyWattsResult | null;
    ghostWatts?: GhostWattsResult | null;
    trainerName?: string | null;
}

export interface PublicWeightVerificationRecord {
    zwiftId: string;
    status: PublicWeightVerificationStatus | string;
}

export interface ResultEntry {
    zwiftId: string;
    name: string;
    club?: string | null;
    finishTime: number;
    raceStatus?: string;
    finishRank?: number;
    finishPoints: number;
    sprintPoints?: number;
    totalPoints: number;
    sprintDetails?: Record<string, number | string>;
    sprintData?: Record<string, SprintPerformance>;
    criticalP?: CriticalPower;
    /** Official race-results average watts (finishers). */
    avgWatts?: number;
    powerType?: string;
    dualRecordingVerification?: DualRecordingVerification;
    declassified?: boolean;
    categoryTransfer?: boolean;
    transferFromCategory?: string;
    transferId?: string;
    disqualified?: boolean;
}

export interface SprintPerformance {
    avgPower: number;
    time: number;
    rank: number;
}

export interface CriticalPower {
    criticalP15Seconds: number;
    criticalP1Minute: number;
    criticalP5Minutes: number;
    criticalP20Minutes: number;
}

export interface Race {
    id: string;
    name: string;
    date: string;
    routeId?: string;
    routeName?: string;
    map?: string;
    laps?: number;
    totalDistance?: number;
    totalElevation?: number;
    type?: RaceType;
    eventId?: string;
    eventSecret?: string;
    eventMode?: EventMode;
    eventConfiguration?: EventCategoryConfig[];
    singleModeCategories?: CategoryConfig[];
    raceGroups?: import('./admin').RaceGroup[];
    selectedSegments?: string[];
    results?: Record<string, ResultEntry[]>;
    sprints?: Sprint[];
    sprintData?: Sprint[];
    segmentType?: SegmentType;
    stageRaceId?: string;
    stageIndex?: number;
    /** Present when the race belongs to a special event (does not count). */
    special?: import('./admin').RaceSpecialMarker;
    manualDQs?: string[];
    manualDeclassifications?: string[];
    manualExclusions?: string[];
    resultsPhase?: ResultsPhase;
    provisionalUpdatedAt?: string;
    finalizedAt?: string;
    finalizeRunId?: string;
    finishAudit?: import('./admin').FinishAudit;
    resultsAutomation?: {
        automationEnabled?: boolean;
        pollingIntervalSeconds?: number;
        windowStart?: string;
        windowEnd?: string;
        windowDurationMinutes?: number;
        finalizeDelayMinutes?: number;
    };
    preRegisterAllowed?: boolean;
}

export interface StandingResultLine {
    raceId?: string | null;
    stageRaceId?: string;
    source?: 'stage' | 'gc';
    points: number;
}

export interface ClassificationResultLine {
    raceId: string;
    points: number;
    /** Points on the last sprint or KOM banner of this race. */
    lastBannerPoints?: number;
}

export interface StandingEntry {
    zwiftId: string;
    name: string;
    totalPoints: number;
    raceCount: number;
    results: StandingResultLine[];
    calculatedTotal?: number;
    pointsByRace?: Record<string, { points: number; isBest: boolean }>;
    sprintPoints?: number;
    komPoints?: number;
    sprintResults?: ClassificationResultLine[];
    komResults?: ClassificationResultLine[];
}

export interface OverlayConfig {
    enabled: boolean;
    text: string | null;
    muted: string | null;
    accent: string | null;
    positive: string | null;
    headerText: string | null;
    headerBg: string | null;
    rowText: string | null;
    rowBg: string | null;
    rowAltBg: string | null;
    border: string | null;
    background: string | null;
}
