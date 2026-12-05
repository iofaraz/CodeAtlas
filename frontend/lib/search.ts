/**
 * MOCK SEARCH SERVICE — the API integration boundary.
 *
 * The UI only calls `searchQuestions`, `getSuggestions` and `getAllTags`.
 * To connect the FastAPI backend, reimplement these three functions with
 * fetch() calls and keep their signatures (see README → "FastAPI integration").
 *
 * Nothing here is a real retrieval algorithm: keyword = AND of query terms,
 * semantic = a small synonym + typo-tolerant approximation.
 */
import { MOCK_QUESTIONS, SUGGESTION_PHRASES } from "@/data/mockQuestions";
import type { SearchParams, SearchQuestion, SearchResponse, SearchResult } from "@/types/search";

const STOP_WORDS = new Set(["a", "an", "the", "and", "or", "of", "on", "in", "is", "to", "how", "does", "do", "what", "why", "vs", "for", "with"]);
const SYNONYMS: Record<string, string[]> = {
  lifo: ["stack"], fifo: ["queue"], runtime: ["complexity"], speed: ["complexity", "time"],
  fast: ["complexity"], lookup: ["search"], find: ["search"], sort: ["sorting"],
  network: ["networks", "tcp"], thread: ["concurrency"], database: ["sql"], table: ["hash"],
};

const normalize = (w: string) => (w.length > 3 && w.endsWith("s") && !w.endsWith("ss") ? w.slice(0, -1) : w);
export const tokenize = (text: string): string[] =>
  text.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).map(normalize);

/** Query terms with stop words removed (kept if the query is only stop words). */
export function queryTerms(query: string): string[] {
  const all = tokenize(query);
  const filtered = all.filter((t) => !STOP_WORDS.has(t));
  return filtered.length ? filtered : all;
}

const exactOrPrefix = (word: string, term: string) => word === term || (term.length >= 3 && word.startsWith(term));

function editDistanceAtMostOne(a: string, b: string): boolean {
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0, j = 0, edits = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { i++; j++; continue; }
    if (++edits > 1) return false;
    if (a.length > b.length) i++; else if (a.length < b.length) j++; else { i++; j++; }
  }
  return edits + (a.length - i) + (b.length - j) <= 1;
}

interface IndexedQuestion { question: SearchQuestion; title: string[]; tags: string[]; excerpt: string[] }
const INDEX: IndexedQuestion[] = MOCK_QUESTIONS.map((question) => ({
  question,
  title: tokenize(question.title),
  tags: question.tags.flatMap(tokenize),
  excerpt: tokenize(question.excerpt),
}));

/** Weight of the best field containing a match for `term` (0 = no match). */
function fieldWeight(doc: IndexedQuestion, term: string, fuzzy: boolean): number {
  const match = (words: string[]) =>
    words.some((w) => exactOrPrefix(w, term) || (fuzzy && term.length >= 4 && w.length >= 4 && editDistanceAtMostOne(w, term)));
  if (match(doc.title)) return 3;
  if (match(doc.tags)) return 2;
  if (match(doc.excerpt)) return 1;
  return 0;
}

function score(doc: IndexedQuestion, terms: string[], mode: SearchParams["mode"]): number {
  let total = 0, matched = 0;
  for (const term of terms) {
    let w = fieldWeight(doc, term, mode === "semantic");
    if (mode === "semantic" && w === 0) {
      const syn = (SYNONYMS[term] ?? []).map((s) => fieldWeight(doc, s, false));
      w = Math.max(0, ...syn) * 0.7;
    }
    if (w > 0) matched++;
    total += w;
  }
  const needed = mode === "keyword" ? terms.length : Math.ceil(terms.length / 2);
  return matched >= needed && matched > 0 ? total / (3 * terms.length) : 0;
}

export async function searchQuestions(params: SearchParams): Promise<SearchResponse> {
  const { query, mode, filters, sort, page, pageSize } = params;
  const terms = queryTerms(query);

  let results: SearchResult[] = INDEX
    .map((doc) => ({ ...doc.question, relevanceScore: terms.length ? Math.round(score(doc, terms, mode) * 100) / 100 : 0 }))
    .filter((r) => r.relevanceScore > 0);

  if (filters.tags.length) results = results.filter((r) => filters.tags.every((t) => r.tags.includes(t)));
  if (filters.accepted === "accepted") results = results.filter((r) => r.hasAcceptedAnswer);
  if (filters.accepted === "unaccepted") results = results.filter((r) => !r.hasAcceptedAnswer);

  const comparators: Record<SearchParams["sort"], (a: SearchResult, b: SearchResult) => number> = {
    relevance: (a, b) => b.relevanceScore - a.relevanceScore || b.votes - a.votes,
    votes: (a, b) => b.votes - a.votes,
    views: (a, b) => b.views - a.views,
    newest: (a, b) => b.createdAt.localeCompare(a.createdAt),
  };
  results.sort(comparators[sort]);

  const total = results.length;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const current = Math.min(Math.max(1, page), totalPages);
  return { results: results.slice((current - 1) * pageSize, current * pageSize), total, page: current, pageSize, totalPages };
}

/** Autocomplete. With an empty prefix, returns popular searches. */
export async function getSuggestions(prefix: string, limit = 5): Promise<string[]> {
  const p = prefix.trim().toLowerCase();
  if (!p) return SUGGESTION_PHRASES.slice(0, limit);
  const starts = SUGGESTION_PHRASES.filter((s) => s.toLowerCase().startsWith(p));
  const contains = SUGGESTION_PHRASES.filter((s) => !starts.includes(s) && s.toLowerCase().includes(p));
  return [...starts, ...contains].filter((s) => s.toLowerCase() !== p).slice(0, limit);
}

/** All tags for the Tags filter. */
export async function getAllTags(): Promise<string[]> {
  return Array.from(new Set(MOCK_QUESTIONS.flatMap((q) => q.tags))).sort();
}
