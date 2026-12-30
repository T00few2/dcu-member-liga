import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import PowerBars from '@/app/riders/[zwiftId]/_components/PowerBars';
import type { Participant } from '@/types/participant';

const rider = (fields: Partial<Participant>) => fields as Participant;

describe('PowerBars', () => {
    it('shows bars relative to the best, in watts or W/kg', () => {
        const { container } = render(
            <PowerBars participant={rider({ cp15s: 800, cp1min: null, cp20min: 300, weightInGrams: 75000 })} />,
        );
        expect(screen.getAllByRole('term').map((el) => el.textContent)).toEqual(['15 sek.', '20 min.']);
        expect(screen.getByText('300 W')).toBeInTheDocument();
        expect([...container.querySelectorAll<HTMLElement>('[style]')].map((el) => el.style.width))
            .toEqual(['100%', '37.5%']);
        fireEvent.click(screen.getByRole('button', { name: 'W/kg' }));
        expect(screen.getByText('4.00 W/kg')).toBeInTheDocument();
        expect(screen.queryByText('300 W')).toBeNull();
    });

    it('marks zMAP on 5 min. and zFTP on 20 min., also beyond the longest bar', () => {
        render(<PowerBars participant={rider({ cp5min: 300, cp20min: 200, zmap: 400, zftp: 240 })} />);
        expect(screen.getByTitle('zMAP 400 W')).toHaveStyle({ left: '100%' });
        expect(screen.getByTitle('zFTP 240 W')).toHaveStyle({ left: '60%' });
        expect(screen.getByText('zMAP (5 min.) og zFTP (20 min.)')).toBeInTheDocument();
    });

    it('has no marks or legend when Zwift has neither', () => {
        render(<PowerBars participant={rider({ cp5min: 300, zmap: 'N/A' })} />);
        expect(screen.queryByText(/zMAP|zFTP/)).toBeNull();
    });

    it('has no switch without a weight, and everything without efforts', () => {
        const { container, rerender } = render(<PowerBars participant={rider({ cp15s: 800 })} />);
        expect(screen.queryByRole('button')).toBeNull();
        expect(screen.getByText('800 W')).toBeInTheDocument();
        rerender(<PowerBars participant={rider({ weightInGrams: 75000 })} />);
        expect(container).toBeEmptyDOMElement();
    });
});
