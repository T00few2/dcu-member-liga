import { describe, it, expect } from 'vitest';
import {
    catalogSegmentsIncludeLeadIn,
    composeRouteProfileSegments,
    mergeElevationProfileWithLapBanners,
    mergeLapBannerProfileSegments,
    mergeMeasuredProfileSegments,
    mergeSplineProfileSegments,
    omitWholeLapProfileSegments,
    resolveRaceRelativeProfileSegments,
    shiftSegmentsByLeadIn,
    tileElevationArrays,
    tileProfileSegments,
    withLeadInElevation,
} from '@/lib/routeProfileSegments';

describe('shiftSegmentsByLeadIn', () => {
    it('shifts catalog coords onto race-start = 0', () => {
        const out = shiftSegmentsByLeadIn(
            [
                { name: 'Mayan Mountainside KOM', type: 'climb', fromKm: 3.532, toKm: 5.52, direction: 'forward' },
                { name: 'Itza KOM', type: 'climb', fromKm: 6.126, toKm: 9.869, direction: 'forward' },
            ],
            3.077,
        );
        expect(out[0].fromKm).toBeCloseTo(0.455, 3);
        expect(out[0].toKm).toBeCloseTo(2.443, 3);
        expect(out[1].fromKm).toBeCloseTo(3.049, 3);
    });

    it('drops segments that finish entirely in the lead-in', () => {
        const out = shiftSegmentsByLeadIn(
            [{ name: 'Early Sprint', type: 'sprint', fromKm: 1.0, toKm: 2.0, direction: 'forward' }],
            2.692,
        );
        expect(out).toEqual([]);
    });

    it('keeps the on-course remnant of a segment that crosses race start', () => {
        const out = shiftSegmentsByLeadIn(
            [{ name: 'Yorkshire Sprint Reverse', type: 'sprint', fromKm: 2.573, toKm: 2.976, direction: 'reverse' }],
            2.692,
        );
        expect(out).toHaveLength(1);
        expect(out[0].fromKm).toBe(0);
        expect(out[0].toKm).toBeCloseTo(0.284, 3);
    });

    it('rounds float noise from lead-in subtraction', () => {
        // 4.882 - 3.185 → 1.6969999999999996 without rounding
        const out = shiftSegmentsByLeadIn(
            [{ name: 'Montmartre KOM', type: 'climb', fromKm: 4.882, toKm: 6.11, direction: 'forward' }],
            3.185,
        );
        expect(out).toEqual([
            { name: 'Montmartre KOM', type: 'climb', fromKm: 1.697, toKm: 2.925, direction: 'forward' },
        ]);
    });

    it('keeps zero-width on-course point banners after lead-in shift', () => {
        const out = shiftSegmentsByLeadIn(
            [{ name: 'Champs-Élysées', type: 'sprint', fromKm: 19.185, toKm: 19.185, direction: 'forward' }],
            3.185,
        );
        expect(out).toEqual([
            { name: 'Champs-Élysées', type: 'sprint', fromKm: 16, toKm: 16, direction: 'forward' },
        ]);
    });
});

