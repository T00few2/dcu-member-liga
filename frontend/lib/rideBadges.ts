import type { RideBadgeKey, RideStatsCategory, RideStatsRider } from '@/types/rideStats';

/** Names and emojis for the fun race badges. Change them here only. */
export const RIDE_BADGES: Record<RideBadgeKey, { emoji: string; label: string; description: string }> = {
    frontsvin: { emoji: '🐗', label: 'Frontsvin', description: 'Mest tid i front af en gruppe' },
    hjulslikker: { emoji: '👅', label: 'Hjulslikker', description: 'Mest energi sparet i hjul' },
    wattmonster: { emoji: '👹', label: 'Wattmonster', description: 'Højeste gennemsnitswatt i løbet' },
};

export const RIDE_BADGE_ORDER: RideBadgeKey[] = ['frontsvin', 'hjulslikker', 'wattmonster'];

export type RideStatsMetric = 'kjSaved' | 'frontSec' | 'avgWatts' | 'liveAvgWatts';

/** 465 -> "7:45", 3725 -> "1:02:05". */
export function formatRideDuration(totalSec: number): string {
    const sec = Math.max(0, Math.round(totalSec));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const ss = String(s).padStart(2, '0');
    return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

/** Short value for a leaderboard row. */
export function formatMetric(metric: RideStatsMetric, rider: RideStatsRider): string {
    switch (metric) {
        case 'kjSaved':
            return `${rider.kjSaved.toFixed(1)} kJ`;
        case 'frontSec':
            return formatRideDuration(rider.frontSec);
        case 'avgWatts':
            return rider.avgWatts != null ? `${rider.avgWatts} W` : '—';
        case 'liveAvgWatts':
            return rider.liveAvgWatts != null ? `${rider.liveAvgWatts} W` : '—';
    }
}

/** Tooltip sentence for a badge holder. */
export function badgeDetail(key: RideBadgeKey, rider: RideStatsRider): string {
    switch (key) {
        case 'frontsvin':
            return `${formatRideDuration(rider.frontSec)} i front · ${Math.round(rider.frontKj)} kJ`;
        case 'hjulslikker':
            return `Sparede ${Math.round(rider.kjSaved)} kJ i hjul (gns. ${rider.avgDraftW} W)`;
        case 'wattmonster':
            return `Gns. ${rider.avgWatts ?? rider.liveAvgWatts ?? 0} W i hele løbet`;
    }
}

/** Top `n` riders by a metric, skipping DQ'd riders and empty values. */
export function topRiders(rows: RideStatsRider[], metric: RideStatsMetric, n = 5): RideStatsRider[] {
    return rows
        .filter((r) => !r.disqualified)
        .filter((r) => {
            const v = r[metric];
            return typeof v === 'number' && v > 0;
        })
        .sort((a, b) => (b[metric] ?? 0) - (a[metric] ?? 0))
        .slice(0, n);
}

/** zwiftId -> badges held, in display order. */
export function badgesByZwiftId(category: RideStatsCategory | undefined | null): Map<string, RideBadgeKey[]> {
    const out = new Map<string, RideBadgeKey[]>();
    if (!category) return out;
    for (const key of RIDE_BADGE_ORDER) {
        const zid = category.badges?.[key]?.zwiftId;
        if (!zid) continue;
        out.set(zid, [...(out.get(zid) ?? []), key]);
    }
    return out;
}
