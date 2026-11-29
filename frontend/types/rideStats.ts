/** GET /races/{raceId}/ride-stats (backend/services/ride_stats.py). */

export type RideBadgeKey = 'frontsvin' | 'hjulslikker' | 'wattmonster';

export interface RideStatsRider {
    userId: string | null;
    zwiftId: string | null;
    name: string | null;
    category: string | null;
    disqualified: boolean;
    /** Official race-results average watts (finishers, real power only). */
    avgWatts: number | null;
    /** Energy saved in the draft, kJ. */
    kjSaved: number;
    avgDraftW: number;
    /** Seconds on the front of a group (draft under 5 W, group of 3+). */
    frontSec: number;
    frontKj: number;
    groupSec: number;
    sampledSec: number;
    /** Average watts from live samples; null until 2 minutes are sampled. */
    liveAvgWatts: number | null;
}

export interface RideBadgeHolder {
    zwiftId: string | null;
    name: string | null;
    value: number;
}

export interface RideStatsCategory {
    riders: RideStatsRider[];
    badges: Record<RideBadgeKey, RideBadgeHolder | null>;
}

export interface RideStatsResponse {
    raceId: string;
    updatedAt: string | null;
    sampleCount: number;
    hasDraftData: boolean;
    categories: Record<string, RideStatsCategory>;
    /** Riders seen live whose category is not known yet (shared subgroup, no result row). */
    uncategorized: RideStatsRider[];
}
