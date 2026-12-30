import { describe, expect, it } from 'vitest';
import { raceEventLabel, raceResultHref, summarizeResults } from '@/lib/riderResults';
import type { RiderRaceResult } from '@/types/rider';

const result = (position: number | null, declassified = false) => ({ position, declassified }) as RiderRaceResult;

describe('summarizeResults', () => {
    it('counts a DNF and a declassified win as starts only', () => {
        expect(summarizeResults([result(1), result(3), result(10), result(11), result(null), result(1, true)]))
            .toEqual({ starts: 6, wins: 1, podiums: 2, topTens: 3, best: 1 });
    });

    it('has no best placing without a finish', () => {
        expect(summarizeResults([result(null)]).best).toBeNull();
    });
});

describe('raceResultHref', () => {
    it.each([
        ['tour', '/results?tab=tour&event=e&view=stage%3Ar'],
        ['special', '/results?tab=special&event=e&view=stage%3Ar'],
        ['wt_classic', '/results?tab=results&race=r'],
        [null, '/results?tab=results&race=r'],
    ] as const)('opens a %s race on its own tab', (seasonClass, href) => {
        expect(raceResultHref({ raceId: 'r', eventId: 'e', seasonClass })).toBe(href);
    });
});

describe('raceEventLabel', () => {
    it('names the stage of a tour, and nothing for a race without an event', () => {
        expect(raceEventLabel({ eventName: 'Liga', seasonClass: 'tour', stageIndex: 5 })).toBe('Liga · Etape 5');
        expect(raceEventLabel({ eventName: 'DZR', seasonClass: 'wt_classic', stageIndex: 1 })).toBe('DZR');
        expect(raceEventLabel({ eventName: null })).toBe('');
    });
});
