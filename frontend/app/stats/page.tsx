'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { useLeagueSettingsQuery } from '@/hooks/queries';
import { categoryRankOrder } from '@/lib/ligaCategories';
import { preferredResultCategory } from '@/lib/preferredResultCategory';

import { ClubSnapshotCards } from './_components/ClubSnapshotCards';
import { DivisionCompareSection } from './_components/DivisionCompareSection';
import { PowerCurveSection } from './_components/PowerCurveSection';
import { SprintAnalysisSection } from './_components/SprintAnalysisSection';
import { RideStatsSection } from './_components/RideStatsSection';
import {
    buildCategoryColorMap,
    categoryRankIndex,
    formatDisplayPower,
    formatTime,
    getConfiguredSprintsForCategory,
    sprintResultLabel,
    normalizeCategoryKey,
    normalizeCriticalPower,
    parsePowerUnit,
    toDisplayPower,
    STATS_PREFS_STORAGE_KEY,
} from './_lib/stats-helpers';
import { useStatsPageData } from './_lib/useStatsPageData';
import type {
    ClubSnapshot,
    HiddenRiderIdsByMode,
    PowerUnit,
    RiderWithCategory,
    RiderWithPower,
    SprintAnalysisRow,
    SprintScatterPoint,
    SprintXAxisMode,
    StatsMode,
} from './_lib/stats-types';
import Throbber from '@/components/shared/Throbber';

