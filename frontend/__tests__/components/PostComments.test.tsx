import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getDocs } = vi.hoisted(() => ({ getDocs: vi.fn() }));
vi.mock('firebase/firestore', async (original) => ({
    ...(await original<typeof import('firebase/firestore')>()),
    collection: vi.fn(), query: vi.fn(), orderBy: vi.fn(), getDocs,
}));
vi.mock('@/lib/firebase', () => ({ db: {}, auth: { currentUser: { uid: 'rider', getIdToken: async () => 'token' } } }));
vi.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user: { uid: 'rider' }, isAdmin: false, loading: false }) }));

import PostComments from '@/components/blog/PostComments';

const comment = (id: string, uid: string) => ({
    id, data: () => ({ uid, displayName: uid, body: `body of ${id}`, parentId: null, reported: false, createdAt: '2026-12-01T10:00:00Z' }),
});

describe('PostComments for a rider who is not an admin', () => {
    const fetchMock = vi.fn();
    beforeEach(() => {
        fetchMock.mockReset().mockResolvedValue({ ok: true, status: 204 });
        vi.stubGlobal('fetch', fetchMock);
        getDocs.mockResolvedValue({ docs: [comment('mine', 'rider'), comment('other', 'someone')] });
    });

    it.each([
        ['Slet', 'DELETE', /\/posts\/p\/comments\/mine$/],
        ['Rapporter', 'POST', /\/posts\/p\/comments\/other\/report$/],
    ])('%s goes through the backend', async (label, method, url) => {
        render(<PostComments postId="p" />);
        fireEvent.click(await screen.findByText(label));
        await waitFor(() => expect(getDocs.mock.calls.length).toBeGreaterThan(1));
        expect(fetchMock).toHaveBeenCalledWith(expect.stringMatching(url), {
            method, headers: { Authorization: 'Bearer token' },
        });
    });

    it('says so when deleting fails', async () => {
        fetchMock.mockResolvedValue({ ok: false, json: async () => ({}) });
        render(<PostComments postId="p" />);
        fireEvent.click(await screen.findByText('Slet'));
        expect(await screen.findByText(/Kunne ikke slette kommentaren/)).toBeInTheDocument();
    });
});
