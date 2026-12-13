'use client';

import { useEffect, useRef, useState } from 'react';
import { useAuth } from '@/lib/auth-context';
import { getMyReactions, togglePostReaction } from '@/lib/posts';
import {
    POST_REACTIONS,
    toggleReactionLocally,
    type ReactionCounts,
    type ReactionKey,
} from '@/lib/postReactions';

/**
 * Emoji reactions under a post. Everyone sees the totals; a signed-in user can add each reaction
 * once and take it back by choosing it again.
 */
export default function PostReactions({ postId, initialCounts }: { postId: string; initialCounts: ReactionCounts }) {
    const { user, loading: authLoading } = useAuth();
    const [counts, setCounts] = useState<ReactionCounts>(initialCounts);
    const [mine, setMine] = useState<ReactionKey[]>([]);
    const [error, setError] = useState('');
    // The newest click wins: an older answer from the backend must not undo a later click.
    const latestRequest = useRef(0);

    useEffect(() => {
        setCounts(initialCounts);
    }, [initialCounts]);

    useEffect(() => {
        if (!user) {
            setMine([]);
            return;
        }
        let cancelled = false;
        getMyReactions(postId)
            .then(keys => { if (!cancelled) setMine(keys); })
            .catch(err => console.error('Failed to load reactions:', err));
        return () => { cancelled = true; };
    }, [postId, user]);

    const handleClick = async (key: ReactionKey) => {
        if (!user) return;
        const before = { mine, counts };
        const next = toggleReactionLocally(mine, counts, key);
        setMine(next.mine);
        setCounts(next.counts);
        setError('');

        const request = ++latestRequest.current;
        try {
            const saved = await togglePostReaction(postId, key);
            if (request !== latestRequest.current) return;
            setMine(saved.myReactions);
            setCounts(saved.reactionCounts);
        } catch {
            if (request !== latestRequest.current) return;
            setMine(before.mine);
            setCounts(before.counts);
            setError('Kunne ikke gemme din reaktion. Prøv igen.');
        }
    };

    const signedOut = !authLoading && !user;

    return (
        <section className="mb-12" aria-label="Reaktioner">
            <div className="flex flex-wrap gap-2">
                {POST_REACTIONS.map(({ key, emoji, label }) => {
                    const count = counts[key] ?? 0;
                    const active = mine.includes(key);
                    return (
                        <button
                            key={key}
                            type="button"
                            onClick={() => handleClick(key)}
                            disabled={!user}
                            aria-pressed={active}
                            aria-label={`${label}${count ? ` (${count})` : ''}`}
                            title={signedOut ? 'Log ind for at reagere' : label}
                            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full border text-sm transition-colors disabled:cursor-default ${
                                active
                                    ? 'border-primary bg-primary/10 text-primary'
                                    : 'border-border bg-card text-foreground enabled:hover:bg-muted'
                            }`}
                        >
                            <span aria-hidden="true">{emoji}</span>
                            {count > 0 && <span className="tabular-nums text-xs font-medium">{count}</span>}
                        </button>
                    );
                })}
            </div>
            {signedOut && (
                <p className="text-xs text-muted-foreground mt-2">Log ind for at reagere på indlægget.</p>
            )}
            {error && <p className="text-xs text-destructive mt-2">{error}</p>}
        </section>
    );
}
