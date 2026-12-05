export type SearchMode = "keyword" | "semantic";
export type SortKey = "relevance" | "votes" | "views" | "newest";
export type AcceptedFilter = "any" | "accepted" | "unaccepted";

export interface SearchQuestion {
  id: string;
  title: string;
  excerpt: string;
  tags: string[];
  votes: number;
  views: number;
  /** ISO date (YYYY-MM-DD) */
  createdAt: string;
  hasAcceptedAnswer: boolean;
}

/** A question as returned by the search service (adds a 0–1 relevance score). */
export interface SearchResult extends SearchQuestion {
  relevanceScore: number;
}

export interface SearchFilters {
  tags: string[];
  accepted: AcceptedFilter;
}

export interface SearchParams {
  query: string;
  mode: SearchMode;
  filters: SearchFilters;
  sort: SortKey;
  page: number; // 1-based
  pageSize: number;
}

export interface SearchResponse {
  results: SearchResult[];
  total: number;
  page: number;
  pageSize: number;
  totalPages: number;
}
