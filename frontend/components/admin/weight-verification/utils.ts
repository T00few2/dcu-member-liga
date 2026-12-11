import type { WeightVerificationsList } from '@/hooks/queries/useWeightVerificationsListQuery';

type ReviewedRow = {
    id: string;
    name: string;
    club: string;
    videoLink?: string;
    weighInDate?: string | null;
    source?: string;
    lastRaceWeightKg?: number | null;
    lastRaceName?: string | null;
    lastRaceDate?: string | null;
    latestProfileUpdatedAt?: string | null;
};

export function applyReviewedVerification(
    current: WeightVerificationsList | undefined,
    id: string,
    action: 'approve' | 'reject',
    reason: string,
    weighInDate?: string,
): WeightVerificationsList | undefined {
    if (!current) return current;
    const source = [...current.pending, ...current.approved, ...current.rejected].find(
        (row) => row.id === id,
    ) as ReviewedRow | undefined;
    if (!source) return current;

    const pending = current.pending.filter((row) => row.id !== id);
    const approved = current.approved.filter((row) => row.id !== id);
    const rejected = current.rejected.filter((row) => row.id !== id);
    const reviewedAt = new Date().toISOString();
    const nextWeighIn = weighInDate || source.weighInDate || null;
    const shared = {
        id,
        name: source.name,
        club: source.club,
        videoLink: source.videoLink,
        weighInDate: nextWeighIn,
        source: source.source,
        lastRaceWeightKg: source.lastRaceWeightKg,
        lastRaceName: source.lastRaceName,
        lastRaceDate: source.lastRaceDate,
        latestProfileUpdatedAt: source.latestProfileUpdatedAt,
    };

    if (action === 'approve') {
        approved.unshift({ ...shared, approvedAt: reviewedAt, approvedBy: 'You' });
    } else {
        rejected.unshift({
            ...shared,
            rejectedAt: reviewedAt,
            rejectedBy: 'You',
            rejectionReason: reason,
        });
    }

    return { ...current, pending, approved, rejected };
}

export function formatCopenhagenDateTime(value: unknown): string | null {
    if (!value) return null;
    const d = value instanceof Date ? value : new Date(String(value));
    if (Number.isNaN(d.getTime())) return null;
    return new Intl.DateTimeFormat('da-DK', {
        timeZone: 'Europe/Copenhagen',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        timeZoneName: 'short',
    }).format(d);
}
