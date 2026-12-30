interface StatProps {
    label: string;
    value: React.ReactNode;
    detail?: string;
    /** A line below the value. */
    children?: React.ReactNode;
}

export default function Stat({ label, value, detail, children }: StatProps) {
    return (
        <div className="bg-card border border-border rounded-lg px-4 py-3 shadow-sm">
            <dt className="text-xs text-muted-foreground">{label}</dt>
            <dd className="text-xl font-bold text-card-foreground">
                <span className="mr-2">{value}</span>
                {detail && <span className="inline-block text-sm font-normal text-muted-foreground">{detail}</span>}
                {children}
            </dd>
        </div>
    );
}
