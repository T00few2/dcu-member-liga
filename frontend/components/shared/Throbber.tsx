'use client';

import { useState, useSyncExternalStore } from 'react';

export const QUIPS = [
    'Pumper dækkene…',
    'Leder efter den anden cykelsko…',
    'Vejer rytterne. Igen…',
    'Kalibrerer undskyldninger…',
    'Tørrer sved af hometraineren…',
    'Venter på ham, der lige skulle tisse…',
    'Overbeviser wattmåleren…',
    'Smører kæden med remoulade…',
    'Barberer ben for aerodynamikken…',
    'Sidder på hjul af serveren…',
    'Fylder dunken med kaffe…',
    'Skruer op for ventilatoren…',
    'Leder efter medvind indendørs…',
    'Forklarer familien, at man ikke kan pause…',
    'Tæller watt på fingrene…',
    'Trækker maven ind til vejningen…',
];

const QUIP_MS = 3500;
const LONGEST = QUIPS.reduce((a, b) => (b.length > a.length ? b : a));

// One shared clock, so several throbbers on a page tell the same joke. It starts at a random quip.
let turn = QUIPS.length + Math.floor(Math.random() * QUIPS.length);
let timer: ReturnType<typeof setInterval> | undefined;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
    listeners.add(listener);
    timer ??= setInterval(() => {
        turn += 1;
        listeners.forEach((notify) => notify());
    }, QUIP_MS);
    return () => {
        listeners.delete(listener);
        if (listeners.size === 0) {
            clearInterval(timer);
            timer = undefined;
        }
    };
}

const quipAt = (at: number) => QUIPS[at % QUIPS.length];

/** The current quip, rolling up into the place of the previous one. */
function Quip() {
    // The server cannot know the client's random quip, so it renders none (avoids a hydration mismatch).
    const now = useSyncExternalStore(subscribe, () => turn, () => null);
    const [first] = useState(() => turn);
    const rolling = now !== null && now !== first;
    return (
        // The longest quip holds the space, so nothing around the text moves when it changes.
        <span aria-hidden="true" className="throbber-quip" data-longest={LONGEST}>
            {rolling && <span key={now - 1} className="throbber-quip-out">{quipAt(now - 1)}</span>}
            {now !== null && <span key={now} className={rolling ? 'throbber-quip-in' : undefined}>{quipAt(now)}</span>}
        </span>
    );
}

const SPOKES = 'M-17 0H17M0-17V17M-12-12L12 12M12-12L-12 12';

function Wheel({ x, spinning = false }: { x: number; spinning?: boolean }) {
    return (
        <g transform={`translate(${x} 82)`}>
            <circle r="17" strokeWidth="3" />
            <path className={spinning ? 'throbber-wheel' : undefined} d={SPOKES} strokeWidth="0.8" opacity="0.5" />
        </g>
    );
}

/** Hip-to-pedal leg. The joint angles in globals.css are solved for exactly these lengths. */
function Leg({ far = false }: { far?: boolean }) {
    return (
        <g transform="translate(48 50)" opacity={far ? 0.45 : 1}>
            <g className={`throbber-thigh ${far ? 'throbber-far' : ''}`}>
                <path d="M0 0V22" stroke="var(--secondary)" strokeWidth="8" />
                <g transform="translate(0 22)">
                    <g className={`throbber-shin ${far ? 'throbber-far' : ''}`}>
                        <path d="M0 0V21" stroke="#f0b48c" strokeWidth="5" />
                        <path d="M-1 22H7" stroke="var(--primary)" strokeWidth="4.5" />
                    </g>
                </g>
            </g>
        </g>
    );
}

