import { cache } from 'react';
import { API_URL } from '@/lib/api';
import type { LeagueSettings, StageRace } from '@/types/admin';

export type PublicSnapshot = {
    settings: LeagueSettings | null;
    stageRaces: StageRace[] | null;
};

async function loadJson<T>(path: string): Promise<T | null> {
    try {
        const res = await fetch(`${API_URL}${path}`, { cache: 'no-store' });
        if (!res.ok) return null;
        return (await res.json()) as T;
    } catch {
        return null;
    }
}

// The layouts that use the snapshot are force-dynamic, which forces every fetch to
// no-store, so Next's fetch cache can't help. A short per-server-instance cache
// keeps those pages from waiting on two backend calls on every request.
const SNAPSHOT_TTL_MS = 60_000;
let snapshotCache: { at: number; value: PublicSnapshot } | null = null;

/**
 * The public league, loaded on the server for /llms.txt and the pages crawlers read.
 * One function so those surfaces cannot drift apart. null means that part could not be loaded.
 */
export const loadPublicSnapshot = cache(async (): Promise<PublicSnapshot> => {
    const now = Date.now();
    if (snapshotCache && now - snapshotCache.at < SNAPSHOT_TTL_MS) return snapshotCache.value;
    const [settingsBody, stageBody] = await Promise.all([
        loadJson<{ settings?: LeagueSettings }>('/league/settings'),
        loadJson<{ stageRaces?: StageRace[] }>('/stage-races'),
    ]);
    const settings = settingsBody?.settings;
    const value: PublicSnapshot = {
        settings: settings && typeof settings === 'object' ? settings : null,
        stageRaces: stageBody ? (stageBody.stageRaces ?? []) : null,
    };
    // Keep only complete snapshots, so a backend hiccup is retried on the next request.
    if (value.settings && value.stageRaces) snapshotCache = { at: now, value };
    return value;
});

export type PublicPolicy = {
    policyKey: string;
    version: string;
    titleDa: string;
    contentMdDa: string;
    changeSummary?: string;
    publishedAt?: number | null;
};

export async function loadCurrentPolicy(policyKey: string): Promise<PublicPolicy | null> {
    const data = await loadJson<PublicPolicy>(`/policy/${policyKey}/current`);
    if (!data?.contentMdDa) return null;
    return data;
}
