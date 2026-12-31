import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ScoreStat from '@/app/riders/[zwiftId]/_components/ScoreStat';

function text(score: unknown, monthAgo?: number) {
    return render(<dl><ScoreStat label="vELO" score={score} monthAgo={monthAgo} /></dl>).container.textContent;
}

describe('ScoreStat', () => {
    it('shows which way the score went and by how much', () => {
        expect(text(1523, 1500)).toBe('vELO1523▲Op 23 seneste måned');
        expect(text(1488, 1500)).toBe('vELO1488▼Ned 12 seneste måned');
    });

    it('compares the rounded scores, so the change fits the number shown', () => {
        expect(text(1500.4, 1499.6)).toBe('vELO1500Uændret seneste måned');
    });

    it('shows only the score without an earlier one, and a dash without a score', () => {
        expect(text(1500)).toBe('vELO1500');
        expect(text('N/A', 1500)).toBe('vELO-');
        expect(text(null, 500)).toBe('vELO-');
    });
});
