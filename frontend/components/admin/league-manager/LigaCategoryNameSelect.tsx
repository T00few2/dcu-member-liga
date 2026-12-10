'use client';

import { VELO2_DIVISION_NAMES } from '@/lib/ligaCategories';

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
      {/* Special events with vELO2 divisions use A–J instead of the league divisions. */}
      {VELO2_DIVISION_NAMES.some((name) => !options.includes(name)) && (
        <optgroup label="vELO2-special (A–J)">
          {VELO2_DIVISION_NAMES.filter((name) => !options.includes(name)).map((name) => (
            <option key={`velo2-${name}`} value={name}>{name}</option>
          ))}
        </optgroup>
      )}
      {value && !options.includes(value) && !VELO2_DIVISION_NAMES.includes(value) && (
        <option value={value}>{value}</option>
      )}
    </select>
  );
}
