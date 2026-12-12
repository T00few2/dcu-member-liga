'use client';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';

export type NoticeSeverity = 'info' | 'warning' | 'danger';
export type NoticeKind = 'permanent' | 'closable';
export type NoticeAudience = 'user' | 'all';

export interface AdminNotice {
    id: string;
    title: string;
    message: string;
    severity: NoticeSeverity;
    kind: NoticeKind;
    audience: NoticeAudience;
    zwiftId: string;
    active: boolean;
    startsAt?: string | null;
    endsAt?: string | null;
    linkUrl: string;
    linkLabel: string;
    createdAt?: string | null;
    updatedAt?: string | null;
    dismissedCount?: number;
}

export type AdminNoticeInput = Partial<Omit<AdminNotice, 'id' | 'createdAt' | 'updatedAt' | 'dismissedCount'>>;

export interface RaceRestriction {
    active: boolean;
    reason: string;
    setAt?: string | null;
    setBy?: string | null;
    liftedAt?: string | null;
    liftedBy?: string | null;
}

export interface RestrictionSignup {
    raceId: string;
    raceName: string;
    date?: string | null;
    status: string;
    lastError?: string;
}

export interface RestrictionSummaryRow {
    raceId: string;
    raceName: string;
    reason?: string;
    status?: string;
}

export interface RaceRestrictionData {
    restriction: RaceRestriction;
    signups: RestrictionSignup[];
    summary?: Record<string, RestrictionSummaryRow[]>;
}

async function adminFetch(token: string, path: string, init: RequestInit = {}) {
    const res = await fetch(`${API_URL}${path}`, {
        ...init,
        headers: {
            ...(init.body ? { 'Content-Type': 'application/json' } : {}),
            Authorization: `Bearer ${token}`,
        },
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `Request failed (${res.status})`);
    return data;
}

const NOTICES_KEY = ['admin', 'notices'] as const;

/** All notices, or (with zwiftId) one rider's plus the global ones. */
export function useAdminNoticesQuery(zwiftId?: string | null) {
    const { user } = useAuth();
    return useQuery<AdminNotice[]>({
        queryKey: [...NOTICES_KEY, zwiftId ?? 'all'],
        queryFn: async () => {
            const token = await user!.getIdToken();
            const qs = zwiftId ? `?zwiftId=${encodeURIComponent(zwiftId)}` : '';
            const data = await adminFetch(token, `/admin/notices${qs}`);
            return (data.notices ?? []) as AdminNotice[];
        },
        enabled: !!user,
        staleTime: 15_000,
    });
}

export function useSaveNoticeMutation() {
    const { user } = useAuth();
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: async ({ id, body }: { id?: string; body: AdminNoticeInput }) => {
            const token = await user!.getIdToken();
            const path = id ? `/admin/notices/${encodeURIComponent(id)}` : '/admin/notices';
            const data = await adminFetch(token, path, {
                method: id ? 'PATCH' : 'POST',
                body: JSON.stringify(body),
            });
            return data.notice as AdminNotice;
        },
        onSettled: () => queryClient.invalidateQueries({ queryKey: NOTICES_KEY }),
    });
}

export function useDeleteNoticeMutation() {
    const { user } = useAuth();
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: async (id: string) => {
            const token = await user!.getIdToken();
            await adminFetch(token, `/admin/notices/${encodeURIComponent(id)}`, { method: 'DELETE' });
        },
        onSettled: () => queryClient.invalidateQueries({ queryKey: NOTICES_KEY }),
    });
}

export function useRaceRestrictionQuery(userId: string | null) {
    const { user } = useAuth();
    return useQuery<RaceRestrictionData>({
        queryKey: ['admin', 'race-restriction', userId],
        queryFn: async () => {
            const token = await user!.getIdToken();
            return adminFetch(token, `/admin/users/${encodeURIComponent(userId!)}/race-restriction`);
        },
        enabled: !!user && !!userId,
        staleTime: 15_000,
    });
}

export function useSetRaceRestrictionMutation(userId: string | null) {
    const { user } = useAuth();
    const queryClient = useQueryClient();
    return useMutation({
        mutationFn: async (body: { active: boolean; reason?: string }) => {
            const token = await user!.getIdToken();
            return adminFetch(token, `/admin/users/${encodeURIComponent(userId!)}/race-restriction`, {
                method: 'POST',
                body: JSON.stringify(body),
            }) as Promise<RaceRestrictionData>;
        },
        onSuccess: (data) => {
            queryClient.setQueryData(['admin', 'race-restriction', userId], data);
        },
        onSettled: () => {
            queryClient.invalidateQueries({ queryKey: ['admin', 'users'] });
            queryClient.invalidateQueries({ queryKey: ['race-signups'] });
        },
    });
}
