import type { RiderRaceResult } from '@/types/rider';

export interface RiderSummary {
    starts: number;
    wins: number;
    podiums: number;
    topTens: number;
    best: number | null;
}

/** Totals over a rider's races. A declassified result counts as a start only. */
export function summarizeResults(results: RiderRaceResult[]): RiderSummary {
    const positions = results.flatMap((r) => (r.position === null || r.declassified ? [] : [r.position]));
    const within = (limit: number) => positions.filter((p) => p <= limit).length;
    return {
        starts: results.length,
        wins: within(1),
        podiums: within(3),
        topTens: within(10),
        best: positions.length > 0 ? Math.min(...positions) : null,
    };
}

/** The race on the results page (this season's races only). */
export function raceResultHref(result: Pick<RiderRaceResult, 'raceId' | 'eventId' | 'seasonClass'>): string {
    const params = new URLSearchParams();
    if (result.eventId && (result.seasonClass === 'tour' || result.seasonClass === 'special')) {
        params.set('tab', result.seasonClass);
        params.set('event', result.eventId);
        params.set('view', `stage:${result.raceId}`);
    } else {
        params.set('tab', 'results');
        params.set('race', result.raceId);
    }
    return `/results?${params}`;
}

/** Where the race belongs, e.g. "DCU Ligaen · Etape 5". Empty for a race without an event. */
export function raceEventLabel(
    result: Pick<RiderRaceResult, 'eventName' | 'seasonClass' | 'stageIndex'>,
): string {
    if (!result.eventName) return '';
    return result.seasonClass === 'tour' && result.stageIndex != null
        ? `${result.eventName} · Etape ${result.stageIndex}`
        : result.eventName;
}
