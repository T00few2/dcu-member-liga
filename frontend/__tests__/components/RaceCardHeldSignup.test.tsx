import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import RaceCard from '@/components/races/RaceCard';
import type { Race } from '@/types/live';

const state = vi.hoisted(() => ({ status: 'registered', restricted: false }));

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));
vi.mock('@/lib/auth-context', () => ({
    useAuth: () => ({ user: { uid: 'rider', getIdToken: async () => 'token' }, isRegistered: true }),
}));
vi.mock('@/hooks/queries', () => ({
    useRouteElevationQuery: () => ({ data: null }),
    useRaceSegmentsQuery: () => ({ data: [] }),
    useMyRaceSignupsQuery: () => ({ data: { 'race-1': { status: state.status } } }),
    useRaceSignupCountsQuery: () => ({ data: {}, isLoading: false }),
}));
vi.mock('@/hooks/queries/useProfileQuery', () => ({
    useProfileQuery: () => ({ data: { dualRecordingMethod: 'strava', raceRestriction: { active: state.restricted } } }),
}));
vi.mock('@/components/races/RouteElevationChart', () => ({ default: () => null }));

const race = {
    id: 'race-1',
    name: 'Aftenløb',
    date: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    preRegisterAllowed: true,
    laps: 1,
} as Race;

function renderCard(status: string, restricted: boolean) {
    state.status = status;
    state.restricted = restricted;
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
        <QueryClientProvider client={client}>
            <RaceCard race={race} leagueSettings={{ finishPoints: [10], sprintPoints: [5], bestRacesCount: 5 }} />
        </QueryClientProvider>,
    );
}

const AMBER_TITLE = 'Tilmeldt, men du kan ikke køre';

/** The card's left accent: the root element's border-l colour class. */
function accent(container: HTMLElement): string | undefined {
    const root = container.firstElementChild as HTMLElement;
    return root.className.split(/\s+/).find((c) => c.startsWith('border-l-') && c !== 'border-l-4');
}

describe('RaceCard signup box for restricted riders', () => {
    it('shows a held signup as amber "can\'t race" with the reason', () => {
        const { container } = renderCard('held', true);
        expect(accent(container)).toBe('border-l-amber-500');
        expect(screen.getByText(AMBER_TITLE)).toBeInTheDocument();
        expect(screen.getByText(/Du er ikke på Zwift-starten, så længe du er udelukket fra løb/)).toBeInTheDocument();
        expect(screen.queryByText('Du er tilmeldt på Zwift.', { exact: false })).toBeNull();
        expect(screen.getByRole('button', { name: 'Afmeld' })).toBeInTheDocument();
    });

    it('shows a restricted rider still on Zwift as amber with the contact-admin message', () => {
        const { container } = renderCard('registered', true);
        expect(accent(container)).toBe('border-l-amber-500');
        expect(screen.getByText(AMBER_TITLE)).toBeInTheDocument();
        expect(screen.getByText(/vi kunne ikke tage dig af Zwift-starten endnu/)).toBeInTheDocument();
        expect(screen.queryByText('Du er tilmeldt på Zwift.', { exact: false })).toBeNull();
    });

    it('keeps a normal registered signup green', () => {
        const { container } = renderCard('registered', false);
        expect(accent(container)).toBe('border-l-green-500');
        expect(screen.queryByText(AMBER_TITLE)).toBeNull();
        expect(screen.getByText('Tilmeldt')).toBeInTheDocument();
        expect(screen.getByText(/Du er tilmeldt på Zwift\./)).toBeInTheDocument();
    });
});
