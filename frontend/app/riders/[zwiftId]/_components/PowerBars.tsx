import { useState } from 'react';
import { PowerUnitToggle } from '@/app/stats/_components/PowerUnitToggle';
import { formatDisplayPower, parseWeightKg } from '@/app/stats/_lib/stats-helpers';
import type { PowerUnit } from '@/app/stats/_lib/stats-types';
import type { Participant } from '@/types/participant';

const DURATIONS = [
    { label: '15 sek.', key: 'cp15s' },
    { label: '1 min.', key: 'cp1min' },
    { label: '5 min.', key: 'cp5min', mark: { label: 'zMAP', key: 'zmap' } },
    { label: '20 min.', key: 'cp20min', mark: { label: 'zFTP', key: 'zftp' } },
] as const;

const MARK = 'w-1 rounded-sm bg-primary ring-2 ring-card';

/** The rider's best power per duration, with zMAP and zFTP marked. Nothing when Zwift has no efforts. */
export default function PowerBars({ participant }: { participant: Participant }) {
    const [chosenUnit, setChosenUnit] = useState<PowerUnit>('watts');
    const weightKg = parseWeightKg(participant.weightInGrams);
    const unit = weightKg ? chosenUnit : 'watts';
    const efforts = DURATIONS.flatMap((duration) => {
        const watts = participant[duration.key];
        if (!watts) return [];
        const markWatts = 'mark' in duration ? Number(participant[duration.mark.key]) : 0;
        const mark = 'mark' in duration && markWatts > 0 ? { label: duration.mark.label, watts: markWatts } : null;
        return [{ label: duration.label, watts, mark }];
    });
    if (efforts.length === 0) return null;
    const max = Math.max(...efforts.flatMap(({ watts, mark }) => [watts, mark?.watts ?? 0]));
    const marked = efforts.filter((effort) => effort.mark);

    return (
        <section className="space-y-3">
            <div className="flex items-center justify-between gap-3">
                <h2 className="text-xl font-bold text-foreground">Bedste watt</h2>
                {weightKg && <PowerUnitToggle value={unit} onChange={setChosenUnit} />}
            </div>
            <div className="bg-card border border-border rounded-lg p-4 shadow-sm space-y-3">
                <dl className="space-y-2">
                    {efforts.map(({ label, watts, mark }) => (
                        <div key={label} className="flex items-center gap-3 text-sm">
                            <dt className="w-14 shrink-0 text-muted-foreground">{label}</dt>
                            <dd className="flex flex-1 items-center gap-3">
                                <div className="relative flex-1" aria-hidden="true">
                                    <div
                                        className="h-5 rounded-r bg-secondary"
                                        style={{ width: `${(watts / max) * 100}%` }}
                                    />
                                    {mark && (
                                        <div
                                            title={`${mark.label} ${formatDisplayPower(mark.watts, weightKg, unit)}`}
                                            className={`absolute -inset-y-0.5 -translate-x-1/2 ${MARK}`}
                                            style={{ left: `${(mark.watts / max) * 100}%` }}
                                        />
                                    )}
                                </div>
                                <span className="w-20 shrink-0 text-right font-bold tabular-nums text-card-foreground">
                                    {formatDisplayPower(watts, weightKg, unit)}
                                </span>
                            </dd>
                        </div>
                    ))}
                </dl>
                {marked.length > 0 && (
                    <p className="flex items-center gap-2 text-xs text-muted-foreground">
                        <span className={`h-4 ${MARK}`} aria-hidden="true" />
                        {marked.map(({ label, mark }) => `${mark?.label} (${label})`).join(' og ')}
                    </p>
                )}
            </div>
        </section>
    );
}
