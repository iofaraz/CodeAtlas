import { Search } from "lucide-react";

interface Props { query: string; filtersActive: boolean; onResetFilters: () => void }

export default function EmptyState({ query, filtersActive, onResetFilters }: Props) {
  return (
    <section className="pt-12" aria-live="polite">
      <Search aria-hidden="true" className="h-6 w-6 text-tertiary" />
      <h2 className="mt-4 break-words text-heading">No results for “{query}”</h2>
      <p className="mt-3 text-body text-secondary">We couldn’t find any questions matching your search.</p>
      <ul className="mt-4 list-disc space-y-1 pl-5 text-body text-secondary marker:text-tertiary">
        <li>Check the spelling of your search terms</li>
        <li>Try fewer or more general keywords</li>
        <li>Switch to Semantic search to match by meaning</li>
        {filtersActive && <li>Reset the filters to widen the results</li>}
      </ul>
      {filtersActive && (
        <button type="button" onClick={onResetFilters} className="mt-4 rounded-sm text-label text-accent hover:text-accent-hover hover:underline">
          Reset filters
        </button>
      )}
    </section>
  );
}
