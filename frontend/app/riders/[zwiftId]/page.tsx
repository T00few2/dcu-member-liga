'use client';

import { use, useState } from 'react';
import { formatDisplayPower, parseWeightKg } from '@/app/stats/_lib/stats-helpers';
import CategoryPill from '@/components/shared/CategoryPill';
import RiderProfileLinks from '@/components/shared/RiderProfileLinks';
import Throbber from '@/components/shared/Throbber';
import { useLeagueSettingsQuery, useRiderQuery } from '@/hooks/queries';
import { useAuth } from '@/lib/auth-context';
import { effectiveLigaCategories } from '@/lib/ligaCategories';
import { summarizeResults } from '@/lib/riderResults';
import type { Participant } from '@/types/participant';
import type { ScoresMonthAgo } from '@/types/rider';
import PowerBars from './_components/PowerBars';
import ScoreStat from './_components/ScoreStat';
import SeasonResults from './_components/SeasonResults';
import Stat from './_components/Stat';

/** The rider's Zwift picture. Nothing when they have none or it cannot be loaded. */
function Avatar({ src }: { src: string | null }) {
    const [failed, setFailed] = useState(false);
    if (!src || failed) return null;
    return (
        // eslint-disable-next-line @next/next/no-img-element
        <img
            src={src}
            alt=""
            referrerPolicy="no-referrer"
            onError={() => setFailed(true)}
            className="h-20 w-20 shrink-0 rounded-full border border-border object-cover"
        />
    );
}

function PowerStat({ label, watts, weightKg }: { label: string; watts: unknown; weightKg: number | null }) {
    const power = Number(watts);
    if (!(power > 0)) return <Stat label={label} value="-" />;
    return (
        <Stat
            label={label}
            value={formatDisplayPower(power, weightKg, 'watts')}
            detail={weightKg ? formatDisplayPower(power, weightKg, 'wkg') : undefined}
        />
    );
}

function Ratings({ participant, monthAgo }: { participant: Participant; monthAgo?: ScoresMonthAgo }) {
    const weightKg = parseWeightKg(participant.weightInGrams);
    return (
        <dl className="grid grid-cols-2 sm:grid-cols-3 gap-3">
            <ScoreStat label="vELO" score={participant.rating} monthAgo={monthAgo?.rating} />
            <ScoreStat label="vELO2" score={participant.velo2Rating} monthAgo={monthAgo?.velo2Rating} />
            <ScoreStat label="ZRS" score={participant.racingScore} monthAgo={monthAgo?.racingScore} />
            <PowerStat label="zFTP" watts={participant.zftp} weightKg={weightKg} />
            <PowerStat label="zMAP" watts={participant.zmap} weightKg={weightKg} />
            <Stat
                label="Fænotype"
                value={participant.phenotype && participant.phenotype !== 'N/A' ? participant.phenotype : '-'}
            />
        </dl>
    );
}

function Message({ children }: { children: React.ReactNode }) {
    return <div className="p-8 text-center text-muted-foreground">{children}</div>;
}

export default function RiderPage({ params }: { params: Promise<{ zwiftId: string }> }) {
    const { zwiftId } = use(params);
    const { user, authReady } = useAuth();
    const { data: rider, isPending, isError } = useRiderQuery(zwiftId);
    const { data: leagueSettings } = useLeagueSettingsQuery();

    if (authReady && !user) return <Message>Log ind for at se rytterprofiler.</Message>;
    if (isPending) return <Throbber label="Indlæser rytter…" size="page" />;
    if (isError) return <Message>Kunne ikke hente rytteren.</Message>;
    if (!rider) return <Message>Rytteren findes ikke.</Message>;

    const cats = effectiveLigaCategories(leagueSettings);
    const { participant, seasons } = rider;
    const division = participant?.ligaCategory?.category;
    const summary = summarizeResults(seasons.flatMap((season) => season.results));

    return (
        <div className="max-w-5xl mx-auto px-4 py-8 space-y-8">
            <header className="flex items-center gap-4">
                <Avatar src={rider.imageSrc} />
                <div className="space-y-2">
                    <div className="flex flex-wrap items-center gap-3">
                        <h1 className="text-3xl font-bold text-foreground">{rider.name}</h1>
                        {division && <CategoryPill name={division} cats={cats} />}
                        <RiderProfileLinks zwiftId={rider.zwiftId} />
                    </div>
                    {rider.club && <p className="text-muted-foreground">{rider.club}</p>}
                </div>
            </header>

            {participant && <Ratings participant={participant} monthAgo={rider.scoresMonthAgo} />}
            {participant && <PowerBars participant={participant} />}

            {summary.starts > 0 ? (
                <dl className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                    <Stat label="Starter" value={summary.starts} />
                    <Stat label="Sejre" value={summary.wins} />
                    <Stat label="Podier" value={summary.podiums} />
                    <Stat label="Top 10" value={summary.topTens} />
                    <Stat label="Bedste" value={summary.best ?? '-'} />
                </dl>
            ) : (
                <Message>Ingen resultater endnu.</Message>
            )}

            {seasons.filter((season) => season.results.length > 0).map((season) => (
                <SeasonResults key={season.id ?? 'current'} season={season} cats={cats} />
            ))}
        </div>
    );
}
