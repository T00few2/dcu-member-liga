'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { shouldHideSiteChrome } from '@/components/layout/siteChrome';
import { useQueryClient } from '@tanstack/react-query';
import { useAuth } from '@/lib/auth-context';
import { API_URL } from '@/lib/api';
import { useProfileQuery } from '@/hooks/queries';
import type { ProfileData, RiderNotice } from '@/hooks/queries';

export const RESTRICTION_TITLE = 'Du kan ikke køre løb lige nu';
export const RESTRICTION_MESSAGE =
    'Dine tilmeldinger er gemt, men du er taget af Zwift-starterne. Kontakt admin hurtigst muligt.';

const STYLES: Record<RiderNotice['severity'], { box: string; icon: string; symbol: string }> = {
    danger: {
        box: 'bg-red-50 border-red-200 text-red-900 dark:bg-red-950/40 dark:border-red-900 dark:text-red-100',
        icon: 'text-red-600 dark:text-red-400',
        symbol: '⛔',
    },
    warning: {
        box: 'bg-amber-50 border-amber-200 text-amber-900 dark:bg-amber-950/40 dark:border-amber-900 dark:text-amber-100',
        icon: 'text-amber-600 dark:text-amber-400',
        symbol: '⚠️',
    },
    info: {
        box: 'bg-sky-50 border-sky-200 text-sky-900 dark:bg-sky-950/40 dark:border-sky-900 dark:text-sky-100',
        icon: 'text-sky-600 dark:text-sky-400',
        symbol: '📣',
    },
};

function NoticeLink({ href, label }: { href: string; label: string }) {
    const className = 'font-semibold underline underline-offset-2 hover:no-underline';
    if (href.startsWith('/')) {
        return <Link href={href} className={className}>{label}</Link>;
    }
    return <a href={href} target="_blank" rel="noopener noreferrer" className={className}>{label}</a>;
}

function Banner({
    severity,
    title,
    message,
    linkUrl,
    linkLabel,
    onClose,
}: {
    severity: RiderNotice['severity'];
    title: string;
    message?: string;
    linkUrl?: string;
    linkLabel?: string;
    onClose?: () => void;
}) {
    const style = STYLES[severity] ?? STYLES.info;
    return (
        <div role={severity === 'info' ? 'status' : 'alert'} className={`w-full border-b px-4 py-3 text-sm ${style.box}`}>
            {/* Same container as the navbar, so ✕ lines up with its right edge; the text stays centred. */}
            <div className="container mx-auto flex items-start gap-3">
                <div className="flex-1 min-w-0">
                    <div className="flex items-start gap-3 max-w-4xl mx-auto">
                        <span className={`text-lg leading-none mt-0.5 ${style.icon}`} aria-hidden>{style.symbol}</span>
                        <div className="flex-1 min-w-0">
                            <strong className="block">{title}</strong>
                            {message && <p className="mt-0.5 whitespace-pre-line">{message}</p>}
                            {linkUrl && (
                                <p className="mt-1">
                                    <NoticeLink href={linkUrl} label={linkLabel || 'Læs mere'} />
                                </p>
                            )}
                        </div>
                    </div>
                </div>
                {onClose && (
                    <button
                        type="button"
                        onClick={onClose}
                        aria-label="Luk besked"
                        className="shrink-0 text-lg leading-none opacity-70 hover:opacity-100 transition-opacity"
                    >
                        ✕
                    </button>
                )}
            </div>
        </div>
    );
}

/** Race restriction and admin notices for the logged-in rider, under the navbar. */
export default function RiderNoticesBanner() {
    const { user } = useAuth();
    const queryClient = useQueryClient();
    const profileQuery = useProfileQuery();
    const profile = profileQuery.data;
    const pathname = usePathname();
    const hidden = shouldHideSiteChrome(pathname);

    if (!user || !profile || hidden) return null;
    const restricted = profile.raceRestriction?.active === true;
    const notices = profile.notices ?? [];
    if (!restricted && notices.length === 0) return null;

    const close = async (noticeId: string) => {
        const key = ['profile', user.uid];
        // Hide at once; the server remembers it for the rider's other devices.
        queryClient.setQueryData<ProfileData | null>(key, (old) =>
            old ? { ...old, notices: (old.notices ?? []).filter((n) => n.id !== noticeId) } : old,
        );
        try {
            const token = await user.getIdToken();
            await fetch(`${API_URL}/profile/notices/${encodeURIComponent(noticeId)}/dismiss`, {
                method: 'POST',
                headers: { Authorization: `Bearer ${token}` },
            });
        } catch {
            // Closed for this visit anyway; it may show again next time.
        }
    };

    return (
        // Sticky with the navbar: cap the height so several notices can't fill a phone screen.
        <div className="max-h-[40vh] overflow-y-auto shadow-md">
            {restricted && (
                <Banner severity="danger" title={RESTRICTION_TITLE} message={RESTRICTION_MESSAGE} />
            )}
            {notices.map((notice) => (
                <Banner
                    key={notice.id}
                    severity={notice.severity}
                    title={notice.title}
                    message={notice.message}
                    linkUrl={notice.linkUrl}
                    linkLabel={notice.linkLabel}
                    onClose={notice.kind === 'closable' ? () => close(notice.id) : undefined}
                />
            ))}
        </div>
    );
}
