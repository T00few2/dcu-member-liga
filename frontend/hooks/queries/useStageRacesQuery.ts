'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { useSeededStageRaces } from '@/components/public/PublicSnapshotSeed';
import type { StageRace } from '@/types/admin';

export function useStageRacesQuery() {
    const { user, authReady } = useAuth();
    const seeded = useSeededStageRaces();

    const query = useQuery({
        queryKey: ['stageRaces', user ? 'auth' : 'public'],
        queryFn: async () => {
            const headers: HeadersInit = {};
            if (user) {
                headers.Authorization = `Bearer ${await user.getIdToken()}`;
            }
            const res = await fetch(`${API_URL}/stage-races`, { headers });
            if (!res.ok) throw new Error('Failed to fetch stage races');
            const data = await res.json();
            return (data.stageRaces ?? []) as StageRace[];
        },
        initialData: !user && seeded ? seeded : undefined,
        // Decide the key once sign-in state is known, so it isn't fetched twice.
        enabled: authReady,
        staleTime: 30_000,
    });
    // A disabled query reports isLoading=false; keep callers' spinners up until it can run.
    return authReady || query.data !== undefined ? query : { ...query, isLoading: true };
}
