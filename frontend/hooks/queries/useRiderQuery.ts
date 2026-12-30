'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import type { RiderProfile } from '@/types/rider';

/** One rider's ratings and results. `null` when no such rider exists. */
export function useRiderQuery(zwiftId: string) {
    const { user } = useAuth();

    return useQuery<RiderProfile | null>({
        // Under 'participants', which is cleared when the user signs out.
        queryKey: ['participants', 'rider', zwiftId],
        queryFn: async () => {
            const token = await user!.getIdToken();
            const res = await fetch(`${API_URL}/riders/${encodeURIComponent(zwiftId)}`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (res.status === 404) return null;
            if (!res.ok) throw new Error('Failed to fetch rider');
            return res.json();
        },
        enabled: !!user,
        staleTime: 2 * 60_000,
    });
}
