'use client';

import type { Sprint } from '@/types/live';

export interface SprintsByLapProfileSegment {
    name: string;
    type: string;
    fromKm: number;
    toKm: number;
    direction?: string;
}

export interface SprintsByLapProfileData {
    leadInDistance: number;
    profileSegments: SprintsByLapProfileSegment[];
}

const normalize = (value?: string | null) => (value || '').trim().toLowerCase();

/** Direction suffix only when the Zwift name does not already say Reverse. */
export function formatSprintLabel(name: string, direction?: string | null): string {
    const trimmed = (name || '').trim();
    const isReverse = normalize(direction) === 'reverse';
    const alreadyReverse = /\b(reverse|rev\.?)$/i.test(trimmed);
    return isReverse && !alreadyReverse ? `${trimmed} Reverse` : trimmed;
}

export function normalizeSprintNameForMatch(name?: string): string {
    return (name || '')
        .normalize('NFD')
        .replace(/[\u0300-\u036f]/g, '')
        .trim()
        .toLowerCase()
        .replace(/['’`]/g, ' ')
        .replace(/\s+\(.*\)\s*$/g, '')
        .replace(/\s+(reverse|rev\.?)$/g, '')
        .replace(/[-_]+/g, ' ')
        .replace(/[^a-z0-9\s]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

export function normalizeSprintDirectionForMatch(direction?: string, name?: string): 'forward' | 'reverse' {
    const d = (direction || '').trim().toLowerCase();
    if (d === 'reverse' || d === 'rev' || d === 'r') return 'reverse';
    if (d === 'forward' || d === 'f') return 'forward';
    const n = (name || '').toLowerCase();
    if (n.includes('reverse') || n.includes(' rev')) return 'reverse';
    return 'forward';
}

export function buildProfileSegmentIndex(
    profileSegments: SprintsByLapProfileSegment[],
): Map<string, SprintsByLapProfileSegment> {
    const counters = new Map<string, number>();
    const index = new Map<string, SprintsByLapProfileSegment>();
    for (const seg of profileSegments) {
        const base = normalizeSprintNameForMatch(seg.name);
        const dir = normalizeSprintDirectionForMatch(seg.direction, seg.name);
        const keyBase = `${base}::${dir}`;
        const count = (counters.get(keyBase) || 0) + 1;
        counters.set(keyBase, count);
        index.set(`${keyBase}::${count}`, seg);
    }
    return index;
}

/** Prefer sprint occurrence `count` (Nth crossing); fall back to lap for legacy rows.

 * Lap 0 with count 0 is the optional lead-in pass. It is not occurrence 1.
 */
export function sprintProfileOccurrence(seg: Pick<Sprint, 'count' | 'lap'>): number {
    const count = Number(seg.count);
    if (Number(seg.lap) === 0 && !(Number.isFinite(count) && count > 0)) return 0;
    if (Number.isFinite(count) && count > 0) return count;
    const lap = Number(seg.lap);
    return Number.isFinite(lap) && lap > 0 ? lap : 1;
}

export function matchSprintProfileSegment(
    profileIndex: Map<string, SprintsByLapProfileSegment>,
    seg: Pick<Sprint, 'name' | 'direction' | 'count' | 'lap'>,
): SprintsByLapProfileSegment | null {
    const base = normalizeSprintNameForMatch(seg.name);
    const dir = normalizeSprintDirectionForMatch(seg.direction, seg.name);
    const occurrence = sprintProfileOccurrence(seg);
    return profileIndex.get(`${base}::${dir}::${occurrence}`) ?? null;
}

interface Props {
    sprints: Sprint[];
    profileData: SprintsByLapProfileData | null;
    /** Column heading for the segment name. Time trials use "Split". */
    nameHeading?: string;
}

export default function SprintsByLap({ sprints, profileData, nameHeading = 'Sprint' }: Props) {
    const sprintLabel = (seg: Sprint) => formatSprintLabel(seg.name, seg.direction);

    const profileIndex = profileData ? buildProfileSegmentIndex(profileData.profileSegments) : null;
    const leadIn = profileData?.leadInDistance ?? 0;

    // Match by occurrence count (Nth crossing of that name/direction), not lap.
    // Routes like Innsbruck KOM After Party pass the same segment multiple times on lap 1.
    const getKmFromTo = (seg: Sprint): { from: string; to: string } | null => {
        if (!profileIndex) return null;
        const match = matchSprintProfileSegment(profileIndex, seg);
        if (!match) return null;
        return {
            from: (Math.min(match.fromKm, match.toKm) + leadIn).toFixed(1),
            to: (Math.max(match.fromKm, match.toKm) + leadIn).toFixed(1),
        };
    };

    const getFromKmValue = (seg: Sprint): number => {
        if (!profileIndex) return Infinity;
        const match = matchSprintProfileSegment(profileIndex, seg);
        if (!match) return Infinity;
        return Math.min(match.fromKm, match.toKm) + leadIn;
    };

    const rows = [...sprints].sort((a, b) => {
        const aFrom = getFromKmValue(a);
        const bFrom = getFromKmValue(b);
        if (aFrom !== bFrom) return aFrom - bFrom;
        const lapOf = (lap?: number) => (lap == null ? 1 : lap);
        const lapDiff = lapOf(a.lap) - lapOf(b.lap);
        if (lapDiff !== 0) return lapDiff;
        return a.count - b.count;
    });

    const hasKmData = rows.some((s) => getKmFromTo(s) !== null);

    return (
        <div>
            <div className="overflow-x-auto">
                <table className="w-full text-sm border-collapse">
                    <thead>
                        <tr className="border-b border-border">
                            <th className="text-left py-1.5 pr-4 font-medium text-muted-foreground text-xs uppercase tracking-wide">{nameHeading}</th>
                            <th className="text-center py-1.5 px-3 font-medium text-muted-foreground text-xs uppercase tracking-wide whitespace-nowrap">Omgang</th>
                            {hasKmData && (
                                <>
                                    <th className="text-right py-1.5 px-3 font-medium text-muted-foreground text-xs uppercase tracking-wide whitespace-nowrap">Fra km</th>
                                    <th className="text-right py-1.5 pl-3 font-medium text-muted-foreground text-xs uppercase tracking-wide whitespace-nowrap">Til km</th>
                                </>
                            )}
                        </tr>
                    </thead>
                    <tbody>
                        {rows.map((seg, idx) => {
                            const kmFromTo = getKmFromTo(seg);
                            return (
                                <tr key={idx} className="border-b border-border/50 last:border-0">
                                    <td className="py-1.5 pr-4 font-medium text-card-foreground">{sprintLabel(seg)}</td>
                                    <td className="py-1.5 px-3 text-center text-muted-foreground">{seg.lap === 0 ? 'leadin' : (seg.lap || 1)}</td>
                                    {hasKmData && (
                                        <>
                                            <td className="py-1.5 px-3 text-right font-mono text-card-foreground">
                                                {kmFromTo ? `${kmFromTo.from}` : '—'}
                                            </td>
                                            <td className="py-1.5 pl-3 text-right font-mono text-card-foreground">
                                                {kmFromTo ? `${kmFromTo.to}` : '—'}
                                            </td>
                                        </>
                                    )}
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>
            {hasKmData && leadIn > 0 && (
                <p className="text-xs text-muted-foreground mt-2">
                    Distancer inkl lead-in ({leadIn.toFixed(1)} km)
                </p>
            )}
            {hasKmData && leadIn === 0 && (
                <p className="text-xs text-muted-foreground mt-2">
                    Distancer inkl lead-in
                </p>
            )}
        </div>
    );
}
