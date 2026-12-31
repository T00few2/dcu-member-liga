import type { SeasonClass } from './admin';
import type { Participant } from './participant';

/** A place in a standings table. `points` is the total that gave it. */
export interface RiderPlacing {
    category: string;
    position: number;
    riderCount: number;
    points: number;
}

export interface RiderEventPlacing extends RiderPlacing {
    eventId: string;
    eventName: string;
    seasonClass?: SeasonClass | null;
    seasonPoints: number | null;
}

export interface RiderRaceResult {
    raceId: string;
    raceName: string;
    date: string;
    eventId: string | null;
    eventName?: string | null;
    seasonClass?: SeasonClass | null;
    stageIndex?: number | null;
    category: string;
    /** Null when the rider did not finish. */
    position: number | null;
    riderCount: number;
    finishTime: number;
    racePoints: number;
    seasonPoints: number | null;
    declassified: boolean;
}

export interface RiderSeason {
    /** Null for the season in progress. */
    id: string | null;
    name: string | null;
    standing: RiderPlacing | null;
    events: RiderEventPlacing[];
    /** Newest first. */
    results: RiderRaceResult[];
}

/** Scores about a month ago; one is missing when it was not stored then. */
export type ScoresMonthAgo = Partial<Record<'rating' | 'velo2Rating' | 'racingScore', number>>;

/** GET /riders/{zwiftId} */
export interface RiderProfile {
    zwiftId: string;
    name: string;
    club: string | null;
    /** Zwift profile picture. */
    imageSrc: string | null;
    /** Null when the rider is no longer registered. */
    participant: Participant | null;
    /** Not sent by a backend older than this field. */
    scoresMonthAgo?: ScoresMonthAgo;
    /** This season first, then archived ones, newest first. */
    seasons: RiderSeason[];
}
