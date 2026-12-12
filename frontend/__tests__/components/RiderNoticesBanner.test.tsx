import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ProfileData } from '@/hooks/queries';

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));

let pathname = '/';
vi.mock('next/navigation', () => ({ usePathname: () => pathname }));

const authUser = { uid: 'u1', getIdToken: async () => 'token' };
vi.mock('@/lib/auth-context', () => ({
  useAuth: () => ({ user: authUser }),
}));

let profile: ProfileData | null = null;
vi.mock('@/hooks/queries', async () => {
  const { useQuery } = await import('@tanstack/react-query');
  return {
    useProfileQuery: () => useQuery({ queryKey: ['profile', 'u1'], queryFn: async () => profile }),
  };
});

import RiderNoticesBanner, { RESTRICTION_TITLE } from '@/components/RiderNoticesBanner';

function renderBanner() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RiderNoticesBanner />
    </QueryClientProvider>,
  );
}

const base: ProfileData = { name: 'Rytter', zwiftId: '1' };

describe('RiderNoticesBanner', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    pathname = '/';
    global.fetch = vi.fn(async () => new Response('{"ok":true}', { status: 200 })) as typeof fetch;
  });

  it('shows nothing without restriction or notices', async () => {
    profile = { ...base, notices: [] };
    const { container } = renderBanner();
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
  });

  it('shows the restriction banner without a close button', async () => {
    profile = { ...base, raceRestriction: { active: true }, notices: [] };
    renderBanner();
    expect(await screen.findByText(RESTRICTION_TITLE)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Luk besked' })).not.toBeInTheDocument();
  });

  it('permanent notices have no close button; closable ones close and call the API', async () => {
    profile = {
      ...base,
      notices: [
        { id: 'p1', title: 'Kontingent mangler', message: 'Betal', severity: 'warning', kind: 'permanent' },
        { id: 'c1', title: 'Nyt løb', message: '', severity: 'info', kind: 'closable', linkUrl: '/races', linkLabel: 'Se løbet' },
      ],
    };
    renderBanner();
    expect(await screen.findByText('Kontingent mangler')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Se løbet' })).toHaveAttribute('href', '/races');

    const closeButtons = screen.getAllByRole('button', { name: 'Luk besked' });
    expect(closeButtons).toHaveLength(1);

    await userEvent.setup().click(closeButtons[0]);

    expect(screen.queryByText('Nyt løb')).not.toBeInTheDocument();
    expect(screen.getByText('Kontingent mangler')).toBeInTheDocument();
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/profile/notices/c1/dismiss'),
      expect.objectContaining({ method: 'POST' }),
    );
  });

  it.each(['/live', '/live/race-1', '/live-race/overlay/profile'])('stays hidden on %s', async (path) => {
    pathname = path;
    profile = {
      ...base,
      raceRestriction: { active: true },
      notices: [{ id: 'p1', title: 'Kontingent mangler', message: '', severity: 'warning', kind: 'permanent' }],
    };
    const { container } = renderBanner();
    await new Promise((r) => setTimeout(r, 0));
    expect(container).toBeEmptyDOMElement();
  });
});
