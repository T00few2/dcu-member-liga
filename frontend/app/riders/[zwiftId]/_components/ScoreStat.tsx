import Stat from './Stat';

/** The score as shown, or null when the rider has none. */
function shown(score: unknown): number | null {
    const n = Number(score);
    return score && Number.isFinite(n) ? Math.round(n) : null;
}

function Change({ by }: { by: number }) {
    if (by === 0) return <span className="text-muted-foreground">Uændret</span>;
    const up = by > 0;
    return (
        <span className={up ? 'text-green-700 dark:text-green-400' : 'text-red-700 dark:text-red-400'}>
            <span aria-hidden="true">{up ? '▲' : '▼'}</span>
            <span className="sr-only">{up ? 'Op' : 'Ned'}</span> {Math.abs(by)}
        </span>
    );
}

/** A score with its change over the last month, when it is known what it was. */
export default function ScoreStat({ label, score, monthAgo }: { label: string; score: unknown; monthAgo?: number }) {
    const now = shown(score);
    const before = shown(monthAgo);
    return (
        <Stat label={label} value={now ?? '-'}>
            {now !== null && before !== null && (
                <span className="block text-xs sm:text-sm font-normal text-muted-foreground">
                    <Change by={now - before} /> seneste måned
                </span>
            )}
        </Stat>
    );
}
