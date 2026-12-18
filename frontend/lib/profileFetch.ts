import type { User } from 'firebase/auth';
import type { QueryClient } from '@tanstack/react-query';
import { API_URL } from './api';

/** Cache key for GET /profile. Scoped by uid so one rider's profile is never shown to the next. */
export function profileQueryKey(uid: string | null | undefined) {
    return ['profile', uid ?? null] as const;
}

/** GET /profile for this user: the parsed body, or null when the server says no. */
export async function fetchProfileData<T = Record<string, unknown>>(user: User): Promise<T | null> {
    const token = await user.getIdToken();
    const res = await fetch(`${API_URL}/profile`, {
        headers: { Authorization: `Bearer ${token}` },
    });
    if (!res.ok) return null;
    return res.json();
}

/**
 * Read the profile through the shared query cache, so callers that ask at the same
 * time share one request, and a recent answer is reused.
 * maxAgeMs 0 always asks the server (it still joins a request already on its way).
 */
export function loadProfile<T = Record<string, unknown>>(
    queryClient: QueryClient,
    user: User,
    maxAgeMs: number,
): Promise<T | null> {
    return queryClient.fetchQuery({
        queryKey: profileQueryKey(user.uid),
        queryFn: () => fetchProfileData<T>(user),
        staleTime: maxAgeMs,
    });
}
