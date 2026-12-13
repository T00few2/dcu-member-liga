/**
 * Emoji reactions on news posts. Keys match backend/services/post_reactions.py; totals live on
 * the post (reactionCounts) and who reacted with what at posts/{postId}/reactions/{uid}.
 */

export const POST_REACTIONS = [
    { key: 'like', emoji: '👍', label: 'Synes godt om' },
    { key: 'love', emoji: '❤️', label: 'Elsker' },
    { key: 'fire', emoji: '🔥', label: 'Fedt' },
    { key: 'clap', emoji: '👏', label: 'Klapper' },
    { key: 'laugh', emoji: '😂', label: 'Haha' },
    { key: 'wow', emoji: '😮', label: 'Wow' },
] as const;

export type ReactionKey = (typeof POST_REACTIONS)[number]['key'];
export type ReactionCounts = Partial<Record<ReactionKey, number>>;

const KEYS = new Set<string>(POST_REACTIONS.map(r => r.key));

export function isReactionKey(value: unknown): value is ReactionKey {
    return typeof value === 'string' && KEYS.has(value);
}

/** Known keys with a positive whole count; anything else from Firestore is dropped. */
export function parseReactionCounts(value: unknown): ReactionCounts {
    const out: ReactionCounts = {};
    if (!value || typeof value !== 'object') return out;
    for (const [key, raw] of Object.entries(value as Record<string, unknown>)) {
        const n = Math.floor(Number(raw));
        if (isReactionKey(key) && Number.isFinite(n) && n > 0) out[key] = n;
    }
    return out;
}

export function parseMyReactions(value: unknown): ReactionKey[] {
    if (!Array.isArray(value)) return [];
    return POST_REACTIONS.map(r => r.key).filter(key => value.includes(key));
}

/** What the screen shows straight after a click, before the backend answers. */
export function toggleReactionLocally(
    mine: ReactionKey[],
    counts: ReactionCounts,
    key: ReactionKey,
): { mine: ReactionKey[]; counts: ReactionCounts } {
    const had = mine.includes(key);
    const nextMine = had ? mine.filter(k => k !== key) : parseMyReactions([...mine, key]);
    const n = Math.max(0, (counts[key] ?? 0) + (had ? -1 : 1));
    const nextCounts = { ...counts };
    if (n > 0) nextCounts[key] = n;
    else delete nextCounts[key];
    return { mine: nextMine, counts: nextCounts };
}

/** The reactions that have at least one vote, in display order, for a compact summary. */
export function reactionSummary(counts: ReactionCounts): { emoji: string; count: number }[] {
    return POST_REACTIONS
        .filter(r => (counts[r.key] ?? 0) > 0)
        .map(r => ({ emoji: r.emoji, count: counts[r.key]! }));
}