describe('mergeLapBannerProfileSegments', () => {
    const lapLengthKm = 16;
    const catalog = [
        { name: 'Lutece Sprint', type: 'sprint' as const, fromKm: 1.178, toKm: 1.33, direction: 'forward' as const },
        { name: 'Monceau Sprint', type: 'sprint' as const, fromKm: 2.732, toKm: 3.026, direction: 'forward' as const },
        { name: 'Montmartre KOM', type: 'climb' as const, fromKm: 4.882, toKm: 6.11, direction: 'forward' as const },
        { name: 'Tchou Tchou Sprint', type: 'sprint' as const, fromKm: 8.664, toKm: 8.817, direction: 'reverse' as const },
    ];

    const eventSegments = [
        { id: 'lutece', count: 1, lap: 1, direction: 'forward', name: 'Lutece Sprint' },
        { id: 'monceau', count: 1, lap: 1, direction: 'forward', name: 'Monceau Sprint' },
        { id: 'montmartre', count: 1, lap: 1, direction: 'forward', name: 'Montmartre KOM' },
        { id: 'tchou', count: 1, lap: 1, direction: 'reverse', name: 'Tchou Tchou Sprint' },
        { id: '1056322864', count: 1, lap: 1, direction: 'forward', name: 'Champs-Élysées' },
        { id: 'lutece', count: 2, lap: 2, direction: 'forward', name: 'Lutece Sprint' },
        { id: 'monceau', count: 2, lap: 2, direction: 'forward', name: 'Monceau Sprint' },
        { id: 'montmartre', count: 2, lap: 2, direction: 'forward', name: 'Montmartre KOM' },
        { id: 'tchou', count: 2, lap: 2, direction: 'reverse', name: 'Tchou Tchou Sprint' },
        { id: '1056322864', count: 2, lap: 2, direction: 'forward', name: 'Champs-Élysées' },
        { id: 'lutece', count: 3, lap: 3, direction: 'forward', name: 'Lutece Sprint' },
        { id: 'monceau', count: 3, lap: 3, direction: 'forward', name: 'Monceau Sprint' },
        { id: 'montmartre', count: 3, lap: 3, direction: 'forward', name: 'Montmartre KOM' },
        { id: 'tchou', count: 3, lap: 3, direction: 'reverse', name: 'Tchou Tchou Sprint' },
        { id: '1056322864', count: 3, lap: 3, direction: 'forward', name: 'Champs-Élysées' },
    ];

    const champsSprints = [
        { id: '1056322864', name: 'Champs-Élysées', count: 1, lap: 1, direction: 'forward' },
        { id: '1056322864', name: 'Champs-Élysées', count: 2, lap: 2, direction: 'forward' },
        { id: '1056322864', name: 'Champs-Élysées', count: 3, lap: 3, direction: 'forward' },
    ];

    it('synthesizes end-of-lap markers for Champs-Élysées when missing from catalog', () => {
        const tiled = [
            ...catalog,
            ...catalog.map((s) => ({ ...s, fromKm: s.fromKm + lapLengthKm, toKm: s.toKm + lapLengthKm })),
            ...catalog.map((s) => ({ ...s, fromKm: s.fromKm + 2 * lapLengthKm, toKm: s.toKm + 2 * lapLengthKm })),
        ];
        const out = mergeLapBannerProfileSegments(tiled, champsSprints, eventSegments, lapLengthKm);
        const champs = out.filter((s) => s.name === 'Champs-Élysées');
        expect(champs).toHaveLength(3);
        expect(champs.map((s) => s.fromKm)).toEqual([16, 32, 48]);
        expect(champs.every((s) => s.fromKm === s.toKm && s.type === 'sprint')).toBe(true);
        // Existing catalog segments unchanged
        expect(out.filter((s) => s.name !== 'Champs-Élysées')).toHaveLength(tiled.length);
        expect(out.slice(0, tiled.length)).toEqual(tiled);
    });

    it('does not duplicate when Champs already has profile coords', () => {
        const withChamps = [
            ...catalog,
            { name: 'Champs-Élysées', type: 'sprint' as const, fromKm: 15.95, toKm: 16, direction: 'forward' as const },
        ];
        const out = mergeLapBannerProfileSegments(
            withChamps,
            [champsSprints[0]],
            eventSegments.filter((e) => e.lap === 1),
            lapLengthKm,
        );
        expect(out.filter((s) => s.name === 'Champs-Élysées')).toHaveLength(1);
        expect(out).toEqual(withChamps);
    });

    it('ignores configured sprints that are not the last segment of their lap', () => {
        const out = mergeLapBannerProfileSegments(
            catalog,
            [{ id: 'montmartre', name: 'Montmartre KOM', count: 1, lap: 1, direction: 'forward' }],
            eventSegments.filter((e) => e.lap === 1),
            lapLengthKm,
        );
        expect(out).toEqual(catalog);
    });

    it('normalizes accented banner names for profile matching', () => {
        const withAscii = [
            ...catalog,
            { name: 'Champs Elysees', type: 'sprint' as const, fromKm: 16, toKm: 16, direction: 'forward' as const },
        ];
        const out = mergeLapBannerProfileSegments(
            withAscii,
            [champsSprints[0]],
            eventSegments.filter((e) => e.lap === 1),
            lapLengthKm,
        );
        expect(out.filter((s) => /champs/i.test(s.name))).toHaveLength(1);
    });
});

