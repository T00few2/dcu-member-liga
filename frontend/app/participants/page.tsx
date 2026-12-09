'use client';

import { Suspense, useCallback, useState, useMemo } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useAuth } from '@/lib/auth-context';
import { useLeagueSettingsQuery, useParticipantsQuery, useRacesQuery, useRaceSignupsQuery } from '@/hooks/queries';
import RaceSignupSelect from '@/components/RaceSignupSelect';
import { filterRidersBySignupIds } from '@/lib/raceSignupOptions';
import {
  ZR_CATEGORY_DEFAULTS,
  categoryBadgeAppearance,
  categoryFromVelo,
  effectiveLigaCategories,
  ligaCategoryNames,
  type LigaCategoryDef,
} from '@/lib/ligaCategories';
import type { Race } from '@/types/live';

interface LigaCategory {
  category: string;
  status: 'ok' | 'grace' | 'over';
  upperBoundary: number | null;
  graceLimit: number | null;
  assignedRating: number;
  lastCheckedRating: number;
}

interface Participant {
  name: string;
  club: string;
  zwiftId?: string;
  category: string;
  zftp: number | string;
  zmap: number | string;
  zwiftCategory: string;
  rating: number | string;
  max30Rating: number | string;
  max90Rating: number | string;
  /** vELO2 (ZwiftRacing's new rating); null when the rider has none yet. */
  velo2Rating?: number | null;
  velo2Max30Rating?: number | null;
  velo2Category?: string | null;
  /** Division used in vELO2 special events, e.g. "4. Division". */
  velo2Division?: string | null;
  velo2WomensCategory?: string | null;
  phenotype: string;
  racingScore: number | string;
  weightInGrams?: number | string;
  cp5s?: number | null;
  cp1min?: number | null;
  cp5min?: number | null;
  cp20min?: number | null;
  ligaCategory?: LigaCategory;
}

type PowerUnit = 'watts' | 'wkg';

type SortColumn =
  | 'name'
  | 'club'
  | 'zrKat'
  | 'ligaKat'
  | 'ligaKatMax30'
  | 'zwiftKat'
  | 'zftp'
  | 'zmap'
  | 'cp5s'
  | 'cp1min'
  | 'cp5min'
  | 'cp20min'
  | 'zrs'
  | 'velo'
  | 'veloMax30'
  | 'veloMax90'
  | 'velo2'
  | 'velo2Division'
  | 'phenotype';

type SortDirection = 'asc' | 'desc';

/** Digits line up ones under ones, so every measured column is right-aligned. */
const NUMERIC_COLUMN = 'text-right';

/** Liga Kat is the category a rider actually races in, so it gets its own band. */
const LIGA_KAT_HIGHLIGHT = 'border-x-2 border-primary/30 bg-primary/5';

/** Hover text for column headers that need more than their label to be read right. */
const COLUMN_HELP: Partial<Record<SortColumn, string>> = {
  ligaKat:
    'Den kategori rytteren rent faktisk kører i. Den følger Liga Kat (max30), indtil den '
    + 'overskrives – rytteren vælger selv en højere kategori, en admin rykker op, eller '
    + 'kategorien låses efter første ligaløb. ! = i grace-zonen, !! = over grace-grænsen.',
  velo2:
    'vELO2 er ZwiftRacing.apps nye rating (skala ca. 0–1000). Bruges kun til special-events.',
  velo2Division:
    'Divisionen i special-events med vELO2-divisioner: rytterens vELO2-kategori (bedste fra de sidste '
    + '30 dage, ellers den nuværende), nummereret 1. Division (Diamond) til 10. Division (Copper).',
  ligaKatMax30:
    'Den liga-kategori rytterens nuværende max30-vELO svarer til – altså hvor rytteren '
    + 'ville blive placeret i dag. Kan afvige fra den tildelte Liga Kat, fordi den låses '
    + 'efter første ligaløb.',
};

