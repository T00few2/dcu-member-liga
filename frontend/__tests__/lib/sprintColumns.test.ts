import { describe, expect, it } from 'vitest';
import { getConfiguredSprintsForCategory, resolveSprintColumns, sprintResultLabel } from '@/lib/sprintColumns';
import type { SelectedSegment } from '@/types/admin';
import type { Race } from '@/types/live';

const champs = (count: number): SelectedSegment => ({
    id: '1056322864',
    count,
    name: 'Champs-Élysées',
    key: `1056322864_${count}`,
    direction: 'forward',
    lap: count,
});

const montmartre = (count: number): SelectedSegment => ({
    id: '1055881124',
    count,
    name: 'Montmartre KOM',
    key: `1055881124_${count}`,
    direction: 'forward',
    lap: count,
});

describe('resolveSprintColumns', () => {
    it('keeps configured sprints even when no rider has sprintDetails yet', () => {
        const configured = [montmartre(1), montmartre(2), montmartre(3), champs(1), champs(2)];
        expect(resolveSprintColumns(configured, [{ sprintDetails: {} }])).toEqual([
            '1055881124_1',
            '1055881124_2',
            '1055881124_3',
            '1056322864_1',
            '1056322864_2',
        ]);
    });

    it('orders configured sprints first, then leftover rider keys', () => {
        const configured = [champs(1)];
        const rows = [{ sprintDetails: { extra_1: 10, '1056322864_1': 5 } }];
        expect(resolveSprintColumns(configured, rows)).toEqual(['1056322864_1', 'extra_1']);
    });
});

describe('getConfiguredSprintsForCategory', () => {
    it('uses grouped race group sprints', () => {
        const race: Race = {
            id: 'r1',
            name: 'eCKD',
            date: '2026-09-17',
            eventMode: 'grouped',
            raceGroups: [
                {
                    id: 'g1',
                    name: 'High end',
                    eventId: 'evt-1',
                    categories: [{ category: '2. Division' }],
                    sprints: [montmartre(1), champs(1), champs(2)],
                },
            ],
        };
        expect(getConfiguredSprintsForCategory(race, '2. Division').map((s) => `${s.id}_${s.count}`)).toEqual([
            '1055881124_1',
            '1056322864_1',
            '1056322864_2',
        ]);
    });
});

describe('sprintResultLabel', () => {
    it('keeps race-lap headings and names the optional lead-in', () => {
        expect(sprintResultLabel({ name: 'Yorkshire Sprint', count: 1, lap: 1 })).toBe('Yorkshire Sprint #1');
        expect(sprintResultLabel({ name: 'Yorkshire Sprint', count: 0, lap: 0 })).toBe('Yorkshire Sprint (leadin)');
        expect(sprintResultLabel({ name: 'Acropolis Sprint', count: 1, lap: 0 })).toBe('Acropolis Sprint #1');
    });
});