describe('mergeElevationProfileWithLapBanners', () => {
    const lapLengthKm = 16;
    const catalog = [
        { name: 'Lutece Sprint', type: 'sprint' as const, fromKm: 1.178, toKm: 1.33, direction: 'forward' as const },
        { name: 'Montmartre KOM', type: 'climb' as const, fromKm: 4.882, toKm: 6.11, direction: 'forward' as const },
    ];
    const eventSegments = [
        { id: 'lutece', count: 1, lap: 1, direction: 'forward' },
        { id: 'montmartre', count: 1, lap: 1, direction: 'forward' },
        { id: '1056322864', count: 1, lap: 1, direction: 'forward' },
        { id: 'lutece', count: 2, lap: 2, direction: 'forward' },
        { id: 'montmartre', count: 2, lap: 2, direction: 'forward' },
        { id: '1056322864', count: 2, lap: 2, direction: 'forward' },
        { id: 'lutece', count: 3, lap: 3, direction: 'forward' },
        { id: 'montmartre', count: 3, lap: 3, direction: 'forward' },
        { id: '1056322864', count: 3, lap: 3, direction: 'forward' },
    ];
    const champsSprints = [
        { id: '1056322864', name: 'Champs-Élysées', count: 1, lap: 1, direction: 'forward' },
        { id: '1056322864', name: 'Champs-Élysées', count: 2, lap: 2, direction: 'forward' },
        { id: '1056322864', name: 'Champs-Élysées', count: 3, lap: 3, direction: 'forward' },
    ];

    it('derives lap length from single-lap elevation and synthesizes missing banners', () => {
        const out = mergeElevationProfileWithLapBanners(
            { distance: [0, 16_000], profileSegments: catalog },
            champsSprints,
            eventSegments,
            3,
        );
        expect(out.filter((s) => s.name === 'Champs-Élysées').map((s) => s.fromKm)).toEqual([16, 32, 48]);
    });
});

describe('catalogSegmentsIncludeLeadIn', () => {
    it('detects lead-in-inclusive Watopia-style coords', () => {
        expect(
            catalogSegmentsIncludeLeadIn(
                [{ name: 'KOM', type: 'climb', fromKm: 3.532, toKm: 5.52 }],
                3.077,
            ),
        ).toBe(true);
    });

    it('detects Paris race-relative coords (sprints before lead-in distance)', () => {
        expect(
            catalogSegmentsIncludeLeadIn(
                [
                    { name: 'Lutece Sprint', type: 'sprint', fromKm: 1.178, toKm: 1.33 },
                    { name: 'Monceau Sprint', type: 'sprint', fromKm: 2.732, toKm: 3.026 },
                ],
                3.185,
            ),
        ).toBe(false);
    });
});

