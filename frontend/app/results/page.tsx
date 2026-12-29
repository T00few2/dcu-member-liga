'use client';

import { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import { useAuth } from '@/lib/auth-context';
import { useProfileQuery } from '@/hooks/queries/useProfileQuery';
import { preferredResultCategory } from '@/lib/preferredResultCategory';
import { lapsLabel } from '@/lib/raceLaps';
import { usePathname, useRouter } from 'next/navigation';
import {
    useRacesQuery,
    useLeagueSettingsQuery,
    useStageRacesQuery,
    useRaceDrVerificationsQuery,
    useRaceWeightVerificationsQuery,
    useRideStatsQuery,
    useParticipantLookupQuery,
    useWomenResultsQuery,
} from '@/hooks/queries';
import { useFirestoreDoc } from '@/hooks/useFirestoreDoc';
import { normalizeRace } from '@/lib/firestore-normalizers';
import { getConfiguredSprintsForCategory, resolveSprintColumns, sprintResultLabel } from '@/lib/sprintColumns';
import type {
    Race,
    ResultEntry,
    StandingEntry,
} from '@/types/live';
import type { ClassificationJersey, StageRace } from '@/types/admin';
import StandingsTable, { type StandingJersey } from './_components/StandingsTable';
import ClubStandingsTable from './_components/ClubStandingsTable';
import RaceResultsTable from './_components/RaceResultsTable';
import ErrorBoundary from '@/components/ErrorBoundary';
import { sortCategoriesByRank } from '@/lib/categories';
import { buildClubStandings } from '@/lib/clubStandings';
import {
    classificationRankKey,
    compareClassificationRank,
    latestClassificationRaceId,
    type ClassificationKind,
} from '@/lib/classificationTiebreak';
import { assignSeasonJerseys } from '@/lib/seasonJerseys';
import {
    buildClassificationColumns,
    buildEventGcColumns,
    buildLegacyStandingColumns,
    buildSeasonStandingColumns,
    oneDayRaces,
    processStandingsForDisplay,
    raceOptionLabel,
    raceUsesVelo2,
    seasonClassLabel,
    seasonEvents,
    seasonModeEnabled,
    seasonRaces,
    specialEvents,
    tourEvents,
    tourStageRaces,
    velo2EventDivisionNames,
} from '@/lib/seasonUi';
import Throbber from '@/components/shared/Throbber';

const DEFAULT_CATEGORY_RANK = [
    'Diamond', 'Ruby', 'Emerald', 'Sapphire', 'Amethyst', 'Platinum', 'Gold', 'Silver', 'Bronze', 'Copper',
    // Also the vELO2 special-event divisions, A (Diamond) … J (Copper).
    'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J',
];

type ResultsTab = 'standings' | 'results' | 'tour' | 'special';

/** Tabs that show one event at a time (event picker + GC/races sub-tabs). */
function isEventTab(tab: ResultsTab): tab is 'tour' | 'special' {
    return tab === 'tour' || tab === 'special';
}
type StandingsClass = 'individual' | 'sprint' | 'kom' | 'clubs';

function parseStandingsClass(value: string | null): StandingsClass {
    if (value === 'sprint' || value === 'kom' || value === 'clubs') return value;
    return 'individual';
}

function standingJersey(
    row: ClassificationJersey | null | undefined,
    titleFor: (name: string) => string,
): StandingJersey | null {
    if (!row?.imageUrl) return null;
    const name = row.jerseyName || 'Trøje';
    return { src: row.imageUrl, alt: name, title: titleFor(name) };
}

type ResultsView =
    | { mode: 'race'; raceId: string }
    | { mode: 'eventGc'; eventId: string };

function parseResultsView(key: string): ResultsView | null {
    if (key.startsWith('gc:')) {
        const eventId = key.slice(3);
        return eventId ? { mode: 'eventGc', eventId } : null;
    }
    if (key.startsWith('race:')) {
        const raceId = key.slice(5);
        return raceId ? { mode: 'race', raceId } : null;
    }
    // Backward-compatible bare race id
    if (key) return { mode: 'race', raceId: key };
    return null;
}

function resultsViewKey(view: ResultsView): string {
    return view.mode === 'eventGc' ? `gc:${view.eventId}` : `race:${view.raceId}`;
}

function parseTab(value: string | null, hasTour: boolean, hasSpecial: boolean): ResultsTab {
    if (value === 'results') return 'results';
    if (value === 'tour' && hasTour) return 'tour';
    if (value === 'special' && hasSpecial) return 'special';
    return 'standings';
}

function parseTourViewParam(value: string | null): ResultsView | null {
    if (!value) return null;
    if (value === 'gc') return null; // needs event id from ?event=
    if (value.startsWith('stage:')) {
        const raceId = value.slice(6);
        return raceId ? { mode: 'race', raceId } : null;
    }
    return parseResultsView(value);
}

export default function ResultsPage() {
    const { user, loading: authLoading, isRegistered } = useAuth();
    // The rider's own Zwift id and division, so the page opens on their division and marks their row.
    const profileQuery = useProfileQuery();
    const myZwiftId = profileQuery.data?.zwiftId ? String(profileQuery.data.zwiftId) : null;
    const myCategory = (() => {
        const category = String(profileQuery.data?.ligaCategory?.category ?? '').trim();
        return category && category !== 'N/A' ? category : null;
    })();
    // Wait for the sign-in and the rider's profile before picking a division. While the sign-in
    // is restoring, user is still null, so without authLoading the page picked 1. Division.
    const waitingForProfile = authLoading || (!!user && profileQuery.isLoading);
    const router = useRouter();
    const pathname = usePathname();

    const [activeTab, setActiveTab] = useState<ResultsTab>('standings');
    const [oneDayViewKey, setOneDayViewKey] = useState<string>('');
    const [tourEventId, setTourEventId] = useState<string>('');
    // Event last picked on each event tab, so leaving a tab and coming back keeps it.
    const eventByTabRef = useRef<Partial<Record<ResultsTab, string>>>({});
    const [tourViewKey, setTourViewKey] = useState<string>('');
    const [lastTourStageId, setLastTourStageId] = useState<string>('');
    const [selectedCategory, setSelectedCategory] = useState<string>('A');
    // Until the rider picks a division in race results, show their own.
    const raceCategoryPickedRef = useRef(false);
    const chooseRaceCategory = useCallback((cat: string) => {
        raceCategoryPickedRef.current = true;
        setSelectedCategory(cat);
    }, []);
    const [standingsCategory, setStandingsCategory] = useState<string>('');
    const [standingsClass, setStandingsClass] = useState<StandingsClass>('individual');
    const [womenOnly, setWomenOnly] = useState(false);
    const [autoSelectStandingsCategory, setAutoSelectStandingsCategory] = useState(true);

    const racesQuery = useRacesQuery();
    const settingsQuery = useLeagueSettingsQuery();
    const stageRacesQuery = useStageRacesQuery();
    const participantsQuery = useParticipantLookupQuery();
    const womenQuery = useWomenResultsQuery(womenOnly);

    const womenRaceResults = useMemo(() => {
        const map = new Map<string, NonNullable<Race['results']>>();
        for (const race of womenQuery.data?.races ?? []) {
            if (race?.id) map.set(race.id, race.results ?? {});
        }
        return map;
    }, [womenQuery.data]);

    const womenEventStandings = useMemo(() => {
        const map = new Map<string, NonNullable<StageRace['standings']>>();
        for (const event of womenQuery.data?.events ?? []) {
            if (event?.id) map.set(event.id, event.standings ?? {});
        }
        return map;
    }, [womenQuery.data]);

    const stageRaces = useMemo(() => {
        const base = stageRacesQuery.data ?? [];
        if (!womenOnly) return base;
        return base.map((event) => ({
            ...event,
            standings: womenEventStandings.get(event.id) ?? {},
        }));
    }, [stageRacesQuery.data, womenOnly, womenQuery.data, womenEventStandings]);
    const tours = useMemo(() => tourEvents(stageRaces), [stageRaces]);
    const hasTour = tours.length > 0;
    const specials = useMemo(
        () => specialEvents(stageRaces, (racesQuery.data ?? []) as Race[]),
        [stageRaces, racesQuery.data],
    );
    const hasSpecial = specials.length > 0;
    /** Events shown by the current event tab (tours or special events). */
    const groupEvents = activeTab === 'special' ? specials : tours;
    const eventsForTab = useCallback(
        (tab: ResultsTab) => (tab === 'special' ? specials : tours),
        [specials, tours],
    );

    const resultsViewKeyState = isEventTab(activeTab) ? tourViewKey : oneDayViewKey;
    const resultsView = useMemo(
        () => parseResultsView(resultsViewKeyState),
        [resultsViewKeyState],
    );
    const selectedRaceId = resultsView?.mode === 'race' ? resultsView.raceId : '';
    const selectedGcEventId = resultsView?.mode === 'eventGc' ? resultsView.eventId : '';

    const drVerificationsQuery = useRaceDrVerificationsQuery(selectedRaceId || null);
    const weightVerificationsQuery = useRaceWeightVerificationsQuery(selectedRaceId || null);
    const rideStatsQuery = useRideStatsQuery(selectedRaceId || null);

    const liveRaceDoc = useFirestoreDoc<Race>('races', selectedRaceId || null);
    const liveStandingsDoc = useFirestoreDoc<{ standings: Record<string, StandingEntry[]> }>(
        'league',
        'standings',
    );

    const races = useMemo<Race[]>(() => {
        const base = (racesQuery.data ?? []) as Race[];
        if (womenOnly) {
            return base.map((race) => {
                const results = womenRaceResults.get(race.id);
                return { ...race, results: results ?? {} };
            });
        }
        if (!liveRaceDoc.data || !selectedRaceId) return base;
        const updated = normalizeRace(liveRaceDoc.data, selectedRaceId);
        return base.map(r => (r.id === selectedRaceId ? { ...r, ...updated } : r));
    }, [racesQuery.data, liveRaceDoc.data, selectedRaceId, womenOnly, womenQuery.data, womenRaceResults]);

    const eventsById = useMemo(
        () => new Map(stageRaces.map((e) => [e.id, e])),
        [stageRaces],
    );

    const seasonMode = seasonModeEnabled(stageRaces, settingsQuery.data?.seasonRankPoints);
    const standings = womenOnly
        ? (womenQuery.data?.standings ?? {})
        : (liveStandingsDoc.data?.standings ?? {});

    const sortedRaces = useMemo(
        () =>
            [...races].sort(
                (a, b) => new Date(a.date).getTime() - new Date(b.date).getTime(),
            ),
        [races],
    );

    const oneDayRaceList = useMemo(
        // Special races never count, so they are never listed as one-day races.
        () => (seasonMode ? oneDayRaces(sortedRaces, stageRaces) : seasonRaces(sortedRaces)),
        [seasonMode, sortedRaces, stageRaces],
    );

    const selectedTourEvent = tourEventId
        ? groupEvents.find((t) => t.id === tourEventId) ?? groupEvents[0]
        : groupEvents[0];
    const isSpecialTab = activeTab === 'special';

    const selectedTourStages = useMemo(
        () => (selectedTourEvent ? tourStageRaces(sortedRaces, selectedTourEvent.id) : []),
        [sortedRaces, selectedTourEvent],
    );

    const seasonColumns = useMemo(
        () => (seasonMode
            ? buildSeasonStandingColumns(sortedRaces, stageRaces)
            : buildLegacyStandingColumns(sortedRaces)),
        [seasonMode, sortedRaces, stageRaces],
    );

    const bestCount = seasonMode
        ? (settingsQuery.data?.seasonBestResultsCount ?? 0)
        : (settingsQuery.data?.bestRacesCount ?? 5);

    const configuredCategoryNames = useMemo(() => {
        const cats = settingsQuery.data?.ligaCategories;
        return Array.isArray(cats) ? cats.map((c: { name: string }) => c.name) : [];
    }, [settingsQuery.data]);

    const drVerifications = drVerificationsQuery.data ?? new Map();
    const weightVerifications = weightVerificationsQuery.data ?? new Map();
    const clubByZwiftId = useMemo(() => {
        const map = new Map<string, string>();
        const participants = Array.isArray(participantsQuery.data) ? participantsQuery.data : [];
        participants.forEach((participant: unknown) => {
            const value = participant as { zwiftId?: string | number; club?: string };
            const zwiftId = String(value?.zwiftId ?? '').trim();
            const club = String(value?.club ?? '').trim();
            if (!zwiftId || !club) return;
            map.set(zwiftId, club);
        });
        return map;
    }, [participantsQuery.data]);

    const categoryByZwiftId = useMemo(() => {
        const map = new Map<string, string>();
        const participants = Array.isArray(participantsQuery.data) ? participantsQuery.data : [];
        participants.forEach((participant: unknown) => {
            const value = participant as { zwiftId?: string | number; category?: string };
            const zwiftId = String(value?.zwiftId ?? '').trim();
            const category = String(value?.category ?? '').trim();
            if (!zwiftId || !category || category === 'N/A') return;
            map.set(zwiftId, category);
        });
        return map;
    }, [participantsQuery.data]);

    const writeUrl = useCallback((opts: {
        tab?: ResultsTab;
        eventId?: string;
        view?: ResultsView | null;
        standingsClass?: StandingsClass;
        /** One-day race shown on the results tab. */
        raceId?: string;
    }) => {
        const params = new URLSearchParams(
            typeof window === 'undefined' ? '' : window.location.search,
        );
        const tab = opts.tab ?? activeTab;
        params.set('tab', tab);
        const tabEvents = eventsForTab(tab);

        if (isEventTab(tab) && tabEvents.length > 0) {
            const eventId = opts.eventId
                ?? (tabEvents.some((t) => t.id === tourEventId) ? tourEventId : tabEvents[0]?.id);
            if (eventId) params.set('event', eventId);
            const view = opts.view;
            if (view?.mode === 'eventGc') {
                params.set('view', 'gc');
            } else if (view?.mode === 'race') {
                params.set('view', `stage:${view.raceId}`);
            } else if (opts.view === null) {
                params.delete('view');
            }
        } else if (tab === 'standings') {
            params.delete('event');
            const cls = opts.standingsClass ?? standingsClass;
            if (cls === 'individual') params.delete('view');
            else params.set('view', cls);
        } else {
            params.delete('event');
            params.delete('view');
        }
        if (tab === 'results' && opts.raceId) params.set('race', opts.raceId);
        else if (tab !== 'results') params.delete('race');

        const query = params.toString();
        router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    }, [activeTab, eventsForTab, standingsClass, tourEventId, router, pathname]);

    const setResultsTab = (tab: ResultsTab) => {
        const next = isEventTab(tab) && eventsForTab(tab).length === 0 ? 'standings' : tab;
        if (!isEventTab(next)) {
            setActiveTab(next);
            writeUrl({ tab: next });
            return;
        }
        const nextEvents = eventsForTab(next);
        const valid = (id: string | undefined) => !!id && nextEvents.some((e) => e.id === id);
        // Same tab: keep the current event. Other event tab: restore the event last picked there.
        const remembered = next === activeTab ? tourEventId : eventByTabRef.current[next];
        const eventId = valid(remembered) ? remembered! : nextEvents[0]?.id ?? '';
        if (eventId !== tourEventId) {
            setTourEventId(eventId);
            setTourViewKey('');
            setLastTourStageId('');
        }
        setActiveTab(next);
        writeUrl({ tab: next, eventId });
    };

    // Sync tab / tour selection from URL
    useEffect(() => {
        if (typeof window === 'undefined') return;
        const syncFromUrl = () => {
            const params = new URLSearchParams(window.location.search);
            const tab = parseTab(params.get('tab'), hasTour, hasSpecial);
            setActiveTab(tab);

            if (tab === 'standings') {
                setStandingsClass(parseStandingsClass(params.get('view')));
            }
            const raceParam = params.get('race');
            if (tab === 'results' && raceParam) {
                setOneDayViewKey(resultsViewKey({ mode: 'race', raceId: raceParam }));
            }

            const tabEvents = eventsForTab(tab);
            if (isEventTab(tab) && tabEvents.length > 0) {
                const eventParam = params.get('event');
                const matched = eventParam && tabEvents.some((t) => t.id === eventParam)
                    ? eventParam
                    : tabEvents[0]?.id;
                if (matched) setTourEventId(matched);

                const viewParam = params.get('view');
                if (viewParam === 'gc' && matched) {
                    setTourViewKey(resultsViewKey({ mode: 'eventGc', eventId: matched }));
                } else {
                    const parsed = parseTourViewParam(viewParam);
                    if (parsed?.mode === 'race') {
                        setTourViewKey(resultsViewKey(parsed));
                    }
                }
            }
        };
        syncFromUrl();
        window.addEventListener('popstate', syncFromUrl);
        return () => window.removeEventListener('popstate', syncFromUrl);
    }, [hasTour, hasSpecial, eventsForTab]);

    useEffect(() => {
        if (typeof window === 'undefined') return;
        const readWomen = () => {
            setWomenOnly(new URLSearchParams(window.location.search).get('women') === '1');
        };
        readWomen();
        window.addEventListener('popstate', readWomen);
        return () => window.removeEventListener('popstate', readWomen);
    }, []);

    // Default one-day race selection
    useEffect(() => {
        if (activeTab !== 'results') return;
        if (oneDayViewKey) {
            const parsed = parseResultsView(oneDayViewKey);
            if (parsed?.mode === 'race' && oneDayRaceList.some((r) => r.id === parsed.raceId)) {
                return;
            }
        }
        if (oneDayRaceList.length > 0) {
            // The latest race that has results (the list runs oldest first).
            const latest = [...oneDayRaceList].reverse().find(
                (r) => Object.values(r.results ?? {}).some((rows) => (rows?.length ?? 0) > 0),
            ) ?? oneDayRaceList[oneDayRaceList.length - 1];
            setOneDayViewKey(resultsViewKey({ mode: 'race', raceId: latest.id }));
        } else {
            setOneDayViewKey('');
        }
    }, [activeTab, oneDayRaceList, oneDayViewKey]);

    useEffect(() => {
        if (isEventTab(activeTab) && tourEventId) eventByTabRef.current[activeTab] = tourEventId;
    }, [activeTab, tourEventId]);

    // Default tour/special event + view
    useEffect(() => {
        if (!isEventTab(activeTab)) return;
        if (groupEvents.length === 0) {
            setActiveTab('standings');
            return;
        }
        if (!tourEventId || !groupEvents.some((t) => t.id === tourEventId)) {
            setTourEventId(groupEvents[0].id);
        }
    }, [groupEvents, tourEventId, activeTab]);

    useEffect(() => {
        if (!isEventTab(activeTab) || !selectedTourEvent) return;
        const stages = selectedTourStages;
        const parsed = parseResultsView(tourViewKey);
        const validRace = parsed?.mode === 'race'
            && stages.some((r) => r.id === parsed.raceId);
        const validGc = parsed?.mode === 'eventGc'
            && parsed.eventId === selectedTourEvent.id;
        if (validRace) {
            if (parsed.mode === 'race') setLastTourStageId(parsed.raceId);
            return;
        }
        if (validGc) return;

        // Default to Tour GC; fall back to first stage if GC event missing somehow
        const nextView: ResultsView = { mode: 'eventGc', eventId: selectedTourEvent.id };
        setTourViewKey(resultsViewKey(nextView));
        writeUrl({ tab: activeTab, eventId: selectedTourEvent.id, view: nextView });
    }, [activeTab, selectedTourEvent, selectedTourStages, tourViewKey, writeUrl]);
    const selectedRace = races.find(r => r.id === selectedRaceId);
    const selectedEvent = selectedRace?.stageRaceId
        ? eventsById.get(selectedRace.stageRaceId)
        : undefined;
    const selectedGcEvent = selectedGcEventId
        ? eventsById.get(selectedGcEventId)
        : undefined;

    const categoryRankOrder = useMemo(
        () => configuredCategoryNames.length > 0
            ? [...configuredCategoryNames, ...DEFAULT_CATEGORY_RANK]
            : DEFAULT_CATEGORY_RANK,
        [configuredCategoryNames],
    );

    const availableRaceCategories = useMemo(() => {
        let cats: string[];
        const eventDivisions = velo2EventDivisionNames(selectedEvent);
        if (selectedRace?.results && Object.keys(selectedRace.results).length > 0) {
            cats = Object.keys(selectedRace.results);
        } else if (eventDivisions) {
            cats = eventDivisions;
        } else if (selectedRace?.eventMode === 'multi' && selectedRace.eventConfiguration) {
            cats = selectedRace.eventConfiguration.map(c => c.customCategory).filter(Boolean) as string[];
        } else if (selectedRace?.singleModeCategories?.length) {
            cats = selectedRace.singleModeCategories.map(c => c.category).filter(Boolean) as string[];
        } else {
            cats = configuredCategoryNames.length > 0 ? configuredCategoryNames : ['A', 'B', 'C', 'D', 'E'];
        }
        return sortCategoriesByRank(cats, categoryRankOrder);
    }, [selectedRace, selectedEvent, configuredCategoryNames, categoryRankOrder]);

    const gcStandings: Record<string, StandingEntry[]> = (() => {
        const raw = selectedGcEvent?.standings;
        if (!raw || typeof raw !== 'object') return {};
        return raw as Record<string, StandingEntry[]>;
    })();
    const availableGcCategories = useMemo(() => {
        const cats = Object.keys(gcStandings);
        if (cats.length > 0) return sortCategoriesByRank(cats, categoryRankOrder);
        const eventDivisions = velo2EventDivisionNames(selectedGcEvent);
        if (eventDivisions) return eventDivisions;
        return configuredCategoryNames.length > 0
            ? sortCategoriesByRank(configuredCategoryNames, categoryRankOrder)
            : ['A', 'B', 'C', 'D', 'E'];
    }, [gcStandings, selectedGcEvent, configuredCategoryNames, categoryRankOrder]);

    const displayRaceCategory = (selectedRace && !availableRaceCategories.includes(selectedCategory) && availableRaceCategories.length > 0)
        ? availableRaceCategories[0]
        : selectedCategory;

    // Show the rider's own division in each race until they pick one themselves.
    useEffect(() => {
        if (raceCategoryPickedRef.current || !myZwiftId) return;
        const own = preferredResultCategory(selectedRace?.results, myZwiftId, myCategory)
            ?? (myCategory && availableRaceCategories.includes(myCategory) ? myCategory : null);
        if (own && own !== selectedCategory) setSelectedCategory(own);
    }, [selectedRace, myZwiftId, myCategory, availableRaceCategories, selectedCategory]);

    const displayGcCategory = (!availableGcCategories.includes(selectedCategory) && availableGcCategories.length > 0)
        ? availableGcCategories[0]
        : selectedCategory;

    const raceResults: ResultEntry[] = selectedRace?.results?.[displayRaceCategory] || [];
    const selectedRaceIsSpecial = Boolean(selectedRace?.special?.eventId);
    const leaguePointsByZwiftId = useMemo(() => {
        const map = new Map<string, number>();
        const raceKey = selectedRaceId;
        if (!raceKey) return map;
        // Special events don't feed the season: show the event's own GC points per race.
        const source = selectedRaceIsSpecial
            ? ((selectedEvent?.standings ?? {}) as Record<string, StandingEntry[]>)
            : standings;
        (source[displayRaceCategory] || []).forEach(entry => {
            const match = entry.results?.find(r => r.raceId === raceKey && r.source !== 'gc');
            if (match) map.set(entry.zwiftId, match.points);
        });
        return map;
    }, [standings, displayRaceCategory, selectedRaceId, selectedRaceIsSpecial, selectedEvent]);

    const displayLaps = useMemo(() => {
        if (!selectedRace) return undefined;
        if (selectedRace.eventMode === 'multi' && selectedRace.eventConfiguration) {
            const cfg = selectedRace.eventConfiguration.find(c => c.customCategory === displayRaceCategory);
            if (cfg?.laps) return cfg.laps;
        } else if (selectedRace.singleModeCategories?.length) {
            const cfg = selectedRace.singleModeCategories.find(c => c.category === displayRaceCategory);
            if (cfg?.laps) return cfg.laps;
        }
        return selectedRace.laps;
    }, [selectedRace, displayRaceCategory]);

    const availableStandingsCategories = useMemo(() => {
        const cats = Object.keys(standings).length > 0 ? Object.keys(standings) : [...availableRaceCategories];
        return sortCategoriesByRank(cats, categoryRankOrder);
    }, [standings, availableRaceCategories, categoryRankOrder]);

    const displayStandingsCategory = (Object.keys(standings).length > 0 && !availableStandingsCategories.includes(standingsCategory))
        ? availableStandingsCategories[0]
        : standingsCategory;

    const selectedRaceLoaded = !selectedRaceId || races.some(r => r.id === selectedRaceId);

    useEffect(() => {
        if (!autoSelectStandingsCategory) return;
        if (!selectedRaceLoaded && seasonMode) {
            // still allow standings categories from season doc
        } else if (!selectedRaceLoaded) {
            return;
        }
        if (availableStandingsCategories.length === 0 || waitingForProfile) return;
        const own = myZwiftId ? preferredResultCategory(standings, myZwiftId, myCategory) : null;
        const fallback = myCategory && availableStandingsCategories.includes(myCategory)
            ? myCategory
            : availableStandingsCategories[0];
        setStandingsCategory(own && availableStandingsCategories.includes(own) ? own : fallback);
        setAutoSelectStandingsCategory(false);
    }, [autoSelectStandingsCategory, selectedRaceLoaded, availableStandingsCategories, seasonMode,
        waitingForProfile, myZwiftId, myCategory, standings]);

    const handleStandingsCategoryChange = (cat: string) => {
        setStandingsCategory(cat);
        setAutoSelectStandingsCategory(false);
    };

    const currentStandings = useMemo(
        () => processStandingsForDisplay(
            standings[displayStandingsCategory] || [],
            seasonColumns,
            bestCount,
        ),
        [standings, displayStandingsCategory, seasonColumns, bestCount],
    );

    const classificationColumns = useMemo(
        () => buildClassificationColumns(sortedRaces, stageRaces),
        [sortedRaces, stageRaces],
    );

    const stageRaceIds = useMemo(
        () => new Set(seasonEvents(stageRaces).map((event) => event.id)),
        [stageRaces],
    );

    const lastClassificationRaceId = useMemo(
        () => latestClassificationRaceId(seasonRaces(sortedRaces), stageRaceIds, seasonMode),
        [sortedRaces, stageRaceIds, seasonMode],
    );

    const categoryStandings = standings[displayStandingsCategory] || [];

    const classificationStandings = useMemo(() => {
        if (standingsClass !== 'sprint' && standingsClass !== 'kom') return [];
        const kind: ClassificationKind = standingsClass;
        const pointsKey = kind === 'sprint' ? 'sprintPoints' : 'komPoints';
        const linesKey = kind === 'sprint' ? 'sprintResults' : 'komResults';
        const rows = categoryStandings.map((rider) => ({
            ...rider,
            totalPoints: rider[pointsKey] ?? 0,
            raceCount: (rider[linesKey] ?? []).length,
            results: (rider[linesKey] ?? []).map((line) => ({
                raceId: line.raceId,
                points: line.points,
                source: 'stage' as const,
            })),
        }));
        return processStandingsForDisplay(rows, classificationColumns, 0)
            .filter((rider) => rider.calculatedTotal > 0)
            .sort((a, b) => compareClassificationRank(
                classificationRankKey(a, kind, lastClassificationRaceId),
                classificationRankKey(b, kind, lastClassificationRaceId),
            ));
    }, [categoryStandings, standingsClass, classificationColumns, lastClassificationRaceId]);

    const clubRows = useMemo(
        () => buildClubStandings(standings, clubByZwiftId, categoryByZwiftId),
        [standings, clubByZwiftId, categoryByZwiftId],
    );

    const classificationJerseys = settingsQuery.data?.classificationJerseys;
    const individualJersey = standingJersey(
        classificationJerseys?.individual,
        (name) => `Fører i divisionen må køre i ${name}`,
    );
    const sprintJersey = standingJersey(
        classificationJerseys?.sprint,
        (name) => `Spurttrøje i divisionen: ${name}`,
    );
    const komJersey = standingJersey(
        classificationJerseys?.kom,
        (name) => `Bjergtrøje i divisionen: ${name}`,
    );
    const komJerseyOn = Boolean(classificationJerseys?.kom?.imageUrl);
    const sprintJerseyOn = Boolean(classificationJerseys?.sprint?.imageUrl);
    const showSeasonJerseys = !womenOnly;
    const jerseyRoles = useMemo(
        () => (showSeasonJerseys
            ? assignSeasonJerseys(categoryStandings, lastClassificationRaceId, {
                individual: true,
                kom: komJerseyOn,
                sprint: sprintJerseyOn,
            })
            : new Map()),
        [showSeasonJerseys, categoryStandings, lastClassificationRaceId, komJerseyOn, sprintJerseyOn],
    );

    const selectStandingsClass = (next: StandingsClass) => {
        setStandingsClass(next);
        writeUrl({ tab: 'standings', standingsClass: next });
    };

    const eventGcColumns = useMemo(
        () => (selectedGcEvent ? buildEventGcColumns(selectedGcEvent, sortedRaces) : []),
        [selectedGcEvent, sortedRaces],
    );

    const eventGcStandings = useMemo(
        () => processStandingsForDisplay(
            gcStandings[displayGcCategory] || [],
            eventGcColumns,
            selectedGcEvent?.bestRacesCount ?? 0,
        ),
        [gcStandings, displayGcCategory, eventGcColumns, selectedGcEvent],
    );

    const { sprintColumns, bestSplitTimes } = useMemo(() => {
        const orderedSprints = getConfiguredSprintsForCategory(selectedRace, displayRaceCategory);
        const finalColumns = resolveSprintColumns(orderedSprints, raceResults);
        const splitTimes: Record<string, number> = {};
        finalColumns.forEach(key => {
            const sample = raceResults.find(r => r.sprintDetails?.[key])?.sprintDetails?.[key];
            if (typeof sample === 'number' && sample > 1_000_000) {
                const times = raceResults.map(r => r.sprintDetails?.[key]).filter((v): v is number => typeof v === 'number' && v > 0);
                if (times.length > 0) splitTimes[key] = Math.min(...times);
            }
        });

        return { sprintColumns: finalColumns, bestSplitTimes: splitTimes };
    }, [selectedRace, raceResults, displayRaceCategory]);

    const setWomenView = (on: boolean) => {
        setWomenOnly(on);
        const params = new URLSearchParams(typeof window === 'undefined' ? '' : window.location.search);
        if (on) params.set('women', '1');
        else params.delete('women');
        const query = params.toString();
        router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    };

    const womenLoading = womenOnly && womenQuery.isLoading && !womenQuery.data;
    const isLoading = authLoading || racesQuery.isLoading || settingsQuery.isLoading || liveStandingsDoc.loading;

    if (isLoading) {
        return <Throbber label="Indlæser resultater…" size="page" />;
    }

    if (!isRegistered) return null;

    const getSprintHeader = (key: string): string => {
        const sourceSprints = getConfiguredSprintsForCategory(selectedRace, displayRaceCategory);

        if (sourceSprints.length === 0) return key.replace(/_/g, ' ');
        const sprint = sourceSprints.find(s => s.key === key || `${s.id}_${s.count}` === key || s.id === key);
        if (sprint) return sprintResultLabel(sprint);

        const parts = key.split('_');
        if (parts.length >= 2) {
            const match = sourceSprints.find(s => s.id == parts[0] && s.count == parseInt(parts[1]));
            if (match) return sprintResultLabel(match);
        }
        return key.replace(/_/g, ' ');
    };

    const getRaceLabel = (race: Race) =>
        raceOptionLabel(race, race.stageRaceId ? eventsById.get(race.stageRaceId) : null);

    const onOneDayViewChange = (key: string) => {
        setOneDayViewKey(key);
        const view = parseResultsView(key);
        if (view?.mode === 'race') writeUrl({ tab: 'results', raceId: view.raceId });
    };

    const onTourEventChange = (eventId: string) => {
        setTourEventId(eventId);
        setLastTourStageId('');
        const nextView: ResultsView = { mode: 'eventGc', eventId };
        setTourViewKey(resultsViewKey(nextView));
        writeUrl({ tab: activeTab, eventId, view: nextView });
    };

    const onTourViewChange = (key: string) => {
        setTourViewKey(key);
        const view = parseResultsView(key);
        if (view?.mode === 'race') setLastTourStageId(view.raceId);
        writeUrl({
            tab: activeTab,
            eventId: selectedTourEvent?.id,
            view,
        });
    };

    const tourSubTab: 'gc' | 'stages' =
        resultsView?.mode === 'eventGc' ? 'gc' : 'stages';

    const setTourSubTab = (sub: 'gc' | 'stages') => {
        if (!selectedTourEvent) return;
        if (sub === 'gc') {
            onTourViewChange(resultsViewKey({ mode: 'eventGc', eventId: selectedTourEvent.id }));
            return;
        }
        const stages = selectedTourStages;
        const preferred = lastTourStageId
            && stages.some((r) => r.id === lastTourStageId)
            ? lastTourStageId
            : stages[0]?.id;
        if (preferred) {
            onTourViewChange(resultsViewKey({ mode: 'race', raceId: preferred }));
        } else {
            onTourViewChange(resultsViewKey({ mode: 'eventGc', eventId: selectedTourEvent.id }));
        }
    };

    const tourTabLabel = (
        tourEventId && activeTab === 'tour'
            ? tours.find((t) => t.id === tourEventId)?.name
            : undefined
    ) || tours[0]?.name || 'Tour';
    const specialTabLabel = (
        tourEventId && activeTab === 'special'
            ? specials.find((t) => t.id === tourEventId)?.name
            : undefined
    ) || (specials.length === 1 ? specials[0].name : 'Special');
    const eventTabLabel = isSpecialTab ? specialTabLabel : tourTabLabel;
    const specialUsesVelo2 = isSpecialTab && selectedTourEvent?.divisionRating === 'velo2';

    const raceResultsPanel = (
        <RaceResultsTable
            races={isEventTab(activeTab) ? selectedTourStages : oneDayRaceList}
            selectedRaceId={selectedRaceId}
            setSelectedRaceId={(id) => {
                const key = resultsViewKey({ mode: 'race', raceId: id });
                if (isEventTab(activeTab)) onTourViewChange(key);
                else onOneDayViewChange(key);
            }}
            selectedRace={selectedRace}
            availableRaceCategories={availableRaceCategories}
            displayRaceCategory={displayRaceCategory}
            selectedCategory={selectedCategory}
            setSelectedCategory={chooseRaceCategory}
            displayLaps={displayLaps}
            raceResults={raceResults}
            sprintColumns={sprintColumns}
            bestSplitTimes={bestSplitTimes}
            getSprintHeader={getSprintHeader}
            leaguePointsByZwiftId={leaguePointsByZwiftId}
            clubByZwiftId={clubByZwiftId}
            drVerifications={drVerifications}
            weightVerifications={weightVerifications}
            user={user}
            highlightZwiftId={myZwiftId}
            hideRaceSelector
            pointsColumnLabel={selectedRaceIsSpecial ? 'Point (samlet)' : seasonMode ? 'Sæsonpoint' : 'Ligapoint'}
            getRaceOptionLabel={getRaceLabel}
            rideStats={rideStatsQuery.data?.categories?.[displayRaceCategory] ?? null}
            eventContextLabel={selectedEvent
                ? `${selectedEvent.name}${selectedRace?.stageIndex != null && selectedEvent.seasonClass === 'tour' ? ` · Etape ${selectedRace.stageIndex}` : ''}${raceUsesVelo2(selectedRace) ? ' · divisioner efter vELO2' : ''}`
                : undefined}
        />
    );

    return (
        <div className="max-w-6xl mx-auto px-4 py-8">
            <div className="mb-8 flex items-center gap-3">
                <h1 className="text-3xl font-bold text-foreground">Resultater & Stilling</h1>
                <button
                    type="button"
                    aria-pressed={womenOnly}
                    aria-label="Kun kvinder"
                    title="Kun kvinder"
                    onClick={() => setWomenView(!womenOnly)}
                    className={`w-9 h-9 rounded-full text-xl leading-none font-semibold transition ${womenOnly
                        ? 'bg-primary text-primary-foreground'
                        : 'border border-border text-foreground/80 hover:border-primary hover:text-primary'
                        }`}
                >
                    ♀
                </button>
            </div>
            {womenOnly && womenQuery.isError && (
                <p className="mb-6 text-sm text-destructive">Kvindestilling kunne ikke hentes.</p>
            )}
            {womenLoading ? (
                <Throbber label="Indlæser kvindestilling…" />
            ) : (
            <>
            <div className="flex gap-4 mb-8 border-b border-border overflow-x-auto">
                <button
                    onClick={() => setResultsTab('standings')}
                    className={`shrink-0 pb-2 px-4 font-medium transition ${activeTab === 'standings' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                >
                    {seasonMode ? 'Sæsonstilling' : 'Ligastilling'}
                </button>
                <button
                    onClick={() => setResultsTab('results')}
                    className={`shrink-0 pb-2 px-4 font-medium transition ${activeTab === 'results' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                >
                    Klassikere
                </button>
                {hasTour && (
                    <button
                        onClick={() => setResultsTab('tour')}
                        className={`shrink-0 pb-2 px-4 font-medium transition ${activeTab === 'tour' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                    >
                        {tourTabLabel}
                    </button>
                )}
                {hasSpecial && (
                    <button
                        onClick={() => setResultsTab('special')}
                        className={`shrink-0 pb-2 px-4 font-medium transition ${activeTab === 'special' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                    >
                        {specialTabLabel}
                    </button>
                )}
            </div>

            {activeTab === 'standings' && (
                <ErrorBoundary label="Sæsonstilling">
                    <div className="space-y-6">
                        <div className="flex gap-2 border-b border-border overflow-x-auto">
                            {([
                                ['individual', 'Individuel'],
                                ['sprint', 'Sprint'],
                                ['kom', 'KOM'],
                                ['clubs', 'Klub'],
                            ] as const).map(([key, label]) => (
                                <button
                                    key={key}
                                    type="button"
                                    onClick={() => selectStandingsClass(key)}
                                    className={`shrink-0 pb-2 px-4 text-sm font-medium transition ${standingsClass === key ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                                >
                                    {label}
                                </button>
                            ))}
                        </div>
                        {standingsClass === 'clubs' ? (
                            <ClubStandingsTable rows={clubRows} />
                        ) : standingsClass === 'individual' ? (
                            <StandingsTable
                                currentStandings={currentStandings}
                                columns={seasonColumns}
                                availableStandingsCategories={availableStandingsCategories}
                                displayStandingsCategory={displayStandingsCategory}
                                standingsCategory={standingsCategory}
                                setStandingsCategory={handleStandingsCategoryChange}
                                clubByZwiftId={clubByZwiftId}
                                highlightZwiftId={myZwiftId}
                                title={seasonMode ? 'Sæsonstilling' : 'Førertavle'}
                                countingHint={seasonMode
                                    ? 'Tæller ikke (uden for sæson best-X)'
                                    : 'Tæller ikke (uden for best-X)'}
                                showDivisionLeaderJersey={showSeasonJerseys}
                                leaderJersey={individualJersey ?? undefined}
                                sprintJersey={showSeasonJerseys ? sprintJersey : null}
                                komJersey={showSeasonJerseys ? komJersey : null}
                                jerseyRoles={jerseyRoles}
                            />
                        ) : (
                            <StandingsTable
                                currentStandings={classificationStandings}
                                columns={classificationColumns}
                                availableStandingsCategories={availableStandingsCategories}
                                displayStandingsCategory={displayStandingsCategory}
                                standingsCategory={standingsCategory}
                                setStandingsCategory={handleStandingsCategoryChange}
                                clubByZwiftId={clubByZwiftId}
                                highlightZwiftId={myZwiftId}
                                title={standingsClass === 'sprint' ? 'Sprint' : 'KOM'}
                                totalLabel={standingsClass === 'sprint' ? 'Sprintpoint' : 'KOM-point'}
                                countingHint="Tæller med"
                                showDivisionLeaderJersey={showSeasonJerseys}
                                leaderJersey={individualJersey ?? undefined}
                                sprintJersey={showSeasonJerseys ? sprintJersey : null}
                                komJersey={showSeasonJerseys ? komJersey : null}
                                jerseyRoles={jerseyRoles}
                            />
                        )}
                    </div>
                </ErrorBoundary>
            )}

            {activeTab === 'results' && (
                <ErrorBoundary label="Løbsresultater">
                    <div className="space-y-6">
                        <div className="flex flex-col sm:flex-row gap-4 items-start sm:items-center justify-between bg-card border border-border p-4 rounded-lg shadow-sm">
                            <div className="flex flex-col gap-1 w-full sm:w-auto">
                                <label htmlFor="results-race" className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                                    Vælg løb
                                </label>
                                <select
                                    id="results-race"
                                    value={oneDayViewKey}
                                    onChange={(e) => onOneDayViewChange(e.target.value)}
                                    className="bg-background border border-input rounded px-3 py-2 text-foreground font-medium w-full sm:w-[28rem]"
                                >
                                    {oneDayRaceList.map((r) => (
                                        <option key={r.id} value={resultsViewKey({ mode: 'race', raceId: r.id })}>
                                            {getRaceLabel(r)}
                                        </option>
                                    ))}
                                    {oneDayRaceList.length === 0 && (
                                        <option value="" disabled>Ingen éndagsløb fundet</option>
                                    )}
                                </select>
                            </div>

                            {selectedRace && (
                                <div className="text-right hidden sm:block">
                                    {selectedEvent && (
                                        <div className="text-xs text-muted-foreground mb-0.5">
                                            {selectedEvent.name}
                                            {' · '}
                                            {seasonClassLabel(selectedEvent.seasonClass)}
                                        </div>
                                    )}
                                    <div className="text-sm font-medium text-card-foreground">{selectedRace.map}</div>
                                    <div className="text-xs text-muted-foreground">{selectedRace.routeName || 'Rute følger'}{selectedRace.routeName ? ` • ${lapsLabel(displayLaps)}` : ''}</div>
                                </div>
                            )}
                        </div>

                        {oneDayRaceList.length > 0 ? raceResultsPanel : (
                            <p className="text-muted-foreground text-sm">Ingen éndagsløb i denne sæson.</p>
                        )}
                    </div>
                </ErrorBoundary>
            )}

            {isEventTab(activeTab) && groupEvents.length > 0 && selectedTourEvent && (
                <ErrorBoundary label={eventTabLabel}>
                    <div className="space-y-6">
                        {isSpecialTab && (
                            <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-200">
                                <strong>{selectedTourEvent.name}</strong> tæller ikke i sæsonstillingen og påvirker ikke din liga-division.
                                {specialUsesVelo2 && (
                                    <> Divisionerne er sat ud fra din <strong>vELO2</strong> på ZwiftRacing.app, ikke ud fra din liga-division.</>
                                )}
                            </div>
                        )}
                        {groupEvents.length > 1 && (
                            <div className="flex flex-col gap-1 w-full sm:w-64">
                                <label htmlFor="results-event" className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                                    {isSpecialTab ? 'Vælg event' : 'Vælg tour'}
                                </label>
                                <select
                                    id="results-event"
                                    value={selectedTourEvent.id}
                                    onChange={(e) => onTourEventChange(e.target.value)}
                                    className="bg-background border border-input rounded px-3 py-2 text-foreground font-medium w-full"
                                >
                                    {groupEvents.map((ev) => (
                                        <option key={ev.id} value={ev.id}>{ev.name}</option>
                                    ))}
                                </select>
                            </div>
                        )}

                        <div className="flex gap-2 border-b border-border">
                            <button
                                type="button"
                                onClick={() => setTourSubTab('gc')}
                                className={`pb-2 px-4 text-sm font-medium transition ${tourSubTab === 'gc' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                            >
                                {isSpecialTab ? 'Samlet' : 'GC'}
                            </button>
                            <button
                                type="button"
                                onClick={() => setTourSubTab('stages')}
                                className={`pb-2 px-4 text-sm font-medium transition ${tourSubTab === 'stages' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                            >
                                {isSpecialTab ? 'Løb' : 'Etaper'}
                            </button>
                        </div>

                        {tourSubTab === 'gc' && selectedGcEvent ? (
                            <EventGcPanel
                                event={selectedGcEvent}
                                columns={eventGcColumns}
                                standings={eventGcStandings}
                                availableCategories={availableGcCategories}
                                displayCategory={displayGcCategory}
                                selectedCategory={selectedCategory}
                                setSelectedCategory={chooseRaceCategory}
                                clubByZwiftId={clubByZwiftId}
                                title={isSpecialTab ? `${selectedGcEvent.name} — Samlet` : `${selectedGcEvent.name} — GC`}
                            />
                        ) : tourSubTab === 'gc' ? (
                            <p className="text-muted-foreground text-sm">{isSpecialTab ? 'Ingen samlet stilling endnu.' : 'Ingen Tour GC endnu.'}</p>
                        ) : (
                            <div className="space-y-6">
                                <div className="flex flex-col sm:flex-row gap-4 items-start sm:items-center justify-between bg-card border border-border p-4 rounded-lg shadow-sm">
                                    <div className="flex flex-col gap-1 w-full sm:w-auto">
                                        <label htmlFor="results-stage" className="text-xs font-medium text-muted-foreground uppercase tracking-wider">
                                            {isSpecialTab ? 'Vælg løb' : 'Vælg etape'}
                                        </label>
                                        <select
                                            id="results-stage"
                                            value={
                                                resultsView?.mode === 'race'
                                                    ? resultsViewKey(resultsView)
                                                    : (selectedTourStages[0]
                                                        ? resultsViewKey({ mode: 'race', raceId: selectedTourStages[0].id })
                                                        : '')
                                            }
                                            onChange={(e) => onTourViewChange(e.target.value)}
                                            className="bg-background border border-input rounded px-3 py-2 text-foreground font-medium w-full sm:w-[28rem]"
                                            disabled={selectedTourStages.length === 0}
                                        >
                                            {selectedTourStages.map((r) => (
                                                <option key={r.id} value={resultsViewKey({ mode: 'race', raceId: r.id })}>
                                                    {r.stageIndex != null && !isSpecialTab ? `Etape ${r.stageIndex}: ${r.name}` : r.name}
                                                </option>
                                            ))}
                                            {selectedTourStages.length === 0 && (
                                                <option value="" disabled>Ingen etaper fundet</option>
                                            )}
                                        </select>
                                    </div>

                                    {selectedRace && (
                                        <div className="text-right hidden sm:block">
                                            <div className="text-xs text-muted-foreground mb-0.5">
                                                {selectedTourEvent.name}
                                                {selectedRace.stageIndex != null && !isSpecialTab ? ` · Etape ${selectedRace.stageIndex}` : ''}
                                            </div>
                                            <div className="text-sm font-medium text-card-foreground">{selectedRace.map}</div>
                                            <div className="text-xs text-muted-foreground">{selectedRace.routeName || 'Rute følger'}{selectedRace.routeName ? ` • ${lapsLabel(displayLaps)}` : ''}</div>
                                        </div>
                                    )}
                                </div>

                                {selectedTourStages.length > 0 ? raceResultsPanel : (
                                    <p className="text-muted-foreground text-sm">{isSpecialTab ? 'Ingen løb i dette event.' : 'Ingen etaper i denne tour.'}</p>
                                )}
                            </div>
                        )}
                    </div>
                </ErrorBoundary>
            )}
            </>
            )}
        </div>
    );
}

function EventGcPanel({
    event,
    columns,
    standings,
    availableCategories,
    displayCategory,
    selectedCategory,
    setSelectedCategory,
    clubByZwiftId,
    title,
}: {
    event: StageRace;
    columns: ReturnType<typeof buildEventGcColumns>;
    standings: ReturnType<typeof processStandingsForDisplay>;
    availableCategories: string[];
    displayCategory: string;
    selectedCategory: string;
    setSelectedCategory: (cat: string) => void;
    clubByZwiftId: Map<string, string>;
    title?: string;
}) {
    return (
        <StandingsTable
            currentStandings={standings}
            columns={columns}
            availableStandingsCategories={availableCategories}
            displayStandingsCategory={displayCategory}
            standingsCategory={selectedCategory}
            setStandingsCategory={setSelectedCategory}
            clubByZwiftId={clubByZwiftId}
            title={title ?? `${event.name} — Event GC`}
            countingHint="Tæller ikke (uden for event best-X)"
        />
    );
}
