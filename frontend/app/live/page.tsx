'use client';

import { useState, useCallback } from 'react';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { useToast } from '@/components/ToastProvider';

// Hooks
import { useOverlayConfig } from '@/hooks/useOverlayConfig';
import { useLiveRaces } from '@/hooks/useLiveRaces';

// Components
import {
    ConfigPanel,
    OverlayColorPanel,
    LiveLinksMatrix,
    LiveResultsModal,
    CategoryResultsModal,
} from '@/components/live-dashboard';
import Throbber from '@/components/shared/Throbber';

export default function LiveLinksPage() {
    const { user, isAdmin } = useAuth();
    const { showToast } = useToast();

    // Custom hooks for data and config
    const {
        config,
        savedSchemes,
        schemeName,
        setSchemeName,
        updateConfig,
        applyPalette,
        saveScheme,
        deleteScheme,
    } = useOverlayConfig();

    const {
        races,
        allCategories,
        loading,
        getRaceCategories,
        refreshRace,
        handleToggleDQ,
        handleToggleDeclass,
        handleToggleExclude,
    } = useLiveRaces(user);

    // Local UI state
    const [processingKey, setProcessingKey] = useState<string | null>(null);
    const [processingCategory, setProcessingCategory] = useState<string | null>(null);
    const [viewingResultsId, setViewingResultsId] = useState<string | null>(null);
    const [viewingCategory, setViewingCategory] = useState<string | null>(null);

    // Refresh results for a single race/category
    const handleRefresh = useCallback(async (raceId: string, category: string = 'All') => {
        if (!user) {
            showToast('Please log in to calculate results.', 'error');
            return;
        }

        const key = `${raceId}-${category}`;
        setProcessingKey(key);

        try {
            const token = await user.getIdToken();

            const res = await fetch(`${API_URL}/races/${raceId}/results/refresh`, {
                method: 'POST',
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    source: config.source,
                    categoryFilter: category,
                    phase: 'provisional',
                }),
            });

            if (!res.ok) {
                const data = await res.json();
                showToast(`Failed: ${data.message}`, 'error');
            } else {
                // Refresh local state from Firebase after successful calculation
                await refreshRace(raceId);
            }
        } catch (e) {
            console.error(e);
            showToast('Error updating results', 'error');
        } finally {
            setProcessingKey(null);
        }
    }, [user, config.source, refreshRace, showToast]);

    // Refresh all races for a specific category
    const handleRefreshCategory = useCallback(async (category: string) => {
        if (!user) {
            showToast('Please log in to calculate results.', 'error');
            return;
        }

        setProcessingCategory(category);

        try {
            const racesToUpdate = races.filter(race => {
                const raceCats = getRaceCategories(race);
                return raceCats.has(category);
            });

            for (const race of racesToUpdate) {
                await handleRefresh(race.id, category);
            }
        } catch (e) {
            console.error(e);
            showToast('Error updating category results', 'error');
        } finally {
            setProcessingCategory(null);
        }
    }, [user, races, getRaceCategories, handleRefresh, showToast]);

    // Loading state
    if (loading) {
        return (
            <div className="min-h-screen bg-live-bg">
                <Throbber label="Loading races…" size="page" className="text-live-fg!" />
            </div>
        );
    }

    // Get currently viewing race
    const viewingRace = viewingResultsId
        ? races.find(r => r.id === viewingResultsId) || null
        : null;

    return (
        <div className="min-h-screen bg-live-bg text-live-fg p-8 font-sans">
            <h1 className="text-3xl font-bold mb-8 text-primary">Live Dashboard Generator</h1>

            {/* Configuration Panel */}
            <ConfigPanel
                config={config}
                user={user}
                updateConfig={updateConfig}
            />

            {/* Overlay Color Settings */}
            <OverlayColorPanel
                config={config}
                savedSchemes={savedSchemes}
                schemeName={schemeName}
                onSchemeNameChange={setSchemeName}
                onApplyPalette={applyPalette}
                onSaveScheme={saveScheme}
                onDeleteScheme={deleteScheme}
                updateConfig={updateConfig}
            />

            {/* Race/Category Matrix */}
            <LiveLinksMatrix
                races={races}
                allCategories={allCategories}
                config={config}
                user={user}
                processingKey={processingKey}
                processingCategory={processingCategory}
                getRaceCategories={getRaceCategories}
                onRefresh={handleRefresh}
                onRefreshCategory={handleRefreshCategory}
                onViewResults={setViewingResultsId}
                onViewCategory={setViewingCategory}
                isAdmin={isAdmin}
            />

            {/* Results Modal (Single Race) */}
            <LiveResultsModal
                race={viewingRace}
                processingKey={processingKey}
                onClose={() => setViewingResultsId(null)}
                onRefresh={handleRefresh}
                onToggleDQ={handleToggleDQ}
                onToggleDeclass={handleToggleDeclass}
                onToggleExclude={handleToggleExclude}
            />

            {/* Category Results Modal (All Races in Category) */}
            <CategoryResultsModal
                category={viewingCategory}
                races={races}
                processingKey={processingKey}
                processingCategory={processingCategory}
                onClose={() => setViewingCategory(null)}
                onRefresh={handleRefresh}
                onRefreshCategory={handleRefreshCategory}
                onToggleDQ={handleToggleDQ}
                onToggleDeclass={handleToggleDeclass}
                onToggleExclude={handleToggleExclude}
            />
        </div>
    );
}