describe('resolveRaceRelativeProfileSegments', () => {
    const catalog = [
        { name: 'Zwift KOM', type: 'climb' as const, fromKm: 0.831, toKm: 1.731, direction: 'forward' as const },
        { name: 'Itza KOM', type: 'climb' as const, fromKm: 42.339, toKm: 46.098, direction: 'forward' as const },
    ];

    it('uses shifted catalog when cache is empty and coords include lead-in', () => {
        // Force inclusive path: first segment after lead-in
        const inclusive = [
            { name: 'Zwift KOM', type: 'climb' as const, fromKm: 3.532, toKm: 5.52, direction: 'forward' as const },
        ];
        const out = resolveRaceRelativeProfileSegments(null, inclusive, 3.077);
        expect(out[0].fromKm).toBeCloseTo(0.455, 3);
    });

    it('does not shift Paris-style race-relative catalog against lead-in metadata', () => {
        const paris = [
            { name: 'Lutece Sprint', type: 'sprint' as const, fromKm: 1.178, toKm: 1.33, direction: 'forward' as const },
            { name: 'Monceau Sprint', type: 'sprint' as const, fromKm: 2.732, toKm: 3.026, direction: 'forward' as const },
            { name: 'Montmartre KOM', type: 'climb' as const, fromKm: 4.882, toKm: 6.11, direction: 'forward' as const },
            { name: 'Tchou Tchou Sprint', type: 'sprint' as const, fromKm: 8.664, toKm: 8.817, direction: 'reverse' as const },
        ];
        const out = resolveRaceRelativeProfileSegments(null, paris, 3.185);
        expect(out).toHaveLength(4);
        expect(out[0].fromKm).toBe(1.178);
        expect(out.map((s) => s.name)).toEqual([
            'Lutece Sprint',
            'Monceau Sprint',
            'Montmartre KOM',
            'Tchou Tchou Sprint',
        ]);
    });

    it('keeps race-relative cache as-is', () => {
        const inclusive = [
            { name: 'Zwift KOM', type: 'climb' as const, fromKm: 3.532, toKm: 5.52, direction: 'forward' as const },
        ];
        const cached = shiftSegmentsByLeadIn(inclusive, 3.077);
        const out = resolveRaceRelativeProfileSegments(cached, inclusive, 3.077);
        expect(out).toEqual(cached);
    });

    it('converts cache that still has lead-in-inclusive catalog coords', () => {
        const inclusive = [
            { name: 'Zwift KOM', type: 'climb' as const, fromKm: 3.532, toKm: 5.52, direction: 'forward' as const },
        ];
        const out = resolveRaceRelativeProfileSegments(inclusive, inclusive, 3.077);
        expect(out[0].fromKm).toBeCloseTo(0.455, 3);
    });

    it('honors streamIncludesLeadIn=false even if catalog looks inclusive', () => {
        const inclusive = [
            { name: 'Zwift KOM', type: 'climb' as const, fromKm: 3.532, toKm: 5.52, direction: 'forward' as const },
        ];
        const out = resolveRaceRelativeProfileSegments(null, inclusive, 3.077, false);
        expect(out[0].fromKm).toBe(3.532);
    });

    it('keeps an explicitly empty saved list empty', () => {
        const out = resolveRaceRelativeProfileSegments([], catalog, 0);
        expect(out).toEqual([]);
    });
});

describe('tileElevationArrays / tileProfileSegments', () => {
    it('repeats one lap of coords across N laps', () => {
        const tiled = tileElevationArrays([0, 1000, 2000], [10, 20, 15], 2);
        expect(tiled.distance).toEqual([0, 1000, 2000, 2000, 3000, 4000]);
        expect(tiled.altitude).toEqual([10, 20, 15, 10, 20, 15]);
    });

    it('offsets profile segments by lap length', () => {
        const segs = tileProfileSegments(
            [{ name: 'Sprint', type: 'sprint', fromKm: 1, toKm: 1.2, direction: 'forward' }],
            2,
            10,
        );
        expect(segs.map((s) => s.fromKm)).toEqual([1, 11]);
        expect(segs.map((s) => s.toKm)).toEqual([1.2, 11.2]);
    });
});

