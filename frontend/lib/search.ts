/** Query tokenization used only to highlight terms in the API-provided body. */
export function queryTerms(query: string): string[] {
  return query.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
}
