'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { normalizeRace } from '@/lib/firestore-normalizers';
import type { Race } from '@/types/live';

function useRacesList(summary: boolean) {
    const { user, authReady } = useAuth();

    const query = useQuery({
        queryKey: summary
            ? ['races', 'summary', user ? 'auth' : 'public']
            : ['races', user ? 'auth' : 'public'],
        queryFn: async () => {
            const headers: HeadersInit = {};
            if (user) {
                headers.Authorization = `Bearer ${await user.getIdToken()}`;
            }
            const res = await fetch(`${API_URL}/races${summary ? '?summary=1' : ''}`, { headers });
            if (!res.ok) throw new Error('Failed to fetch races');
            const data = await res.json();
            return (data.races ?? []).map((r: Race) => normalizeRace(r, r.id)) as Race[];
        },
        // Wait until sign-in state is known, so the key is decided once and the
        // list isn't downloaded twice (public, then signed-in).
        enabled: authReady,
        staleTime: 30_000,
    });
    // A disabled query reports isLoading=false; keep callers' spinners up until it can run.
    return authReady || query.data !== undefined ? query : { ...query, isLoading: true };
}

/** Every race with its embedded results. Use only where results are read. */
export function useRacesQuery() {
    return useRacesList(false);
}

/**
 * Every race without result data (`results`, `finishAudit`, `veloChanges` are empty).
 * Much smaller than useRacesQuery; for pages that list or schedule races.
 */
export function useRaceSummariesQuery() {
    return useRacesList(true);
}
