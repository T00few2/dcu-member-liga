import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import RiderLink from '@/components/shared/RiderLink';

const auth = vi.hoisted(() => ({ user: null as object | null }));
vi.mock('@/lib/auth-context', () => ({ useAuth: () => auth }));

describe('RiderLink', () => {
    beforeEach(() => { auth.user = {}; });

    it('links a signed-in user to the profile', () => {
        render(<RiderLink zwiftId="42" name="Ada" />);
        expect(screen.getByRole('link', { name: 'Ada' })).toHaveAttribute('href', '/riders/42');
    });

    it('is plain text for visitors and for riders without a Zwift id', () => {
        const { rerender } = render(<RiderLink name="Ada" />);
        expect(screen.queryByRole('link')).toBeNull();
        auth.user = null;
        rerender(<RiderLink zwiftId="42" name="Ada" />);
        expect(screen.queryByRole('link')).toBeNull();
        expect(screen.getByText('Ada')).toBeInTheDocument();
    });
});
