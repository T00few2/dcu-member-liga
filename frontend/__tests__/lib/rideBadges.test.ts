import { describe, expect, it } from 'vitest';
import { badgeDetail, badgesByZwiftId, formatRideDuration, topRiders } from '@/lib/rideBadges';
import type { RideStatsCategory, RideStatsRider } from '@/types/rideStats';

const rider = (over: Partial<RideStatsRider>): RideStatsRider => ({
    userId: null,
    zwiftId: null,
    name: null,
    category: 'A',
    disqualified: false,
    avgWatts: null,
    kjSaved: 0,
    avgDraftW: 0,
    frontSec: 0,
    frontKj: 0,
    groupSec: 0,
    sampledSec: 0,
    liveAvgWatts: null,
    ...over,
});

describe('rideBadges', () => {
    it('formats durations', () => {
        expect(formatRideDuration(465)).toBe('7:45');
        expect(formatRideDuration(3725)).toBe('1:02:05');
        expect(formatRideDuration(-3)).toBe('0:00');
    });

    it('ranks top riders, skipping DQ and empty values', () => {
        const rows = [
            rider({ zwiftId: '1', kjSaved: 10 }),
            rider({ zwiftId: '2', kjSaved: 50, disqualified: true }),
            rider({ zwiftId: '3', kjSaved: 30 }),
            rider({ zwiftId: '4', kjSaved: 0 }),
        ];
        expect(topRiders(rows, 'kjSaved').map((r) => r.zwiftId)).toEqual(['3', '1']);
        expect(topRiders(rows, 'avgWatts')).toEqual([]);
    });

    it('maps badge holders to zwiftIds in display order', () => {
        const cat: RideStatsCategory = {
            riders: [],
            badges: {
                frontsvin: { zwiftId: '1', name: 'A', value: 300 },
                hjulslikker: { zwiftId: '2', name: 'B', value: 40 },
                wattmonster: { zwiftId: '1', name: 'A', value: 320 },
            },
        };
        const map = badgesByZwiftId(cat);
        expect(map.get('1')).toEqual(['frontsvin', 'wattmonster']);
        expect(map.get('2')).toEqual(['hjulslikker']);
        expect(badgesByZwiftId(null).size).toBe(0);
    });

    it('writes badge tooltips', () => {
        const r = rider({ frontSec: 465, frontKj: 210.4, kjSaved: 52.3, avgDraftW: 68, avgWatts: 312 });
        expect(badgeDetail('frontsvin', r)).toBe('7:45 i front · 210 kJ');
        expect(badgeDetail('hjulslikker', r)).toBe('Sparede 52 kJ i hjul (gns. 68 W)');
        expect(badgeDetail('wattmonster', r)).toBe('Gns. 312 W i hele løbet');
    });
});
