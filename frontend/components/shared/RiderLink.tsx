'use client';

import Link from 'next/link';
import { useAuth } from '@/lib/auth-context';

/** A rider's name, linking to their profile. Profiles need a sign-in, so others see plain text. */
export default function RiderLink({ zwiftId, name }: { zwiftId?: string | null; name: string }) {
    const { user } = useAuth();
    if (!user || !zwiftId) return <span>{name}</span>;
    return (
        // No prefetch: these lists hold hundreds of names.
        <Link
            href={`/riders/${encodeURIComponent(zwiftId)}`}
            prefetch={false}
            className="hover:text-primary hover:underline underline-offset-2"
        >
            {name}
        </Link>
    );
}
