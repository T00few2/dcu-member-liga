'use client';

import { useEffect, useMemo, useState } from 'react';
import { useRideStatsQuery } from '@/hooks/queries';
import { RIDE_BADGES, formatMetric, topRiders, type RideStatsMetric } from '@/lib/rideBadges';
import type { RideBadgeKey, RideStatsRider } from '@/types/rideStats';

type Props = {
    raceId: string;
    /** Categories ordered best -> worst. */
    categories: string[];
    defaultCategory: string | null;
    currentUserZwiftId: string | null;
    /** In club view, only these riders are listed. */
    clubZwiftIds?: Set<string> | null;
};

const BOARDS: { key: RideBadgeKey; metric: RideStatsMetric; heading: string; extra: (r: RideStatsRider) => string }[] = [
    {
        key: 'hjulslikker',
        metric: 'kjSaved',
        heading: 'Mest sparet i hjul',
        extra: (r) => `gns. ${r.avgDraftW} W`,
    },
    {
        key: 'frontsvin',
        metric: 'frontSec',
        heading: 'Mest tid i front',
        extra: (r) => `${Math.round(r.frontKj)} kJ`,
    },
    {
        key: 'wattmonster',
        metric: 'avgWatts',
        heading: 'Højeste gns. watt',
        extra: () => '',
    },
];

export function RideStatsSection({ raceId, categories, defaultCategory, currentUserZwiftId, clubZwiftIds }: Props) {
    const { data, isLoading } = useRideStatsQuery(raceId);
    const available = useMemo(
        () => categories.filter((c) => (data?.categories?.[c]?.riders?.length ?? 0) > 0),
        [categories, data],
    );
    const [category, setCategory] = useState<string | null>(null);

    useEffect(() => {
        setCategory(null);
    }, [raceId]);

    const activeCategory =
        category && available.includes(category)
            ? category
            : defaultCategory && available.includes(defaultCategory)
              ? defaultCategory
              : available[0] ?? null;

    const rows = useMemo(() => {
        const all = (activeCategory && data?.categories?.[activeCategory]?.riders) || [];
        if (!clubZwiftIds) return all;
        return all.filter((r) => r.zwiftId && clubZwiftIds.has(r.zwiftId));
    }, [data, activeCategory, clubZwiftIds]);

    if (isLoading || !data || available.length === 0) return null;
    const hasAnyValue = rows.some((r) => r.kjSaved > 0 || r.frontSec > 0 || (r.avgWatts ?? 0) > 0);
    if (!hasAnyValue) return null;

    const me = currentUserZwiftId ? rows.find((r) => r.zwiftId === currentUserZwiftId) : undefined;
    const rankOf = (metric: RideStatsMetric) => {
        if (!me) return null;
        const ranked = topRiders(rows, metric, rows.length);
        const idx = ranked.findIndex((r) => r.zwiftId === me.zwiftId);
        return idx >= 0 ? { rank: idx + 1, of: ranked.length } : null;
    };

    return (
        <section>
            <div className="flex justify-between items-center mb-4 gap-3 flex-wrap">
                <h2 className="text-2xl font-bold">Hjul &amp; træk</h2>
                {available.length > 1 && (
                    <div className="bg-muted/30 p-1 rounded-lg flex flex-wrap text-xs font-medium">
                        {available.map((c) => (
                            <button
                                key={c}
                                type="button"
                                onClick={() => setCategory(c)}
                                className={`px-3 py-1 rounded transition-colors ${c === activeCategory ? 'bg-background shadow text-foreground' : 'text-muted-foreground hover:text-foreground'}`}
                            >
                                {c}
                            </button>
                        ))}
                    </div>
                )}
            </div>

            {!data.hasDraftData && (
                <p className="text-sm text-muted-foreground mb-3">
                    Draft- og føringsdata blev ikke opsamlet i dette løb. Kun watt fra officielle resultater vises.
                </p>
            )}

            {me && (
                <div className="mb-4 rounded-lg border border-primary/30 bg-primary/5 px-4 py-3 text-sm">
                    <span className="font-semibold">Du:</span>{' '}
                    {(() => {
                        const parts = [
                            { metric: 'kjSaved' as const, text: me.kjSaved > 0 ? `${me.kjSaved.toFixed(1)} kJ sparet i hjul` : null },
                            { metric: 'frontSec' as const, text: me.frontSec > 0 ? `${formatMetric('frontSec', me)} i front` : null },
                            { metric: 'avgWatts' as const, text: me.avgWatts ? `${me.avgWatts} W i gns.` : null },
                        ].filter((p) => p.text);
                        if (parts.length === 0) return 'Ingen data';
                        return parts.map((p, i) => {
                            const r = rankOf(p.metric);
                            return (
                                <span key={p.metric}>
                                    {i > 0 && ' · '}
                                    {p.text}
                                    {r && <span className="text-muted-foreground"> (nr. {r.rank}/{r.of})</span>}
                                </span>
                            );
                        });
                    })()}
                </div>
            )}

            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                {BOARDS.map((board) => {
                    const meta = RIDE_BADGES[board.key];
                    const top = topRiders(rows, board.metric);
                    return (
                        <div key={board.key} className="bg-card border border-border rounded-lg p-4 shadow-sm">
                            <div className="text-xs text-muted-foreground uppercase tracking-wide">{board.heading}</div>
                            <div className="text-lg font-bold mb-3">
                                <span aria-hidden>{meta.emoji}</span> {meta.label}
                            </div>
                            {top.length === 0 ? (
                                <p className="text-sm text-muted-foreground">Ingen data</p>
                            ) : (
                                <ol className="space-y-1.5 text-sm">
                                    {top.map((r, i) => {
                                        const isMe = !!currentUserZwiftId && r.zwiftId === currentUserZwiftId;
                                        const extra = board.extra(r);
                                        return (
                                            <li
                                                key={r.zwiftId ?? r.userId ?? i}
                                                className={`flex items-baseline justify-between gap-2 ${isMe ? 'font-semibold text-primary' : ''}`}
                                            >
                                                <span className="truncate">
                                                    <span className="text-muted-foreground mr-1.5">{i + 1}.</span>
                                                    {r.name || 'Ukendt rytter'}
                                                </span>
                                                <span className="shrink-0 font-mono text-xs">
                                                    {formatMetric(board.metric, r)}
                                                    {extra && <span className="text-muted-foreground"> · {extra}</span>}
                                                </span>
                                            </li>
                                        );
                                    })}
                                </ol>
                            )}
                            <p className="mt-3 text-[11px] text-muted-foreground">{meta.description}</p>
                        </div>
                    );
                })}
            </div>
        </section>
    );
}