/** A viking on a home trainer: maximum effort, zero distance. */
function Viking({ className }: { className: string }) {
    return (
        <svg
            viewBox="0 0 124 108"
            className={`throbber ${className}`}
            fill="none"
            stroke="currentColor"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
        >
            {/* The sweat puddle, and its resident */}
            <ellipse cx="62" cy="103" rx="38" ry="3.5" fill="#7dd3fc" stroke="none" />
            {/* It is a home trainer: only the rear wheel turns */}
            <Wheel x={30} spinning />
            <Wheel x={94} />
            <path d="M22 102L30 82L38 102" strokeWidth="3" />
            <Leg far />
            <path d="M58 84L49 56L82 58L58 84L30 82L49 56M94 82L81 52L88 51" strokeWidth="2.5" />
            <path d="M43 54H54" strokeWidth="4" />
            <g transform="translate(58 84)">
                <path className="throbber-crank" d="M-7 0H7" strokeWidth="2.5" />
            </g>
            <g className="throbber-duck" stroke="none">
                <path d="M66 98q6 5 12 0q1 5-5 5q-6 0-7-5z" fill="#facc15" />
                <circle cx="76" cy="95" r="3.2" fill="#facc15" />
                <path d="M79 94.500l4 1l-4 1.500z" fill="#f97316" />
                <circle cx="77" cy="94.3" r="0.7" fill="#212121" />
            </g>
            <g className="throbber-body">
                <path d="M49 47L69 34" stroke="var(--primary)" strokeWidth="13" />
                <path d="M70 35L76 47L87 51" stroke="#f0b48c" strokeWidth="4.5" />
                <g className="throbber-head">
                    <circle cx="79" cy="22" r="8.5" fill="#f0b48c" stroke="none" />
                    <path d="M75 24q-1 13 8 14q6-5 4.5-13q-6 3-12.5-1z" fill="#ea7a26" stroke="none" />
                    <path d="M84 29q3 5 0 6q-3-1-1.5-6z" fill="#f43f5e" stroke="none" />
                    <circle cx="84" cy="20.5" r="1.3" fill="#212121" stroke="none" />
                    <path d="M69.5 18a9.5 9.5 0 0 1 19 0z" fill="#94a3b8" stroke="none" />
                    <path d="M69 18H89" stroke="var(--tertiary)" strokeWidth="2.5" />
                    <path d="M71 12q-7-1-6-9q3 5 9 5zM87 12q7-1 6-9q-3 5-9 5z" fill="#f5ecd7" stroke="#a8906a" strokeWidth="0.8" />
                </g>
            </g>
            <Leg />
            <g fill="#38bdf8" stroke="none">
                {[0, 1, 2].map((i) => (
                    <path
                        key={i}
                        className="throbber-sweat"
                        style={{ animationDelay: `${i * -0.3}s` }}
                        d={`M${66 - i * 2} ${20 + i * 5}q-3 4 0 5q3-1 0-5z`}
                    />
                ))}
            </g>
        </svg>
    );
}

type Size = 'page' | 'lg' | 'sm';

// Each size brings its own breathing room, so callers need no wrapper or margins.
const STACKED = 'flex-col justify-center gap-3 p-8 text-center text-sm font-medium';
const LAYOUT: Record<Size, string> = {
    page: `min-h-[70dvh] ${STACKED}`,
    lg: `min-h-64 ${STACKED}`,
    sm: 'gap-3 py-3 text-sm',
};

interface ThrobberProps {
    /** What is loading. Only screen readers get this; everyone else gets a joke. */
    label?: string;
    /** `page` stands in for a whole page, `lg` for a tab, table or card body, `sm` for a line of text. */
    size?: Size;
    className?: string;
}

export default function Throbber({ label = 'Indlæser…', size = 'lg', className = '' }: ThrobberProps) {
    return (
        <div
            role="status"
            className={`throbber-appear flex items-center text-muted-foreground ${LAYOUT[size]} ${className}`}
        >
            <Viking className={size === 'sm' ? 'h-10 w-auto shrink-0' : 'h-28 w-auto shrink-0'} />
            <span className="sr-only">{label}</span>
            <Quip />
        </div>
    );
}
