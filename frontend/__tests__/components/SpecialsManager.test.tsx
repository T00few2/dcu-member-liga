import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import SpecialsManager from '@/components/admin/SpecialsManager';

const user = { getIdToken: async () => 'token' };
vi.mock('@/lib/auth-context', () => ({ useAuth: () => ({ user }) }));

const ORDER = ['Diamond', 'Ruby', 'Emerald', 'Sapphire', 'Amethyst', 'Platinum', 'Gold', 'Silver', 'Bronze', 'Copper'];

const overview = {
    event: {
        id: 'e1',
        name: 'Special',
        divisions: ORDER.map((c, i) => ({ name: 'ABCDEFGHIJ'[i], velo2Categories: [c] })),
        divisionsConfirmed: false,
        locked: false,
    },
    categoryOrder: ORDER,
    riderCountsByCategory: Object.fromEntries(ORDER.map((c) => [c, 10])),
    ridersWithoutVelo2: 0,
    signedUpRiders: [
        { category: 'Platinum', chosenCategory: null, riders: 4 },
        { category: 'Gold', chosenCategory: null, riders: 3 },
        { category: 'Silver', chosenCategory: null, riders: 2 },
        { category: 'Silver', chosenCategory: 'Platinum', riders: 1 },
        { category: 'Copper', chosenCategory: 'Silver', riders: 1 },
    ],
    races: [],
    choices: [],
};

afterEach(() => vi.unstubAllGlobals());

const signedUpIn = (category: string) =>
    screen.getByRole('cell', { name: category }).closest('tr')!.lastElementChild!.textContent;

it('regroups the signed-up counts while a merge is still unsaved', async () => {
    vi.stubGlobal('fetch', vi.fn(async (url: string) => ({
        ok: true,
        json: async () => (url.endsWith('/admin/specials') ? { events: [{ id: 'e1', name: 'Special' }] } : overview),
    })));
    render(<QueryClientProvider client={new QueryClient()}><SpecialsManager /></QueryClientProvider>);

    expect(screen.getByRole('status')).toHaveTextContent('Indlæser…');
    const gold = await screen.findByLabelText('Slå Gold sammen med Platinum');
    await waitFor(() => expect(gold).toBeEnabled());
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    const totals = () => screen.getByRole('row', { name: /^I alt/ }).textContent;
    expect(totals()).toBe('I alt10011');
    expect(['Platinum', 'Gold', 'Silver', 'Bronze'].map(signedUpIn)).toEqual(['5', '3', '3', '0']);

    fireEvent.click(gold);
    expect(['Platinum', 'Silver', 'Bronze'].map(signedUpIn)).toEqual(['8', '3', '0']);
    expect(screen.getByText('20 registrerede')).toBeInTheDocument();
    expect(totals()).toBe('I alt10011');

    fireEvent.click(screen.getByText('Fortryd'));
    expect(['Platinum', 'Gold', 'Silver'].map(signedUpIn)).toEqual(['5', '3', '3']);
});
