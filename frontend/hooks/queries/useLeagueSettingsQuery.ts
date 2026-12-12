'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { useSeededLeagueSettings } from '@/components/public/PublicSnapshotSeed';
import type { LeagueSettings } from '@/types/admin';

export function useLeagueSettingsQuery() {
    const { user, authReady } = useAuth();
    const seeded = useSeededLeagueSettings();

    const query = useQuery({
        queryKey: ['league', 'settings', user ? 'auth' : 'public'],
        queryFn: async () => {
            const headers: HeadersInit = {};
            if (user) {
                headers.Authorization = `Bearer ${await user.getIdToken()}`;
            }
            const res = await fetch(`${API_URL}/league/settings`, { headers });
            if (!res.ok) throw new Error('Failed to fetch league settings');
            const data = await res.json();
            return (data.settings ?? {}) as LeagueSettings;
        },
        initialData: !user && seeded ? seeded : undefined,
        // Decide the key once sign-in state is known, so it isn't fetched twice.
        enabled: authReady,
        staleTime: 5 * 60_000,
    });
    // A disabled query reports isLoading=false; keep callers' spinners up until it can run.
    return authReady || query.data !== undefined ? query : { ...query, isLoading: true };
}
