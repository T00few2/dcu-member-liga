'use client';

import { useState } from 'react';
import { useAdminNoticesQuery } from '@/hooks/queries';
import { NoticeForm, NoticeList } from './notices/NoticeEditor';
import Throbber from '@/components/shared/Throbber';

/** Admin tab: notices for all riders or one rider, shown under the navbar when they're logged in. */
export default function NoticesManager() {
    const { data: notices = [], isLoading, error } = useAdminNoticesQuery();
    const [creating, setCreating] = useState(false);
    const [showRemoved, setShowRemoved] = useState(false);

    const visible = showRemoved ? notices : notices.filter((n) => n.active);
    const removedCount = notices.length - notices.filter((n) => n.active).length;

    return (
        <div className="space-y-4 max-w-4xl">
            <div className="flex items-start justify-between gap-4 flex-wrap">
                <p className="text-sm text-muted-foreground max-w-2xl">
                    Notices show as a strip under the menu for logged-in riders. Permanent notices stay until you remove them;
                    riders can close closable ones, and they stay closed on all their devices.
                </p>
                {!creating && (
                    <button
                        type="button"
                        onClick={() => setCreating(true)}
                        className="text-sm px-3 py-1.5 rounded-lg bg-primary text-white hover:opacity-90"
                    >
                        New notice
                    </button>
                )}
            </div>
            {creating && <NoticeForm onDone={() => setCreating(false)} />}
            {isLoading && <Throbber label="Loading notices…" size="sm" />}
            {error && <p className="text-sm text-red-600">{error instanceof Error ? error.message : 'Could not load notices'}</p>}
            {!isLoading && !error && <NoticeList notices={visible} />}
            {removedCount > 0 && (
                <button type="button" onClick={() => setShowRemoved((v) => !v)} className="text-xs underline hover:no-underline text-muted-foreground">
                    {showRemoved ? 'Hide removed notices' : `Show ${removedCount} removed`}
                </button>
            )}
        </div>
    );
}
