"use client";

import { useCallback, useEffect, useState } from "react";
import LandingPage from "./LandingPage";
import SearchPage from "./SearchPage";
import { getAllTags, searchQuestions } from "@/lib/search";
import type { SearchFilters, SearchMode, SearchResponse, SortKey } from "@/types/search";

const PAGE_SIZE = 6;
const DEFAULT_FILTERS: SearchFilters = { tags: [], accepted: "any" };

/** Owns all search state; renders Landing (no query yet) or Results. */
export default function SearchApp() {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [mode, setMode] = useState<SearchMode>("keyword");
  const [filters, setFilters] = useState<SearchFilters>(DEFAULT_FILTERS);
  const [sort, setSort] = useState<SortKey>("relevance");
  const [page, setPage] = useState(1);
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [allTags, setAllTags] = useState<string[]>([]);

  useEffect(() => { getAllTags().then(setAllTags); }, []);

  useEffect(() => {
    if (query === null) return;
    let cancelled = false;
    setLoading(true);
    searchQuestions({ query, mode, filters, sort, page, pageSize: PAGE_SIZE }).then((r) => {
      if (!cancelled) { setResponse(r); setLoading(false); }
    });
    return () => { cancelled = true; };
  }, [query, mode, filters, sort, page]);

  const submit = useCallback((q: string) => {
    const trimmed = q.trim();
    if (!trimmed) return;
    setInput(trimmed);
    setQuery(trimmed);
    setPage(1);
  }, []);

  const resetFilters = () => { setFilters(DEFAULT_FILTERS); setSort("relevance"); setPage(1); };
  const goHome = () => { setQuery(null); setResponse(null); setInput(""); resetFilters(); };
  const changePage = (p: number) => { setPage(p); window.scrollTo({ top: 0 }); };

  if (query === null) {
    return <LandingPage input={input} onInputChange={setInput} onSubmit={submit} mode={mode} onModeChange={setMode} />;
  }
  return (
    <SearchPage
      input={input} onInputChange={setInput} onSubmit={submit} onHome={goHome}
      query={query} mode={mode} onModeChange={(m) => { setMode(m); setPage(1); }}
      filters={filters} onFiltersChange={(f) => { setFilters(f); setPage(1); }}
      sort={sort} onSortChange={(s) => { setSort(s); setPage(1); }}
      allTags={allTags} response={response} loading={loading}
      onPageChange={changePage} onResetFilters={resetFilters}
    />
  );
}
