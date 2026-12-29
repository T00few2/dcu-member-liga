import { act, render, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import Throbber, { QUIPS } from '@/components/shared/Throbber';

afterEach(() => vi.useRealTimers());

const shownQuip = () => QUIPS.find((quip) => screen.getByRole('status').textContent!.includes(quip));

it('announces what is loading and hides the jokes from screen readers', () => {
    render(<Throbber label="Indlæser ruter…" />);
    expect(screen.getByRole('status')).toHaveTextContent('Indlæser ruter…');
    expect(screen.getByText(shownQuip()!)).toHaveAttribute('aria-hidden', 'true');
});

it('moves on to another joke and stops the clock when unmounted', () => {
    vi.useFakeTimers();
    const { unmount } = render(<Throbber />);
    const first = shownQuip();
    act(() => { vi.advanceTimersByTime(3000); });
    expect(shownQuip()).toBeDefined();
    expect(shownQuip()).not.toBe(first);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
});

it('leaves the random joke out of server markup', () => {
    const html = renderToString(<Throbber />);
    expect(QUIPS.some((quip) => html.includes(quip))).toBe(false);
});
