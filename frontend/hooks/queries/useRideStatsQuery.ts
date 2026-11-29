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
    {
        live = false,
        refetchIntervalInBackground = false,
        archiveId = null,
    }: {
        live?: boolean;
        refetchIntervalInBackground?: boolean;
        /** Read an archived race (/historik) instead of a current one. */
        archiveId?: string | null;
    } = {},
) {
    return useQuery<RideStatsResponse | null>({
        queryKey: ['ride-stats', archiveId, raceId, live],
        queryFn: async () => {
            const url = archiveId
                ? `${API_URL}/archives/${archiveId}/races/${raceId}/ride-stats`
                : `${API_URL}/races/${raceId}/ride-stats${live ? '?live=1' : ''}`;
            const res = await fetch(url);
            if (!res.ok) return null;
            return res.json();
        },
        enabled: !!raceId,
        refetchInterval: live && !archiveId ? 3_000 : false,
        refetchIntervalInBackground: live && refetchIntervalInBackground,
        staleTime: live ? 0 : 60_000,
    });
}
