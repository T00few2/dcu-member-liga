'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { formatDateShort, fromTimestamp } from '@/lib/formatDate';
import { VELO2_DIVISION_NAMES } from '@/lib/ligaCategories';

interface SpecialEventListItem {
    id: string;
    name: string;
    resultsPhase?: string;
    divisionsConfirmed: boolean;
}

interface DivisionDef {
    name: string;
    velo2Categories: string[];
}

interface SignedUpRiders {
    category: string;
    chosenCategory: string | null;
    riders: number;
}

interface RaceSummary {
    id: string;
    name: string;
    date?: string;
    started: boolean;
    hasZwiftEvent: boolean;
    configuredCategories: string[];
    missingPens: string[];
    signups: number;
    signupsByDivision: Record<string, number>;
    staleSignups: number;
    staleRegistered: number;
    signupsWithoutVelo2: number;
}

interface ChoiceRow {
    zwiftId: string;
    name: string;
    baseDivision: string | null;
    chosenDivision: string;
    valid: boolean;
    setBy?: string;
    updatedAt?: string;
}

interface Overview {
    event: {
        id: string;
        name: string;
        divisions: DivisionDef[];
        divisionsConfirmed: boolean;
        locked: boolean;
    };
    categoryOrder: string[];
    riderCountsByCategory: Record<string, number>;
    ridersWithoutVelo2: number;
    /** Distinct riders signed up for at least one race; a rider in two races counts once. */
    signedUpRiders?: SignedUpRiders[];
    races: RaceSummary[];
    choices: ChoiceRow[];
}

/** mergedWithAbove[i] = category i shares a division with category i-1. */
function mergeFlagsFromDivisions(order: string[], divisions: DivisionDef[]): boolean[] {
    const firstOfGroup = new Set(divisions.map((d) => d.velo2Categories[0]));
    return order.map((cat, i) => i > 0 && !firstOfGroup.has(cat));
}

function divisionsFromMergeFlags(order: string[], merged: boolean[]): DivisionDef[] {
    const out: DivisionDef[] = [];
    order.forEach((cat, i) => {
        if (i === 0 || !merged[i]) {
            out.push({ name: VELO2_DIVISION_NAMES[out.length] ?? `${out.length + 1}`, velo2Categories: [cat] });
        } else {
            out[out.length - 1].velo2Categories.push(cat);
        }
    });
    return out;
}

/**
 * Signed-up riders per division under any grouping, saved or not. Same rule as the backend's
 * effective_division: a choice follows its vELO2 category, and counts only when it is above the
 * rider's own division.
 */
function signedUpByDivision(divisions: DivisionDef[], signedUp: SignedUpRiders[]): number[] {
    const counts = divisions.map(() => 0);
    signedUp.forEach(({ category, chosenCategory, riders }) => {
        const base = divisions.findIndex((d) => d.velo2Categories.includes(category));
        if (base < 0) return;
        const chosen = chosenCategory ? divisions.findIndex((d) => d.velo2Categories.includes(chosenCategory)) : -1;
        counts[chosen >= 0 && chosen < base ? chosen : base] += riders;
    });
    return counts;
}

const sum = (counts: number[]) => counts.reduce((total, n) => total + n, 0);

function Loading() {
    return (
        <div role="status" className="flex items-center justify-center gap-3 p-12 text-muted-foreground">
            <span className="w-8 h-8 border-4 border-primary/30 border-t-primary rounded-full animate-spin" />
            Indlæser…
        </div>
    );
}

const HOURS_BEFORE_START_WARNING = 24;

