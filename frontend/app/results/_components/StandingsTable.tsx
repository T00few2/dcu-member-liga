import RiderLink from '@/components/shared/RiderLink';
import type { Race, StandingEntry } from '@/types/live';
import {
    buildLegacyStandingColumns,
    columnMatchesResult,
    type SeasonStandingColumn,
} from '@/lib/seasonUi';
import {
    DEFAULT_DIVISION_LEADER_JERSEY,
    type SeasonJerseyMarks,
    type SeasonJerseyRole,
} from '@/lib/seasonJerseys';

const DEFAULT_LEADER_JERSEY: StandingJersey = {
    src: DEFAULT_DIVISION_LEADER_JERSEY.src,
    alt: DEFAULT_DIVISION_LEADER_JERSEY.alt,
    title: 'Fører i divisionen må køre i Danish Cycling Member',
};

export type StandingJersey = {
    src: string;
    alt: string;
    title: string;
};

type ProcessedRider = StandingEntry & {
    calculatedTotal: number;
    countingKeys: Set<string>;
};

interface Props {
    currentStandings: ProcessedRider[];
    /** @deprecated Prefer `columns`. Used as fallback for Historik / legacy. */
    races?: Race[];
    columns?: SeasonStandingColumn[];
    availableStandingsCategories: string[];
    displayStandingsCategory: string;
    standingsCategory: string;
    setStandingsCategory: (cat: string) => void;
    clubByZwiftId?: Map<string, string>;
    title?: string;
    countingHint?: string;
    /** Season division leader may wear the individual classification jersey. */
    showDivisionLeaderJersey?: boolean;
    /** Replaces the default Danish Cycling Member image when set. */
    leaderJersey?: StandingJersey;
    /** Shown beside the division sprint leader. Omitted until a jersey is chosen. */
    sprintJersey?: StandingJersey | null;
    /** Shown beside the division KOM leader. Omitted until a jersey is chosen. */
    komJersey?: StandingJersey | null;
    /** Sprint leaders after last-race tiebreaks. Falls back to equal points when omitted. */
    sprintLeaderIds?: Set<string>;
    /** KOM leaders after last-race tiebreaks. Falls back to equal points when omitted. */
    komLeaderIds?: Set<string>;
    /** Classification-tab leaders. Falls back to equal totals when omitted. */
    leaderIds?: Set<string>;
    /**
     * Who rides each season jersey, and who only earned a lower one.
     * When set, this replaces the equal-points leader check.
     */
    jerseyRoles?: Map<string, SeasonJerseyMarks>;
    totalLabel?: string;
    /** The signed-in rider's row is highlighted. */
    highlightZwiftId?: string | null;
}