describe('withLeadInElevation', () => {
    it('places the lead-in once in front of the lap and meets the banner height', () => {
        const joined = withLeadInElevation(
            [0, 1000, 2000],
            [40, 50, 45],
            { distance: [0, 500, 1100], altitude: [10, 20, 12] },
        );
        expect(joined.leadInM).toBe(1100);
        expect(joined.distance).toEqual([0, 500, 1100, 2100, 3100]);
        expect(joined.altitude).toEqual([38, 48, 40, 50, 45]);
    });

    it('stretches a short profile to the official lead-in, so the lap starts where the table says', () => {
        const joined = withLeadInElevation(
            [0, 1000],
            [40, 50],
            { distance: [0, 500, 1000], altitude: [10, 20, 30] },
            1500,
        );
        expect(joined.leadInM).toBe(1500);
        expect(joined.distance).toEqual([0, 750, 1500, 2500]);
    });

    it('draws a flat lead-in when the route has one but no profile', () => {
        const joined = withLeadInElevation([0, 1000], [40, 50], null, 2300);
        expect(joined.leadInM).toBe(2300);
        expect(joined.distance).toEqual([0, 2300, 3300]);
        expect(joined.altitude).toEqual([40, 40, 50]);
    });

    it('leaves a lap unchanged when there is no lead-in', () => {
        const joined = withLeadInElevation([0, 1000], [10, 12], { distance: [], altitude: [] });
        expect(joined.leadInM).toBe(0);
        expect(joined.distance).toEqual([0, 1000]);
    });
});

describe('mergeSplineProfileSegments', () => {
    const catalog = [
        { name: 'Zwift KOM', type: 'climb' as const, fromKm: 0.831, toKm: 1.731, direction: 'forward' as const },
        { name: 'Titans Grove KOM Rev.', type: 'climb' as const, fromKm: 15.13, toKm: 16.033, direction: 'reverse' as const },
        { name: 'Mayan Mountainside KOM', type: 'climb' as const, fromKm: 39.743, toKm: 41.731, direction: 'forward' as const },
        { name: 'Itza KOM', type: 'climb' as const, fromKm: 42.339, toKm: 46.098, direction: 'forward' as const },
    ];
    const spline = [
        { name: 'Zwift KOM', direction: 'forward' as const, splineFrom: 77931, splineTo: 162693, lengthM: 913 },
        { name: 'Titans Grove KOM Reverse', direction: 'reverse' as const, splineFrom: 1667703, splineTo: 1744334, lengthM: 897 },
        { name: 'Woodland Sprint Reverse', direction: 'reverse' as const, splineFrom: 2687230, splineTo: 2736053, lengthM: 500, type: 'sprint' },
        { name: 'Sasquatch Sprint Reverse', direction: 'reverse' as const, splineFrom: 3170433, splineTo: 3187464, lengthM: 350, type: 'sprint' },
        { name: 'Acropolis Sprint Reverse', direction: 'reverse' as const, splineFrom: 3748065, splineTo: 3790110, lengthM: 450, type: 'sprint' },
        { name: 'Stoneway Sprint Reverse', direction: 'reverse' as const, splineFrom: 4023563, splineTo: 4059262, lengthM: 400, type: 'sprint' },
        { name: 'Mayan Mountainside KOM', direction: 'forward' as const, splineFrom: 4184285, splineTo: 4338711, lengthM: 2000 },
        { name: 'Itza KOM', direction: 'forward' as const, splineFrom: 4393848, splineTo: 4821027, lengthM: 3750 },
    ];

    it('marks Itza Party sprints that segmentsOnRoute leaves out, without moving the climbs', () => {
        const shift = 0.497;
        const resolved = catalog.map((seg) => ({
            ...seg,
            fromKm: Math.round((seg.fromKm - shift) * 1000) / 1000,
            toKm: Math.round((seg.toKm - shift) * 1000) / 1000,
        }));
        const out = mergeSplineProfileSegments(catalog, resolved, spline);

        for (const climb of resolved) {
            const kept = out.find((seg) => seg.name === climb.name);
            expect(kept?.fromKm).toBe(climb.fromKm);
            expect(kept?.toKm).toBe(climb.toKm);
        }

        const names = out.map((seg) => seg.name);
        const woodland = names.indexOf('Woodland Sprint Reverse');
        const sasquatch = names.indexOf('Sasquatch Sprint Reverse');
        const acropolis = names.indexOf('Acropolis Sprint Reverse');
        const stoneway = names.indexOf('Stoneway Sprint Reverse');
        const mayan = names.indexOf('Mayan Mountainside KOM');
        expect(woodland).toBeGreaterThan(names.indexOf('Titans Grove KOM Rev.'));
        expect(sasquatch).toBeGreaterThan(woodland);
        expect(acropolis).toBeGreaterThan(sasquatch);
        expect(stoneway).toBeGreaterThan(acropolis);
        expect(mayan).toBeGreaterThan(stoneway);

        const byName = (name: string) => out.find((seg) => seg.name === name)!;
        expect(byName('Woodland Sprint Reverse').toKm - byName('Woodland Sprint Reverse').fromKm).toBeCloseTo(0.475, 2);
        expect(byName('Sasquatch Sprint Reverse').toKm - byName('Sasquatch Sprint Reverse').fromKm).toBeCloseTo(0.35, 2);
        expect(byName('Sasquatch Sprint Reverse').type).toBe('sprint');
        expect(byName('Stoneway Sprint Reverse').toKm).toBeLessThan(byName('Mayan Mountainside KOM').fromKm);
        expect(byName('Woodland Sprint Reverse').fromKm).toBeCloseTo(25.197 - shift, 2);
    });
});

