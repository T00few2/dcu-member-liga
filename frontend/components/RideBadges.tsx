'use client';

import { RIDE_BADGES, badgeDetail } from '@/lib/rideBadges';
import type { RideBadgeKey, RideStatsRider } from '@/types/rideStats';

/** Emoji chips for Frontsvin / Hjulslikker / Wattmonster next to a rider name. */
export default function RideBadges({
    badges,
    rider,
}: {
    badges: RideBadgeKey[] | undefined;
    rider: RideStatsRider | undefined;
}) {
    if (!badges?.length) return null;
    return (
        <span className="ml-1.5 inline-flex shrink-0 items-center gap-0.5">
            {badges.map((key) => {
                const meta = RIDE_BADGES[key];
                const title = rider ? `${meta.label}: ${badgeDetail(key, rider)}` : meta.label;
                return (
                    <span
                        key={key}
                        title={title}
                        aria-label={title}
                        className="inline-flex items-center rounded border border-border bg-muted/40 px-1 py-px text-[11px] leading-none"
                    >
                        {meta.emoji}
                    </span>
                );
            })}
        </span>
    );
}
