import SearchApp from "@/components/SearchApp";
import { API_BASE_URL, mapSearchResponse } from "@/lib/api";
import type { SearchMode, SearchResponse } from "@/types/search";

type PageSearchParams = { q?: string | string[]; mode?: string | string[] };

export default async function Home({ searchParams = {} }: { searchParams?: PageSearchParams }) {
  const query = typeof searchParams.q === "string" ? searchParams.q.trim() : "";
  const rawMode = typeof searchParams.mode === "string" ? searchParams.mode : "keyword";
  const mode: SearchMode = rawMode === "semantic" || rawMode === "hybrid" ? rawMode : "keyword";
  let initialResponse: SearchResponse | null = null;
  let initialError: string | null = null;

  if (query) {
    try {
      const params = new URLSearchParams({ q: query, mode, limit: "10", offset: "0" });
      const response = await fetch(`${API_BASE_URL}/api/search?${params}`, { cache: "no-store" });
      if (!response.ok) throw new Error("Search request failed");
      initialResponse = mapSearchResponse(await response.json(), mode);
    } catch {
      initialError = "Search is unavailable. Please try again.";
    }
  }

  return <SearchApp initialQuery={query || null} initialMode={mode} initialResponse={initialResponse} initialError={initialError} />;
}
