import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

vi.mock('@/lib/firebase', () => ({ app: {}, auth: {}, db: {}, storage: {} }));
vi.mock('next/navigation', () => ({ usePathname: () => '/' }));
vi.mock('@/lib/auth-context', () => ({
    useAuth: () => ({ user: null, loading: false, isRegistered: false, logOut: vi.fn() }),
}));
vi.mock('@/hooks/useNotifications', () => ({ useNotifications: () => ({}) }));
vi.mock('@/components/SignInModal', () => ({
    default: () => <div data-testid="sign-in-modal" />,
}));

import Navbar from '@/components/Navbar';

describe('Navbar sticky header', () => {
    it('sticks the bar and the notices together, with overlays outside', () => {
        const { container } = render(<Navbar belowNav={<div data-testid="notices" />} />);
        const header = container.querySelector('.sticky');
        expect(header).not.toBeNull();
        expect(header!.querySelector('nav')).not.toBeNull();
        expect(header!.contains(screen.getByTestId('notices'))).toBe(true);
        // Mobile drawer and sign-in modal must not sit in the sticky header's stacking context.
        expect(header!.contains(screen.getByTestId('sign-in-modal'))).toBe(false);
        const fixedOverlays = Array.from(container.querySelectorAll('.fixed.xl\\:hidden'));
        expect(fixedOverlays.length).toBeGreaterThan(0);
        fixedOverlays.forEach((el) => expect(header!.contains(el)).toBe(false));
    });
});
