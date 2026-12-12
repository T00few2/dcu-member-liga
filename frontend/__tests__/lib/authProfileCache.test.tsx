import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

// Capture the auth listener so the test can sign riders in and out.
let authListener: ((user: unknown) => Promise<void> | void) | null = null;

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));
vi.mock('firebase/auth', () => ({
    onAuthStateChanged: (_auth: unknown, cb: (user: unknown) => void) => {
        authListener = cb;
        return () => {};
    },
    signInWithPopup: vi.fn(),
    signInWithCustomToken: vi.fn(),
    signOut: vi.fn(),
    GoogleAuthProvider: vi.fn(),
}));
vi.mock('@/components/ToastProvider', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('next/navigation', () => ({
    useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
    usePathname: () => '/',
}));

const { AuthProvider } = await import('@/lib/auth-context');

function rider(uid: string) {
    return {
        uid,
        providerData: [{}],
        getIdToken: async () => `token-${uid}`,
        getIdTokenResult: async () => ({ claims: {} }),
    };
}

describe('profile cache across sign-in and sign-out', () => {
    beforeEach(() => {
        authListener = null;
        vi.stubGlobal('fetch', vi.fn(async () => ({
            ok: true,
            json: async () => ({ registered: true, zwiftId: '111', club: 'Club One', ligaCategory: { category: 'A' } }),
        })));
    });

    it('seeds the profile under the rider uid and removes it on sign-out', async () => {
        const client = new QueryClient();
        render(
            <QueryClientProvider client={client}>
                <AuthProvider><div /></AuthProvider>
            </QueryClientProvider>,
        );

        await act(async () => { await authListener!(rider('u1')); });
        expect(client.getQueryData(['profile', 'u1'])).toMatchObject({ club: 'Club One' });

        client.setQueryData(['participants', 'lookup'], [{ zwiftId: '111' }]);
        await act(async () => { await authListener!(null); });

        expect(client.getQueryData(['profile', 'u1'])).toBeUndefined();
        expect(client.getQueryData(['participants', 'lookup'])).toBeUndefined();
    });
});
