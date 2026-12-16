"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import LandingPage from "./LandingPage";
import SearchPage from "./SearchPage";
import DocumentSubmission from "./DocumentSubmission";
import { ApiRequestError, searchQuestions } from "@/lib/api";
import type { SearchMode, SearchResponse } from "@/types/search";

interface Props {
  initialQuery: string | null;
  initialMode: SearchMode;
  initialResponse: SearchResponse | null;
  initialError: string | null;
}

/** Owns all search state; renders Landing (no query yet) or Results. */
export default function SearchApp({ initialQuery, initialMode, initialResponse, initialError }: Props) {
  const [input, setInput] = useState(initialQuery ?? "");
  const [query, setQuery] = useState<string | null>(initialQuery);
  const [mode, setMode] = useState<SearchMode>(initialMode);
  const [response, setResponse] = useState<SearchResponse | null>(initialResponse);
  const [loading, setLoading] = useState(false);
  const [loadTimeMs, setLoadTimeMs] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(initialError);
  const [inputError, setInputError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 10;
  const [showSubmission, setShowSubmission] = useState(false);
  const skipInitialFetch = useRef(initialQuery !== null);

  useEffect(() => {
    if (query === null) return;
    if (skipInitialFetch.current) {
      skipInitialFetch.current = false;
      return;
    }
    const controller = new AbortController();
    const startedAt = performance.now();
    setLoading(true);
    setError(null);
    setLoadTimeMs(null);
    searchQuestions({ query, mode, limit: pageSize, offset: (page - 1) * pageSize }, controller.signal).then((r) => {
      setResponse(r);
      setPage((current) => Math.min(current, Math.max(1, Math.ceil(r.total / pageSize))));
    }).catch((reason: unknown) => {
      if (reason instanceof Error && reason.name === "AbortError") return;
      setError(reason instanceof ApiRequestError ? reason.message : "Search failed. Please try again.");
    }).finally(() => {
      if (!controller.signal.aborted) {
        setLoading(false);
        setLoadTimeMs(performance.now() - startedAt);
      }
    });
    return () => controller.abort();
  }, [query, mode, page, attempt]);

  const submit = useCallback((q: string) => {
    const trimmed = q.trim();
    if (!trimmed) {
      setInputError("Enter a search query before searching.");
      return;
    }
    setInputError(null);
    setInput(trimmed);
    setPage(1);
    setQuery(trimmed);
  }, []);

  const goHome = () => { setQuery(null); setResponse(null); setError(null); setInputError(null); setInput(""); setPage(1); };
  const searchSubmittedTitle = (submittedTitle: string) => {
    setInput(submittedTitle);
    setPage(1);
    setQuery(submittedTitle);
    setError(null);
    setInputError(null);
    setAttempt((current) => current + 1);
    setShowSubmission(false);
  };

  if (showSubmission) {
    return <DocumentSubmission onBack={() => setShowSubmission(false)} onSearchSubmitted={searchSubmittedTitle} />;
  }

  if (query === null) {
    return <LandingPage input={input} onInputChange={(value) => { setInput(value); setInputError(null); }} onSubmit={submit} mode={mode} onModeChange={(value) => { setMode(value); setPage(1); }} error={inputError} onSubmitDocument={() => setShowSubmission(true)} />;
  }
  return (
    <SearchPage
      input={input} onInputChange={(value) => { setInput(value); setInputError(null); }} onSubmit={submit} onHome={goHome}
      query={query} mode={mode} onModeChange={(value) => { setMode(value); setPage(1); }}
      response={response} loading={loading} error={error} inputError={inputError}
      loadTimeMs={loadTimeMs}
      page={page} pageSize={pageSize} onPageChange={(nextPage) => { setPage(nextPage); if (typeof window !== "undefined") window.scrollTo({ top: 0, behavior: "smooth" }); }}
      onRetry={() => setAttempt((current) => current + 1)}
      onSubmitDocument={() => setShowSubmission(true)}
    />
  );
}
