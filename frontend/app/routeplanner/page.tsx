'use client';

import { useRoutesQuery } from '@/hooks/queries';
import { RoutePlanningTab } from '@/components/admin/league-manager';
import Throbber from '@/components/shared/Throbber';

export default function RoutePlannerPage() {
    const routesQuery = useRoutesQuery();
    const routes = routesQuery.data ?? [];

    return (
        <div className="max-w-6xl mx-auto px-4 py-8 pb-24">
            <h1 className="text-3xl font-bold mb-2 text-foreground">Route Planner</h1>
            <p className="text-muted-foreground mb-8">
                Pick a map and route, set a target W/kg per category, and estimate lap counts and finish times.
                Select sprint segments per category to preview the finish and sprint points riders would earn,
                based on a configurable number of scoring riders per category.
            </p>

            {routesQuery.isLoading ? (
                <Throbber label="Indlæser ruter…" />
            ) : (
                <RoutePlanningTab routes={routes} />
            )}
        </div>
    );
}
