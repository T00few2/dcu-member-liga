'use client';

import { useEffect, useState, useCallback } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useRaceForm } from '@/hooks/useRaceForm';
import { fetchSegments, calculateRouteTotals } from '@/hooks/useLeagueData';
import { API_URL } from '@/lib/api';
import { User } from 'firebase/auth';
import type { Race, Route, Segment, LeagueSettings, LoadingStatus, RaceGroup } from '@/types/admin';
import { ligaCategoryNames, VELO2_DIVISION_NAMES } from '@/lib/ligaCategories';
import { useStageRacesQuery } from '@/hooks/queries';
import { overlayRaceGroups } from '@/lib/overlayRaceGroups';
import RaceForm from './RaceForm';
import RaceList from './RaceList';
import StreamRidersPanel from './StreamRidersPanel';

interface RacesTabProps {
    user: User | null;
    races: Race[];
    routes: Route[];
    leagueSettings: LeagueSettings;
    status: LoadingStatus;
    setStatus: (s: LoadingStatus) => void;
}

export default function RacesTab({
    user,
    races,
    routes,
    leagueSettings,
    status,
    setStatus,
}: RacesTabProps) {
    const queryClient = useQueryClient();
    const raceForm = useRaceForm();
    const [availableSegments, setAvailableSegments] = useState<Segment[]>([]);

    // Special event the race belongs to. Saving attaches or detaches it, like the Events tab.
    const stageRacesQuery = useStageRacesQuery();
    const specialEventList = (stageRacesQuery.data ?? []).filter((e) => e.seasonClass === 'special');
    const [specialEventId, setSpecialEventId] = useState('');
    const editingRace = races.find((r) => r.id === raceForm.formState.editingRaceId);
    const attachedEventId = editingRace?.stageRaceId ?? '';
    const attachedSpecialId = specialEventList.some((e) => e.id === attachedEventId) ? attachedEventId : '';
    const attachedToSeasonEvent = !!attachedEventId && !attachedSpecialId;
    const selectedSpecial = specialEventList.find((e) => e.id === specialEventId);
    const categoryOptions = selectedSpecial?.divisionRating === 'velo2'
        ? VELO2_DIVISION_NAMES
        : ligaCategoryNames(leagueSettings);

    const eventConfigLapSig = raceForm.formState.eventConfiguration.map(c => c.laps ?? 0).join(',');
    const singleCatLapSig = raceForm.formState.singleModeCategories.map(c => c.laps ?? 0).join(',');
    const raceGroupLapSig = raceForm.formState.raceGroups.map(g => g.laps ?? 0).join(',');

    useEffect(() => {
        const loadSegments = async () => {
            if (!raceForm.formState.selectedRouteId) { setAvailableSegments([]); return; }

            let maxLaps = raceForm.formState.laps;
            if (raceForm.formState.eventMode === 'multi' && raceForm.formState.eventConfiguration.length > 0) {
                maxLaps = Math.max(maxLaps, ...raceForm.formState.eventConfiguration.map(c => c.laps || 0));
            }
            if (raceForm.formState.eventMode === 'single' && raceForm.formState.singleModeCategories.length > 0) {
                maxLaps = Math.max(maxLaps, ...raceForm.formState.singleModeCategories.map(c => c.laps || 0));
            }
            if (raceForm.formState.eventMode === 'grouped' && raceForm.formState.raceGroups.length > 0) {
                maxLaps = Math.max(maxLaps, ...raceForm.formState.raceGroups.map(g => g.laps || 0));
            }

            setAvailableSegments(await fetchSegments(raceForm.formState.selectedRouteId, maxLaps));
        };
        loadSegments();
    }, [
        raceForm.formState.selectedRouteId,
        raceForm.formState.laps,
        raceForm.formState.eventMode,
        eventConfigLapSig,
        singleCatLapSig,
        raceGroupLapSig,
    ]);

    const handleEdit = useCallback((race: Race) => {
        raceForm.loadRace(race);
        setSpecialEventId(race.special?.eventId ?? '');
        window.scrollTo({ top: 0, behavior: 'smooth' });
    }, [raceForm]);

    const handleCancel = useCallback(() => {
        raceForm.resetForm(leagueSettings);
        setSpecialEventId('');
    }, [raceForm, leagueSettings]);

    /** Put the race in (or take it out of) a special event, keeping its stages in date order. */
    const setRaceSpecialEvent = async (raceId: string, raceDate: string, token: string): Promise<string | null> => {
        const headers = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` };
        const dateOf = (id: string) => (id === raceId ? raceDate : races.find((r) => r.id === id)?.date ?? '');
        const putStages = async (eventId: string, ids: string[]) => {
            const ordered = [...ids].sort((a, b) => String(dateOf(a)).localeCompare(String(dateOf(b))));
            const res = await fetch(`${API_URL}/stage-races/${eventId}/stages`, {
                method: 'PUT',
                headers,
                body: JSON.stringify({ stages: ordered.map((id, i) => ({ raceId: id, stageIndex: i + 1 })) }),
            });
            const data = await res.json().catch(() => ({}));
            if (!res.ok) throw new Error(data.message || 'Kunne ikke opdatere eventet');
            return typeof data.message === 'string' && data.message !== 'Stages updated' ? data.message : null;
        };
        const stageIds = (eventId: string) =>
            (specialEventList.find((e) => e.id === eventId)?.stages ?? []).map((s) => s.id);

        let note: string | null = null;
        if (attachedSpecialId && attachedSpecialId !== specialEventId) {
            await putStages(attachedSpecialId, stageIds(attachedSpecialId).filter((id) => id !== raceId));
        }
        if (specialEventId && specialEventId !== attachedSpecialId) {
            note = await putStages(specialEventId, [...stageIds(specialEventId).filter((id) => id !== raceId), raceId]);
        }
        return note;
    };

    // Re-apply season defaults when they change, only for a blank (non-editing) form
    const defaultsKey = JSON.stringify({
        mode: leagueSettings.defaultEventMode ?? null,
        single: leagueSettings.defaultSingleCategories ?? null,
        multi: leagueSettings.defaultEventConfiguration ?? null,
        groups: leagueSettings.defaultRaceGroups ?? null,
    });
    useEffect(() => {
        if (raceForm.formState.editingRaceId) return;
        raceForm.resetForm(leagueSettings);
        // eslint-disable-next-line react-hooks/exhaustive-deps -- only when defaults change
    }, [defaultsKey]);

    const handleSaveRace = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!user) return;
        const { formState } = raceForm;
        const selectedRoute = routes.find(r => r.id === formState.selectedRouteId) ?? null;
        // Map may be set without a route (world known, route TBD). Route without map is invalid.
        if (formState.selectedRouteId && !selectedRoute) return;
        if (selectedRoute && formState.selectedMap && selectedRoute.map !== formState.selectedMap) return;

        setStatus('saving');
        try {
            const token = await user.getIdToken();
            const totals = selectedRoute
                ? calculateRouteTotals(selectedRoute, formState.laps)
                : { totalDistance: 0, totalElevation: 0 };
            const clearRouteSprints = !selectedRoute;
            const raceData: Partial<Race> = {
                name: formState.name,
                date: formState.date,
                type: formState.raceType,
                // Always send route fields so edits can clear a previously saved route (TBD).
                routeId: selectedRoute?.id ?? '',
                routeName: selectedRoute?.name ?? '',
                map: selectedRoute?.map ?? formState.selectedMap ?? '',
                laps: selectedRoute ? formState.laps : formState.laps || 1,
                totalDistance: totals.totalDistance,
                totalElevation: totals.totalElevation,
                selectedSegments: clearRouteSprints ? [] : formState.selectedSprints.map(s => s.key),
                sprints: clearRouteSprints ? [] : formState.selectedSprints,
                segmentType: formState.segmentType,
                eventMode: formState.eventMode,
                preRegisterAllowed: !!formState.preRegisterAllowed,
            };

            if (formState.eventMode === 'single') {
                raceData.eventId = formState.eventId;
                raceData.eventSecret = formState.eventSecret;
                raceData.eventConfiguration = [];
                raceData.singleModeCategories = clearRouteSprints
                    ? formState.singleModeCategories.map(c => ({ ...c, sprints: [] }))
                    : formState.singleModeCategories;
                raceData.raceGroups = [];
                raceData.linkedEventIds = formState.eventId ? [formState.eventId] : [];
            } else if (formState.eventMode === 'grouped') {
                raceData.raceGroups = clearRouteSprints
                    ? formState.raceGroups.map(g => ({
                        ...g,
                        sprints: [],
                        categories: (g.categories || []).map(c => ({ ...c, sprints: [] })),
                    }))
                    : formState.raceGroups;
                raceData.eventConfiguration = [];
                raceData.singleModeCategories = [];
                raceData.eventId = '';
                raceData.eventSecret = '';
                raceData.linkedEventIds = [...new Set(formState.raceGroups.map(g => g.eventId).filter(Boolean))];
            } else {
                raceData.eventConfiguration = clearRouteSprints
                    ? formState.eventConfiguration.map(c => ({ ...c, sprints: [] }))
                    : formState.eventConfiguration;
                raceData.singleModeCategories = [];
                raceData.raceGroups = [];
                raceData.eventId = '';
                raceData.eventSecret = '';
                raceData.linkedEventIds = formState.eventConfiguration.map(c => c.eventId).filter(Boolean);
            }

            const specialChange = !attachedToSeasonEvent && specialEventId !== attachedSpecialId;

            const method = formState.editingRaceId ? 'PUT' : 'POST';
            const url = formState.editingRaceId ? `${API_URL}/races/${formState.editingRaceId}` : `${API_URL}/races`;
            const res = await fetch(url, {
                method,
                headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
                body: JSON.stringify(raceData),
            });

            if (res.ok) {
                const data = await res.json();
                const warnings = Array.isArray(data.warnings) ? [...data.warnings] : [];
                // The event changes only once the race itself is saved, so a failed save changes
                // nothing. The save's own signup sync ran under the old division rating, so an
                // existing race is synced again afterwards to put its riders in the right pens.
                const savedId = formState.editingRaceId || data.id;
                if (specialChange && savedId) {
                    let attached = false;
                    try {
                        const note = await setRaceSpecialEvent(savedId, formState.date, token);
                        if (note) warnings.push(note);
                        attached = true;
                    } catch (err) {
                        warnings.push(`Special-event: ${err instanceof Error ? err.message : 'kunne ikke opdateres'}`);
                    }
                    await queryClient.invalidateQueries({ queryKey: ['stageRaces'] });
                    if (attached && formState.editingRaceId) {
                        const syncRes = await fetch(`${API_URL}/races/${savedId}/sync-signups`, {
                            method: 'POST',
                            headers: { Authorization: `Bearer ${token}` },
                        });
                        const sync = await syncRes.json().catch(() => ({}));
                        if (!syncRes.ok) {
                            warnings.push(`Tilmeldinger ikke synkroniseret efter event-skift: ${sync.message || syncRes.status}`);
                        } else if (sync.registered || sync.moved || sync.failed) {
                            warnings.push(
                                `Signup sync efter event-skift: ${sync.registered ?? 0} registered, ${sync.moved ?? 0} moved, ${sync.failed ?? 0} failed`,
                            );
                        }
                    }
                }
                if (data.signupSync && (data.signupSync.registered || data.signupSync.failed || data.signupSync.moved)) {
                    warnings.push(
                        `Zwift signup sync: ${data.signupSync.registered ?? 0} registered, ${data.signupSync.moved ?? 0} moved, ${data.signupSync.failed ?? 0} failed`
                    );
                }
                if (warnings.length > 0) {
                    alert(`Race saved with warnings:\n- ${warnings.join('\n- ')}`);
                }
                raceForm.resetForm(leagueSettings);
                setSpecialEventId('');
                await queryClient.invalidateQueries({ queryKey: ['races'] });
            } else {
                const err = await res.json();
                alert(`Error: ${err.message}`);
            }
        } catch {
            alert('Failed to save race');
        } finally {
            setStatus('idle');
        }
    };

    const handleDeleteRace = async (id: string) => {
        if (!user || !confirm('Delete this race?')) return;
        try {
            const token = await user.getIdToken();
            await fetch(`${API_URL}/races/${id}`, { method: 'DELETE', headers: { Authorization: `Bearer ${token}` } });
            await queryClient.invalidateQueries({ queryKey: ['races'] });
        } catch {
            alert('Failed to delete');
        }
    };

    return (
        <>
            <StreamRidersPanel categoryOptions={ligaCategoryNames(leagueSettings)} />

            {/* Race Form */}
            <RaceForm
                user={user}
                routes={routes}
                segments={availableSegments}
                formState={raceForm.formState}
                status={status}
                onFieldChange={raceForm.updateField}
                onToggleSegment={raceForm.toggleSegment}
                onAddEventConfig={raceForm.addEventConfig}
                onRemoveEventConfig={raceForm.removeEventConfig}
                onUpdateEventConfig={raceForm.updateEventConfig}
                onToggleConfigSprint={raceForm.toggleConfigSprint}
                onAddSingleModeCategory={raceForm.addSingleModeCategory}
                onRemoveSingleModeCategory={raceForm.removeSingleModeCategory}
                onUpdateSingleModeCategory={raceForm.updateSingleModeCategory}
                onToggleSingleModeCategorySprint={raceForm.toggleSingleModeCategorySprint}
                onAddRaceGroup={raceForm.addRaceGroup}
                onRemoveRaceGroup={raceForm.removeRaceGroup}
                onUpdateRaceGroup={raceForm.updateRaceGroup}
                onAddGroupCategory={raceForm.addGroupCategory}
                onRemoveGroupCategory={raceForm.removeGroupCategory}
                onUpdateGroupCategory={raceForm.updateGroupCategory}
                onToggleGroupCategorySprint={raceForm.toggleGroupCategorySprint}
                onToggleGroupSprint={raceForm.toggleGroupSprint}
                categoryOptions={categoryOptions}
                specialEventField={
                    <div>
                        <label className="block text-sm font-medium mb-1">Special-event</label>
                        <select
                            value={specialEventId}
                            onChange={(e) => setSpecialEventId(e.target.value)}
                            disabled={attachedToSeasonEvent}
                            className="w-full p-2 border border-input rounded bg-background disabled:opacity-60"
                        >
                            <option value="">Ingen (almindeligt løb)</option>
                            {specialEventList.map((e) => (
                                <option key={e.id} value={e.id}>
                                    {e.name}{e.divisionRating === 'velo2' ? ' · vELO2-divisioner' : ''}
                                </option>
                            ))}
                        </select>
                        <p className="text-xs text-muted-foreground mt-1">
                            {attachedToSeasonEvent
                                ? 'Løbet hører til et sæson-event. Fjern det under Events, før det kan blive et special-løb.'
                                : selectedSpecial?.divisionRating === 'velo2'
                                    ? 'Tæller ikke i sæsonen. Kategorierne er divisionerne A–J; hvilke vELO2-kategorier de dækker, styres under Admin → Specials.'
                                    : selectedSpecial
                                        ? 'Tæller ikke i sæsonen. Bruger liga-divisionerne.'
                                        : 'Vælg et special-event for løb, der ikke tæller i sæsonen.'}
                        </p>
                    </div>
                }
                onResetGroupsFromTemplate={() => {
                    const result = overlayRaceGroups(
                        leagueSettings.defaultRaceGroups,
                        raceForm.formState.raceGroups,
                    );
                    if (result.diff.droppedEventIds.length) {
                        const names = result.diff.droppedEventIds.map((d) => `${d.group || '?'} (${d.eventId})`).join(', ');
                        if (!confirm(`Group rename/mismatch would drop event IDs: ${names}. Continue?`)) return;
                    }
                    raceForm.updateField('raceGroups', result.next as RaceGroup[]);
                }}
                onCancel={handleCancel}
                onSave={handleSaveRace}
            />

            {/* Race List */}
            <RaceList
                races={races}
                leagueSettings={leagueSettings}
                editingRaceId={raceForm.formState.editingRaceId}
                status={status}
                onEdit={handleEdit}
                onDelete={handleDeleteRace}
            />
        </>
    );
}