export default function MyStatsPage() {
    const router = useRouter();
    const pathname = usePathname();
    const { data: leagueSettings } = useLeagueSettingsQuery();
    const rankOrder = categoryRankOrder(leagueSettings);

    const [selectedRaceId, setSelectedRaceId] = useState<string>('');

    const [sprintXAxis, setSprintXAxis] = useState<SprintXAxisMode>('time');
    const [powerUnit, setPowerUnit] = useState<PowerUnit>('watts');

    const [statsMode, setStatsMode] = useState<StatsMode>('all');
    const [hiddenRiderIdsByMode, setHiddenRiderIdsByMode] = useState<HiddenRiderIdsByMode>({ all: [], club: [] });
    const [highlightedRiderId, setHighlightedRiderId] = useState<string | null>(null);
    const [sprintCategoryFilter, setSprintCategoryFilter] = useState<string>('all');
    const [prefsHydrated, setPrefsHydrated] = useState(false);
    const powerCurveChartRef = useRef<HTMLDivElement | null>(null);
    const powerUnitChosenRef = useRef(false);

    const {
        races,
        currentUserZwiftId,
        currentUserCategory,
        currentUserClub,
        clubByZwiftId,
        weightKgByZwiftId,
        isLoading,
    } = useStatsPageData({ selectedRaceId, setSelectedRaceId });

    const parseStatsMode = (value: string | null): StatsMode => {
        if (value === 'club' || value === 'divisions') return value;
        return 'all';
    };

    const choosePowerUnit = (unit: PowerUnit) => {
        powerUnitChosenRef.current = true;
        setPowerUnit(unit);
    };

    const parseSprintXAxis = (value: string | null): SprintXAxisMode => {
        return value === 'rank' ? 'rank' : 'time';
    };

    useEffect(() => {
        if (typeof window === 'undefined') return;
        try {
            const raw = window.localStorage.getItem(STATS_PREFS_STORAGE_KEY);
            if (!raw) return;
            const parsed = JSON.parse(raw) as {
                statsMode?: string;
                sprintXAxis?: string;
                sprintCategoryFilter?: string;
                powerUnit?: string;
                powerUnitChosen?: boolean;
                hiddenRiderIdsByMode?: { all?: unknown; club?: unknown };
            };

            if (parsed.statsMode === 'all' || parsed.statsMode === 'club' || parsed.statsMode === 'divisions') {
                setStatsMode(parsed.statsMode);
            }
            if (parsed.powerUnitChosen === true) {
                powerUnitChosenRef.current = true;
            }
            if (parsed.sprintXAxis === 'rank' || parsed.sprintXAxis === 'time') {
                setSprintXAxis(parsed.sprintXAxis);
            }
            if (parsed.powerUnit === 'watts' || parsed.powerUnit === 'wkg') {
                setPowerUnit(parsed.powerUnit);
            }
            if (typeof parsed.sprintCategoryFilter === 'string') {
                setSprintCategoryFilter(parsed.sprintCategoryFilter);
            }
            const hiddenByMode = parsed.hiddenRiderIdsByMode;
            if (hiddenByMode && typeof hiddenByMode === 'object') {
                const all = Array.isArray(hiddenByMode.all) ? hiddenByMode.all.filter((id): id is string => typeof id === 'string') : [];
                const club = Array.isArray(hiddenByMode.club) ? hiddenByMode.club.filter((id): id is string => typeof id === 'string') : [];
                setHiddenRiderIdsByMode({ all, club });
            }
        } catch (error) {
            console.warn('Could not hydrate stats page preferences', error);
        } finally {
            setPrefsHydrated(true);
        }
    }, []);

    useEffect(() => {
        if (typeof window === 'undefined') return;
        const syncFromUrl = () => {
            const params = new URLSearchParams(window.location.search);
            setStatsMode(parseStatsMode(params.get('mode')));
            setSprintXAxis(parseSprintXAxis(params.get('x')));
            const unitParam = params.get('unit');
            const modeParam = params.get('mode');
            if (unitParam === 'watts' || unitParam === 'wkg') {
                setPowerUnit(parsePowerUnit(unitParam));
                if (modeParam === 'divisions') powerUnitChosenRef.current = true;
            } else if (modeParam === 'divisions' && !powerUnitChosenRef.current) {
                setPowerUnit('wkg');
            }
            const categoryParam = params.get('cat');
            setSprintCategoryFilter(categoryParam && categoryParam.trim() ? categoryParam.trim() : 'all');
            const raceParam = params.get('race');
            if (raceParam && raceParam.trim()) {
                setSelectedRaceId(raceParam.trim());
            }
        };
        syncFromUrl();
        window.addEventListener('popstate', syncFromUrl);
        return () => window.removeEventListener('popstate', syncFromUrl);
    }, []);

    useEffect(() => {
        if (!prefsHydrated || typeof window === 'undefined') return;
        const payload = {
            statsMode,
            sprintXAxis,
            sprintCategoryFilter,
            powerUnit,
            powerUnitChosen: powerUnitChosenRef.current,
            hiddenRiderIdsByMode,
        };
        window.localStorage.setItem(STATS_PREFS_STORAGE_KEY, JSON.stringify(payload));
    }, [prefsHydrated, statsMode, sprintXAxis, sprintCategoryFilter, powerUnit, hiddenRiderIdsByMode]);

    const selectedRace = useMemo(() => races.find((race) => race.id === selectedRaceId), [races, selectedRaceId]);

    const userCategory = useMemo(() => {
        return preferredResultCategory(selectedRace?.results, currentUserZwiftId || '', currentUserCategory);
    }, [selectedRace, currentUserZwiftId, currentUserCategory]);

    const userResult = useMemo(() => {
        if (!selectedRace?.results || !userCategory || !currentUserZwiftId) return null;
        return selectedRace.results[userCategory].find((r) => r.zwiftId === currentUserZwiftId) ?? null;
    }, [selectedRace, userCategory, currentUserZwiftId]);

    const primaryRaceCategory = useMemo(() => {
        if (!selectedRace?.results) return null;
        const categories = Object.keys(selectedRace.results).filter((cat) => selectedRace.results?.[cat]?.length);
        if (categories.length === 0) return null;
        return categories.sort((a, b) => categoryRankIndex(a, rankOrder) - categoryRankIndex(b, rankOrder))[0];
    }, [selectedRace, rankOrder]);

    const referenceCategory = userCategory ?? primaryRaceCategory;

    const raceCategoriesByRank = useMemo(() => {
        if (!selectedRace?.results) return [];
        return Object.keys(selectedRace.results)
            .filter((cat) => selectedRace.results?.[cat]?.length)
            .sort((a, b) => categoryRankIndex(a, rankOrder) - categoryRankIndex(b, rankOrder));
    }, [selectedRace, rankOrder]);

    const allRiders = useMemo(() => {
        if (!selectedRace?.results) return [];
        const all: RiderWithCategory[] = [];
        Object.entries(selectedRace.results).forEach(([cat, riders]) => {
            riders.forEach((rider) => all.push({ ...rider, category: cat }));
        });
        return all;
    }, [selectedRace]);

    const clubRiderIdsInRace = useMemo(() => {
        if (!currentUserClub) return new Set<string>();
        return new Set(
            allRiders
                .filter((rider) => clubByZwiftId[String(rider.zwiftId)] === currentUserClub)
                .map((rider) => String(rider.zwiftId))
        );
    }, [allRiders, clubByZwiftId, currentUserClub]);

    const displayRiders = useMemo<RiderWithCategory[]>(() => {
        let riders: RiderWithCategory[] = [];

        if (statsMode === 'all') {
            if (!referenceCategory || !selectedRace?.results) return [];
            riders = selectedRace.results[referenceCategory].map((rider) => ({ ...rider, category: referenceCategory }));
        } else if (statsMode === 'club') {
            riders = allRiders.filter((rider) =>
                clubRiderIdsInRace.has(String(rider.zwiftId)),
            );
        }

        return riders.sort((a, b) => {
            if (a.zwiftId === currentUserZwiftId) return 1;
            if (b.zwiftId === currentUserZwiftId) return -1;
            return 0;
        });
    }, [statsMode, selectedRace, referenceCategory, allRiders, currentUserZwiftId, clubRiderIdsInRace]);

    const displayRidersWithPower = useMemo<RiderWithPower[]>(() => {
        return displayRiders.flatMap((rider) => {
            // Some race payloads store CP on `criticalP`, others inline on the rider.
            const raceCriticalPower = normalizeCriticalPower(rider.criticalP ?? rider);
            if (!raceCriticalPower) return [];
            const weightKg = weightKgByZwiftId[String(rider.zwiftId)];
            const withPower: RiderWithPower = {
                ...rider,
                resolvedCriticalPower: raceCriticalPower,
                weightKg: weightKg ?? null,
            };
            return [withPower];
        });
    }, [displayRiders, weightKgByZwiftId]);

    const categoryColorMap = useMemo(() => {
        return buildCategoryColorMap(displayRiders.map((rider) => rider.category));
    }, [displayRiders]);

    const sprintSourceRiders = useMemo(() => {
        return statsMode === 'all' ? allRiders : displayRiders;
    }, [statsMode, allRiders, displayRiders]);

    const sprintCategoryColorMap = useMemo(() => {
        return buildCategoryColorMap(sprintSourceRiders.map((rider) => rider.category));
    }, [sprintSourceRiders]);

    const getLineStyle = (rider: RiderWithPower) => {
        const isMe = rider.zwiftId === currentUserZwiftId;
        const isTeammate = clubRiderIdsInRace.has(String(rider.zwiftId));
        const riderCategoryColor = categoryColorMap[rider.category] || '#8884d8';

        let strokeColor = '#8884d8';
        let strokeWidth = 1.5;
        let opacity = 0.45;
        let name = rider.name;
        let tooltipName = rider.name;

        if (statsMode === 'club') {
            if (isMe) {
                strokeColor = riderCategoryColor;
                strokeWidth = 5;
                opacity = 1;
                name = "Mig";
                tooltipName = "Mig";
            } else if (isTeammate) {
                strokeColor = riderCategoryColor;
                strokeWidth = 2.5;
                opacity = 0.7;
                tooltipName = `${rider.name} (Kat ${rider.category})`;
            }
        } else if (isMe) {
            strokeColor = riderCategoryColor;
            strokeWidth = 5;
            opacity = 1;
            name = "Mig";
            tooltipName = "Mig";
        } else {
            strokeColor = '#7c6ee6';
            strokeWidth = 1.75;
            opacity = 0.55;
        }

        return { isMe, isTeammate, strokeColor, strokeWidth, opacity, name, tooltipName };
    };

    const hiddenRiderIds = useMemo(() => {
        if (statsMode === 'divisions') return new Set<string>();
        return new Set(hiddenRiderIdsByMode[statsMode] || []);
    }, [hiddenRiderIdsByMode, statsMode]);

    const powerLegendEntries = useMemo(() => {
        return [...displayRidersWithPower]
            .sort((a, b) => {
                const aIsMe = a.zwiftId === currentUserZwiftId;
                const bIsMe = b.zwiftId === currentUserZwiftId;
                if (aIsMe !== bIsMe) return aIsMe ? -1 : 1;
                const aRank = categoryRankIndex(String(a.category), rankOrder);
                const bRank = categoryRankIndex(String(b.category), rankOrder);
                if (aRank !== bRank) return aRank - bRank;
                const cat = String(a.category).localeCompare(String(b.category));
                if (cat !== 0) return cat;
                return String(a.name).localeCompare(String(b.name));
            })
            .map((rider) => ({
                rider,
                style: getLineStyle(rider),
                isHidden: hiddenRiderIds.has(String(rider.zwiftId)),
            }));
    }, [displayRidersWithPower, hiddenRiderIds, statsMode, currentUserZwiftId, clubRiderIdsInRace, categoryColorMap, rankOrder]);

    const visibleDisplayRidersWithPower = useMemo(() => {
        return displayRidersWithPower.filter((rider) => !hiddenRiderIds.has(String(rider.zwiftId)));
    }, [displayRidersWithPower, hiddenRiderIds]);

    useEffect(() => {
        if (statsMode === 'divisions') return;
        if (displayRidersWithPower.length > 0 && visibleDisplayRidersWithPower.length === 0) {
            setHiddenRiderIdsByMode((prev) => ({
                ...prev,
                [statsMode]: [],
            }));
        }
    }, [displayRidersWithPower, visibleDisplayRidersWithPower, statsMode]);

    const toggleRiderVisibility = (zwiftId: string) => {
        if (statsMode === 'divisions') return;
        setHiddenRiderIdsByMode((prev) => {
            const current = new Set(prev[statsMode] || []);
            if (current.has(zwiftId)) current.delete(zwiftId);
            else current.add(zwiftId);
            return {
                ...prev,
                [statsMode]: [...current],
            };
        });
    };

    const showAllRiders = () => {
        if (statsMode === 'divisions') return;
        setHiddenRiderIdsByMode((prev) => ({
            ...prev,
            [statsMode]: [],
        }));
    };

    const hideAllRiders = () => {
        if (statsMode === 'divisions') return;
        const ids = displayRidersWithPower.map((rider) => String(rider.zwiftId));
        setHiddenRiderIdsByMode((prev) => ({
            ...prev,
            [statsMode]: ids,
        }));
    };

    const showOnlyMe = () => {
        if (statsMode === 'divisions') return;
        const myId = String(currentUserZwiftId || '').trim();
        if (!myId) return;
        const ids = displayRidersWithPower
            .map((rider) => String(rider.zwiftId))
            .filter((id) => id !== myId);
        setHiddenRiderIdsByMode((prev) => ({
            ...prev,
            [statsMode]: ids,
        }));
    };

    const sprintFilterCategories = useMemo(() => {
        const categories = [...new Set(sprintSourceRiders.map((r) => String(r.category || '').trim()).filter(Boolean))];
        return categories.sort((a, b) => categoryRankIndex(a, rankOrder) - categoryRankIndex(b, rankOrder));
    }, [sprintSourceRiders, rankOrder]);

    useEffect(() => {
        if (sprintCategoryFilter === 'all') return;
        if (!sprintFilterCategories.includes(sprintCategoryFilter)) {
            setSprintCategoryFilter('all');
        }
    }, [sprintCategoryFilter, sprintFilterCategories]);

    useEffect(() => {
        if (typeof window === 'undefined') return;
        if (!selectedRaceId) return;
        const params = new URLSearchParams(window.location.search);
        params.set('race', selectedRaceId);
        params.set('mode', statsMode);
        params.set('x', sprintXAxis);
        params.set('unit', powerUnit);
        if (sprintCategoryFilter === 'all') params.delete('cat');
        else params.set('cat', sprintCategoryFilter);
        const query = params.toString();
        router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    }, [selectedRaceId, statsMode, sprintXAxis, powerUnit, sprintCategoryFilter, pathname, router]);

    const comparisonCategory = useMemo(() => {
        if (referenceCategory) return referenceCategory;
        if (statsMode === 'club' && displayRiders.length > 0) return displayRiders[0].category;
        return null;
    }, [referenceCategory, statsMode, displayRiders]);

    const configuredSprints = useMemo(() => {
        return getConfiguredSprintsForCategory(selectedRace, comparisonCategory);
    }, [selectedRace, comparisonCategory]);

    const canRenderStatsSections = statsMode === 'club'
        ? displayRiders.length > 0
        : displayRiders.length > 0;

    const sprintAnalysisRows = useMemo<SprintAnalysisRow[]>(() => {
        return configuredSprints.map((sprint, index) => {
            const sprintKey = sprint.key || `${sprint.id}_${sprint.count}`;
            const myData = userResult?.sprintData?.[sprintKey] || null;

            const scatterData = sprintSourceRiders.reduce<SprintScatterPoint[]>((acc, rider) => {
                    const sData = rider.sprintData?.[sprintKey];
                    if (!sData) return acc;
                    const isMe = rider.zwiftId === currentUserZwiftId;
                    const isTeammate = clubRiderIdsInRace.has(String(rider.zwiftId));

                    let color = '#8884d8';
                    let opacity = 0.7;
                    let size = 75;

                    if (statsMode === 'club') {
                        if (isMe) {
                            color = sprintCategoryColorMap[rider.category] || '#ff0000';
                            opacity = 1;
                            size = 100;
                        } else if (isTeammate) {
                            color = sprintCategoryColorMap[rider.category] || '#8884d8';
                            opacity = 0.8;
                            size = 90;
                        }
                    } else {
                        if (isMe) {
                            color = sprintCategoryColorMap[rider.category] || '#ff0000';
                            opacity = 1;
                            size = 100;
                        } else {
                            color = sprintCategoryColorMap[rider.category] || '#6f5ff0';
                            opacity = 0.75;
                            size = 85;
                        }
                    }

                    acc.push({
                        id: rider.zwiftId,
                        name: rider.name,
                        category: rider.category,
                        time: sData.time / 1000,
                        rank: sData.rank,
                        power: sData.avgPower,
                        weightKg: weightKgByZwiftId[String(rider.zwiftId)] ?? null,
                        isMe,
                        color,
                        opacity,
                        size,
                    });
                    return acc;
                }, []);

            return {
                sprint,
                sprintKey,
                sprintIndex: index + 1,
                myData,
                scatterData,
            };
        });
    }, [configuredSprints, userResult, sprintSourceRiders, currentUserZwiftId, clubRiderIdsInRace, statsMode, sprintCategoryColorMap, weightKgByZwiftId]);

    const sprintAnalysisRowsForDisplay = useMemo<SprintAnalysisRow[]>(() => {
        return sprintAnalysisRows.map((row) => ({
            ...row,
            scatterData: row.scatterData.filter((entry) => {
                if (sprintCategoryFilter === 'all') return true;
                return normalizeCategoryKey(entry.category) === normalizeCategoryKey(sprintCategoryFilter);
            }),
        }));
    }, [sprintAnalysisRows, sprintCategoryFilter]);

    const clubSnapshot = useMemo<ClubSnapshot | null>(() => {
        if (statsMode !== 'club' || displayRiders.length === 0) return null;

        const ridersWithRank = displayRiders.filter((r) => Number(r.finishRank) > 0);
        const avgRank = ridersWithRank.length > 0
            ? ridersWithRank.reduce((sum, rider) => sum + Number(rider.finishRank || 0), 0) / ridersWithRank.length
            : null;

        let bestSprint:
            | { label: string; riderName: string; timeSec: number }
            | null = null;

        sprintAnalysisRows.forEach((row) => {
            row.scatterData.forEach((entry) => {
                if (!bestSprint || Number(entry.time) < bestSprint.timeSec) {
                    bestSprint = {
                        label: sprintResultLabel(row.sprint),
                        riderName: String(entry.name),
                        timeSec: Number(entry.time),
                    };
                }
            });
        });

        const bestCp20 = displayRidersWithPower.reduce<{
            riderName: string;
            watts: number;
            weightKg: number | null;
        } | null>((best, rider) => {
            const watts = Number(rider.resolvedCriticalPower.criticalP20Minutes || 0);
            const display = toDisplayPower(watts, rider.weightKg, powerUnit);
            const bestDisplay = best ? toDisplayPower(best.watts, best.weightKg, powerUnit) : null;
            if (display === null) return best;
            if (bestDisplay === null || display > bestDisplay) {
                return { riderName: rider.name, watts, weightKg: rider.weightKg };
            }
            return best;
        }, null);

        return {
            riderCount: displayRiders.length,
            avgRank,
            bestSprint,
            bestCp20,
        };
    }, [statsMode, displayRiders, sprintAnalysisRows, displayRidersWithPower, powerUnit]);

    const exportSprintCsv = () => {
        const rows: string[][] = [[
            'Sprint',
            'Rytter',
            'Kategori',
            'Rang',
            'Tid (s)',
            powerUnit === 'wkg' ? 'Effekt (W/kg)' : 'Effekt (W)',
        ]];
        sprintAnalysisRowsForDisplay.forEach((row) => {
            row.scatterData.forEach((entry) => {
                rows.push([
                    sprintResultLabel(row.sprint),
                    String(entry.name || ''),
                    String(entry.category || ''),
                    String(entry.rank ?? ''),
                    Number(entry.time).toFixed(2),
                    formatDisplayPower(entry.power, entry.weightKg, powerUnit).replace(' W/kg', '').replace(' W', ''),
                ]);
            });
        });
        const csv = rows
            .map((line) => line.map((value) => `"${String(value).replace(/"/g, '""')}"`).join(','))
            .join('\n');
        const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `sprintanalyse-${selectedRaceId || 'race'}.csv`;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
    };

    const exportPowerCurvePng = async () => {
        const container = powerCurveChartRef.current;
        const svg = container?.querySelector('svg');
        if (!container || !svg) return;

        const rect = container.getBoundingClientRect();
        const width = Math.max(1200, Math.round(rect.width));
        const height = Math.max(420, Math.round(rect.height));
        const svgData = new XMLSerializer().serializeToString(svg);
        const encoded = window.btoa(unescape(encodeURIComponent(svgData)));
        const imgSrc = `data:image/svg+xml;base64,${encoded}`;

        await new Promise<void>((resolve) => {
            const image = new Image();
            image.onload = () => {
                const canvas = document.createElement('canvas');
                canvas.width = width;
                canvas.height = height;
                const ctx = canvas.getContext('2d');
                if (ctx) {
                    ctx.fillStyle = '#ffffff';
                    ctx.fillRect(0, 0, width, height);
                    ctx.drawImage(image, 0, 0, width, height);
                    const png = canvas.toDataURL('image/png');
                    const link = document.createElement('a');
                    link.href = png;
                    link.download = `effektkurve-${selectedRaceId || 'race'}.png`;
                    document.body.appendChild(link);
                    link.click();
                    document.body.removeChild(link);
                }
                resolve();
            };
            image.onerror = () => resolve();
            image.src = imgSrc;
        });
    };
    if (isLoading) {
        return <Throbber label="Indlæser din statistik…" size="page" />;
    }

    if (!selectedRace) {
        return (
            <div className="max-w-6xl mx-auto px-4 py-8">
                <h1 className="text-3xl font-bold mb-8">Min Statistik</h1>
                <div className="p-8 bg-muted/20 rounded text-center text-muted-foreground">
                    Ingen afsluttede løb med resultater fundet.
                </div>
            </div>
        );
    }

    return (
        <div className="max-w-6xl mx-auto px-4 py-8 pb-24">
            <h1 className="text-3xl font-bold mb-8 text-foreground">Statistik</h1>

            {/* Main Tabs */}
            <div className="flex flex-wrap gap-4 mb-8 border-b border-border">
                <button
                    onClick={() => setStatsMode('all')}
                    className={`pb-2 px-4 font-medium transition ${statsMode === 'all' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                >
                    Min Statistik
                </button>
                <button
                    onClick={() => setStatsMode('club')}
                    className={`pb-2 px-4 font-medium transition ${statsMode === 'club' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                >
                    Klubstatistik
                </button>
                <button
                    onClick={() => {
                        setStatsMode('divisions');
                        if (!powerUnitChosenRef.current) setPowerUnit('wkg');
                    }}
                    className={`pb-2 px-4 font-medium transition ${statsMode === 'divisions' ? 'text-primary border-b-2 border-primary' : 'text-muted-foreground hover:text-foreground'}`}
                >
                    Divisioner
                </button>
            </div>

            {/* 1. Race Selector */}
            <div className="bg-card border border-border p-6 rounded-lg shadow-sm mb-8">
                <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4">
                    <div>
                        <label htmlFor="stats-race" className="block text-xs font-medium text-muted-foreground uppercase tracking-wider mb-1">
                            Vælg løb
                        </label>
                        <select
                            id="stats-race"
                            value={selectedRaceId}
                            onChange={(e) => setSelectedRaceId(e.target.value)}
                            className="bg-background border border-input rounded px-3 py-2 text-foreground font-medium w-full sm:w-80"
                        >
                            {races.map(r => (
                                <option key={r.id} value={r.id}>
                                    {new Date(r.date).toLocaleDateString()} - {r.name}
                                </option>
                            ))}
                        </select>
                    </div>

                    {userResult ? (
                        <div className="text-right">
                            <div className="text-2xl font-bold text-primary">
                                Rang {userResult.finishRank}
                            </div>
                            <div className="text-sm text-muted-foreground">
                                Kat {userCategory} • {userResult.totalPoints} Point
                            </div>
                        </div>
                    ) : (
                        <div className="text-right text-muted-foreground italic">
                            Du deltog ikke i dette løb (eller resultater mangler)
                        </div>
                    )}
                </div>
            </div>

            {statsMode === 'divisions' ? (
                <DivisionCompareSection
                    key={selectedRace.id}
                    race={selectedRace}
                    riders={allRiders}
                    weightKgByZwiftId={weightKgByZwiftId}
                    currentUserZwiftId={currentUserZwiftId}
                    rankOrder={rankOrder}
                    powerUnit={powerUnit}
                    setPowerUnit={choosePowerUnit}
                />
            ) : !canRenderStatsSections ? (
                <div className="p-6 bg-muted/20 rounded text-center text-muted-foreground">
                    {statsMode === 'club'
                        ? 'Ingen holdkammerater fra din klub har resultater i dette løb. Tjek at klubbens ryttere er registreret korrekt og at resultaterne er behandlet.'
                        : 'Du deltog ikke i dette løb (eller resultater mangler). Prøv et andet løb i vælgeren ovenfor.'}
                </div>
            ) : (
                <div className="space-y-12">
                    {statsMode === 'club' && clubSnapshot && <ClubSnapshotCards snapshot={clubSnapshot} powerUnit={powerUnit} />}

                    <PowerCurveSection
                        statsMode={statsMode}
                        userCategory={referenceCategory}
                        powerUnit={powerUnit}
                        setPowerUnit={choosePowerUnit}
                        powerLegendEntries={powerLegendEntries}
                        visibleDisplayRidersWithPower={visibleDisplayRidersWithPower}
                        highlightedRiderId={highlightedRiderId}
                        powerCurveChartRef={powerCurveChartRef}
                        getLineStyle={getLineStyle}
                        toggleRiderVisibility={toggleRiderVisibility}
                        setHighlightedRiderId={setHighlightedRiderId}
                        showAllRiders={showAllRiders}
                        hideAllRiders={hideAllRiders}
                        showOnlyMe={showOnlyMe}
                        exportPowerCurvePng={exportPowerCurvePng}
                    />

                    <SprintAnalysisSection
                        sprintXAxis={sprintXAxis}
                        setSprintXAxis={setSprintXAxis}
                        sprintCategoryFilter={sprintCategoryFilter}
                        setSprintCategoryFilter={setSprintCategoryFilter}
                        sprintFilterCategories={sprintFilterCategories}
                        configuredSprintsCount={configuredSprints.length}
                        sprintAnalysisRowsForDisplay={sprintAnalysisRowsForDisplay}
                        highlightedRiderId={highlightedRiderId}
                        setHighlightedRiderId={setHighlightedRiderId}
                        statsMode={statsMode}
                        userResult={userResult}
                        userWeightKg={currentUserZwiftId ? (weightKgByZwiftId[currentUserZwiftId] ?? null) : null}
                        powerUnit={powerUnit}
                        setPowerUnit={choosePowerUnit}
                        exportSprintCsv={exportSprintCsv}
                        formatTime={formatTime}
                    />

                    {selectedRaceId && (
                        <RideStatsSection
                            raceId={selectedRaceId}
                            categories={raceCategoriesByRank}
                            defaultCategory={referenceCategory}
                            currentUserZwiftId={currentUserZwiftId || null}
                            clubZwiftIds={statsMode === 'club' ? clubRiderIdsInRace : null}
                        />
                    )}

                </div>
            )}
        </div>
    );
}
