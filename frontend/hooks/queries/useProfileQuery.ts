'use client';

import { useQuery } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';

interface LigaCategory {
    category: string;
    upperBoundary: number | null;
    graceLimit: number | null;
    assignedRating: number;
    status: string;
    assignedAt?: number;
    lastCheckedRating?: number;
    lastCheckedAt?: number;
    locked?: boolean;
    lockedAt?: number;
    autoAssignedCategory?: string;
    selfSelectedCategory?: string;
    manualAssignedCategory?: string;
}

/** Admin-written message shown to a logged-in rider (GET /profile). */
export interface RiderNotice {
    id: string;
    title: string;
    message: string;
    severity: 'info' | 'warning' | 'danger';
    /** 'permanent' stays until an admin removes it; 'closable' the rider can close. */
    kind: 'permanent' | 'closable';
    linkUrl?: string;
    linkLabel?: string;
}

export interface ProfileData {
    name: string;
    zwiftId: string;
    club?: string | null;
    ligaCategory?: LigaCategory;
    dropLevel?: number | null;
    dualRecordingMethod?: 'direct' | 'strava' | 'upload';
    clubKit?: {
        jerseyName: string;
        imageUrl?: string | null;
        minLevel?: number | null;
        unlockCode?: string | null;
        notes?: string | null;
        hasLevelGrant?: boolean;
        showCode?: boolean;
        codeBlocked?: boolean;
        canEnterUnlockCode?: boolean;
        assignment?: string;
    } | null;
    /** Active while an admin holds the rider's signups off Zwift. */
    raceRestriction?: { active: boolean };
    notices?: RiderNotice[];
}

export function useProfileQuery() {
    const { user } = useAuth();

    return useQuery<ProfileData | null>({
        // Scoped by uid so one rider's cached profile is never shown to the next.
        // invalidateQueries({ queryKey: ['profile'] }) still matches by prefix.
        queryKey: ['profile', user?.uid ?? null],
        queryFn: async () => {
            const token = await user!.getIdToken();
            const res = await fetch(`${API_URL}/profile`, {
                headers: { Authorization: `Bearer ${token}` },
            });
            if (!res.ok) return null;
            return res.json();
        },
        enabled: !!user,
        staleTime: 5 * 60_000,
    });
}
