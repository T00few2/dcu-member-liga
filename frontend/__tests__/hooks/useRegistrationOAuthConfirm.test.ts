import { describe, it, expect, vi, beforeEach } from 'vitest';
import { queryWrapper } from '../helpers/queryWrapper';
import { renderHook, waitFor } from '@testing-library/react';

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));

let params = new URLSearchParams();
const replace = vi.fn();
const router = { push: vi.fn(), replace };
vi.mock('next/navigation', () => ({ useSearchParams: () => params, useRouter: () => router }));
const rider = { getIdToken: async () => 'my-token', uid: 'u1', displayName: 'Me' };
let user: typeof rider | null = rider;
vi.mock('@/lib/auth-context', () => ({
    useAuth: () => ({ user, loading: false, refreshProfile: vi.fn() }),
}));
vi.mock('@/components/ToastProvider', () => ({ useToast: () => ({ showToast: vi.fn() }) }));

const { useRegistration } = await import('@/hooks/useRegistration');
const { takePendingLink } = await import('@/lib/pendingLink');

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
        user = rider;
        sessionStorage.clear();
        replace.mockClear();
        localStorage.clear();
    });

    it('finishes the link once as the logged-in rider and keeps the typed fields', async () => {
        localStorage.setItem('temp_reg_name', 'Draft Name');
        const fetchMock = mockConfirm(200, { status: 'connected' });
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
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
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        await waitFor(() => expect(result.current.error).toMatch(text));
        expect(result.current.zwiftConnected).toBe(false);
        expect(result.current.stravaConnected).toBe(false);
    });

    it('keeps the URL for a retry when the request never reaches the server', async () => {
        vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        await waitFor(() => expect(result.current.error).toMatch(/Genindlæs siden/));
        expect(replace).not.toHaveBeenCalled();
    });

    it('keeps typed club and trainer, and its own message, when the profile has none yet', async () => {
        localStorage.setItem('temp_reg_name', 'Draft Name');
        localStorage.setItem('temp_reg_club', 'My Club');
        localStorage.setItem('temp_reg_trainer', 'Kickr');
        let linked = false;
        vi.stubGlobal('fetch', vi.fn(async (url: string) => {
            if (String(url).endsWith('/confirm')) { linked = true; return { ok: true, status: 200, json: async () => ({ status: 'connected' }) }; }
            if (String(url).endsWith('/profile')) return { ok: true, status: 200, json: async () => ({ hasDraft: true, name: 'Draft Name', club: '', trainer: '', zwiftConnected: linked, stravaConnected: linked }) };
            return { ok: true, status: 200, json: async () => ({}) };
        }));
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        await waitFor(() => expect(replace).toHaveBeenCalled());
        await waitFor(() => expect(result.current.fetchingProfile).toBe(false));
        await new Promise(r => setTimeout(r, 20));
        expect(result.current.club).toBe('My Club');
        expect(result.current.trainer).toBe('Kickr');
        expect(result.current.message).toBe(`${label} forbundet med succes!`);
        expect(result.current.linkingProvider).toBeNull();
    });

    it('counts a lost answer as connected when the profile says so', async () => {
        vi.stubGlobal('fetch', vi.fn(async (url: string) => String(url).endsWith('/confirm')
            ? { ok: false, status: 410, json: async () => ({ status: 'expired' }) }
            : { ok: true, status: 200, json: async () => ({ zwiftConnected: true, stravaConnected: true }) }));
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        await waitFor(() => expect(result.current.message).toBe(`${label} forbundet med succes!`));
        expect(result.current.error).toBe('');
    });

    it('asks for a login and saves the link when nobody is logged in', async () => {
        user = null;
        const fetchMock = mockConfirm(200, { status: 'connected' });
        const { result, rerender } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        expect(result.current.needsLogin).toBe(true);
        expect(result.current.linkPending).toBe(true);
        expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/confirm'))).toBe(false);
        expect(takePendingLink()).toBe(`/register?${provider}=confirm&state=abc&code=c1`);
        expect(takePendingLink()).toBeNull();
        user = rider;
        rerender();
        await waitFor(() => expect(result.current.message).toBe(`${label} forbundet med succes!`));
    });

    it('explains a cancelled login', async () => {
        params = new URLSearchParams(`${provider}=cancelled`);
        mockConfirm(200, {});
        const { result } = renderHook(() => useRegistration(), { wrapper: queryWrapper() });
        await waitFor(() => expect(result.current.error).toBe(`${label}-forbindelsen blev afbrudt.`));
    });
});
