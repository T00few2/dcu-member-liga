import { act, render, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, expect, it, vi } from 'vitest';
import Throbber, { QUIPS } from '@/components/shared/Throbber';

afterEach(() => vi.useRealTimers());

const quipSlot = () => screen.getByRole('status').querySelector('.throbber-quip')!;
const shownQuip = () => quipSlot().lastElementChild!.textContent!;

it('announces what is loading and hides the jokes from screen readers', () => {
    render(<Throbber label="Indlæser ruter…" />);
    expect(screen.getByRole('status')).toHaveTextContent('Indlæser ruter…');
    expect(QUIPS).toContain(shownQuip());
    expect(quipSlot()).toHaveAttribute('aria-hidden', 'true');
});

it('rolls on to the next joke and stops the clock when unmounted', () => {
    vi.useFakeTimers();
    const { unmount } = render(<Throbber />);
    const first = shownQuip();
    expect(quipSlot().children).toHaveLength(1);
    act(() => { vi.advanceTimersByTime(3500); });
    expect(shownQuip()).toBe(QUIPS[(QUIPS.indexOf(first) + 1) % QUIPS.length]);
    expect(quipSlot().querySelector('.throbber-quip-out')).toHaveTextContent(first);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
});

it('leaves the random joke out of server markup', () => {
    const page = document.createElement('div');
    page.innerHTML = renderToString(<Throbber />);
    expect(page).toHaveTextContent(/^Indlæser…$/);
});
