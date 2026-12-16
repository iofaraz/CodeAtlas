export type SearchMode = "keyword" | "semantic" | "hybrid";

export interface SearchResult {
  id: string;
  title: string;
  excerpt: string;
  tags: string[];
  /** Backend relevance value; its scale depends on the selected mode. */
  relevanceScore: number;
  source?: string;
  sourceUrl?: string;
  authorDisplayName?: string;
  authorProfileUrl?: string;
}

export interface SearchParams {
  query: string;
  mode: SearchMode;
  limit?: number;
  offset?: number;
}

export interface SearchResponse {
  query: string;
  mode: SearchMode;
  total: number;
  results: SearchResult[];
  semanticCoverage?: Record<string, unknown>;
}
