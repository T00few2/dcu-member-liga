'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';

export interface ParticipantLookupRow {
    zwiftId: string;
    club: string | null;
    category: string | null;
    weightInGrams: number | null;
}

/**
 * Club, category and weight per registered rider: a much smaller payload than
 * `/participants` for pages that only label riders (results, stats).
 */
export function useParticipantLookupQuery() {
    const { user } = useAuth();

    return useQuery<ParticipantLookupRow[]>({
        queryKey: ['participants', 'lookup'],
        queryFn: async () => {
            const token = await user!.getIdToken();
            const res = await fetch(`${API_URL}/participants/lookup`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (!res.ok) throw new Error('Failed to fetch participant lookup');
            const data = await res.json();
            const riders = (data.riders ?? {}) as Record<string, Omit<ParticipantLookupRow, 'zwiftId'>>;
            return Object.entries(riders).map(([zwiftId, row]) => ({ zwiftId, ...row }));
        },
        enabled: !!user,
        staleTime: 2 * 60_000,
    });
}
