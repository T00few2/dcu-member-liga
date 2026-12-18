'use client';

import { calculateRacePointsSplit } from '@/lib/racePointsSplit';
import type { Race } from '@/types/live';

interface PointsSplitBadgeProps {
    race: Race;
    finishPoints: number[];
    sprintPoints: number[];
    ridersCount?: number;
    compact?: boolean;
}

/**
 * How a race's points are shared between the finish and the sprints/KOMs, as percentages.
 * The raw totals (all riders' points added up) read like points you could win, so they are
 * only in the hover text.
 */
export default function PointsSplitBadge({
    race,
    finishPoints,
    sprintPoints,
    ridersCount,
    compact = false,
}: PointsSplitBadgeProps) {
    const split = calculateRacePointsSplit(race, finishPoints, sprintPoints, ridersCount);
    const finishPct = Math.round(split.finishPct);
    const sprintPct = split.total > 0 ? 100 - finishPct : 0;

    const summary = split.total > 0
        ? `Mål: ${finishPct} % af pointene. Sprint og KOM: ${sprintPct} %.`
        : 'Pointfordelingen er ikke klar endnu.';
    const hoverText = split.total > 0
        ? `${summary}\nI alt ${split.finishTotal} point i mål og ${split.sprintTotal} på ${split.sprintSegments} sprint/KOM, regnet med ${split.ridersCount} ryttere.`
        : summary;

    return (
        <div className="flex items-center gap-3" title={hoverText}>
            <div
                className={compact ? 'w-10 h-10 rounded-full border border-border' : 'w-12 h-12 rounded-full border border-border'}
                style={{
                    background: split.total > 0
                        ? `conic-gradient(#2563eb 0 ${split.finishPct}%, #16a34a ${split.finishPct}% 100%)`
                        : 'var(--muted)',
                }}
                role="img"
                aria-label={summary}
            />
            {split.total > 0 && (
                <div className={compact ? 'text-[11px] leading-4' : 'text-xs leading-5'} aria-hidden>
                    <div className="text-muted-foreground flex items-center gap-1.5">
                        <span className="inline-block w-2 h-2 rounded-full bg-[#2563eb]" />
                        Mål: <span className="font-medium text-foreground">{finishPct} %</span>
                    </div>
                    <div className="text-muted-foreground flex items-center gap-1.5">
                        <span className="inline-block w-2 h-2 rounded-full bg-[#16a34a]" />
                        Sprint/KOM: <span className="font-medium text-foreground">{sprintPct} %</span>
                    </div>
                </div>
            )}
        </div>
    );
}
