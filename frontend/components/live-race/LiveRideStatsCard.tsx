'use client';

import { useMemo } from 'react';
import { RIDE_BADGES, formatMetric, topRiders, type RideStatsMetric } from '@/lib/rideBadges';
import type { RideBadgeKey, RideStatsResponse, RideStatsRider } from '@/types/rideStats';

interface Props {
    rideStats: RideStatsResponse | null | undefined;
    category: string | null | undefined;
}

const BOARDS: { key: RideBadgeKey; metric: RideStatsMetric }[] = [
    { key: 'frontsvin', metric: 'frontSec' },
    { key: 'hjulslikker', metric: 'kjSaved' },
    { key: 'wattmonster', metric: 'liveAvgWatts' },
];

/** Live top 5 for Frontsvin, Hjulslikker and Wattmonster in the shown division. */
export default function LiveRideStatsCard({ rideStats, category }: Props) {
    // Riders whose division is still unknown (shared subgroup, no result row and
    // no profile division) are left out rather than shown in every tab.
    const rows = useMemo<RideStatsRider[]>(
        () => (category && rideStats?.categories?.[category]?.riders) || [],
        [rideStats, category],
    );

    if (!rideStats?.hasDraftData || rows.every((r) => r.sampledSec <= 0)) return null;

    return (
        <div className="rounded-lg border border-border bg-card p-4 mt-3">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {BOARDS.map(({ key, metric }) => {
                    const meta = RIDE_BADGES[key];
                    const top = topRiders(rows, metric);
                    return (
                        <div key={key}>
                            <h3 className="text-xs font-bold uppercase tracking-wide text-muted-foreground mb-2">
                                <span aria-hidden>{meta.emoji}</span> {meta.label}
                                {key === 'wattmonster' && <span className="normal-case font-normal"> · lige nu</span>}
                            </h3>
                            {top.length === 0 ? (
                                <p className="text-sm text-muted-foreground">Ingen data endnu</p>
                            ) : (
                                <ol className="space-y-1 text-sm">
                                    {top.map((r, i) => (
                                        <li key={r.userId ?? r.zwiftId ?? i} className="flex justify-between gap-2">
                                            <span className="truncate text-card-foreground">
                                                <span className="text-muted-foreground mr-1">{i + 1}.</span>
                                                {r.name || 'Ukendt rytter'}
                                            </span>
                                            <span className="font-mono text-xs text-primary shrink-0">
                                                {formatMetric(metric, r)}
                                            </span>
                                        </li>
                                    ))}
                                </ol>
                            )}
                        </div>
                    );
                })}
            </div>
        </div>
    );
}
