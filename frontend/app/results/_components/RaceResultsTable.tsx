'use client';

import { useState } from 'react';
import type {
    Race,
    Sprint,
    ResultEntry,
    DualRecordingVerification,
    PublicWeightVerificationRecord,
} from '@/types/live';
import { formatDateShort } from '@/lib/formatDate';
import { formatTime, formatGap } from './formatTime';
import { STICKY_NAME, STICKY_RANK, rowClass } from './StandingsTable';
import { lapsLabel } from '@/lib/raceLaps';
import DualRecordingStatusBadge from '@/components/DualRecordingStatusBadge';
import PublicWeightVerificationStatusBadge from '@/components/PublicWeightVerificationStatusBadge';
import DualRecordingResultModal from '@/components/DualRecordingResultModal';
import DeclassifiedBadge, { isRiderDeclassified } from '@/components/DeclassifiedBadge';
import RiderLink from '@/components/shared/RiderLink';
import RideBadges from '@/components/RideBadges';
import { badgesByZwiftId } from '@/lib/rideBadges';
import type { RideStatsCategory } from '@/types/rideStats';
import type { User } from 'firebase/auth';
import { API_URL } from '@/lib/api';
import type { DualRecordingResult } from '@/hooks/useDualRecording';

interface Props {
    races: Race[];
    selectedRaceId: string;
    setSelectedRaceId: (id: string) => void;
    selectedRace: Race | undefined;
    availableRaceCategories: string[];
    displayRaceCategory: string;
    selectedCategory: string;
    setSelectedCategory: (cat: string) => void;
    displayLaps: number | undefined;
    raceResults: ResultEntry[];
    sprintColumns: string[];
    bestSplitTimes: Record<string, number>;
    getSprintHeader: (key: string) => string;
    leaguePointsByZwiftId?: Map<string, number>;
    clubByZwiftId?: Map<string, string>;
    drVerifications?: Map<string, DualRecordingVerification>;
    weightVerifications?: Map<string, PublicWeightVerificationRecord>;
    user?: User | null;
    /** Base path for DR detail fetch, e.g. `/archives/{id}/races/{raceId}`. Defaults to `/races/{selectedRaceId}`. */
    drVerificationsApiBase?: string;
    pointsColumnLabel?: string;
    /** When true, parent owns the race/event selector. */
    hideRaceSelector?: boolean;
    getRaceOptionLabel?: (race: Race) => string;
    eventContextLabel?: string;
    /** Ride stats for the shown category; adds Frontsvin/Hjulslikker/Wattmonster badges. */
    rideStats?: RideStatsCategory | null;
    /** The signed-in rider's row is highlighted. */
    highlightZwiftId?: string | null;
}

