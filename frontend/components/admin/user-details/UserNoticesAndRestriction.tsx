'use client';

import { useState } from 'react';
import {
    useAdminNoticesQuery,
    useRaceRestrictionQuery,
    useSetRaceRestrictionMutation,
    type RaceRestrictionData,
} from '@/hooks/queries';
import { NoticeForm, NoticeList } from '../notices/NoticeEditor';
import { SectionCard } from './shared';

const STATUS_LABEL: Record<string, string> = {
    registered: 'On Zwift',
    pending: 'Waiting for Zwift event',
    failed: 'Zwift signup failed',
    held: 'Held (off Zwift)',
};

const STATUS_CLASS: Record<string, string> = {
    registered: 'bg-green-100 text-green-800',
    pending: 'bg-sky-100 text-sky-800',
    failed: 'bg-red-100 text-red-800',
    held: 'bg-amber-100 text-amber-800',
};

function fmt(iso?: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('da-DK', { dateStyle: 'short', timeStyle: 'short' });
}

function summaryText(active: boolean, summary: RaceRestrictionData['summary']): string {
    if (!summary) return '';
    const count = (key: string) => summary[key]?.length ?? 0;
    const parts = active
        ? [`${count('held')} signup(s) held`]
        : [`${count('released')} signup(s) put back`];
    if (count('kept')) parts.push(`${count('kept')} already started (left as is)`);
    if (count('failed')) {
        const reasons = (summary.failed ?? []).map((r) => `${r.raceName}: ${r.reason || 'unknown error'}`).join('; ');
        parts.push(`${count('failed')} failed (${reasons})`);
    }
    return parts.join(' · ');
}

function RaceRestrictionCard({ userId }: { userId: string }) {
    const { data, isLoading, error } = useRaceRestrictionQuery(userId);
    const setRestriction = useSetRaceRestrictionMutation(userId);
    const [reason, setReason] = useState('');
    const [result, setResult] = useState('');
    const [actionError, setActionError] = useState('');

    const restriction = data?.restriction;
    const active = restriction?.active === true;

    const apply = async (next: boolean) => {
        setResult('');
        setActionError('');
        const prompt = next
            ? 'Restrict this rider? They are taken off the Zwift pens for every upcoming race. Their signups are kept.'
            : 'Lift the restriction? Held signups for upcoming races are put back on Zwift.';
        if (!confirm(prompt)) return;
        try {
            const res = await setRestriction.mutateAsync({ active: next, reason: next ? reason.trim() : undefined });
            setResult(summaryText(next, res.summary));
            setReason('');
        } catch (err) {
            setActionError(err instanceof Error ? err.message : 'Could not update the restriction');
        }
    };

    return (
        <SectionCard title="Race restriction">
            {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
            {error && <p className="text-sm text-red-600">{error instanceof Error ? error.message : 'Could not load'}</p>}
            {data && (
                <div className="space-y-3 text-sm">
                    <div className="flex items-center gap-2">
                        <span className={`text-xs font-semibold rounded px-2 py-0.5 ${active ? 'bg-red-100 text-red-800' : 'bg-green-100 text-green-800'}`}>
                            {active ? 'Restricted' : 'Can race'}
                        </span>
                        {active && restriction?.setAt && (
                            <span className="text-xs text-muted-foreground">since {fmt(restriction.setAt)}</span>
                        )}
                        {!active && restriction?.liftedAt && (
                            <span className="text-xs text-muted-foreground">lifted {fmt(restriction.liftedAt)}</span>
                        )}
                    </div>
                    {restriction?.reason && (
                        <p className="text-xs text-muted-foreground">Internal note: {restriction.reason}</p>
                    )}
                    <p className="text-xs text-muted-foreground">
                        While restricted, the rider sees a red banner saying they can’t race and should contact admin. Signups stay on
                        the site but are kept off Zwift; new signups are saved the same way.
                    </p>
                    {active ? (
                        <button
                            type="button"
                            onClick={() => apply(false)}
                            disabled={setRestriction.isPending}
                            className="text-sm px-3 py-1.5 rounded-lg border border-border hover:bg-muted/60 disabled:opacity-60"
                        >
                            {setRestriction.isPending ? 'Updating…' : 'Lift restriction'}
                        </button>
                    ) : (
                        <div className="flex flex-col sm:flex-row gap-2">
                            <input
                                value={reason}
                                onChange={(e) => setReason(e.target.value)}
                                placeholder="Internal note (riders don’t see this)"
                                maxLength={500}
                                className="flex-1 px-3 py-1.5 border border-border rounded-lg bg-background text-sm"
                            />
                            <button
                                type="button"
                                onClick={() => apply(true)}
                                disabled={setRestriction.isPending}
                                className="text-sm px-3 py-1.5 rounded-lg bg-red-600 text-white hover:bg-red-700 disabled:opacity-60"
                            >
                                {setRestriction.isPending ? 'Updating…' : 'Restrict from racing'}
                            </button>
                        </div>
                    )}
                    {result && <p className="text-xs text-green-700 dark:text-green-400">{result}</p>}
                    {actionError && <p className="text-xs text-red-600">{actionError}</p>}
                    <div>
                        <p className="text-xs font-medium text-muted-foreground mb-1">Upcoming signups</p>
                        {data.signups.length === 0 ? (
                            <p className="text-xs text-muted-foreground">None.</p>
                        ) : (
                            <ul className="space-y-1">
                                {data.signups.map((s) => (
                                    <li key={s.raceId} className="flex items-center justify-between gap-2 text-xs">
                                        <span className="truncate">{s.raceName}</span>
                                        <span className={`shrink-0 rounded px-1.5 py-0.5 ${STATUS_CLASS[s.status] ?? 'bg-muted'}`} title={s.lastError || undefined}>
                                            {STATUS_LABEL[s.status] ?? s.status}
                                        </span>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                </div>
            )}
        </SectionCard>
    );
}

function RiderNoticesCard({ zwiftId }: { zwiftId: string }) {
    const { data = [], isLoading } = useAdminNoticesQuery(zwiftId);
    const [creating, setCreating] = useState(false);
    const own = data.filter((n) => n.audience === 'user');
    const globalLive = data.filter((n) => n.audience === 'all' && n.active).length;

    return (
        <SectionCard title="Notices for this rider">
            <div className="space-y-3">
                {isLoading ? (
                    <p className="text-sm text-muted-foreground">Loading…</p>
                ) : (
                    <NoticeList notices={own} fixedZwiftId={zwiftId} />
                )}
                {globalLive > 0 && (
                    <p className="text-xs text-muted-foreground">
                        Plus {globalLive} notice(s) for all riders (managed under Users → Notices).
                    </p>
                )}
                {creating ? (
                    <NoticeForm fixedZwiftId={zwiftId} onDone={() => setCreating(false)} />
                ) : (
                    <button
                        type="button"
                        onClick={() => setCreating(true)}
                        className="text-sm px-3 py-1.5 rounded-lg border border-border hover:bg-muted/60"
                    >
                        Add notice
                    </button>
                )}
            </div>
        </SectionCard>
    );
}

export default function UserNoticesAndRestriction({ userId, zwiftId }: { userId: string; zwiftId: string }) {
    return (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <RaceRestrictionCard userId={userId} />
            <RiderNoticesCard zwiftId={zwiftId || userId} />
        </div>
    );
}
