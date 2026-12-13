import { describe, expect, it } from 'vitest';
import {
    parseMyReactions,
    parseReactionCounts,
    reactionSummary,
    toggleReactionLocally,
} from '@/lib/postReactions';

describe('parseReactionCounts', () => {
    it('keeps known keys with a positive count', () => {
        expect(parseReactionCounts({ like: 3, fire: 0, bogus: 9, love: '2', wow: -1 })).toEqual({ like: 3, love: 2 });
    });

    it('treats a missing field as no reactions', () => {
        expect(parseReactionCounts(undefined)).toEqual({});
        expect(parseReactionCounts('x')).toEqual({});
    });
});

describe('parseMyReactions', () => {
    it('returns known keys once, in display order', () => {
        expect(parseMyReactions(['wow', 'like', 'nope', 'like'])).toEqual(['like', 'wow']);
        expect(parseMyReactions(null)).toEqual([]);
    });
});

describe('toggleReactionLocally', () => {
    it('adds a reaction the user did not give yet', () => {
        expect(toggleReactionLocally([], { like: 1 }, 'fire')).toEqual({ mine: ['fire'], counts: { like: 1, fire: 1 } });
    });

    it('takes a reaction back and drops a count that reaches zero', () => {
        expect(toggleReactionLocally(['fire'], { like: 1, fire: 1 }, 'fire')).toEqual({ mine: [], counts: { like: 1 } });
    });
});

describe('reactionSummary', () => {
    it('lists used reactions in display order', () => {
        expect(reactionSummary({ wow: 1, like: 4 })).toEqual([
            { emoji: '👍', count: 4 },
            { emoji: '😮', count: 1 },
        ]);
    });
});
