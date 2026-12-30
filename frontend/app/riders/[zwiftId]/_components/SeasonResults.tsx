import Link from 'next/link';
import DeclassifiedBadge from '@/components/DeclassifiedBadge';
import CategoryPill from '@/components/shared/CategoryPill';
import { rowClass } from '@/app/results/_components/StandingsTable';
import { formatTime } from '@/app/results/_components/formatTime';
import { formatDateShort } from '@/lib/formatDate';
import type { LigaCategoryDef } from '@/lib/ligaCategories';
import { raceEventLabel, raceResultHref } from '@/lib/riderResults';
import type { RiderSeason } from '@/types/rider';

const MEDALS: Record<number, string> = { 1: '🥇', 2: '🥈', 3: '🥉' };

function Position({ position, riderCount }: { position: number | null; riderCount: number }) {
    if (position === null) return <span className="text-muted-foreground">DNF</span>;
    return (
        <>
            {MEDALS[position] && <span aria-hidden className="mr-1">{MEDALS[position]}</span>}
            <span className="font-bold text-foreground">{position}</span>
            <span className="text-xs text-muted-foreground"> / {riderCount}</span>
        </>
    );
}

export default function SeasonResults({ season, cats }: { season: RiderSeason; cats: LigaCategoryDef[] }) {
    const { standing, events, results } = season;
    const archived = season.id !== null;
    // Archived divisions may share a name with a current one but not its colour.
    const pillCats = archived ? undefined : cats;
    return (
        <section className="space-y-3">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h2 className="text-xl font-semibold text-foreground">{season.name ?? 'Denne sæson'}</h2>
                {standing && (
                    <p className="text-sm text-muted-foreground">
                        Nr. <strong className="text-foreground">{standing.position}</strong> af {standing.riderCount} i{' '}
                        {standing.category} · <strong className="text-foreground">{standing.points}</strong> point
                    </p>
                )}
            </div>
            <div className="bg-card border border-border rounded-lg overflow-hidden shadow-sm">
                <div className="overflow-x-auto">
                    <table className="w-full text-left text-sm whitespace-nowrap">
                        <thead className="bg-[#E7E3D6] text-slate-800 border-b-2 border-slate-300">
                            <tr>
                                <th className="px-3 py-3">Dato</th>
                                <th className="px-3 py-3">Løb</th>
                                <th className="px-3 py-3">Placering</th>
                                <th className="px-3 py-3">Division</th>
                                <th className="px-3 py-3 text-right">Tid</th>
                                <th className="px-3 py-3 text-right">Løbspoint</th>
                                <th className="px-3 py-3 text-right">Sæsonpoint</th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                            {events.map((event) => (
                                <tr key={event.eventId} className={`${rowClass(false)} font-medium`}>
                                    <td className="px-3 py-3 text-muted-foreground">Samlet</td>
                                    <td className="px-3 py-3 text-foreground whitespace-normal min-w-[9rem]">{event.eventName}</td>
                                    <td className="px-3 py-3"><Position {...event} /></td>
                                    <td className="px-3 py-3"><CategoryPill name={event.category} cats={pillCats} /></td>
                                    <td className="px-3 py-3 text-right">-</td>
                                    <td className="px-3 py-3 text-right">{event.points}</td>
                                    <td className="px-3 py-3 text-right font-bold text-foreground">{event.seasonPoints ?? '-'}</td>
                                </tr>
                            ))}
                            {results.map((result) => {
                                const eventLabel = raceEventLabel(result);
                                return (
                                    <tr key={`${result.raceId}-${result.category}`} className={rowClass(false)}>
                                        <td className="px-3 py-3 text-muted-foreground">{formatDateShort(result.date)}</td>
                                        <td className="px-3 py-3 whitespace-normal min-w-[9rem]">
                                            {archived ? (
                                                <span className="font-medium text-foreground">{result.raceName}</span>
                                            ) : (
                                                <Link
                                                    href={raceResultHref(result)}
                                                    className="font-medium text-foreground hover:text-primary hover:underline underline-offset-2"
                                                >
                                                    {result.raceName}
                                                </Link>
                                            )}
                                            <DeclassifiedBadge show={result.declassified} />
                                            {eventLabel && <div className="text-xs text-muted-foreground">{eventLabel}</div>}
                                        </td>
                                        <td className="px-3 py-3"><Position {...result} /></td>
                                        <td className="px-3 py-3"><CategoryPill name={result.category} cats={pillCats} /></td>
                                        <td className="px-3 py-3 text-right font-mono text-muted-foreground">
                                            {result.position === null ? '-' : formatTime(result.finishTime)}
                                        </td>
                                        <td className="px-3 py-3 text-right text-muted-foreground">
                                            {result.position === null ? '-' : result.racePoints}
                                        </td>
                                        <td className="px-3 py-3 text-right font-bold text-foreground">{result.seasonPoints ?? '-'}</td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </div>
            </div>
        </section>
    );
}
