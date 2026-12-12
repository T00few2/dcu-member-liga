'use client';

import { useState } from 'react';
import {
    useDeleteNoticeMutation,
    useSaveNoticeMutation,
    type AdminNotice,
    type AdminNoticeInput,
    type NoticeAudience,
    type NoticeKind,
    type NoticeSeverity,
} from '@/hooks/queries';

const SEVERITY_LABEL: Record<NoticeSeverity, string> = { info: 'Info (blue)', warning: 'Warning (yellow)', danger: 'Danger (red)' };
const SEVERITY_BADGE: Record<NoticeSeverity, string> = {
    info: 'bg-sky-100 text-sky-800',
    warning: 'bg-amber-100 text-amber-800',
    danger: 'bg-red-100 text-red-800',
};

const inputClass =
    'w-full px-3 py-2 border border-border rounded-lg bg-background text-sm focus:outline-none focus:ring-2 focus:ring-primary/50';

/** ISO string to the value a datetime-local input wants (local time). */
function toLocalInput(iso?: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fromLocalInput(value: string): string | null {
    if (!value) return null;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

function fmt(iso?: string | null): string {
    if (!iso) return '';
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('da-DK', { dateStyle: 'short', timeStyle: 'short' });
}

interface NoticeFormProps {
    initial?: AdminNotice;
    /** Fixed rider for the form (user details page); otherwise the admin picks the audience. */
    fixedZwiftId?: string;
    onDone: () => void;
}

export function NoticeForm({ initial, fixedZwiftId, onDone }: NoticeFormProps) {
    const save = useSaveNoticeMutation();
    const [title, setTitle] = useState(initial?.title ?? '');
    const [message, setMessage] = useState(initial?.message ?? '');
    const [severity, setSeverity] = useState<NoticeSeverity>(initial?.severity ?? (fixedZwiftId ? 'warning' : 'info'));
    const [kind, setKind] = useState<NoticeKind>(initial?.kind ?? (fixedZwiftId ? 'permanent' : 'closable'));
    const [audience, setAudience] = useState<NoticeAudience>(initial?.audience ?? (fixedZwiftId ? 'user' : 'all'));
    const [zwiftId, setZwiftId] = useState(initial?.zwiftId ?? fixedZwiftId ?? '');
    const [linkUrl, setLinkUrl] = useState(initial?.linkUrl ?? '');
    const [linkLabel, setLinkLabel] = useState(initial?.linkLabel ?? '');
    const [startsAt, setStartsAt] = useState(toLocalInput(initial?.startsAt));
    const [endsAt, setEndsAt] = useState(toLocalInput(initial?.endsAt));
    const [error, setError] = useState('');

    const submit = async (e: React.FormEvent) => {
        e.preventDefault();
        setError('');
        if (!title.trim()) {
            setError('Enter a title');
            return;
        }
        if (audience === 'user' && !zwiftId.trim()) {
            setError('Enter the rider’s Zwift ID');
            return;
        }
        const body: AdminNoticeInput = {
            title: title.trim(),
            message: message.trim(),
            severity,
            kind,
            audience,
            zwiftId: audience === 'user' ? zwiftId.trim() : '',
            linkUrl: linkUrl.trim(),
            linkLabel: linkLabel.trim(),
            startsAt: fromLocalInput(startsAt),
            endsAt: fromLocalInput(endsAt),
            active: initial?.active ?? true,
        };
        try {
            await save.mutateAsync({ id: initial?.id, body });
            onDone();
        } catch (err) {
            setError(err instanceof Error ? err.message : 'Could not save the notice');
        }
    };

    return (
        <form onSubmit={submit} className="space-y-3 border border-border rounded-lg p-4 bg-muted/20">
            <div>
                <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-title">Title</label>
                <input id="notice-title" className={inputClass} value={title} onChange={(e) => setTitle(e.target.value)} maxLength={120} />
            </div>
            <div>
                <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-message">Message</label>
                <textarea id="notice-message" className={inputClass} rows={3} value={message} onChange={(e) => setMessage(e.target.value)} maxLength={2000} />
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-kind">Type</label>
                    <select id="notice-kind" className={inputClass} value={kind} onChange={(e) => setKind(e.target.value as NoticeKind)}>
                        <option value="permanent">Permanent: stays until removed</option>
                        <option value="closable">Closable: rider can close it</option>
                    </select>
                </div>
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-severity">Colour</label>
                    <select id="notice-severity" className={inputClass} value={severity} onChange={(e) => setSeverity(e.target.value as NoticeSeverity)}>
                        {(Object.keys(SEVERITY_LABEL) as NoticeSeverity[]).map((s) => (
                            <option key={s} value={s}>{SEVERITY_LABEL[s]}</option>
                        ))}
                    </select>
                </div>
                {!fixedZwiftId && (
                    <>
                        <div>
                            <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-audience">Show to</label>
                            <select id="notice-audience" className={inputClass} value={audience} onChange={(e) => setAudience(e.target.value as NoticeAudience)}>
                                <option value="all">All logged-in riders</option>
                                <option value="user">One rider</option>
                            </select>
                        </div>
                        {audience === 'user' && (
                            <div>
                                <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-zwift">Rider Zwift ID</label>
                                <input id="notice-zwift" className={inputClass} value={zwiftId} onChange={(e) => setZwiftId(e.target.value)} />
                            </div>
                        )}
                    </>
                )}
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-link">Link (optional)</label>
                    <input id="notice-link" className={inputClass} value={linkUrl} onChange={(e) => setLinkUrl(e.target.value)} placeholder="/races or https://…" />
                </div>
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-link-label">Link text</label>
                    <input id="notice-link-label" className={inputClass} value={linkLabel} onChange={(e) => setLinkLabel(e.target.value)} placeholder="Læs mere" maxLength={60} />
                </div>
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-start">Show from (optional)</label>
                    <input id="notice-start" type="datetime-local" className={inputClass} value={startsAt} onChange={(e) => setStartsAt(e.target.value)} />
                </div>
                <div>
                    <label className="block text-xs font-medium text-muted-foreground mb-1" htmlFor="notice-end">Hide after (optional)</label>
                    <input id="notice-end" type="datetime-local" className={inputClass} value={endsAt} onChange={(e) => setEndsAt(e.target.value)} />
                </div>
            </div>
            {error && <p className="text-sm text-red-600">{error}</p>}
            <div className="flex gap-2 justify-end">
                <button type="button" onClick={onDone} className="text-sm px-3 py-1.5 border border-border rounded-lg hover:bg-muted/60">
                    Cancel
                </button>
                <button type="submit" disabled={save.isPending} className="text-sm px-3 py-1.5 rounded-lg bg-primary text-white hover:opacity-90 disabled:opacity-60">
                    {save.isPending ? 'Saving…' : initial ? 'Save notice' : 'Create notice'}
                </button>
            </div>
        </form>
    );
}

function NoticeRow({ notice, fixedZwiftId }: { notice: AdminNotice; fixedZwiftId?: string }) {
    const [editing, setEditing] = useState(false);
    const save = useSaveNoticeMutation();
    const remove = useDeleteNoticeMutation();

    if (editing) {
        return <NoticeForm initial={notice} fixedZwiftId={fixedZwiftId} onDone={() => setEditing(false)} />;
    }
    const timeWindow = [notice.startsAt && `from ${fmt(notice.startsAt)}`, notice.endsAt && `until ${fmt(notice.endsAt)}`]
        .filter(Boolean)
        .join(' ');

    return (
        <li className={`border border-border rounded-lg p-3 ${notice.active ? '' : 'opacity-60'}`}>
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-sm">{notice.title}</span>
                        <span className={`text-[11px] rounded px-1.5 py-0.5 ${SEVERITY_BADGE[notice.severity]}`}>{notice.severity}</span>
                        <span className="text-[11px] rounded px-1.5 py-0.5 bg-muted text-muted-foreground">
                            {notice.kind === 'permanent' ? 'Permanent' : 'Closable'}
                        </span>
                        <span className="text-[11px] rounded px-1.5 py-0.5 bg-muted text-muted-foreground">
                            {notice.audience === 'all' ? 'All riders' : `Rider ${notice.zwiftId}`}
                        </span>
                        {!notice.active && <span className="text-[11px] text-muted-foreground">Removed</span>}
                    </div>
                    {notice.message && <p className="text-sm text-muted-foreground mt-1 whitespace-pre-line">{notice.message}</p>}
                    <p className="text-xs text-muted-foreground mt-1">
                        {[
                            notice.linkUrl && `Link: ${notice.linkUrl}`,
                            timeWindow,
                            notice.kind === 'closable' && notice.dismissedCount != null && `Closed by ${notice.dismissedCount}`,
                            notice.createdAt && `Created ${fmt(notice.createdAt)}`,
                        ].filter(Boolean).join(' · ')}
                    </p>
                </div>
                <div className="flex gap-2 shrink-0 text-xs">
                    <button type="button" onClick={() => setEditing(true)} className="underline hover:no-underline">Edit</button>
                    <button
                        type="button"
                        onClick={() => save.mutate({ id: notice.id, body: { active: !notice.active } })}
                        className="underline hover:no-underline"
                    >
                        {notice.active ? 'Remove' : 'Show again'}
                    </button>
                    <button
                        type="button"
                        onClick={() => {
                            if (confirm(`Delete "${notice.title}" for good?`)) remove.mutate(notice.id);
                        }}
                        className="underline hover:no-underline text-red-600"
                    >
                        Delete
                    </button>
                </div>
            </div>
        </li>
    );
}

export function NoticeList({ notices, fixedZwiftId }: { notices: AdminNotice[]; fixedZwiftId?: string }) {
    if (notices.length === 0) {
        return <p className="text-sm text-muted-foreground">No notices yet.</p>;
    }
    return (
        <ul className="space-y-2">
            {notices.map((n) => (
                <NoticeRow key={n.id} notice={n} fixedZwiftId={fixedZwiftId} />
            ))}
        </ul>
    );
}
