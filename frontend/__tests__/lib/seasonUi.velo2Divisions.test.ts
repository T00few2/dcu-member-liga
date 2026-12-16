import { describe, expect, it } from 'vitest';
import { velo2EventDivisionNames } from '@/lib/seasonUi';

describe('velo2EventDivisionNames', () => {
    it('defaults to A–J when no grouping is saved', () => {
        expect(velo2EventDivisionNames({ seasonClass: 'special', divisionRating: 'velo2' }))
            .toEqual(['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J']);
    });

    it('uses the saved grouping', () => {
        expect(velo2EventDivisionNames({
            seasonClass: 'special',
            divisionRating: 'velo2',
            divisions: [
                { name: 'A', velo2Categories: ['Diamond', 'Ruby'] },
                { name: 'B', velo2Categories: ['Emerald'] },
            ],
        })).toEqual(['A', 'B']);
    });

    it('is null for events on league divisions', () => {
        expect(velo2EventDivisionNames({ seasonClass: 'special', divisionRating: 'league' })).toBeNull();
        expect(velo2EventDivisionNames({ seasonClass: 'tour' })).toBeNull();
        expect(velo2EventDivisionNames(undefined)).toBeNull();
    });
});
