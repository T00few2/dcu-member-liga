import { describe, it, expect, vi, beforeEach } from 'vitest';
import { renderHook, waitFor } from '@testing-library/react';

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));

let params = new URLSearchParams();
const replace = vi.fn();
const router = { push: vi.fn(), replace };
vi.mock('next/navigation', () => ({ useSearchParams: () => params, useRouter: () => router }));
const user = { getIdToken: async () => 'my-token', uid: 'u1', displayName: 'Me' };
vi.mock('@/lib/auth-context', () => ({
    useAuth: () => ({ user, loading: false, refreshProfile: vi.fn() }),
}));
vi.mock('@/components/ToastProvider', () => ({ useToast: () => ({ showToast: vi.fn() }) }));

const { useRegistration } = await import('@/hooks/useRegistration');

function mockConfirm(status: number, body: unknown) {
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) =>
        String(url).endsWith('/confirm')
            ? { ok: status < 400, status, json: async () => body }
            : { ok: false, status: 404, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
}

describe.each([['zwift', 'Zwift'], ['strava', 'Strava']])('useRegistration – %s confirm', (provider, label) => {
    beforeEach(() => {
        params = new URLSearchParams(`${provider}=confirm&state=abc&code=c1`);
        replace.mockClear();
        localStorage.clear();
    });

    it('finishes the link once as the logged-in rider and keeps the typed fields', async () => {
        localStorage.setItem('temp_reg_name', 'Draft Name');
        const fetchMock = mockConfirm(200, { status: 'connected' });
        const { result } = renderHook(() => useRegistration());
        await waitFor(() => expect(result.current.message).toBe(`${label} forbundet med succes!`));
        expect(provider === 'zwift' ? result.current.zwiftConnected : result.current.stravaConnected).toBe(true);
        const calls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith(`/${provider}/confirm`));
        expect(calls).toHaveLength(1);
        const init = calls[0][1] as RequestInit;
        expect((init.headers as Record<string, string>).Authorization).toBe('Bearer my-token');
        expect(JSON.parse(String(init.body))).toEqual({ state: 'abc', code: 'c1' });
        expect(replace).toHaveBeenCalledWith('/register', { scroll: false });
        expect(result.current.name).toBe('Draft Name');
        expect(result.current.currentStep).toBe(1);
    });

    it.each([
        ['mismatch', 403, /startet af en anden konto/],
        ['expired', 410, /udløb/],
        ['error', 502, /mislykkedes/],
    ])('shows an error for %s', async (status, http, text) => {
        mockConfirm(http, { status });
        const { result } = renderHook(() => useRegistration());
        await waitFor(() => expect(result.current.error).toMatch(text));
        expect(result.current.zwiftConnected).toBe(false);
        expect(result.current.stravaConnected).toBe(false);
    });

    it('keeps the URL for a retry when the request never reaches the server', async () => {
        vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
        const { result } = renderHook(() => useRegistration());
        await waitFor(() => expect(result.current.error).toMatch(/Genindlæs siden/));
        expect(replace).not.toHaveBeenCalled();
    });
});
