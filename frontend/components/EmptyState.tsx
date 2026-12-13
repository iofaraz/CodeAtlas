import { Search } from "lucide-react";

export default function EmptyState({ query }: { query: string }) {
  return (
    <section className="pt-12" aria-live="polite">
      <Search aria-hidden="true" className="h-6 w-6 text-tertiary" />
      <h2 className="mt-4 break-words text-heading">No results for “{query}”</h2>
      <p className="mt-3 text-body text-secondary">The API returned no matching questions. Try a different query or search mode.</p>
    </section>
  );
}
