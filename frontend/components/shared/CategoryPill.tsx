import { categoryBadgeAppearance, type LigaCategoryDef } from '@/lib/ligaCategories';

export default function CategoryPill({ name, cats }: { name: string; cats?: LigaCategoryDef[] }) {
  const { className, style } = categoryBadgeAppearance(name, cats);
  return (
    <span
      className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium whitespace-nowrap ${className}`}
      style={style}
    >
      {name}
    </span>
  );
}