export default function SpecialsManager() {
    const { user } = useAuth();
    const queryClient = useQueryClient();
    const [events, setEvents] = useState<SpecialEventListItem[] | null>(null);
    const [eventId, setEventId] = useState<string>('');
    const [overview, setOverview] = useState<Overview | null>(null);
    const [merged, setMerged] = useState<boolean[]>([]);
    const [confirmed, setConfirmed] = useState(false);
    const [busy, setBusy] = useState(false);
    const [message, setMessage] = useState<string | null>(null);

    const authHeaders = useCallback(async (): Promise<HeadersInit> => {
        const token = await user?.getIdToken();
        return { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };
    }, [user]);

    const applyOverview = useCallback((data: Overview) => {
        setOverview(data);
        setMerged(mergeFlagsFromDivisions(data.categoryOrder, data.event.divisions));
        setConfirmed(data.event.divisionsConfirmed);
    }, []);

    useEffect(() => {
        if (!user) return;
        (async () => {
            const res = await fetch(`${API_URL}/admin/specials`, { headers: await authHeaders() });
            const data = await res.json().catch(() => ({}));
            const list: SpecialEventListItem[] = data.events ?? [];
            setEvents(list);
            setEventId((current) => current || list[0]?.id || '');
        })().catch(() => setEvents([]));
    }, [user, authHeaders]);

    const loadOverview = useCallback(async () => {
        if (!user || !eventId) return;
        setBusy(true);
        try {
            const res = await fetch(`${API_URL}/admin/specials/${eventId}`, { headers: await authHeaders() });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                setMessage(data.message || 'Kunne ikke hente eventet');
                return;
            }
            applyOverview(data as Overview);
        } catch {
            setMessage('Kunne ikke hente eventet');
        } finally {
            setBusy(false);
        }
    }, [user, eventId, authHeaders, applyOverview]);

    useEffect(() => {
        setMessage(null);
        loadOverview();
    }, [loadOverview]);

    const order = overview?.categoryOrder ?? [];
    const proposed = useMemo(() => divisionsFromMergeFlags(order, merged), [order, merged]);
    const signedUpCounts = overview?.signedUpRiders ? signedUpByDivision(proposed, overview.signedUpRiders) : null;
    const savedKey = JSON.stringify(overview?.event.divisions.map((d) => d.velo2Categories) ?? []);
    const proposedKey = JSON.stringify(proposed.map((d) => d.velo2Categories));
    const groupingChanged = !!overview && savedKey !== proposedKey;
    const confirmedChanged = !!overview && confirmed !== overview.event.divisionsConfirmed;
    const totalSignups = overview?.races.reduce((sum, r) => sum + r.signups, 0) ?? 0;

    const firstRaceStart = useMemo(() => {
        const times = (overview?.races ?? [])
            .map((r) => fromTimestamp(r.date)?.getTime())
            .filter((t): t is number => typeof t === 'number' && Number.isFinite(t));
        return times.length ? Math.min(...times) : null;
    }, [overview]);

    const save = async () => {
        if (!overview) return;
        if (groupingChanged && firstRaceStart !== null) {
            const hoursLeft = (firstRaceStart - Date.now()) / 3_600_000;
            if (hoursLeft < HOURS_BEFORE_START_WARNING && !confirm(
                `Første løb starter om ${Math.max(0, Math.round(hoursLeft))} timer. `
                + 'Vil du stadig ændre divisionerne? Tilmeldte skal derefter synkroniseres til nye Zwift-starter.',
            )) return;
        }
        setBusy(true);
        setMessage(null);
        try {
            const res = await fetch(`${API_URL}/admin/specials/${overview.event.id}/divisions`, {
                method: 'PUT',
                headers: await authHeaders(),
                body: JSON.stringify({
                    ...(groupingChanged ? { divisions: proposed } : {}),
                    divisionsConfirmed: confirmed,
                }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) {
                setMessage(data.message || 'Kunne ikke gemme');
                return;
            }
            applyOverview(data as Overview);
            const stale = (data as Overview).races.reduce((s, r) => s + r.staleSignups, 0);
            setMessage(stale > 0
                ? `Gemt. ${stale} tilmelding(er) står i en anden Zwift-start end deres nye division — synkronisér løbene nedenfor.`
                : 'Gemt.');
            await queryClient.invalidateQueries({ queryKey: ['profile'] });
        } finally {
            setBusy(false);
        }
    };

    const syncRace = async (raceId: string) => {
        setBusy(true);
        setMessage(null);
        try {
            const res = await fetch(`${API_URL}/races/${raceId}/sync-signups`, {
                method: 'POST',
                headers: await authHeaders(),
            });
            const data = await res.json().catch(() => ({}));
            setMessage(!res.ok
                ? (data.message || 'Synkronisering fejlede')
                : data.noZwiftEvent
                ? `Ingen Zwift-event endnu: ${data.divisionsUpdated ?? 0} tilmelding(er) fik opdateret division. `
                    + 'De registreres på Zwift, når løbet har event-ID\'er.'
                : `Synkroniseret: ${data.registered ?? 0} tilmeldt, ${data.moved ?? 0} flyttet, ${data.failed ?? 0} fejlede.`);
        } finally {
            setBusy(false);
        }
        await loadOverview();
    };

    const clearChoice = async (zwiftId: string, name: string) => {
        if (!overview || !confirm(`Nulstil ${name}s valg, så rytteren kører i sin vELO2-division?`)) return;
        setBusy(true);
        try {
            const res = await fetch(`${API_URL}/admin/specials/${overview.event.id}/choices/${zwiftId}`, {
                method: 'DELETE',
                headers: await authHeaders(),
            });
            const data = await res.json().catch(() => ({}));
            if (res.ok) applyOverview(data as Overview);
            setMessage(data.message || (res.ok ? 'Nulstillet' : 'Kunne ikke nulstille'));
        } finally {
            setBusy(false);
        }
    };

    if (events === null) return <Loading />;
    if (events.length === 0) {
        return (
            <div className="bg-card border border-border rounded-lg p-6 text-muted-foreground">
                Der er ingen special-events med vELO2-divisioner. Opret et under League Management → Events
                med klassen &quot;Special&quot; og &quot;Divisioner efter: vELO2&quot;.
            </div>
        );
    }

    return (
        <div className="space-y-6">
            <div className="flex flex-wrap items-end gap-4">
                <div>
                    <label className="block text-sm font-medium mb-1">Special-event</label>
                    <select
                        value={eventId}
                        onChange={(e) => {
                            setOverview(null);
                            setEventId(e.target.value);
                        }}
                        className="p-2 border border-input rounded bg-background min-w-[16rem]"
                    >
                        {events.map((e) => (
                            <option key={e.id} value={e.id}>{e.name}</option>
                        ))}
                    </select>
                </div>
                {overview?.event.locked && (
                    <span className="text-sm rounded bg-amber-100 text-amber-900 dark:bg-amber-950/40 dark:text-amber-200 px-3 py-2">
                        Eventet er startet — ryttere kan ikke længere skifte division.
                    </span>
                )}
            </div>

            {message && (
                <div className="rounded border border-border bg-muted/40 px-4 py-3 text-sm">{message}</div>
            )}

            {!overview && busy && <Loading />}

            {overview && (
                <>
                    <section className="bg-card border border-border rounded-lg p-6 space-y-4">
                        <div>
                            <h2 className="text-xl font-semibold">Divisioner</h2>
                            <p className="text-sm text-muted-foreground mt-1">
                                Hver vELO2-kategori er sin egen division, A til J. Slå en kategori sammen med den over for
                                at samle små felter. Navnene følger rækkefølgen, så de nederste Zwift-starter bliver tomme:
                                slås I og J sammen, hedder den nye division I, og start J står tom. Registrerede er alle
                                registrerede ryttere med vELO2 nu, også dem der ikke er tilmeldt{overview.ridersWithoutVelo2 > 0
                                    ? ` (${overview.ridersWithoutVelo2} uden vELO2 kan ikke tilmelde sig)` : ''}.
                                Tilmeldte er ryttere tilmeldt mindst ét løb; hver rytter tælles én gang.
                            </p>
                        </div>

                        <table className="w-full max-w-3xl text-sm">
                            <thead>
                                <tr className="text-left text-muted-foreground border-b border-border">
                                    <th className="py-2">vELO2-kategori</th>
                                    <th className="py-2 text-right">Registrerede</th>
                                    <th className="py-2 pl-6">Slå sammen med ovenstående</th>
                                    <th className="py-2 pl-6">Division</th>
                                    <th className="py-2 pl-6 text-right">Tilmeldte</th>
                                </tr>
                            </thead>
                            <tbody>
                                {proposed.flatMap((div, d) => {
                                    const letter = VELO2_DIVISION_NAMES[d];
                                    const span = div.velo2Categories.length;
                                    const riders = div.velo2Categories.reduce((s, c) => s + (overview.riderCountsByCategory[c] ?? 0), 0);
                                    return div.velo2Categories.map((cat, k) => {
                                        const i = order.indexOf(cat);
                                        const lastInGroup = k === span - 1;
                                        return (
                                            <tr key={cat} className={lastInGroup ? 'border-b border-border' : ''}>
                                                <td className="py-2">{cat}</td>
                                                <td className="py-2 text-right tabular-nums">{overview.riderCountsByCategory[cat] ?? 0}</td>
                                                <td className="py-2 pl-6">
                                                    {i > 0 && (
                                                        <input
                                                            type="checkbox"
                                                            checked={!!merged[i]}
                                                            disabled={busy || overview.event.locked}
                                                            onChange={(e) => setMerged((prev) => prev.map((v, j) => (j === i ? e.target.checked : v)))}
                                                            aria-label={`Slå ${cat} sammen med ${order[i - 1]}`}
                                                        />
                                                    )}
                                                </td>
                                                {k === 0 && (
                                                    <>
                                                        <td rowSpan={span} className="py-2 pl-6 align-middle border-l border-border">
                                                            <span className="font-semibold">{letter}</span>
                                                            {span > 1 && (
                                                                <span className="ml-2 text-muted-foreground tabular-nums">{riders} registrerede</span>
                                                            )}
                                                        </td>
                                                        <td rowSpan={span} className="py-2 text-right align-middle tabular-nums">
                                                            {signedUpCounts?.[d] ?? '–'}
                                                        </td>
                                                    </>
                                                )}
                                            </tr>
                                        );
                                    });
                                })}
                            </tbody>
                            <tfoot>
                                <tr className="font-semibold">
                                    <th scope="row" className="py-2 text-left">I alt</th>
                                    <td className="py-2 text-right tabular-nums">
                                        {sum(order.map((cat) => overview.riderCountsByCategory[cat] ?? 0))}
                                    </td>
                                    <td />
                                    <td className="border-l border-border" />
                                    <td className="py-2 text-right tabular-nums">
                                        {signedUpCounts ? sum(signedUpCounts) : '–'}
                                    </td>
                                </tr>
                            </tfoot>
                        </table>
                        {proposed.length < VELO2_DIVISION_NAMES.length && (
                            <p className="text-sm text-muted-foreground">
                                Tomme Zwift-starter: {VELO2_DIVISION_NAMES.slice(proposed.length).join(', ')}
                            </p>
                        )}

                        <label className="flex items-center gap-2 text-sm">
                            <input
                                type="checkbox"
                                checked={confirmed}
                                disabled={busy}
                                onChange={(e) => setConfirmed(e.target.checked)}
                            />
                            Divisionerne er endelige: vis dem for rytterne (ellers står der &quot;TBD&quot;), og lad dem vælge en højere division
                        </label>

                        <div className="flex items-center gap-3">
                            <button
                                onClick={save}
                                disabled={busy || (!groupingChanged && !confirmedChanged)}
                                className="bg-primary text-primary-foreground px-4 py-2 rounded font-medium disabled:opacity-50"
                            >
                                Gem divisioner
                            </button>
                            {groupingChanged && totalSignups > 0 && (
                                <span className="text-sm text-amber-700 dark:text-amber-300">
                                    Der er allerede {totalSignups} tilmeldinger — synkronisér løbene efter du har gemt.
                                </span>
                            )}
                            {groupingChanged && (
                                <button
                                    onClick={() => setMerged(mergeFlagsFromDivisions(order, overview.event.divisions))}
                                    disabled={busy}
                                    className="text-sm text-muted-foreground underline"
                                >
                                    Fortryd
                                </button>
                            )}
                        </div>
                    </section>

                    <section className="bg-card border border-border rounded-lg p-6 space-y-3">
                        <h2 className="text-xl font-semibold">Løb og Zwift-starter</h2>
                        {overview.races.length === 0 && (
                            <p className="text-sm text-muted-foreground">
                                Ingen løb er knyttet til eventet endnu. Vælg eventet under &quot;Special-event&quot; i løbsformularen.
                            </p>
                        )}
                        {overview.races.map((race) => (
                            <div key={race.id} className="border border-border rounded p-4 space-y-2">
                                <div className="flex flex-wrap items-center justify-between gap-2">
                                    <div>
                                        <div className="font-semibold">{race.name}</div>
                                        <div className="text-xs text-muted-foreground">
                                            {race.date ? formatDateShort(fromTimestamp(race.date) || new Date(race.date)) : 'Ingen dato'}
                                            {race.started ? ' · startet' : ''}
                                        </div>
                                    </div>
                                    <button
                                        onClick={() => syncRace(race.id)}
                                        disabled={busy || race.started || race.signups === 0}
                                        className="text-sm border border-border rounded px-3 py-1.5 hover:bg-muted disabled:opacity-50"
                                    >
                                        Synkronisér tilmeldinger
                                    </button>
                                </div>
                                <div className="text-sm">
                                    {race.signups} tilmeldt
                                    {race.signups > 0 && (
                                        <span className="text-muted-foreground">
                                            {' '}({Object.entries(race.signupsByDivision)
                                                .sort(([a], [b]) => a.localeCompare(b))
                                                .map(([d, n]) => `${d}: ${n}`).join(', ')})
                                        </span>
                                    )}
                                </div>
                                {race.staleSignups > 0 && (
                                    <div className="text-sm text-amber-700 dark:text-amber-300">
                                        {race.hasZwiftEvent
                                            ? `${race.staleSignups} står i en anden start end deres nuværende division — synkronisér.`
                                            : [
                                                race.staleSignups > race.staleRegistered
                                                    ? `${race.staleSignups - race.staleRegistered} har en gammel division på tilmeldingen — synkronisér for at opdatere den.`
                                                    : '',
                                                race.staleRegistered > 0
                                                    ? `${race.staleRegistered} er registreret på Zwift i en gammel start og flyttes først, når løbet har Zwift-event-ID'er.`
                                                    : '',
                                            ].filter(Boolean).join(' ')}
                                    </div>
                                )}
                                {!race.hasZwiftEvent && (
                                    <div className="text-sm text-muted-foreground">
                                        Løbet har ingen Zwift-event-ID endnu. Tilmeldte venter og bliver registreret på Zwift ved
                                        første synkronisering, når ID&apos;erne er sat.
                                    </div>
                                )}
                                {race.signupsWithoutVelo2 > 0 && (
                                    <div className="text-sm text-amber-700 dark:text-amber-300">
                                        {race.signupsWithoutVelo2} tilmeldte har ikke længere en vELO2-rating.
                                    </div>
                                )}
                                {race.missingPens.length > 0 ? (
                                    <div className="text-sm text-red-600">
                                        Løbet mangler Zwift-start for {race.missingPens.join(', ')} — ryttere i de divisioner kan
                                        ikke tilmelde sig. Løbets kategorier: {race.configuredCategories.join(', ') || 'ingen'}.
                                    </div>
                                ) : (
                                    <div className="text-xs text-muted-foreground">
                                        Zwift-starter: {race.configuredCategories.join(', ')}
                                    </div>
                                )}
                            </div>
                        ))}
                    </section>

                    <section className="bg-card border border-border rounded-lg p-6 space-y-3">
                        <h2 className="text-xl font-semibold">Ryttere der kører højere</h2>
                        {overview.choices.length === 0 ? (
                            <p className="text-sm text-muted-foreground">Ingen har valgt en højere division.</p>
                        ) : (
                            <table className="w-full text-sm">
                                <thead>
                                    <tr className="text-left text-muted-foreground border-b border-border">
                                        <th className="py-2">Rytter</th>
                                        <th className="py-2">vELO2-division</th>
                                        <th className="py-2">Valgt</th>
                                        <th className="py-2" />
                                    </tr>
                                </thead>
                                <tbody>
                                    {overview.choices.map((c) => (
                                        <tr key={c.zwiftId} className="border-b border-border/50">
                                            <td className="py-2">{c.name}</td>
                                            <td className="py-2">{c.baseDivision ?? '–'}</td>
                                            <td className="py-2">
                                                {c.chosenDivision}
                                                {!c.valid && (
                                                    <span className="ml-2 text-xs text-amber-700 dark:text-amber-300">
                                                        (gælder ikke efter ny inddeling)
                                                    </span>
                                                )}
                                            </td>
                                            <td className="py-2 text-right">
                                                <button
                                                    onClick={() => clearChoice(c.zwiftId, c.name)}
                                                    disabled={busy}
                                                    className="text-sm underline text-muted-foreground disabled:opacity-50"
                                                >
                                                    Nulstil
                                                </button>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        )}
                    </section>
                </>
            )}
        </div>
    );
}
