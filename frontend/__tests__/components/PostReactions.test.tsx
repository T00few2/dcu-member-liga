import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

let authUser: { uid: string } | null = null;

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));
vi.mock('@/lib/auth-context', () => ({
    useAuth: () => ({ user: authUser, loading: false }),
}));

const getMyReactions = vi.fn();
const togglePostReaction = vi.fn();
vi.mock('@/lib/posts', () => ({
    getMyReactions: (...args: unknown[]) => getMyReactions(...args),
    togglePostReaction: (...args: unknown[]) => togglePostReaction(...args),
}));

import PostReactions from '@/components/blog/PostReactions';

describe('PostReactions', () => {
    beforeEach(() => {
        authUser = null;
        getMyReactions.mockReset().mockResolvedValue([]);
        togglePostReaction.mockReset();
    });

    it('shows totals and asks a signed-out reader to log in', () => {
        render(<PostReactions postId="p1" initialCounts={{ like: 3 }} />);
        const like = screen.getByRole('button', { name: 'Synes godt om (3)' });
        expect(like).toBeDisabled();
        expect(screen.getByText('Log ind for at reagere på indlægget.')).toBeInTheDocument();
    });

    it('marks the reader’s own reactions and toggles one', async () => {
        authUser = { uid: 'u1' };
        getMyReactions.mockResolvedValue(['like']);
        togglePostReaction.mockResolvedValue({ myReactions: ['like', 'fire'], reactionCounts: { like: 3, fire: 1 } });

        render(<PostReactions postId="p1" initialCounts={{ like: 3 }} />);
        await waitFor(() =>
            expect(screen.getByRole('button', { name: 'Synes godt om (3)' })).toHaveAttribute('aria-pressed', 'true'),
        );

        fireEvent.click(screen.getByRole('button', { name: 'Fedt' }));
        expect(togglePostReaction).toHaveBeenCalledWith('p1', 'fire');
        await waitFor(() =>
            expect(screen.getByRole('button', { name: 'Fedt (1)' })).toHaveAttribute('aria-pressed', 'true'),
        );
    });

    it('undoes the click when saving fails', async () => {
        authUser = { uid: 'u1' };
        togglePostReaction.mockRejectedValue(new Error('nope'));

        render(<PostReactions postId="p1" initialCounts={{}} />);
        fireEvent.click(screen.getByRole('button', { name: 'Wow' }));
        expect(await screen.findByText('Kunne ikke gemme din reaktion. Prøv igen.')).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Wow' })).toHaveAttribute('aria-pressed', 'false');
    });
});
