"use client";

import { useCallback, useEffect, useState } from "react";
import LandingPage from "./LandingPage";
import SearchPage from "./SearchPage";
import DocumentSubmission from "./DocumentSubmission";
import { ApiRequestError, searchQuestions } from "@/lib/api";
import type { SearchMode, SearchResponse } from "@/types/search";

/** Owns all search state; renders Landing (no query yet) or Results. */
export default function SearchApp() {
  const [input, setInput] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const [mode, setMode] = useState<SearchMode>("keyword");
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [showSubmission, setShowSubmission] = useState(false);

  useEffect(() => {
    if (query === null) return;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    searchQuestions({ query, mode, limit: 10 }, controller.signal).then((r) => {
      setResponse(r);
    }).catch((reason: unknown) => {
      if (reason instanceof Error && reason.name === "AbortError") return;
      setError(reason instanceof ApiRequestError ? reason.message : "Search failed. Please try again.");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [query, mode, attempt]);

  const submit = useCallback((q: string) => {
    const trimmed = q.trim();
    if (!trimmed) {
      setInputError("Enter a search query before searching.");
      return;
    }
    setInputError(null);
    setInput(trimmed);
    setQuery(trimmed);
  }, []);

  const goHome = () => { setQuery(null); setResponse(null); setError(null); setInputError(null); setInput(""); };
  const searchSubmittedTitle = (submittedTitle: string) => {
    setInput(submittedTitle);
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
    return <LandingPage input={input} onInputChange={(value) => { setInput(value); setInputError(null); }} onSubmit={submit} mode={mode} onModeChange={setMode} error={inputError} onSubmitDocument={() => setShowSubmission(true)} />;
  }
  return (
    <SearchPage
      input={input} onInputChange={(value) => { setInput(value); setInputError(null); }} onSubmit={submit} onHome={goHome}
      query={query} mode={mode} onModeChange={setMode}
      response={response} loading={loading} error={error} inputError={inputError}
      onRetry={() => setAttempt((current) => current + 1)}
      onSubmitDocument={() => setShowSubmission(true)}
    />
  );
}
