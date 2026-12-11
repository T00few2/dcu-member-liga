import { describe, expect, it } from 'vitest';
import { applyReviewedVerification } from '@/components/admin/weight-verification/utils';
import type { WeightVerificationsList } from '@/hooks/queries/useWeightVerificationsListQuery';

function lists(): WeightVerificationsList {
    return {
        pending: [{
            id: 'a',
            name: 'Ada',
            club: 'DZR',
            videoLink: 'https://example.test/video',
            submittedAt: '2026-05-01T10:00:00Z',
            weighInDate: '2026-05-01',
            lastRaceWeightKg: 71.2,
            source: 'sampled',
        }],
        requests: [{ id: 'b', name: 'Bo', club: 'DZR', deadline: '2026-05-03T00:00:00Z' }],
        approved: [],
        rejected: [],
    };
}

describe('applyReviewedVerification', () => {
    it('moves a pending rider to approved without waiting for a refetch', () => {
        const next = applyReviewedVerification(lists(), 'a', 'approve', '', '2026-05-02');
        expect(next?.pending).toEqual([]);
        expect(next?.requests).toHaveLength(1);
        expect(next?.approved[0]).toMatchObject({
            id: 'a',
            name: 'Ada',
            weighInDate: '2026-05-02',
            lastRaceWeightKg: 71.2,
            videoLink: 'https://example.test/video',
        });
        expect(next?.rejected).toEqual([]);
    });

    it('moves an approved rider to rejected with the new reason', () => {
        const current = lists();
        const approved = applyReviewedVerification(current, 'a', 'approve', '')!;
        const rejected = applyReviewedVerification(approved, 'a', 'reject', 'Scale not visible');
        expect(rejected?.approved).toEqual([]);
        expect(rejected?.rejected[0]).toMatchObject({
            id: 'a',
            rejectionReason: 'Scale not visible',
        });
    });
});