describe('mergeMeasuredProfileSegments', () => {
    const catalog = [
        { name: 'Tower Sprint', type: 'sprint' as const, fromKm: 2.527, toKm: 2.842, direction: 'forward' as const },
        { name: 'Rooftop KOM', type: 'climb' as const, fromKm: 9.435, toKm: 11.314, direction: 'forward' as const },
        { name: 'Richmond UCI Cource', type: 'segment' as const, fromKm: 0, toKm: 16.2, direction: 'forward' as const },
    ];

    it('drops a segment that spans the lap', () => {
        const kept = omitWholeLapProfileSegments(catalog, 16.2);
        expect(kept.map((seg) => seg.name)).toEqual(['Tower Sprint', 'Rooftop KOM']);
    });

    it('draws only the segments Sauce lists', () => {
        const measured = [
            { name: 'TOWER SPRINT', type: 'sprint' as const, fromKm: 2.54, toKm: 2.847, direction: 'forward' as const },
            { name: 'Boardwalk Sprint', type: 'sprint' as const, fromKm: 25.386, toKm: 25.622, direction: 'forward' as const },
        ];
        const out = mergeMeasuredProfileSegments(measured);
        expect(out.map((seg) => seg.name)).toEqual(['TOWER SPRINT', 'Boardwalk Sprint']);
    });
});

describe('composeRouteProfileSegments', () => {
    const catalog = [
        { name: 'Richmond KOM', type: 'climb' as const, fromKm: 11.956, toKm: 12.579, direction: 'forward' as const },
        { name: 'Richmond UCI Cource', type: 'segment' as const, fromKm: 0, toKm: 16.215, direction: 'forward' as const },
    ];
    const spline = [
        { name: 'KOM', direction: 'forward' as const, splineFrom: 1, splineTo: 2, lengthM: 644, type: 'climb' },
        { name: 'Richmond KOM', direction: 'forward' as const, splineFrom: 3, splineTo: 4, lengthM: 623, type: 'climb' },
    ];

    it('does not put removed game arches back onto a saved list', () => {
        const saved = [
            { name: 'Richmond KOM', type: 'climb' as const, fromKm: 11.956, toKm: 12.579, direction: 'forward' as const },
        ];
        const out = composeRouteProfileSegments(saved, catalog, spline, 0.284, false);
        expect(out.map((seg) => seg.name)).toEqual(['Richmond KOM']);
    });

    it('still fills unsaved routes from the catalog and game arches', () => {
        const out = composeRouteProfileSegments(null, catalog, spline, 0, false);
        expect(out.map((seg) => seg.name)).toEqual(['Richmond UCI Cource', 'KOM', 'Richmond KOM']);
    });
});
