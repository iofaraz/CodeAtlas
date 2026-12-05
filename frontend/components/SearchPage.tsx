"use client";

import FilterDropdown from "./FilterDropdown";
import EmptyState from "./EmptyState";
import Logo from "./Logo";
import Pagination from "./Pagination";
import SearchInput from "./SearchInput";
import SearchModeSelector from "./SearchModeSelector";
import SearchResultsList from "./SearchResultsList";
import type { AcceptedFilter, SearchFilters, SearchMode, SearchResponse, SortKey } from "@/types/search";

const ACCEPTED_OPTIONS = [
  { value: "any", label: "Any" },
  { value: "accepted", label: "Accepted only" },
  { value: "unaccepted", label: "No accepted answer" },
];
const SORT_OPTIONS = [
  { value: "relevance", label: "Relevance" },
  { value: "votes", label: "Votes" },
  { value: "views", label: "Views" },
  { value: "newest", label: "Newest" },
];

interface Props {
  input: string;
  onInputChange: (v: string) => void;
  onSubmit: (q: string) => void;
  onHome: () => void;
  query: string;
  mode: SearchMode;
  onModeChange: (m: SearchMode) => void;
  filters: SearchFilters;
  onFiltersChange: (f: SearchFilters) => void;
  sort: SortKey;
  onSortChange: (s: SortKey) => void;
  allTags: string[];
  response: SearchResponse | null;
  loading: boolean;
  onPageChange: (p: number) => void;
  onResetFilters: () => void;
}

export default function SearchPage(p: Props) {
  const { filters, sort, response } = p;
  const filtersActive = filters.tags.length > 0 || filters.accepted !== "any" || sort !== "relevance";
  const tagsLabel = filters.tags.length === 0 ? "Tags" : filters.tags.length === 1 ? `Tags: ${filters.tags[0]}` : `Tags: ${filters.tags.length}`;
  const acceptedLabel = ACCEPTED_OPTIONS.find((o) => o.value === filters.accepted)?.label;
  const sortLabel = SORT_OPTIONS.find((o) => o.value === sort)?.label;

  return (
    <div className="min-h-screen">
      <header className="border-b border-border bg-page lg:sticky lg:top-0 lg:z-20">
        <div className="mx-auto flex max-w-[1200px] flex-col gap-3 px-4 py-3 md:px-6 lg:flex-row lg:items-center lg:gap-6">
          <button type="button" onClick={p.onHome} aria-label="CodeAtlas home" className="shrink-0 rounded-sm lg:w-[160px]">
            <Logo />
          </button>
          <SearchInput className="min-w-0 flex-1 lg:max-w-[720px]" value={p.input} onChange={p.onInputChange} onSubmit={p.onSubmit} />
          <div className="self-start lg:self-auto"><SearchModeSelector value={p.mode} onChange={p.onModeChange} /></div>
        </div>
      </header>

      <main className="mx-auto max-w-[1200px] px-4 pb-16 pt-5 md:px-6 lg:pl-[208px]">
        <div className="max-w-[860px]">
          <div className="-mx-4 flex items-center gap-2 overflow-x-auto px-4 pb-1 md:mx-0 md:px-0" role="group" aria-label="Filters and sorting">
            <FilterDropdown
              label={tagsLabel}
              multiple
              options={p.allTags.map((t) => ({ value: t, label: t }))}
              value={filters.tags}
              active={filters.tags.length > 0}
              onChange={(tags) => p.onFiltersChange({ ...filters, tags })}
            />
            <FilterDropdown
              label={filters.accepted === "any" ? "Accepted answer" : `Accepted answer: ${acceptedLabel}`}
              options={ACCEPTED_OPTIONS}
              value={[filters.accepted]}
              active={filters.accepted !== "any"}
              onChange={([v]) => p.onFiltersChange({ ...filters, accepted: v as AcceptedFilter })}
            />
            <FilterDropdown
              label={`Sort: ${sortLabel}`}
              options={SORT_OPTIONS}
              value={[sort]}
              active={sort !== "relevance"}
              onChange={([v]) => p.onSortChange(v as SortKey)}
            />
            {filtersActive && (
              <button type="button" onClick={p.onResetFilters} className="shrink-0 whitespace-nowrap rounded-sm px-2 py-1.5 text-label text-accent hover:text-accent-hover hover:underline">
                Reset filters
              </button>
            )}
          </div>

          {response && response.total > 0 && (
            <>
              <p className="mt-4 text-body text-secondary" aria-live="polite">
                {response.total.toLocaleString("en-US")} {response.total === 1 ? "result" : "results"}
              </p>
              <div className="mt-5">
                <SearchResultsList results={response.results} query={p.query} busy={p.loading} />
              </div>
              {response.totalPages > 1 && <Pagination page={response.page} totalPages={response.totalPages} onPageChange={p.onPageChange} />}
            </>
          )}
          {response && response.total === 0 && (
            <EmptyState query={p.query} filtersActive={filtersActive} onResetFilters={p.onResetFilters} />
          )}
        </div>
      </main>
    </div>
  );
}
