import type { ReactNode } from "react";
import { Search } from "lucide-react";

interface Props {
  id: string;
  items: string[];
  query: string;
  activeIndex: number;
  onHover: (index: number) => void;
  onSelect: (item: string) => void;
  onFill: (item: string) => void;
  fillIcon: ReactNode;
  status?: string | null;
  onRetry?: () => void;
}

export default function SearchSuggestions({ id, items, query, activeIndex, onHover, onSelect, onFill, fillIcon, status, onRetry }: Props) {
  const q = query.trim().toLowerCase();
  return (
    <ul
      id={id}
      role="listbox"
      aria-label="Suggested searches"
      className="absolute left-0 right-0 top-full z-30 mt-1 overflow-hidden rounded-lg border border-border bg-page py-1 shadow-sm"
    >
      {status && (
        <li role="presentation" className="flex items-center justify-between gap-3 px-4 py-2 text-caption text-secondary">
          <span>{status}</span>
          {onRetry && <button type="button" onMouseDown={(event) => event.preventDefault()} onClick={onRetry} className="text-accent hover:underline">Retry</button>}
        </li>
      )}
      {items.map((item, i) => {
        const hasPrefix = q && item.toLowerCase().startsWith(q);
        return (
          <li
            key={item}
            id={`${id}-${i}`}
            role="option"
            aria-selected={i === activeIndex}
            onMouseDown={(e) => e.preventDefault()}
            onMouseEnter={() => onHover(i)}
            className={`flex items-center gap-3 px-4 py-2 text-body ${i === activeIndex ? "bg-accent-subtle" : ""}`}
          >
            <Search aria-hidden="true" className="h-4 w-4 shrink-0 text-tertiary" />
            <button type="button" tabIndex={-1} onClick={() => onSelect(item)} className="min-w-0 flex-1 truncate text-left text-secondary">
              {hasPrefix ? (<>{item.slice(0, q.length)}<span className="font-medium text-primary">{item.slice(q.length)}</span></>) : item}
            </button>
            <button
              type="button"
              tabIndex={-1}
              aria-label={`Use “${item}” in search box`}
              onClick={() => onFill(item)}
              className="rounded-sm p-1 text-tertiary hover:bg-hover hover:text-primary"
            >
              {fillIcon}
            </button>
          </li>
        );
      })}
    </ul>
  );
}
