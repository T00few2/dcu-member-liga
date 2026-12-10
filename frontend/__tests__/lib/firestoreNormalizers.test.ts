import { describe, expect, it } from 'vitest';
import { normalizeRace } from '@/lib/firestore-normalizers';

describe('normalizeRace special marker', () => {
  it('keeps the special event a race belongs to', () => {
    const race = normalizeRace(
      { name: 'Afdeling 1', stageRaceId: 'ev1', special: { eventId: 'ev1', divisionRating: 'velo2' } },
      'r1',
    );
    expect(race.special).toEqual({ eventId: 'ev1', divisionRating: 'velo2' });
  });

  it('defaults the rating to league and drops a marker without an event', () => {
    expect(normalizeRace({ special: { eventId: 'ev2' } }, 'r2').special)
      .toEqual({ eventId: 'ev2', divisionRating: 'league' });
    expect(normalizeRace({ special: { divisionRating: 'velo2' } }, 'r3').special).toBeUndefined();
    expect(normalizeRace({}, 'r4').special).toBeUndefined();
  });
});
