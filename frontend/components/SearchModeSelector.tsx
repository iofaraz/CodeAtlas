import type { SearchMode } from "@/types/search";

const MODES: { value: SearchMode; label: string }[] = [
  { value: "keyword", label: "Keyword" },
  { value: "semantic", label: "Semantic" },
  { value: "hybrid", label: "Hybrid" },
];

interface Props { value: SearchMode; onChange: (mode: SearchMode) => void }

export default function SearchModeSelector({ value, onChange }: Props) {
  return (
    <div role="radiogroup" aria-label="Search mode" className="inline-flex rounded-md border border-border bg-subtle p-0.5">
      {MODES.map((m) => {
        const active = m.value === value;
        return (
          <button
            key={m.value}
            type="button"
            role="radio"
            aria-checked={active}
            onClick={() => onChange(m.value)}
            className={`rounded-sm border px-3 py-1 text-label transition-colors ${
              active ? "border-border bg-page text-primary" : "border-transparent text-secondary hover:text-primary"
            }`}
          >
            {m.label}
          </button>
        );
      })}
    </div>
  );
}
