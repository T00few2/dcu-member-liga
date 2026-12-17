/**
 * A Zwift / Strava / Discord link waiting for the rider to log in. "Log ind med Zwift" leaves the
 * site, so the confirm URL is kept here and /auth/zwift returns to it after the login.
 */
const KEY = 'pending_link_return';
const MAX_AGE_MS = 10 * 60 * 1000; // the backend rejects older links

export function savePendingLink(path: string): void {
    try {
        sessionStorage.setItem(KEY, JSON.stringify({ path, at: Date.now() }));
    } catch {
        // storage unavailable: the rider starts the link again after logging in
    }
}

/** The saved /register URL, once; null when there is none or it is too old. */
export function takePendingLink(): string | null {
    try {
        const raw = sessionStorage.getItem(KEY);
        sessionStorage.removeItem(KEY);
        const { path, at } = JSON.parse(raw || '{}');
        if (typeof path !== 'string' || !path.startsWith('/register?')) return null;
        return Date.now() - at < MAX_AGE_MS ? path : null;
    } catch {
        return null;
    }
}