export default function RaceResultsTable({
    races,
    selectedRaceId,
    setSelectedRaceId,
    selectedRace,
    availableRaceCategories,
    displayRaceCategory,
    selectedCategory,
    setSelectedCategory,
    displayLaps,
    raceResults,
    sprintColumns,
    bestSplitTimes,
    getSprintHeader,
    leaguePointsByZwiftId,
    clubByZwiftId,
    drVerifications,
    weightVerifications,
    user = null,
    drVerificationsApiBase,
    pointsColumnLabel = 'Ligapoint',
    hideRaceSelector = false,
    getRaceOptionLabel,
    eventContextLabel,
    highlightZwiftId = null,
    rideStats,
}: Props) {
    const rideBadges = badgesByZwiftId(rideStats);
    const rideStatsByZwiftId = new Map((rideStats?.riders ?? []).filter((r) => r.zwiftId).map((r) => [r.zwiftId as string, r]));
    const [drModal, setDrModal] = useState<{ name: string; verification: DualRecordingVerification; zwiftId: string } | null>(null);
    const [drDetailResult, setDrDetailResult] = useState<DualRecordingResult | null>(null);
    const [drDetailLoading, setDrDetailLoading] = useState(false);
    const [drDetailError, setDrDetailError] = useState<string | null>(null);

    const loadDualRecordingDetail = async (riderZwiftId: string): Promise<void> => {
        if (!user || !selectedRaceId) return;
        setDrDetailLoading(true);
        setDrDetailError(null);
        setDrDetailResult(null);
        try {
            const token = await user.getIdToken();
            const base = drVerificationsApiBase || `/races/${selectedRaceId}`;
            const res = await fetch(
                `${API_URL}${base}/dr-verifications/${riderZwiftId}`,
                { headers: { Authorization: `Bearer ${token}` } },
            );
            const data = await res.json();
            if (!res.ok) {
                setDrDetailError(data?.message || 'Kunne ikke hente Dual Recording-grafen');
                return;
            }
            // Archived summaries without stream blobs still return 200 for status display.
            if (data?.streamUnavailable && !data?.zwift && !data?.strava) {
                setDrDetailResult(null);
                setDrDetailError(null);
                return;
            }
            setDrDetailResult(data as DualRecordingResult);
        } catch {
            setDrDetailError('Network error while loading DR stream graph');
        } finally {
            setDrDetailLoading(false);
        }
    };

    const showFinishPointsColumn = raceResults.some(r => (r.finishPoints ?? 0) > 0);
    const showTotalPointsColumn = raceResults.some(r => (r.totalPoints ?? 0) > 0);
    const showLeaguePointsColumn = !!leaguePointsByZwiftId && raceResults.some(r => leaguePointsByZwiftId.has(r.zwiftId));
    const showDrColumn = true;
    const normalizeWeightStatus = (status?: string): 'pending' | 'approved' | 'rejected' | '' => {
        const normalized = String(status || '').trim().toLowerCase();
        if (normalized === 'pending' || normalized === 'submitted') return 'pending';
        if (normalized === 'approved') return 'approved';
        if (normalized === 'rejected') return 'rejected';
        return '';
    };
    const showWeightVerificationColumn = true;

    return (
        <>
        <div className="space-y-6">
            {!hideRaceSelector && (
                <div className="flex flex-col sm:flex-row gap-4 items-start sm:items-center justify-between bg-card border border-border p-4 rounded-lg shadow-sm">
                    <div className="flex flex-col gap-1 w-full sm:w-auto">
                        <label htmlFor="race-results-race" className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Vælg løb</label>
                        <select
                            id="race-results-race"
                            value={selectedRaceId}
                            onChange={(e) => setSelectedRaceId(e.target.value)}
                            className="bg-background border border-input rounded px-3 py-2 text-foreground font-medium w-full sm:w-80"
                        >
                            {races.map(r => (
                                <option key={r.id} value={r.id}>
                                    {getRaceOptionLabel
                                        ? getRaceOptionLabel(r)
                                        : `${formatDateShort(r.date)} - ${r.name}`}
                                </option>
                            ))}
                            {races.length === 0 && <option>Ingen løb fundet</option>}
                        </select>
                    </div>

                    {selectedRace && (
                        <div className="text-right hidden sm:block">
                            {eventContextLabel && (
                                <div className="text-xs text-muted-foreground mb-0.5">{eventContextLabel}</div>
                            )}
                            <div className="text-sm font-medium text-card-foreground">{selectedRace.map}</div>
                            <div className="text-xs text-muted-foreground">{selectedRace.routeName || 'Rute følger'}{selectedRace.routeName ? ` • ${lapsLabel(displayLaps)}` : ''}</div>
                        </div>
                    )}
                </div>
            )}

            {hideRaceSelector && eventContextLabel && (
                <div className="text-sm text-muted-foreground px-1">
                    {eventContextLabel}
                    {selectedRace?.name ? ` · ${selectedRace.name}` : ''}
                </div>
            )}

            {/* Category Tabs */}
            <div className="flex gap-2 border-b border-border pb-1 overflow-x-auto">
                {availableRaceCategories.map(cat => (
                    <button
                        key={cat}
                        onClick={() => setSelectedCategory(cat)}
                        className={`px-4 py-2 rounded-t-md font-bold text-sm transition-colors whitespace-nowrap ${displayRaceCategory === cat
                            ? 'bg-primary text-primary-foreground'
                            : 'bg-muted/30 text-muted-foreground hover:bg-muted/50 hover:text-foreground'
                            }`}
                    >
                        {cat}
                    </button>
                ))}
            </div>

            {/* Results Table */}
            <div className="bg-card border border-border rounded-lg overflow-hidden shadow-sm">
                {raceResults.length > 0 ? (
                    <div className="overflow-x-auto">
                        <table className="w-full text-left text-sm whitespace-nowrap">
                            <thead className="bg-[#E7E3D6] text-slate-800 border-b-2 border-slate-300">
                                <tr>
                                    <th className={`${STICKY_RANK} bg-[#E7E3D6] px-1 sm:px-2 py-3 text-center`}>Pos</th>
                                    <th className={`${STICKY_NAME} bg-[#E7E3D6] px-2 sm:px-4 py-3`}>Rytter</th>
                                    <th className="px-4 py-3">Klub</th>
                                    <th className="px-4 py-3 text-right">Tid</th>
                                    {sprintColumns.map(sprintKey => (
                                        <th
                                            key={sprintKey}
                                            className="px-2 py-3 text-center text-xs uppercase tracking-wider text-muted-foreground/70 whitespace-normal sm:max-w-[120px] min-w-[80px]"
                                        >
                                            {getSprintHeader(sprintKey)}
                                        </th>
                                    ))}
                                    {showFinishPointsColumn && (
                                        <th className="px-4 py-3 text-right text-muted-foreground/70">Målpoint</th>
                                    )}
                                    {showTotalPointsColumn && (
                                        <th className="px-4 py-3 text-right font-bold text-primary">Total point</th>
                                    )}
                                    {showLeaguePointsColumn && (
                                        <th className="px-4 py-3 text-right font-bold text-primary">{pointsColumnLabel}</th>
                                    )}
                                    {showDrColumn && (
                                        <th className="px-4 py-3 text-center whitespace-normal leading-tight" title="Dual Recording">Dual Recording</th>
                                    )}
                                    {showWeightVerificationColumn && (
                                        <th className="px-4 py-3 text-center whitespace-normal leading-tight" title="Vægtverifikation">Vægt</th>
                                    )}
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-border">
                                {raceResults.map((rider, idx) => {
                                    const drVerification = drVerifications?.get(rider.zwiftId);
                                    const isTransfer = String(rider.raceStatus || '').toUpperCase() === 'XFER' || rider.categoryTransfer === true;
                                    const isDnf = !isTransfer && (!rider.finishTime || rider.finishTime <= 0);
                                    const isDeclassified = isRiderDeclassified(rider.zwiftId, selectedRace, rider);
                                    return (
                                    <tr
                                        key={rider.zwiftId}
                                        className={rowClass(rider.zwiftId === highlightZwiftId)}
                                        aria-current={rider.zwiftId === highlightZwiftId ? 'true' : undefined}
                                    >
                                        <td className={`${STICKY_RANK} bg-inherit px-1 sm:px-2 py-3 text-center font-medium text-muted-foreground`}>{isTransfer && rider.finishRank ? rider.finishRank : idx + 1}</td>
                                        <td className={`${STICKY_NAME} bg-inherit px-2 sm:px-4 py-3 font-medium text-card-foreground whitespace-normal`}>
                                            <span className="inline-flex flex-wrap items-center">
                                                <RiderLink zwiftId={rider.zwiftId} name={rider.name} />
                                                <DeclassifiedBadge show={isDeclassified} />
                                                <RideBadges
                                                    badges={rideBadges.get(rider.zwiftId)}
                                                    rider={rideStatsByZwiftId.get(rider.zwiftId)}
                                                />
                                            </span>
                                        </td>
                                        <td className="px-4 py-3 text-muted-foreground">{rider.club || clubByZwiftId?.get(rider.zwiftId) || '-'}</td>
                                        <td className="px-4 py-3 text-right font-mono text-muted-foreground">{formatTime(rider.finishTime, rider.raceStatus)}</td>
                                        {sprintColumns.map(sprintKey => {
                                            if (isDnf) {
                                                return (
                                                    <td key={sprintKey} className="px-4 py-3 text-center text-muted-foreground">
                                                        -
                                                    </td>
                                                );
                                            }
                                            const val = rider.sprintDetails?.[sprintKey];
                                            const best = bestSplitTimes[sprintKey];

                                            let displayVal: React.ReactNode = '-';

                                            if (val !== undefined && val !== null) {
                                                if (best) {
                                                    const diff = (val as number) - best;
                                                    if (diff === 0) displayVal = <span className="text-green-600 dark:text-green-400 font-bold">0.00</span>;
                                                    else displayVal = <span className="text-red-500 dark:text-red-400">+{formatGap(diff)}</span>;
                                                } else {
                                                    displayVal = val;
                                                }
                                            }

                                            return (
                                                <td key={sprintKey} className="px-4 py-3 text-center text-muted-foreground">
                                                    {displayVal}
                                                </td>
                                            );
                                        })}
                                        {showFinishPointsColumn && (
                                            <td className="px-4 py-3 text-right text-muted-foreground font-medium">{isDnf ? '-' : rider.finishPoints}</td>
                                        )}
                                        {showTotalPointsColumn && (
                                            <td className="px-4 py-3 text-right font-bold text-foreground">{isDnf ? '-' : rider.totalPoints}</td>
                                        )}
                                        {showLeaguePointsColumn && (
                                            <td className="px-4 py-3 text-right font-bold text-foreground">
                                                {isDnf ? '-' : (leaguePointsByZwiftId?.get(rider.zwiftId) ?? '-')}
                                            </td>
                                        )}
                                        {showDrColumn && (
                                            <td className="px-4 py-3 text-center">
                                                {drVerification && (
                                                    <DualRecordingStatusBadge
                                                        verification={drVerification}
                                                        onClick={() => {
                                                            setDrModal({
                                                                name: rider.name,
                                                                verification: drVerification,
                                                                zwiftId: rider.zwiftId,
                                                            });
                                                            void loadDualRecordingDetail(rider.zwiftId);
                                                        }}
                                                    />
                                                )}
                                            </td>
                                        )}
                                        {showWeightVerificationColumn && (
                                            <td className="px-4 py-3 text-center">
                                                <PublicWeightVerificationStatusBadge
                                                    status={normalizeWeightStatus(weightVerifications?.get(rider.zwiftId)?.status)}
                                                />
                                            </td>
                                        )}
                                    </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                ) : (
                    <div className="p-12 text-center">
                        <p className="text-muted-foreground mb-4">
                            Ingen resultater tilgængelige for <span className="font-semibold text-foreground">{selectedRace?.name}</span> ({displayRaceCategory})
                        </p>
                        {selectedRace?.eventId || (selectedRace?.eventConfiguration && selectedRace.eventConfiguration.length > 0) ? (
                            <div className="inline-block px-4 py-2 bg-primary/10 text-primary rounded text-sm">
                                Resultatbehandling afventer eller er ufuldstændig. Prøv igen senere.
                            </div>
                        ) : (
                            <div className="inline-block px-4 py-2 bg-yellow-500/10 text-yellow-600 dark:text-yellow-400 rounded text-sm">
                                Begivenheds-ID er endnu ikke tilføjet. Resultater kan ikke hentes.
                            </div>
                        )}
                    </div>
                )}
            </div>
        </div>
        {drModal && (
            <DualRecordingResultModal
                open
                onClose={() => {
                    setDrModal(null);
                    setDrDetailResult(null);
                    setDrDetailError(null);
                    setDrDetailLoading(false);
                }}
                riderName={drModal.name}
                verification={drModal.verification}
                streamResult={drDetailResult}
                streamLoading={drDetailLoading}
                streamError={drDetailError}
                hideHeartRate
                showRunActions={false}
            />
        )}
    </>
    );
}
