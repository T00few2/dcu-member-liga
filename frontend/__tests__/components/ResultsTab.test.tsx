import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { User } from 'firebase/auth';
import type { Race } from '@/types/admin';

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));
vi.mock('@/hooks/useFirestoreDoc', () => ({ useFirestoreDoc: () => ({ data: null }) }));
vi.mock('@/hooks/queries', () => ({ useCurrentLiveRaceQuery: () => ({ data: null }) }));
vi.mock('@/components/admin/league-manager/ResultsModal', () => ({ default: () => null }));

const { default: ResultsTab, raceCategoryOptions } = await import('@/components/admin/league-manager/ResultsTab');

const race = (extra: Partial<Race>): Race => ({ id: 'r1', name: 'Stage 2', date: '2026-11-11T19:00', ...extra } as Race);

const GROUPED = race({
    eventMode: 'grouped',
    raceGroups: [
        { id: 'g1', name: 'Top', eventId: '1', categories: [{ category: '1. Division' }, { category: '2. Division' }] },
        { id: 'g2', name: 'Rest', eventId: '2', categories: [{ category: '3. Division' }] },
    ],
    results: { '1. Division': [] },
});

function renderTab(races: Race[]) {
    const user = { getIdToken: async () => 'token' } as unknown as User;
    render(
        <QueryClientProvider client={new QueryClient()}>
            <ResultsTab user={user} races={races} status="idle" setStatus={() => {}} />
        </QueryClientProvider>,
    );
}

describe('raceCategoryOptions', () => {
    it('lists the divisions of the race setup', () => {
        expect(raceCategoryOptions(GROUPED)).toEqual(['1. Division', '2. Division', '3. Division']);
        expect(raceCategoryOptions(race({
            eventMode: 'multi',
            eventConfiguration: [{ customCategory: 'Damer' }, { customCategory: 'Damer' }, { customCategory: 'Herrer' }],
        } as Partial<Race>))).toEqual(['Damer', 'Herrer']);
    });

    it('falls back to stored results, then to the Zwift pens', () => {
        expect(raceCategoryOptions(race({ results: { B: [], A: [] } }))).toEqual(['A', 'B']);
        expect(raceCategoryOptions(race({}))).toEqual(['A', 'B', 'C', 'D', 'E']);
        expect(raceCategoryOptions(null)).toEqual([]);
    });
});

describe('ResultsTab', () => {
    const fetchMock = vi.fn();
    beforeEach(() => {
        fetchMock.mockReset().mockResolvedValue({ ok: true, json: async () => ({}) });
        vi.stubGlobal('fetch', fetchMock);
        vi.stubGlobal('confirm', () => true);
    });
    afterEach(() => vi.unstubAllGlobals());

    it('shows the divisions of the selected race in the category dropdown', async () => {
        renderTab([GROUPED]);
        await userEvent.selectOptions(screen.getAllByRole('combobox')[0], 'r1');
        const options = within(screen.getAllByRole('combobox')[1]).getAllByRole('option').map(o => o.textContent);
        expect(options).toEqual(['All', '1. Division', '2. Division', '3. Division']);
    });

    it('recalculates the selected race', async () => {
        renderTab([GROUPED]);
        expect(screen.getByRole('button', { name: 'Recalculate Points' })).toBeDisabled();
        await userEvent.selectOptions(screen.getAllByRole('combobox')[0], 'r1');
        await userEvent.click(screen.getByRole('button', { name: 'Recalculate Points' }));
        await waitFor(() => expect(screen.getByText('Points and standings recalculated.')).toBeInTheDocument());
        expect(fetchMock).toHaveBeenCalledTimes(1);
        expect(fetchMock.mock.calls[0][0]).toMatch(/\/races\/r1\/results\/recalculate$/);
    });

    it('shows the reason when recalculation fails', async () => {
        fetchMock.mockResolvedValue({ ok: false, json: async () => ({ message: 'Standings failed' }) });
        renderTab([GROUPED]);
        await userEvent.selectOptions(screen.getAllByRole('combobox')[0], 'r1');
        await userEvent.click(screen.getByRole('button', { name: 'Recalculate Points' }));
        expect(await screen.findByText('Standings failed')).toBeInTheDocument();
    });
});
