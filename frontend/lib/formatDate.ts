type FirestoreTimestamp = { seconds: number; nanoseconds?: number };
type DateInput = string | number | Date;
type TimestampInput = FirestoreTimestamp | DateInput | null | undefined;

/** League clocks are Copenhagen. Naive race strings have no offset. */
export const LEAGUE_TIME_ZONE = 'Europe/Copenhagen';

const NAIVE_WALL = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?$/;

function zoneOffsetMs(utcMs: number): number {
    const parts = new Intl.DateTimeFormat('en-US', {
        timeZone: LEAGUE_TIME_ZONE,
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hourCycle: 'h23',
    }).formatToParts(new Date(utcMs));
    const pick = (type: Intl.DateTimeFormatPartTypes) =>
        Number(parts.find((part) => part.type === type)?.value);
    let hour = pick('hour');
    if (hour === 24) hour = 0;
    const asUtc = Date.UTC(pick('year'), pick('month') - 1, pick('day'), hour, pick('minute'), pick('second'));
    return asUtc - utcMs;
}

/** Wall-clock time in Europe/Copenhagen, as an absolute instant. */
function copenhagenWallTimeToDate(
    year: number,
    month: number,
    day: number,
    hour: number,
    minute: number,
    second: number,
): Date {
    const utcGuess = Date.UTC(year, month - 1, day, hour, minute, second);
    const first = utcGuess - zoneOffsetMs(utcGuess);
    return new Date(utcGuess - zoneOffsetMs(first));
}

function parseDateInput(value: DateInput): Date {
    if (value instanceof Date) return value;
    if (typeof value === 'number') return new Date(value);

    const raw = String(value).trim();
    // "2026-11-25T19:00" is the Copenhagen start, not the viewer's local clock.
    // new Date() would read it as local time, so a rider in Singapore sees the race as already started.
    const naive = NAIVE_WALL.exec(raw);
    if (naive) {
        return copenhagenWallTimeToDate(
            Number(naive[1]),
            Number(naive[2]),
            Number(naive[3]),
            naive[4] != null ? Number(naive[4]) : 0,
            naive[5] != null ? Number(naive[5]) : 0,
            naive[6] != null ? Number(naive[6]) : 0,
        );
    }

    const direct = new Date(raw);
    if (!Number.isNaN(direct.getTime())) return direct;

    // Safari does not reliably parse "YYYY-MM-DD HH:mm:ss" when a zone suffix is present.
    const isoLike = raw.replace(' ', 'T');
    const fixed = new Date(isoLike);
    if (!Number.isNaN(fixed.getTime())) return fixed;

    return new Date(NaN);
}

/** Resolve a Firestore timestamp object, date string, or number to a JS Date. */
export function fromTimestamp(value: TimestampInput): Date | null {
    if (!value) return null;
    if (typeof value === 'object' && !(value instanceof Date) && 'seconds' in value) {
        return new Date((value as FirestoreTimestamp).seconds * 1000);
    }
    return parseDateInput(value as DateInput);
}

/** "mandag, 3. marts 2026" */
export function formatDateLong(date: DateInput): string {
    const parsed = parseDateInput(date);
    if (Number.isNaN(parsed.getTime())) return 'Ugyldig dato';
    return parsed.toLocaleDateString(undefined, {
        weekday: 'long', year: 'numeric', month: 'long', day: 'numeric',
        timeZone: LEAGUE_TIME_ZONE,
    });
}

/** "03.03.2026" (da-DK) */
export function formatDateShort(date: DateInput): string {
    const parsed = parseDateInput(date);
    if (Number.isNaN(parsed.getTime())) return 'Ugyldig dato';
    return parsed.toLocaleDateString('da-DK', {
        day: '2-digit', month: '2-digit', year: 'numeric',
        timeZone: LEAGUE_TIME_ZONE,
    });
}

/** "14:30" in Copenhagen. */
export function formatTime(date: DateInput): string {
    const parsed = parseDateInput(date);
    if (Number.isNaN(parsed.getTime())) return '--:--';
    return parsed.toLocaleTimeString(undefined, {
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
        timeZone: LEAGUE_TIME_ZONE,
    });
}

/** "14:30 CET" */
export function formatTimeWithTz(date: DateInput): string {
    const parsed = parseDateInput(date);
    if (Number.isNaN(parsed.getTime())) return '--:--';
    return parsed.toLocaleTimeString(undefined, {
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZoneName: 'short',
        timeZone: LEAGUE_TIME_ZONE,
    });
}