/** "4. Division" -> -4, so a descending sort puts 1. Division first; no division sorts last. */
function velo2DivisionNumber(name?: string | null): number {
  const n = parseInt(String(name ?? ''), 10);
  return Number.isFinite(n) ? -n : -Infinity;
}

function getNumericValue(value: number | string | null | undefined): number | null {
  if (value === undefined || value === null || value === '' || value === 'N/A') {
    return null;
  }
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function getWeightKg(p: Participant): number | null {
  const grams = getNumericValue(p.weightInGrams);
  if (!grams || grams <= 0) return null;
  return grams / 1000;
}

function toDisplayPower(powerWatts: number | string | null | undefined, p: Participant, unit: PowerUnit): number | null {
  const watts = getNumericValue(powerWatts);
  if (watts === null) return null;
  if (unit === 'watts') return watts;
  const weightKg = getWeightKg(p);
  if (!weightKg) return null;
  return watts / weightKg;
}

function formatPower(powerWatts: number | string | null | undefined, p: Participant, unit: PowerUnit): string {
  const value = toDisplayPower(powerWatts, p, unit);
  if (value === null) return '-';
  if (unit === 'watts') return `${Math.round(value)}`;
  return value.toFixed(2);
}

function getSortValue(p: Participant, col: SortColumn, powerUnit: PowerUnit): string | number {
  switch (col) {
    case 'name': return p.name?.toLowerCase() ?? '';
    case 'club': return p.club?.toLowerCase() ?? '';
    case 'zrKat': return p.rating !== 'N/A' ? Number(p.rating) : -Infinity;
    case 'ligaKat': return p.ligaCategory?.category?.toLowerCase() ?? '';
    case 'ligaKatMax30': return p.max30Rating !== 'N/A' ? Number(p.max30Rating) : -Infinity;
    case 'zwiftKat': return p.zwiftCategory?.toLowerCase() ?? '';
    case 'zftp': return toDisplayPower(p.zftp, p, powerUnit) ?? -Infinity;
    case 'zmap': return toDisplayPower(p.zmap, p, powerUnit) ?? -Infinity;
    case 'cp5s': return toDisplayPower(p.cp5s, p, powerUnit) ?? -Infinity;
    case 'cp1min': return toDisplayPower(p.cp1min, p, powerUnit) ?? -Infinity;
    case 'cp5min': return toDisplayPower(p.cp5min, p, powerUnit) ?? -Infinity;
    case 'cp20min': return toDisplayPower(p.cp20min, p, powerUnit) ?? -Infinity;
    case 'zrs': return p.racingScore !== 'N/A' && p.racingScore ? Number(p.racingScore) : -Infinity;
    case 'velo': return p.rating !== 'N/A' ? Number(p.rating) : -Infinity;
    case 'veloMax30': return p.max30Rating !== 'N/A' ? Number(p.max30Rating) : -Infinity;
    case 'veloMax90': return p.max90Rating !== 'N/A' ? Number(p.max90Rating) : -Infinity;
    case 'velo2': return getNumericValue(p.velo2Rating) ?? -Infinity;
    case 'velo2Division': return velo2DivisionNumber(p.velo2Division);
    case 'phenotype': return p.phenotype !== 'N/A' ? p.phenotype?.toLowerCase() ?? '' : '';
    default: return '';
  }
}

function SortIcon({ active, direction }: { active: boolean; direction: SortDirection }) {
  if (!active) {
    return (
      <svg className="inline ml-1 opacity-30" width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
        <path d="M7 10l5-5 5 5zM7 14l5 5 5-5z" />
      </svg>
    );
  }
  return direction === 'asc' ? (
    <svg className="inline ml-1" width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
      <path d="M7 14l5-5 5 5z" />
    </svg>
  ) : (
    <svg className="inline ml-1" width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
      <path d="M7 10l5 5 5-5z" />
    </svg>
  );
}

function CategoryPill({ name, cats }: { name: string; cats?: LigaCategoryDef[] }) {
  const { className, style } = categoryBadgeAppearance(name, cats);
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium whitespace-nowrap ${className}`}
      style={style}
    >
      {name}
    </span>
  );
}

function ParticipantsPageContent() {
  const { loading: authLoading } = useAuth();
  const participantsQuery = useParticipantsQuery();
  const racesQuery = useRacesQuery();
  const { data: leagueSettings } = useLeagueSettingsQuery();
  const ligaCats = useMemo(() => effectiveLigaCategories(leagueSettings), [leagueSettings]);
  const ligaKatOrder = useMemo(() => ligaCategoryNames(leagueSettings), [leagueSettings]);
  const participants = (participantsQuery.data ?? []) as Participant[];
  const races = (racesQuery.data ?? []) as Race[];
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [search, setSearch] = useState('');
  const [ligaKatFilter, setLigaKatFilter] = useState('');

  // The race filter lives in the URL so race cards can deep-link here, and so
  // back/forward restores the selection. An id that matches no known race falls
  // back to the unfiltered list rather than showing an empty table.
  const raceParam = searchParams.get('race') ?? '';
  const raceFilter =
    raceParam && (racesQuery.isLoading || races.some(r => r.id === raceParam)) ? raceParam : '';

  const setRaceFilter = useCallback((nextRaceId: string) => {
    const params = new URLSearchParams(searchParams.toString());
    if (nextRaceId) {
      params.set('race', nextRaceId);
    } else {
      params.delete('race');
    }
    const query = params.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  }, [pathname, router, searchParams]);

  const [sortCol, setSortCol] = useState<SortColumn>('name');
  const [sortDir, setSortDir] = useState<SortDirection>('asc');
  const [powerUnit, setPowerUnit] = useState<PowerUnit>('watts');

  const raceSignupsQuery = useRaceSignupsQuery(raceFilter || null);
  const signupZwiftIds = useMemo(() => {
    const ids = new Set<string>();
    for (const row of raceSignupsQuery.data ?? []) {
      if (row.zwiftId) ids.add(String(row.zwiftId));
    }
    return ids;
  }, [raceSignupsQuery.data]);

  const selectedRace = races.find(r => r.id === raceFilter);

  const ligaKatOptions = useMemo(() => {
    const cats = new Set<string>();
    for (const p of participants) {
      if (p.ligaCategory?.category) cats.add(p.ligaCategory.category);
    }
    return Array.from(cats).sort((a, b) => {
      const ai = ligaKatOrder.indexOf(a);
      const bi = ligaKatOrder.indexOf(b);
      const ai2 = ai === -1 ? 999 : ai;
      const bi2 = bi === -1 ? 999 : bi;
      return ai2 - bi2;
    });
  }, [participants, ligaKatOrder]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    let result = filterRidersBySignupIds(participants, raceFilter ? signupZwiftIds : null).filter(p => {
      const matchesSearch = !q || p.name.toLowerCase().includes(q) || (p.club && p.club.toLowerCase().includes(q));
      const matchesLigaKat = !ligaKatFilter || p.ligaCategory?.category === ligaKatFilter;
      return matchesSearch && matchesLigaKat;
    });

    result = [...result].sort((a, b) => {
      const av = getSortValue(a, sortCol, powerUnit);
      const bv = getSortValue(b, sortCol, powerUnit);
      if (av === bv) return 0;
      if (av === -Infinity) return 1;
      if (bv === -Infinity) return -1;
      const cmp = av < bv ? -1 : 1;
      return sortDir === 'asc' ? cmp : -cmp;
    });

    return result;
  }, [participants, search, ligaKatFilter, raceFilter, signupZwiftIds, sortCol, sortDir, powerUnit]);

  function handleSort(col: SortColumn) {
    if (sortCol === col) {
      setSortDir(d => d === 'asc' ? 'desc' : 'asc');
    } else {
      setSortCol(col);
      setSortDir('asc');
    }
  }

  function thProps(col: SortColumn, extraClass = '') {
    return {
      onClick: () => handleSort(col),
      className: `px-3 py-3 font-bold cursor-pointer select-none hover:bg-muted/80 transition-colors whitespace-nowrap ${extraClass}`,
      ...(COLUMN_HELP[col] ? { title: COLUMN_HELP[col] } : {}),
    };
  }

  if (authLoading || participantsQuery.isLoading) return <div className="p-8 text-center text-muted-foreground">Indlæser deltagere...</div>;

  if (participantsQuery.isError) return <div className="p-8 text-center text-red-600">Kunne ikke hente deltagere</div>;

  return (
    <div className="max-w-7xl mx-auto px-4 pt-8 pb-4 flex flex-col gap-4 h-[calc(100dvh-4.75rem)] min-h-0">
      <div className="shrink-0">
        <h1 className="text-3xl font-bold mb-2 text-foreground">Deltagere</h1>
        <p className="text-muted-foreground mb-4">
          {raceFilter
            ? `${filtered.length} tilmeldt til ${selectedRace?.name || 'løb'}`
            : `${filtered.length} ryttere i DCU E-Serien.`}
        </p>
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <RaceSignupSelect
            races={races}
            value={raceFilter}
            onChange={setRaceFilter}
            label="Tilmeldte til"
            allLabel="DCU E-Serien"
          />
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="flex flex-row gap-2 items-center flex-wrap">
              <div className="inline-flex rounded-lg border border-input overflow-hidden">
                <button
                  type="button"
                  onClick={() => setPowerUnit('watts')}
                  className={`px-3 py-2 text-sm transition-colors ${powerUnit === 'watts' ? 'bg-primary text-primary-foreground' : 'bg-background text-foreground hover:bg-muted/60'}`}
                >
                  Watt
                </button>
                <button
                  type="button"
                  onClick={() => setPowerUnit('wkg')}
                  className={`px-3 py-2 text-sm transition-colors border-l border-input ${powerUnit === 'wkg' ? 'bg-primary text-primary-foreground' : 'bg-background text-foreground hover:bg-muted/60'}`}
                >
                  W/kg
                </button>
              </div>
              <label className="flex items-center gap-2 text-sm text-muted-foreground">
                <span className="whitespace-nowrap">Liga kat</span>
                <select
                  value={ligaKatFilter}
                  onChange={e => setLigaKatFilter(e.target.value)}
                  className="w-fit px-3 py-2 border border-input rounded-lg text-sm bg-background text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                >
                  <option value="">Alle</option>
                  {ligaKatOptions.map(cat => (
                    <option key={cat} value={cat}>{cat}</option>
                  ))}
                </select>
              </label>
            </div>
            <input
              type="search"
              placeholder="Søg navn eller klub..."
              value={search}
              onChange={e => setSearch(e.target.value)}
              className="w-full sm:w-72 px-3 py-2 border border-input rounded-lg text-sm bg-background text-foreground placeholder-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring"
            />
          </div>
        </div>
      </div>

      <div className="bg-card rounded-lg shadow border border-border overflow-hidden flex-1 min-h-0">
        <div className="h-full overflow-auto overscroll-contain">
          <table className="min-w-max w-full text-left text-sm text-muted-foreground">
            <thead className="sticky top-0 z-10 bg-muted text-xs uppercase text-muted-foreground border-b border-border">
              <tr>
                <th {...thProps('name')}>
                  Navn <SortIcon active={sortCol === 'name'} direction={sortDir} />
                </th>
                <th {...thProps('club')}>
                  Klub <SortIcon active={sortCol === 'club'} direction={sortDir} />
                </th>
                <th {...thProps('zwiftKat', 'text-center')}>
                  Zwift Kat <SortIcon active={sortCol === 'zwiftKat'} direction={sortDir} />
                </th>
                <th {...thProps('zrKat')}>
                  ZR Kat <SortIcon active={sortCol === 'zrKat'} direction={sortDir} />
                </th>
                <th {...thProps('ligaKatMax30')}>
                  Liga Kat (max30) <SortIcon active={sortCol === 'ligaKatMax30'} direction={sortDir} />
                </th>
                <th {...thProps('ligaKat', LIGA_KAT_HIGHLIGHT)}>
                  Liga Kat <SortIcon active={sortCol === 'ligaKat'} direction={sortDir} />
                </th>
                <th {...thProps('zrs', NUMERIC_COLUMN)}>
                  ZRS <SortIcon active={sortCol === 'zrs'} direction={sortDir} />
                </th>
                <th {...thProps('velo', NUMERIC_COLUMN)}>
                  vELO <SortIcon active={sortCol === 'velo'} direction={sortDir} />
                </th>
                <th {...thProps('veloMax30', NUMERIC_COLUMN)}>
                  vELO max30 <SortIcon active={sortCol === 'veloMax30'} direction={sortDir} />
                </th>
                <th {...thProps('veloMax90', NUMERIC_COLUMN)}>
                  vELO max90 <SortIcon active={sortCol === 'veloMax90'} direction={sortDir} />
                </th>
                <th {...thProps('velo2', NUMERIC_COLUMN)}>
                  vELO2 <SortIcon active={sortCol === 'velo2'} direction={sortDir} />
                </th>
                <th {...thProps('velo2Division')}>
                  vELO2 Div <SortIcon active={sortCol === 'velo2Division'} direction={sortDir} />
                </th>
                <th {...thProps('zftp', NUMERIC_COLUMN)}>
                  zFTP <SortIcon active={sortCol === 'zftp'} direction={sortDir} />
                </th>
                <th {...thProps('zmap', NUMERIC_COLUMN)}>
                  zMAP <SortIcon active={sortCol === 'zmap'} direction={sortDir} />
                </th>
                <th {...thProps('cp5s', NUMERIC_COLUMN)}>
                  5s <SortIcon active={sortCol === 'cp5s'} direction={sortDir} />
                </th>
                <th {...thProps('cp1min', NUMERIC_COLUMN)}>
                  1m <SortIcon active={sortCol === 'cp1min'} direction={sortDir} />
                </th>
                <th {...thProps('cp5min', NUMERIC_COLUMN)}>
                  5m <SortIcon active={sortCol === 'cp5min'} direction={sortDir} />
                </th>
                <th {...thProps('cp20min', NUMERIC_COLUMN)}>
                  20m <SortIcon active={sortCol === 'cp20min'} direction={sortDir} />
                </th>
                <th {...thProps('phenotype')}>
                  Fænotype <SortIcon active={sortCol === 'phenotype'} direction={sortDir} />
                </th>
                <th className="px-3 py-3 font-bold whitespace-nowrap">Profillinks</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={20} className="px-3 py-8 text-center text-muted-foreground">
                    {search || ligaKatFilter || raceFilter ? 'Ingen deltagere matcher søgningen.' : 'Ingen deltagere fundet endnu.'}
                  </td>
                </tr>
              ) : (
                filtered.map((p, idx) => {
                  // ZR Kat is ZwiftRacing's own gem scale (Copper…Diamond), not the
                  // league's divisions, so it always uses the ZR defaults.
                  const zrKat = categoryFromVelo(p.rating, ZR_CATEGORY_DEFAULTS);
                  // What the rider's liga category would be on today's max30 vELO —
                  // the assigned Liga Kat only moves between seasons.
                  const ligaKatMax30 = categoryFromVelo(p.max30Rating, ligaCats);
                  return (
                  <tr key={`${p.zwiftId || 'no-zwift'}-${idx}`} className="hover:bg-muted/50 transition">
                    <td className="px-3 py-3 font-medium text-card-foreground whitespace-nowrap">{p.name}</td>
                    <td className="px-3 py-3 text-card-foreground whitespace-nowrap">{p.club || '-'}</td>
                    <td className="px-3 py-3 whitespace-nowrap text-center">
                      {p.zwiftCategory && p.zwiftCategory !== 'N/A' ? (
                        <CategoryPill name={p.zwiftCategory} />
                      ) : '-'}
                    </td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      {zrKat !== '-' ? <CategoryPill name={zrKat} cats={ZR_CATEGORY_DEFAULTS} /> : '-'}
                    </td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      {ligaKatMax30 !== '-' ? <CategoryPill name={ligaKatMax30} cats={ligaCats} /> : '-'}
                    </td>
                    <td className={`px-3 py-3 whitespace-nowrap ${LIGA_KAT_HIGHLIGHT}`}>
                      {p.ligaCategory ? (
                        <div className="flex items-center gap-1.5">
                          <CategoryPill name={p.ligaCategory.category} cats={ligaCats} />
                          {p.ligaCategory.status === 'grace' && (
                            <span title={`In grace zone (limit: ${p.ligaCategory.graceLimit})`} className="text-yellow-500 cursor-help text-xs font-bold">!</span>
                          )}
                          {p.ligaCategory.status === 'over' && (
                            <span title={`Over grace limit (${p.ligaCategory.graceLimit})`} className="text-red-500 cursor-help text-xs font-bold">!!</span>
                          )}
                        </div>
                      ) : '-'}
                    </td>
                    <td className={`px-3 py-3 font-mono font-medium text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {p.racingScore !== 'N/A' && p.racingScore ? Math.round(Number(p.racingScore)) : '-'}
                    </td>
                    <td className={`px-3 py-3 font-mono font-medium text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {p.rating !== 'N/A' ? Math.round(Number(p.rating)) : '-'}
                    </td>
                    <td className={`px-3 py-3 font-mono text-muted-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {p.max30Rating !== 'N/A' ? Math.round(Number(p.max30Rating)) : '-'}
                    </td>
                    <td className={`px-3 py-3 font-mono text-muted-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {p.max90Rating !== 'N/A' ? Math.round(Number(p.max90Rating)) : '-'}
                    </td>
                    <td
                      className={`px-3 py-3 font-mono font-medium text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}
                      title={getNumericValue(p.velo2Max30Rating) !== null ? `max30: ${Math.round(Number(p.velo2Max30Rating))}` : undefined}
                    >
                      {getNumericValue(p.velo2Rating) !== null ? Math.round(Number(p.velo2Rating)) : '-'}
                    </td>
                    <td
                      className="px-3 py-3 whitespace-nowrap text-card-foreground"
                      title={[
                        p.velo2Category ? `vELO2 ${p.velo2Category}` : '',
                        p.velo2WomensCategory ? `kvinder: ${p.velo2WomensCategory}` : '',
                      ].filter(Boolean).join(' · ') || undefined}
                    >
                      {p.velo2Division || '-'}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.zftp, p, powerUnit)}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.zmap, p, powerUnit)}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.cp5s, p, powerUnit)}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.cp1min, p, powerUnit)}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.cp5min, p, powerUnit)}
                    </td>
                    <td className={`px-3 py-3 font-mono text-card-foreground whitespace-nowrap ${NUMERIC_COLUMN}`}>
                      {formatPower(p.cp20min, p, powerUnit)}
                    </td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      {p.phenotype !== 'N/A' ? p.phenotype : '-'}
                    </td>
                    <td className="px-3 py-3 whitespace-nowrap">
                      {p.zwiftId ? (
                        <div className="flex items-center gap-3">
                          <a
                            href={`https://www.zwiftracing.app/riders/${p.zwiftId}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-purple-500 hover:text-purple-600 transition-colors"
                            title="ZwiftRacing Profile"
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                              <line x1="18" y1="20" x2="18" y2="10"></line>
                              <line x1="12" y1="20" x2="12" y2="4"></line>
                              <line x1="6" y1="20" x2="6" y2="14"></line>
                            </svg>
                          </a>
                          <a
                            href={`https://zwiftpower.com/profile.php?z=${p.zwiftId}`}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-orange-500 hover:text-orange-600 transition-colors"
                            title="ZwiftPower Profile"
                          >
                            <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                              <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"></polygon>
                            </svg>
                          </a>
                        </div>
                      ) : '-'}
                    </td>
                  </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export default function ParticipantsPage() {
  return (
    <Suspense fallback={<div className="p-8 text-center text-muted-foreground">Indlæser deltagere...</div>}>
      <ParticipantsPageContent />
    </Suspense>
  );
}
