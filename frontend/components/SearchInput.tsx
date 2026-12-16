"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ArrowUpLeft, Search, X } from "lucide-react";
import { ApiRequestError, getSuggestions } from "@/lib/api";
import SearchSuggestions from "./SearchSuggestions";

interface Props {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (query: string) => void;
  className?: string;
}

export default function SearchInput({ value, onChange, onSubmit, className = "" }: Props) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<string[]>([]);
  const [active, setActive] = useState(-1);
  const [suggestionError, setSuggestionError] = useState<string | null>(null);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const [suggestionAttempt, setSuggestionAttempt] = useState(0);
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const uid = useId();
  const listId = `${uid}-list`;
  const visible = open && (items.length > 0 || suggestionsLoading || suggestionError !== null);

  useEffect(() => {
    if (!open) return;
    const prefix = value.trim();
    setItems([]);
    setActive(-1);
    setSuggestionError(null);

    // Focusing an empty field (or typing whitespace) should not issue a request.
    if (!prefix) {
      setSuggestionsLoading(false);
      return;
    }

    const controller = new AbortController();
    setSuggestionsLoading(true);
    const timeout = window.setTimeout(() => {
      getSuggestions(prefix, 5, controller.signal).then((r) => {
        if (!controller.signal.aborted) setItems(r);
      }).catch((reason: unknown) => {
        if (controller.signal.aborted || (reason instanceof Error && reason.name === "AbortError")) return;
        setItems([]);
        setSuggestionError(reason instanceof ApiRequestError ? reason.message : "Suggestions are unavailable.");
      }).finally(() => {
        if (!controller.signal.aborted) setSuggestionsLoading(false);
      });
    }, 40);
    return () => {
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [value, open, suggestionAttempt]);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, []);

  const commit = (q: string) => {
    setOpen(false);
    onChange(q);
    onSubmit(q);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      if (!items.length) return;
      if (!visible) { setOpen(true); return; }
      e.preventDefault();
      const dir = e.key === "ArrowDown" ? 1 : -1;
      setActive((a) => (a + dir + items.length + (a === -1 && dir === -1 ? 1 : 0)) % items.length);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  };

  return (
    <div ref={wrapRef} className={`relative ${className}`}>
      <form
        role="search"
        action="/"
        method="get"
        onSubmit={(e) => {
          e.preventDefault();
          commit(visible && active >= 0 ? items[active] : value);
        }}
        className="flex h-12 items-center gap-3 rounded-lg border border-border-strong bg-page px-4 focus-within:border-accent focus-within:ring-1 focus-within:ring-accent"
      >
        <Search aria-hidden="true" className="h-[18px] w-[18px] shrink-0 text-secondary" />
        <label htmlFor={`${uid}-input`} className="sr-only">Search computer science questions</label>
        <input
          ref={inputRef}
          id={`${uid}-input`}
          name="q"
          type="text"
          role="combobox"
          aria-expanded={visible}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={visible && active >= 0 ? `${listId}-${active}` : undefined}
          autoComplete="off"
          spellCheck={false}
          value={value}
          placeholder="Search computer science questions"
          onChange={(e) => { onChange(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onKeyDown={onKeyDown}
          className="min-w-0 flex-1 bg-transparent text-input text-primary outline-none placeholder:text-tertiary"
        />
        {value && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => { onChange(""); inputRef.current?.focus(); }}
            className="rounded-sm p-1 text-secondary hover:bg-hover hover:text-primary"
          >
            <X aria-hidden="true" className="h-4 w-4" />
          </button>
        )}
        <button type="submit" aria-label="Search" className="rounded-sm p-1 text-secondary hover:text-primary">
          <Search aria-hidden="true" className="h-[18px] w-[18px]" />
        </button>
      </form>

      {visible && (
        <SearchSuggestions
          id={listId}
          items={items}
          query={value}
          activeIndex={active}
          status={suggestionsLoading ? "Loading suggestions…" : suggestionError}
          onRetry={suggestionError ? () => setSuggestionAttempt((current) => current + 1) : undefined}
          onHover={setActive}
          onSelect={commit}
          onFill={(s) => { onChange(s); inputRef.current?.focus(); }}
          fillIcon={<ArrowUpLeft aria-hidden="true" className="h-4 w-4" />}
        />
      )}
    </div>
  );
}
