'use client';

import { useQuery } from '@tanstack/react-query';
import { API_URL } from '@/lib/api';
import type { RideStatsResponse } from '@/types/rideStats';

/**
 * Frontsvin / Hjulslikker / Wattmonster stats for a race.
 *
 * With `live`, the request also lets the backend take a live-data sample, which
 * is how the draft totals are collected while the race runs. Only live-race
 * views should pass it.
 */
export function useRideStatsQuery(
    raceId: string | null | undefined,
    { live = false, refetchIntervalInBackground = false }: { live?: boolean; refetchIntervalInBackground?: boolean } = {},
) {
    return useQuery<RideStatsResponse | null>({
        queryKey: ['ride-stats', raceId, live],
        queryFn: async () => {
            const qs = live ? '?live=1' : '';
            const res = await fetch(`${API_URL}/races/${raceId}/ride-stats${qs}`);
            if (!res.ok) return null;
            return res.json();
        },
        enabled: !!raceId,
        refetchInterval: live ? 3_000 : false,
        refetchIntervalInBackground: live && refetchIntervalInBackground,
        staleTime: live ? 0 : 60_000,
    });
}
