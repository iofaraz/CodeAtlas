import SearchResultItem from "./SearchResultItem";
import type { SearchResult } from "@/types/search";

export default function SearchResultsList({ results, query, busy }: { results: SearchResult[]; query: string; busy: boolean }) {
  return (
    <section aria-label="Search results" aria-busy={busy} className={busy ? "opacity-70" : ""}>
      {results.map((r) => <SearchResultItem key={r.id} result={r} query={query} />)}
    </section>
  );
}
