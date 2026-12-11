'use client';

/** Category picker for the race form. `options` already depends on the race:
 *  league divisions normally, A–J for races in a vELO2 special event (see RacesTab). */
interface LigaCategoryNameSelectProps {
  value: string;
  onChange: (value: string) => void;
  options: string[];
  placeholder?: string;
  className?: string;
}

export default function LigaCategoryNameSelect({
  value,
  onChange,
  options,
  placeholder = 'Select category',
  className = 'w-full p-2 border border-input rounded bg-background text-foreground text-sm',
}: LigaCategoryNameSelectProps) {
  if (options.length === 0) {
    return (
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={className}
        placeholder={placeholder}
      />
    );
  }
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)} className={className}>
      <option value="">{placeholder}</option>
      {options.map((name) => (
        <option key={name} value={name}>{name}</option>
      ))}
      {/* Keep a saved value that is no longer offered (e.g. after switching special event). */}
      {value && !options.includes(value) && (
        <option value={value}>{value}</option>
      )}
    </select>
  );
}
