import { describe, expect, it } from 'vitest';
import { formatDateShort, formatTimeWithTz, fromTimestamp } from '@/lib/formatDate';

describe('fromTimestamp league clock', () => {
    it('reads a naive race start as Copenhagen time, including winter and summer', () => {
        // CET (UTC+1) in November, CEST (UTC+2) in July.
        expect(fromTimestamp('2026-11-25T19:00')?.toISOString()).toBe('2026-11-25T18:00:00.000Z');
        expect(fromTimestamp('2026-07-15T19:00')?.toISOString()).toBe('2026-07-15T17:00:00.000Z');
    });

    it('keeps an explicit offset as that instant', () => {
        expect(fromTimestamp('2026-11-25T18:00:00.000Z')?.toISOString()).toBe('2026-11-25T18:00:00.000Z');
        expect(fromTimestamp('2026-11-25T19:00:00+01:00')?.toISOString()).toBe('2026-11-25T18:00:00.000Z');
    });

    it('reads a date-only value as Copenhagen midnight', () => {
        expect(fromTimestamp('2026-11-25')?.toISOString()).toBe('2026-11-24T23:00:00.000Z');
    });

    it('still shows the Copenhagen clock to a rider in another timezone', () => {
        const start = fromTimestamp('2026-11-25T19:00');
        expect(start).toBeTruthy();
        // 20:00 in Singapore is 13:00 in Copenhagen. The 19:00 start is still ahead.
        const singaporeEvening = Date.parse('2026-11-25T12:00:00.000Z');
        expect((start as Date).getTime()).toBeGreaterThan(singaporeEvening);

        expect(formatDateShort('2026-11-25T19:00')).toBe('25.11.2026');
        const label = formatTimeWithTz('2026-11-25T19:00');
        expect(label).toMatch(/19[:.]00/);
        expect(label).toMatch(/CET|GMT\+1/);
    });
});
