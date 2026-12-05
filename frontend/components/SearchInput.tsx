"use client";

import { useEffect, useId, useRef, useState } from "react";
import { ArrowUpLeft, Search, X } from "lucide-react";
import { getSuggestions } from "@/lib/search";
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
  const wrapRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const uid = useId();
  const listId = `${uid}-list`;
  const visible = open && items.length > 0;

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getSuggestions(value).then((r) => {
      if (!cancelled) { setItems(r); setActive(-1); }
    });
    return () => { cancelled = true; };
  }, [value, open]);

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
        <button type="submit" className="sr-only">Search</button>
      </form>

      {visible && (
        <SearchSuggestions
          id={listId}
          items={items}
          query={value}
          activeIndex={active}
          onHover={setActive}
          onSelect={commit}
          onFill={(s) => { onChange(s); inputRef.current?.focus(); }}
          fillIcon={<ArrowUpLeft aria-hidden="true" className="h-4 w-4" />}
        />
      )}
    </div>
  );
}