export default function StandingsTable({
    currentStandings,
    races = [],
    columns: columnsProp,
    availableStandingsCategories,
    displayStandingsCategory,
    standingsCategory,
    setStandingsCategory,
    clubByZwiftId,
    title = 'Førertavle',
    countingHint = 'Tæller ikke (uden for best-X)',
    showDivisionLeaderJersey = false,
    leaderJersey,
    sprintJersey = null,
    komJersey = null,
    sprintLeaderIds,
    komLeaderIds,
    leaderIds,
    jerseyRoles,
    totalLabel = 'Samlede point',
    highlightZwiftId = null,
}: Props) {
    const columns = columnsProp?.length
        ? columnsProp
        : buildLegacyStandingColumns(races);
    const leaderPoints = currentStandings[0]?.calculatedTotal;
    const individualJersey = leaderJersey ?? DEFAULT_LEADER_JERSEY;
    const sprintLeaderPoints = maxPoints(currentStandings, 'sprintPoints');
    const komLeaderPoints = maxPoints(currentStandings, 'komPoints');

    return (
        <div className="space-y-6">
            <div className="flex justify-between items-center mb-4">
                <h2 className="text-xl font-semibold text-card-foreground">{title}</h2>
                <div className="flex gap-2 bg-muted/20 rounded p-1 overflow-x-auto">
                    {availableStandingsCategories.map(cat => (
                        <button
                            key={cat}
                            onClick={() => setStandingsCategory(cat)}
                            className={`px-3 py-1 text-sm rounded transition-colors whitespace-nowrap ${displayStandingsCategory === cat
                                ? 'bg-primary text-primary-foreground shadow-sm'
                                : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'
                                }`}
                        >
                            {cat}
                        </button>
                    ))}
                </div>
            </div>

            <div className="bg-card border border-border rounded-lg overflow-hidden shadow-sm">
                {currentStandings.length > 0 ? (
                    <div className="overflow-x-auto">
                        <table className="w-full text-left text-sm whitespace-nowrap">
                            <thead className="bg-[#E7E3D6] text-slate-800 border-b-2 border-slate-300">
                                <tr>
                                    <th className={`${STICKY_RANK} bg-[#E7E3D6] px-1 sm:px-2 py-3 text-center`}>
                                        <span aria-hidden className="sm:hidden">#</span>
                                        <span className="sr-only sm:not-sr-only">Rang</span>
                                    </th>
                                    <th className={`${STICKY_NAME} bg-[#E7E3D6] px-2 sm:px-4 py-3`}>Rytter</th>
                                    <th className="px-4 py-3">Klub</th>
                                    <th className="px-4 py-3 text-center">Resultater</th>
                                    {columns.map((col) => (
                                        <th
                                            key={col.key}
                                            className="px-2 py-3 text-center text-xs font-medium text-muted-foreground whitespace-normal min-w-[60px]"
                                        >
                                            {col.label}
                                        </th>
                                    ))}
                                    <th className={`${STICKY_TOTAL} bg-[#E7E3D6] px-2 sm:px-4 py-3 text-right font-bold text-primary whitespace-normal leading-tight min-w-[4rem]`}>{totalLabel}</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {currentStandings.map((rider, idx) => {
                                    const roles = jerseyRoles?.get(rider.zwiftId);
                                    const individualRole = showDivisionLeaderJersey
                                        ? slotRole(jerseyRoles, roles, 'individual', wearsJersey(rider, leaderIds, leaderPoints))
                                        : undefined;
                                    const komRole = komJersey
                                        ? slotRole(jerseyRoles, roles, 'kom', wearsClassJersey(rider, komLeaderIds, 'komPoints', komLeaderPoints))
                                        : undefined;
                                    const sprintRole = sprintJersey
                                        ? slotRole(jerseyRoles, roles, 'sprint', wearsClassJersey(rider, sprintLeaderIds, 'sprintPoints', sprintLeaderPoints))
                                        : undefined;
                                    return (
                                    <tr
                                        key={rider.zwiftId}
                                        className={rowClass(rider.zwiftId === highlightZwiftId)}
                                        aria-current={rider.zwiftId === highlightZwiftId ? 'true' : undefined}
                                    >
                                        <td className={`${STICKY_RANK} bg-inherit px-1 sm:px-2 py-3 text-center font-medium text-muted-foreground`}>
                                            {idx === 0 ? '🥇' : idx === 1 ? '🥈' : idx === 2 ? '🥉' : idx + 1}
                                        </td>
                                        <td className={`${STICKY_NAME} bg-inherit px-2 sm:px-4 py-3 font-medium text-card-foreground whitespace-normal`}>
                                            <span className="flex flex-col items-start gap-1 sm:flex-row sm:flex-wrap sm:items-center sm:gap-2">
                                                <RiderLink zwiftId={rider.zwiftId} name={rider.name} />
                                                {(individualRole || (komRole && komJersey) || (sprintRole && sprintJersey)) && (
                                                    // One row of jerseys under the name on a phone, not one line each.
                                                    <span className="flex flex-wrap items-center gap-1">
                                                        {individualRole && (
                                                            <JerseyIcon jersey={individualJersey} role={individualRole} roles={roles} />
                                                        )}
                                                        {komRole && komJersey && (
                                                            <JerseyIcon jersey={komJersey} role={komRole} roles={roles} />
                                                        )}
                                                        {sprintRole && sprintJersey && (
                                                            <JerseyIcon jersey={sprintJersey} role={sprintRole} roles={roles} />
                                                        )}
                                                    </span>
                                                )}
                                            </span>
                                        </td>
                                        <td
                                            className="px-4 py-3 text-muted-foreground max-w-[14rem] truncate"
                                            title={clubByZwiftId?.get(rider.zwiftId) || undefined}
                                        >
                                            {clubByZwiftId?.get(rider.zwiftId) || '-'}
                                        </td>
                                        <td className="px-4 py-3 text-center text-muted-foreground">{rider.raceCount}</td>
                                        {columns.map((col) => {
                                            const result = rider.results.find((r) => columnMatchesResult(col, r));
                                            const isCounting = result ? rider.countingKeys.has(col.key) : false;
                                            return (
                                                <td
                                                    key={col.key}
                                                    className={`px-2 py-3 text-center text-sm ${result
                                                        ? isCounting
                                                            ? 'text-foreground font-medium'
                                                            : 'text-muted-foreground/50 line-through'
                                                        : 'text-muted-foreground'
                                                        }`}
                                                    title={result && !isCounting ? countingHint : undefined}
                                                >
                                                    {result ? result.points : '-'}
                                                </td>
                                            );
                                        })}
                                        <td className={`${STICKY_TOTAL} bg-inherit px-2 sm:px-4 py-3 text-right font-bold text-foreground text-base sm:text-lg`}>{rider.calculatedTotal}</td>
                                    </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                ) : (
                    <div className="p-12 text-center text-muted-foreground">
                        Ingen stilling tilgængelig endnu.
                    </div>
                )}
            </div>
        </div>
    );
}

/**
 * On a narrow screen the table scrolls sideways: rank and rider stay pinned on the left and the
 * total on the right. On a phone the three are kept narrow ("#" for rank, a slim rider column,
 * a wrapped "Samlede point" heading) so about 140 px are left for the scrolling columns.
 * Rank has a fixed width and the rider column pins exactly where it ends, so the rider never
 * slides over the rank. Sticky cells need a solid background, so rows have one too (bg-inherit).
 */
export const STICKY_RANK = 'sticky left-0 z-10 w-9 min-w-9 max-w-9 sm:w-14 sm:min-w-14 sm:max-w-14';
export const STICKY_NAME = 'sticky left-9 sm:left-14 z-10 min-w-[6.5rem] max-w-[7rem] sm:min-w-[8.5rem] sm:max-w-none shadow-[1px_0_0_0_var(--border)]';
export const STICKY_TOTAL = 'sticky right-0 z-10 shadow-[-1px_0_0_0_var(--border)]';

/** Alternating rows, and the signed-in rider's row in yellow. */
export function rowClass(isMe: boolean): string {
    return isMe
        ? 'transition bg-amber-50 dark:bg-amber-950 font-semibold'
        : 'transition odd:bg-card even:bg-[#f1efe7] hover:bg-muted';
}

function slotRole(
    jerseyRoles: Map<string, SeasonJerseyMarks> | undefined,
    roles: SeasonJerseyMarks | undefined,
    slot: keyof SeasonJerseyMarks,
    fallback: boolean,
): SeasonJerseyRole | undefined {
    if (jerseyRoles) return roles?.[slot];
    return fallback ? 'wear' : undefined;
}

function wearsJersey(rider: ProcessedRider, leaderIds: Set<string> | undefined, leaderPoints: number | undefined): boolean {
    if (leaderIds) return leaderIds.has(rider.zwiftId);
    return leaderPoints !== undefined && rider.calculatedTotal === leaderPoints;
}

function wearsClassJersey(
    rider: ProcessedRider,
    leaderIds: Set<string> | undefined,
    field: 'sprintPoints' | 'komPoints',
    leaderPoints: number,
): boolean {
    if (leaderIds) return leaderIds.has(rider.zwiftId);
    return leaderPoints > 0 && (rider[field] ?? 0) === leaderPoints;
}

function maxPoints(riders: ProcessedRider[], field: 'sprintPoints' | 'komPoints'): number {
    let max = 0;
    for (const rider of riders) {
        const value = Number(rider[field]) || 0;
        if (value > max) max = value;
    }
    return max;
}

function JerseyIcon({
    jersey,
    role,
    roles,
}: {
    jersey: StandingJersey;
    role: SeasonJerseyRole;
    roles?: SeasonJerseyMarks;
}) {
    const faded = role === 'ghost';
    return (
        // eslint-disable-next-line @next/next/no-img-element
        <img
            src={jersey.src}
            alt={jersey.alt}
            title={faded ? ghostTitle(jersey, roles) : jersey.title}
            className={`w-8 h-8 sm:w-10 sm:h-10 object-contain shrink-0 ${faded ? 'opacity-40' : ''}`}
        />
    );
}

function ghostTitle(jersey: StandingJersey, roles?: SeasonJerseyMarks): string {
    if (roles?.individual === 'wear') {
        return `${jersey.alt}: har trøjen, men kører i førertrøjen`;
    }
    if (roles?.kom === 'wear') {
        return `${jersey.alt}: har trøjen, men kører i bjergtrøjen`;
    }
    return `${jersey.alt}: har trøjen, men kører ikke i den`;
}
