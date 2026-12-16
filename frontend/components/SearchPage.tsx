"use client";

import Logo from "./Logo";
import SearchInput from "./SearchInput";
import SearchModeSelector from "./SearchModeSelector";
import SearchResultsList from "./SearchResultsList";
import EmptyState from "./EmptyState";
import Pagination from "./Pagination";
import type { SearchMode, SearchResponse } from "@/types/search";

interface Props {
  input: string;
  onInputChange: (value: string) => void;
  onSubmit: (query: string) => void;
  onHome: () => void;
  query: string;
  mode: SearchMode;
  onModeChange: (mode: SearchMode) => void;
  response: SearchResponse | null;
  loading: boolean;
  loadTimeMs: number | null;
  error: string | null;
  inputError: string | null;
  onRetry: () => void;
  onSubmitDocument: () => void;
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
}

export default function SearchPage(p: Props) {
  const coverageStatus = p.response?.semanticCoverage?.status;
  const loadTimeColor = p.loadTimeMs === null
    ? "text-tertiary"
    : p.loadTimeMs < 500
      ? "text-green-600"
      : p.loadTimeMs >= 1000 && p.loadTimeMs <= 1500
        ? "text-orange-600"
        : p.loadTimeMs > 1500
          ? "text-red-600"
          : "text-tertiary";
  return (
    <div className="min-h-screen">
      <header className="border-b border-border bg-page lg:sticky lg:top-0 lg:z-20">
        <div className="mx-auto flex max-w-[1200px] flex-col gap-3 px-4 py-3 md:px-6 lg:flex-row lg:items-center lg:gap-6">
          <button type="button" onClick={p.onHome} aria-label="CodeAtlas home" className="shrink-0 rounded-sm lg:w-[160px]"><Logo /></button>
          <SearchInput className="min-w-0 flex-1 lg:max-w-[720px]" value={p.input} onChange={p.onInputChange} onSubmit={p.onSubmit} />
          <div className="flex items-center gap-3 self-start lg:self-auto">
            <SearchModeSelector value={p.mode} onChange={p.onModeChange} />
            <button type="button" onClick={p.onSubmitDocument} className="whitespace-nowrap rounded-sm text-label text-accent hover:underline">Submit document</button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-[1200px] px-4 pb-16 pt-5 md:px-6 lg:pl-[208px]">
        <div className="max-w-[860px]">
          {p.inputError && <p role="alert" className="mb-4 text-body text-secondary">{p.inputError}</p>}
          {p.loading && <p role="status" className="py-8 text-body text-secondary">Searching…</p>}
          {!p.loading && p.error && (
            <section role="alert" className="py-8 text-body text-secondary">
              <p>{p.error}</p>
              <button type="button" onClick={p.onRetry} className="mt-3 rounded-sm text-label text-accent hover:underline">Retry search</button>
            </section>
          )}
          {!p.loading && !p.error && p.response?.total === 0 && <EmptyState query={p.query} />}
          {!p.loading && !p.error && p.response && p.response.total > 0 && (
            <>
              <div className="mb-5 flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-body text-secondary" aria-live="polite">
                <p>
                {p.response.results.length > 0
                  ? `Showing ${(p.page - 1) * p.pageSize + 1}–${(p.page - 1) * p.pageSize + p.response.results.length} of ${p.response.total} results`
                  : `${p.response.total} results`}
                {p.response.semanticCoverage && <span className="ml-2">(semantic coverage: {typeof coverageStatus === "string" ? coverageStatus : "metadata available"})</span>}
                </p>
                {p.loadTimeMs !== null && (
                  <p className={`text-caption ${loadTimeColor}`}>
                    Loaded in {p.loadTimeMs.toFixed(1)} ms
                  </p>
                )}
              </div>
              <SearchResultsList results={p.response.results} query={p.query} busy={false} />
              <p className="mt-6 text-caption text-tertiary">
                Content originates from Computer Science Stack Exchange and is used under the applicable CC BY-SA license.
              </p>
              {p.response.total > p.pageSize && (
                <Pagination
                  page={p.page}
                  totalPages={Math.ceil(p.response.total / p.pageSize)}
                  onPageChange={p.onPageChange}
                />
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
}
